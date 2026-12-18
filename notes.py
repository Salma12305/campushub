"""Course Notes Hub.

Lecturer uploads go straight to  notes/<COURSE>/...   (published)
Student uploads go to            pending/<COURSE>/... and move to notes/ when the course lecturer approves.
On AWS, every new file in notes/ triggers the Lambda, which emails followers of that course.
"""
import os
import uuid

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

import aws
import db
from auth import followed_courses, lecturer_courses, login_required, role_required

bp = Blueprint("notes", __name__, url_prefix="/notes")
ALLOWED = {".pdf", ".pptx", ".ppt", ".docx", ".doc", ".zip", ".png", ".jpg", ".jpeg", ".txt"}


def _can_approve(course):
    return g.user["role"] == "admin" or (g.user["role"] == "lecturer" and course in lecturer_courses(g.user["id"]))


def pending_count(user):
    """Number of student uploads waiting for this lecturer (or for any lecturer, if admin)."""
    if user["role"] == "admin":
        return db.query("SELECT COUNT(*) AS n FROM notes WHERE status = 'pending'", one=True)["n"]
    if user["role"] == "lecturer":
        return db.query("SELECT COUNT(*) AS n FROM notes n JOIN lecturer_courses lc "
                        "ON lc.course_code = n.course_code AND lc.user_id = %s WHERE n.status = 'pending'",
                        (user["id"],), one=True)["n"]
    return 0


@bp.route("/")
@login_required
def index():
    courses = db.query("SELECT course_code, COUNT(*) AS n, MAX(created_at) AS last FROM notes "
                       "WHERE status = 'published' GROUP BY course_code ORDER BY course_code")
    return render_template("notes/list.html", courses=courses, following=followed_courses(g.user["id"]))


@bp.route("/course/<code>")
@login_required
def course(code):
    code = code.upper()
    notes = db.query("SELECT n.*, u.name AS uploader, u.role AS uploader_role FROM notes n JOIN users u ON u.id = n.uploader_id "
                     "WHERE n.course_code = %s AND n.status = 'published' ORDER BY n.upvotes DESC, n.created_at DESC", (code,))
    voted = {r["note_id"] for r in db.query("SELECT note_id FROM votes WHERE user_id = %s", (g.user["id"],))}
    return render_template("notes/course.html", code=code, notes=notes, voted=voted,
                           following=code in followed_courses(g.user["id"]), can_manage=_can_approve(code))


@bp.route("/<int:note_id>/remove", methods=["POST"])
@role_required("lecturer", "admin")
def remove(note_id):
    """Moderation: admin, or the course lecturer, removes a published file."""
    note = db.query("SELECT * FROM notes WHERE id = %s", (note_id,), one=True)
    if note is None:
        abort(404)
    if not _can_approve(note["course_code"]):
        abort(403)
    aws.delete(note["s3_key"])
    db.execute("DELETE FROM votes WHERE note_id = %s", (note_id,))
    db.execute("DELETE FROM notes WHERE id = %s", (note_id,))
    flash("File removed.", "info")
    return redirect(url_for("notes.course", code=note["course_code"]))


@bp.route("/upload", methods=["GET", "POST"])
@login_required
def upload():
    if request.method == "POST":
        code = request.form["course_code"].strip().upper()
        title = request.form["title"].strip()
        file = request.files.get("file")
        if not code or not title or not file or not file.filename:
            flash("Course, title and file are all required.", "danger")
            return redirect(url_for("notes.upload"))
        ext = os.path.splitext(file.filename)[1].lower()
        if ext not in ALLOWED:
            flash("That file type is not allowed.", "danger")
            return redirect(url_for("notes.upload"))
        official = _can_approve(code)
        name = f"{uuid.uuid4().hex[:8]}_{secure_filename(file.filename)}"
        key = f"{'notes' if official else 'pending'}/{code}/{name}"
        aws.put_file(key, file.stream, file.mimetype)
        db.execute("INSERT INTO notes (course_code, uploader_id, title, s3_key, status) VALUES (%s, %s, %s, %s, %s)",
                   (code, g.user["id"], title, key, "published" if official else "pending"))
        if official:
            aws.notify_course_locally(code, f"New notes for {code}", f"New file posted in {code}: {title}")
            flash("Published.", "success")
            return redirect(url_for("notes.course", code=code))
        flash("Uploaded. It will appear once the course lecturer approves it.", "info")
        return redirect(url_for("notes.index"))
    return render_template("notes/upload.html", my_courses=lecturer_courses(g.user["id"]))


