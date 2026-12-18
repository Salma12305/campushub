"""Admin: exam halls, users and roles, lecturer courses."""
from flask import Blueprint, flash, g, redirect, render_template, request, url_for

import db
from auth import role_required

bp = Blueprint("admin", __name__, url_prefix="/admin")
ROLES = ("student", "lecturer", "admin")


@bp.route("/halls", methods=["GET", "POST"])
@role_required("admin")
def halls():
    if request.method == "POST":
        if request.form.get("action") == "delete":
            used = db.query("SELECT 1 FROM seats WHERE hall_id = %s LIMIT 1", (request.form["hall_id"],))
            if used:
                flash("That hall has seated students. Re-run those exams without it first.", "danger")
            else:
                db.execute("DELETE FROM halls WHERE id = %s", (request.form["hall_id"],))
                flash("Hall removed.", "info")
        else:
            try:
                cap = int(request.form["capacity"])
                assert cap > 0
                db.execute("INSERT INTO halls (name, capacity) VALUES (%s, %s)", (request.form["name"].strip(), cap))
                flash("Hall added.", "success")
            except (ValueError, AssertionError):
                flash("Capacity must be a positive number.", "danger")
            except db.IntegrityError:
                flash("A hall with that name already exists.", "danger")
        return redirect(url_for("admin.halls"))
    rows = db.query("SELECT h.*, (SELECT COUNT(DISTINCT exam_id) FROM seats s WHERE s.hall_id = h.id) AS n_exams "
                    "FROM halls h ORDER BY h.name")
    return render_template("admin/halls.html", halls=rows, total=sum(h["capacity"] for h in rows))


@bp.route("/users", methods=["GET", "POST"])
@role_required("admin")
def users():
    if request.method == "POST":
        uid = int(request.form["user_id"])
        action = request.form.get("action")
        back = redirect(url_for("admin.users", role=request.args.get("role", ""), q=request.args.get("q", "")))
        if uid == g.user["id"] and action == "role":
            flash("You can't change your own role.", "warning")
            return back
        if action == "role" and request.form["role"] in ROLES:
            new_role = request.form["role"]
            if new_role == "student":
                db.execute("UPDATE users SET role = 'student' WHERE id = %s", (uid,))
                db.execute("DELETE FROM lecturer_courses WHERE user_id = %s", (uid,))
                flash("Now a student. Add their student number so exam lists can find them.", "success")
            else:
                # staff have no student number; only lecturers keep taught courses
                db.execute("UPDATE users SET role = %s, student_no = NULL WHERE id = %s", (new_role, uid))
                if new_role == "admin":
                    db.execute("DELETE FROM lecturer_courses WHERE user_id = %s", (uid,))
                flash(f"Now {'a lecturer' if new_role == 'lecturer' else 'an admin'}. Student number removed.", "success")
        elif action == "student_no":
            sno = request.form.get("student_no", "").strip() or None
            user = db.query("SELECT role FROM users WHERE id = %s", (uid,), one=True)
            if user and user["role"] == "student":
                db.execute("UPDATE users SET student_no = %s WHERE id = %s", (sno, uid))
                flash("Student number saved.", "success")
        elif action == "add_course":
            code = request.form["course_code"].strip().upper()
            if code:
                try:
                    db.execute("INSERT INTO lecturer_courses (user_id, course_code) VALUES (%s, %s)", (uid, code))
                except db.IntegrityError:
                    pass
                flash(f"{code} assigned.", "success")
        elif action == "remove_course":
            db.execute("DELETE FROM lecturer_courses WHERE user_id = %s AND course_code = %s",
                       (uid, request.form["course_code"]))
            flash("Course removed.", "info")
        return back

    role, q = request.args.get("role", ""), request.args.get("q", "").strip()
    sql, args = "SELECT * FROM users WHERE 1 = 1", []
    if role in ROLES:
        sql += " AND role = %s"; args.append(role)
    if q:
        sql += " AND (name LIKE %s OR email LIKE %s OR student_no LIKE %s)"; args += [f"%{q}%"] * 3
    rows = db.query(sql + " ORDER BY CASE role WHEN 'admin' THEN 0 WHEN 'lecturer' THEN 1 ELSE 2 END, name", tuple(args))
    counts = {r["role"]: r["n"] for r in db.query("SELECT role, COUNT(*) AS n FROM users GROUP BY role")}
    courses = {}
    for r in db.query("SELECT * FROM lecturer_courses ORDER BY course_code"):
        courses.setdefault(r["user_id"], []).append(r["course_code"])
    return render_template("admin/users.html", users=rows, courses=courses, counts=counts, role=role, q=q)
