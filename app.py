"""CampusHub entry point.

Local:  python seed.py   then   python app.py     -> http://localhost:5000
AWS:    gunicorn -w 3 -b 0.0.0.0:80 app:app       (started by the user-data script)
"""
import logging
import os
import socket
import time

from flask import Flask, abort, g, render_template, send_from_directory

import aws
import config
import db
from auth import bp as auth_bp, followed_courses, lecturer_courses, login_required


def create_app():
    app = Flask(__name__)
    app.config["SECRET_KEY"] = config.SECRET_KEY
    app.config["MAX_CONTENT_LENGTH"] = 25 * 1024 * 1024  # 25 MB uploads
    logging.basicConfig(level=logging.INFO)

    db.init_app(app)
    try:
        db.init_db()  # creates tables if they don't exist (safe to run on every server)
    except Exception as e:
        app.logger.error("Could not initialise the database: %s", e)

    from admin import bp as admin_bp
    from assistant import SUGGESTIONS, bp as assistant_bp
    from exams import bp as exams_bp
    from lostfound import bp as lf_bp
    from notes import bp as notes_bp
    for bp in (auth_bp, lf_bp, exams_bp, notes_bp, admin_bp, assistant_bp):
        app.register_blueprint(bp)

    @app.context_processor
    def inject():
        from notes import pending_count
        pending = 0
        if g.get("user") is not None:
            try:
                pending = pending_count(g.user)
            except Exception:
                pending = 0
        # server name in the footer: handy in the video to show the load balancer switching servers
        role = g.user["role"] if g.get("user") is not None else "student"
        return {"server_name": socket.gethostname(), "using_aws": aws.using_s3(), "nav_pending": pending,
                "assistant_suggestions": SUGGESTIONS.get(role, [])}

    def count(sql, args=()):
        return db.query(sql, args, one=True)["n"]

    def in_list(values):
        return ", ".join(["%s"] * len(values))

    @app.route("/")
    @login_required
    def index():
        u = g.user
        if u["role"] == "admin":
            stats = {
                "students": count("SELECT COUNT(*) AS n FROM users WHERE role = 'student'"),
                "lecturers": count("SELECT COUNT(*) AS n FROM users WHERE role = 'lecturer'"),
                "halls": count("SELECT COUNT(*) AS n FROM halls"),
                "seats": count("SELECT COALESCE(SUM(capacity), 0) AS n FROM halls"),
                "exams": count("SELECT COUNT(*) AS n FROM exams"),
                "unseated": count("SELECT COUNT(*) AS n FROM exams WHERE seated_at IS NULL"),
                "pending": count("SELECT COUNT(*) AS n FROM notes WHERE status = 'pending'"),
                "notes": count("SELECT COUNT(*) AS n FROM notes WHERE status = 'published'"),
                "open_items": count("SELECT COUNT(*) AS n FROM items WHERE status = 'open'"),
                "returned": count("SELECT COUNT(*) AS n FROM items WHERE status = 'returned'"),
                "matches": count("SELECT COUNT(*) AS n FROM matches"),
            }
            recent_users = db.query("SELECT * FROM users ORDER BY created_at DESC, id DESC LIMIT 6")
            no_courses = db.query("SELECT * FROM users u WHERE role = 'lecturer' AND NOT EXISTS "
                                  "(SELECT 1 FROM lecturer_courses lc WHERE lc.user_id = u.id)")
            return render_template("dash_admin.html", stats=stats, recent_users=recent_users, no_courses=no_courses)

        if u["role"] == "lecturer":
            codes = lecturer_courses(u["id"])
            exams = db.query(
                "SELECT e.*, (SELECT COUNT(*) FROM exam_students s WHERE s.exam_id = e.id) AS n_students, "
                "(SELECT COUNT(*) FROM seats s WHERE s.exam_id = e.id) AS n_seated "
                "FROM exams e WHERE e.lecturer_id = %s ORDER BY e.exam_date, e.start_time LIMIT 6", (u["id"],))
            notes, followers = [], 0
            if codes:
                notes = db.query(f"SELECT n.*, us.name AS uploader FROM notes n JOIN users us ON us.id = n.uploader_id "
                                 f"WHERE n.status = 'published' AND n.course_code IN ({in_list(codes)}) "
                                 "ORDER BY n.created_at DESC, n.id DESC LIMIT 5", tuple(codes))
                followers = count(f"SELECT COUNT(DISTINCT user_id) AS n FROM follows WHERE course_code IN ({in_list(codes)})",
                                  tuple(codes))
            return render_template("dash_lecturer.html", codes=codes, exams=exams, notes=notes, followers=followers)

        # student
        seats = db.query(
            "SELECT e.course_code, e.title, e.exam_date, e.start_time, h.name AS hall, s.seat_no FROM seats s "
            "JOIN exams e ON e.id = s.exam_id JOIN halls h ON h.id = s.hall_id "
            "JOIN exam_students es ON es.exam_id = s.exam_id AND es.student_no = s.student_no "
            "WHERE es.student_no = %s OR es.email = %s ORDER BY e.exam_date, e.start_time LIMIT 4",
            (u["student_no"] or "-", u["email"]))
        my_items = db.query(
            "SELECT i.*, (SELECT COUNT(*) FROM matches m WHERE m.lost_id = i.id OR m.found_id = i.id) AS n_matches "
            "FROM items i WHERE i.user_id = %s AND i.status = 'open' ORDER BY i.created_at DESC LIMIT 4", (u["id"],))
        recent = db.query("SELECT * FROM items WHERE status = 'open' AND user_id <> %s "
                          "ORDER BY created_at DESC, id DESC LIMIT 4", (u["id"],))
        follows = followed_courses(u["id"])
        latest_notes = []
        if follows:
            latest_notes = db.query(f"SELECT * FROM notes WHERE status = 'published' AND course_code IN ({in_list(follows)}) "
                                    "ORDER BY created_at DESC, id DESC LIMIT 5", tuple(follows))
        return render_template("dash_student.html", seats=seats, my_items=my_items, recent=recent,
                               follows=follows, latest_notes=latest_notes)

    @app.route("/health")
    def health():
        return "ok", 200  # used by the load balancer's target group

    @app.route("/stress")
    def stress():
        """Burns CPU for ~2 seconds so the load test can trigger Auto Scaling in the demo."""
        end = time.time() + 2
        x = 0
        while time.time() < end:
            x += 1
        return f"busy on {socket.gethostname()}", 200

    @app.route("/files/<path:key>")
    @login_required
    def local_file(key):
        if aws.using_s3():
            abort(404)  # on AWS files are served by S3 presigned links
        return send_from_directory(os.path.abspath(config.LOCAL_STORAGE), key)

    return app


app = create_app()

if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