@bp.route("/pending")
@role_required("lecturer", "admin")
def pending():
    if g.user["role"] == "admin":
        rows = db.query("SELECT n.*, u.name AS uploader FROM notes n JOIN users u ON u.id = n.uploader_id "
                        "WHERE n.status = 'pending' ORDER BY n.created_at")
    else:
        rows = db.query("SELECT n.*, u.name AS uploader FROM notes n JOIN users u ON u.id = n.uploader_id "
                        "JOIN lecturer_courses lc ON lc.course_code = n.course_code AND lc.user_id = %s "
                        "WHERE n.status = 'pending' ORDER BY n.created_at", (g.user["id"],))
    for r in rows:
        r["url"] = aws.file_url(r["s3_key"])
    return render_template("notes/pending.html", notes=rows)


@bp.route("/<int:note_id>/review", methods=["POST"])
@role_required("lecturer", "admin")
def review(note_id):
    note = db.query("SELECT * FROM notes WHERE id = %s AND status = 'pending'", (note_id,), one=True)
    if note is None:
        abort(404)
    if not _can_approve(note["course_code"]):
        abort(403)
    if request.form.get("action") == "approve":
        new_key = "notes/" + note["s3_key"].split("/", 1)[1]
        aws.move(note["s3_key"], new_key)  # on AWS this copy into notes/ fires the Lambda
        db.execute("UPDATE notes SET status = 'published', s3_key = %s WHERE id = %s", (new_key, note_id))
        aws.notify_course_locally(note["course_code"], f"New notes for {note['course_code']}",
                                  f"New file posted in {note['course_code']}: {note['title']}")
        flash("Approved and published.", "success")
    else:
        aws.delete(note["s3_key"])
        db.execute("DELETE FROM notes WHERE id = %s", (note_id,))
        flash("Rejected and removed.", "info")
    return redirect(url_for("notes.pending"))


@bp.route("/<int:note_id>/download")
@login_required
def download(note_id):
    note = db.query("SELECT * FROM notes WHERE id = %s AND status = 'published'", (note_id,), one=True)
    if note is None:
        abort(404)
    return redirect(aws.file_url(note["s3_key"], download_name=note["s3_key"].rsplit("/", 1)[-1][9:]))


@bp.route("/<int:note_id>/vote", methods=["POST"])
@login_required
def vote(note_id):
    note = db.query("SELECT * FROM notes WHERE id = %s", (note_id,), one=True)
    if note is None:
        abort(404)
    if note["uploader_id"] == g.user["id"]:
        flash("You can't upvote your own upload.", "warning")
        return redirect(url_for("notes.course", code=note["course_code"]))
    try:
        db.execute("INSERT INTO votes (user_id, note_id) VALUES (%s, %s)", (g.user["id"], note_id))
        db.execute("UPDATE notes SET upvotes = upvotes + 1 WHERE id = %s", (note_id,))
    except db.IntegrityError:
        flash("You already upvoted this.", "info")
    return redirect(url_for("notes.course", code=note["course_code"]))


@bp.route("/course/<code>/follow", methods=["POST"])
@login_required
def follow(code):
    code = code.upper()
    if request.form.get("action") == "unfollow":
        db.execute("DELETE FROM follows WHERE user_id = %s AND course_code = %s", (g.user["id"], code))
        flash(f"Unfollowed {code}.", "info")
    else:
        try:
            db.execute("INSERT INTO follows (user_id, course_code) VALUES (%s, %s)", (g.user["id"], code))
        except db.IntegrityError:
            pass
        flash(f"Following {code}. You'll get an email when new notes are posted.", "success")
    aws.sync_courses(g.user["email"], followed_courses(g.user["id"]))
    return redirect(url_for("notes.course", code=code))
