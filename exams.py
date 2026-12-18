"""Exam Seat Allocator: lecturer uploads a student CSV, the system seats everyone with no clashes.

The hard part (and the video's "hardest problem"):
  * all seats for an exam are written in ONE transaction: if anything fails, nothing is saved
  * if the halls are too small, nothing is saved and the lecturer is told how many seats are missing
  * a student already seated in another exam at the same date and time is flagged, not seated
  * the database itself refuses duplicates: PRIMARY KEY(exam_id, student_no) and UNIQUE(exam_id, hall_id, seat_no)
"""
import csv
import io

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for

import aws
import db
from auth import lecturer_courses, login_required, role_required

bp = Blueprint("exams", __name__, url_prefix="/exams")


def _can_manage(exam):
    return g.user["role"] == "admin" or (g.user["role"] == "lecturer" and exam["lecturer_id"] == g.user["id"])


def _exam_or_404(exam_id):
    exam = db.query("SELECT * FROM exams WHERE id = %s", (exam_id,), one=True)
    if exam is None:
        abort(404)
    return exam


@bp.route("/")
@login_required
def index():
    if g.user["role"] in ("lecturer", "admin"):
        where, args = ("", ()) if g.user["role"] == "admin" else ("WHERE e.lecturer_id = %s", (g.user["id"],))
        exams = db.query(
            "SELECT e.*, u.name AS lecturer, (SELECT COUNT(*) FROM exam_students s WHERE s.exam_id = e.id) AS n_students, "
            "(SELECT COUNT(*) FROM seats s WHERE s.exam_id = e.id) AS n_seated "
            f"FROM exams e JOIN users u ON u.id = e.lecturer_id {where} ORDER BY e.exam_date, e.start_time", args)
        return render_template("exams/manage.html", exams=exams)
    # student: their own seats, matched by student number or email
    seats = db.query(
        "SELECT e.course_code, e.title, e.exam_date, e.start_time, h.name AS hall, s.seat_no "
        "FROM seats s JOIN exams e ON e.id = s.exam_id JOIN halls h ON h.id = s.hall_id "
        "JOIN exam_students es ON es.exam_id = s.exam_id AND es.student_no = s.student_no "
        "WHERE es.student_no = %s OR es.email = %s ORDER BY e.exam_date, e.start_time",
        (g.user["student_no"] or "-", g.user["email"]))
    return render_template("exams/my_seats.html", seats=seats)


@bp.route("/new", methods=["GET", "POST"])
@role_required("lecturer", "admin")
def new():
    courses = lecturer_courses(g.user["id"])
    if request.method == "POST":
        f = request.form
        code = f["course_code"].strip().upper()
        if g.user["role"] == "lecturer" and code not in courses:
            flash("You can only create exams for your own courses.", "danger")
            return redirect(url_for("exams.new"))
        exam_id, _ = db.execute(
            "INSERT INTO exams (course_code, title, exam_date, start_time, lecturer_id) VALUES (%s, %s, %s, %s, %s)",
            (code, f["title"].strip(), f["exam_date"], f["start_time"], g.user["id"]))
        flash("Exam created. Now upload the student list.", "success")
        return redirect(url_for("exams.detail", exam_id=exam_id))
    return render_template("exams/new.html", courses=courses)


@bp.route("/<int:exam_id>")
@role_required("lecturer", "admin")
def detail(exam_id):
    exam = _exam_or_404(exam_id)
    if not _can_manage(exam):
        abort(403)
    students = db.query("SELECT * FROM exam_students WHERE exam_id = %s ORDER BY student_no", (exam_id,))
    halls = db.query("SELECT * FROM halls ORDER BY name")
    seats = db.query("SELECT s.*, h.name AS hall, es.name FROM seats s JOIN halls h ON h.id = s.hall_id "
                     "JOIN exam_students es ON es.exam_id = s.exam_id AND es.student_no = s.student_no "
                     "WHERE s.exam_id = %s ORDER BY h.name, s.seat_no", (exam_id,))
    hall_files = {h["name"]: aws.file_url(f"exams/{exam_id}/hall_{h['id']}.csv", f"{exam['course_code']}_{h['name']}.csv")
                  for h in halls if any(s["hall_id"] == h["id"] for s in seats)}
    return render_template("exams/detail.html", exam=exam, students=students, halls=halls, seats=seats,
                           capacity=sum(h["capacity"] for h in halls), hall_files=hall_files)


@bp.route("/<int:exam_id>/upload", methods=["POST"])
@role_required("lecturer", "admin")
def upload(exam_id):
    exam = _exam_or_404(exam_id)
    if not _can_manage(exam):
        abort(403)
    file = request.files.get("csv")
    if not file or not file.filename.lower().endswith(".csv"):
        flash("Please choose a .csv file with columns: student_no, name, email", "danger")
        return redirect(url_for("exams.detail", exam_id=exam_id))
    text = file.read().decode("utf-8-sig")
    rows, problems, seen = [], [], set()
    for i, r in enumerate(csv.DictReader(io.StringIO(text)), start=2):
        r = {k.strip().lower(): (v or "").strip() for k, v in r.items() if k}
        if not r.get("student_no") or not r.get("email"):
            problems.append(f"line {i}: missing student_no or email")
        elif r["student_no"] in seen:
            problems.append(f"line {i}: duplicate student {r['student_no']}")
        else:
            seen.add(r["student_no"])
            rows.append((exam_id, r["student_no"], r.get("name") or r["student_no"], r["email"].lower()))
    if not rows:
        flash("No valid rows found. Columns needed: student_no, name, email", "danger")
        return redirect(url_for("exams.detail", exam_id=exam_id))
    key = f"exams/{exam_id}/students.csv"
    aws.put_text(key, text)
    with db.transaction():
        db.execute("DELETE FROM seats WHERE exam_id = %s", (exam_id,))
        db.execute("DELETE FROM exam_students WHERE exam_id = %s", (exam_id,))
        for row in rows:
            db.execute("INSERT INTO exam_students (exam_id, student_no, name, email) VALUES (%s, %s, %s, %s)", row)
        db.execute("UPDATE exams SET csv_key = %s, seated_at = NULL WHERE id = %s", (key, exam_id))
    flash(f"Loaded {len(rows)} students." + (f" Skipped: {'; '.join(problems[:5])}" if problems else ""),
          "warning" if problems else "success")
    return redirect(url_for("exams.detail", exam_id=exam_id))


def allocate(exam):
    """Returns (seated_count, flagged_students). Raises ValueError if capacity is short."""
    exam_id = exam["id"]
    students = db.query("SELECT * FROM exam_students WHERE exam_id = %s ORDER BY student_no", (exam_id,))
    halls = db.query("SELECT * FROM halls ORDER BY name")
    clash_rows = db.query(
        "SELECT s.student_no FROM seats s JOIN exams e ON e.id = s.exam_id "
        "WHERE e.exam_date = %s AND e.start_time = %s AND e.id <> %s",
        (str(exam["exam_date"])[:10], exam["start_time"], exam_id))
    clashing = {r["student_no"] for r in clash_rows}
    flagged = [s for s in students if s["student_no"] in clashing]
    to_seat = [s for s in students if s["student_no"] not in clashing]

    capacity = sum(h["capacity"] for h in halls)
    if len(to_seat) > capacity:
        raise ValueError(f"Not enough seats: {len(to_seat)} students but only {capacity} seats. "
                         f"Need {len(to_seat) - capacity} more seats. Nothing was saved.")

    plan, i = [], 0
    for h in halls:
        for seat_no in range(1, h["capacity"] + 1):
            if i == len(to_seat):
                break
            plan.append((exam_id, to_seat[i]["student_no"], h["id"], seat_no))
            i += 1

    with db.transaction():  # all or nothing
        db.execute("DELETE FROM seats WHERE exam_id = %s", (exam_id,))
        for row in plan:
            db.execute("INSERT INTO seats (exam_id, student_no, hall_id, seat_no) VALUES (%s, %s, %s, %s)", row)
        db.execute("UPDATE exams SET seated_at = CURRENT_TIMESTAMP WHERE id = %s", (exam_id,))
    return len(plan), flagged


@bp.route("/<int:exam_id>/allocate", methods=["POST"])
@role_required("lecturer", "admin")
def run_allocation(exam_id):
    exam = _exam_or_404(exam_id)
    if not _can_manage(exam):
        abort(403)
    try:
        seated, flagged = allocate(exam)
    except ValueError as e:
        flash(str(e), "danger")
        return redirect(url_for("exams.detail", exam_id=exam_id))

    # hall lists to S3 + one email per student
    rows = db.query("SELECT s.*, h.name AS hall, es.name, es.email FROM seats s JOIN halls h ON h.id = s.hall_id "
                    "JOIN exam_students es ON es.exam_id = s.exam_id AND es.student_no = s.student_no "
                    "WHERE s.exam_id = %s ORDER BY h.name, s.seat_no", (exam_id,))
    by_hall = {}
    for r in rows:
        by_hall.setdefault(r["hall_id"], []).append(r)
    for hall_id, lst in by_hall.items():
        out = io.StringIO()
        w = csv.writer(out)
        w.writerow(["seat_no", "student_no", "name"])
        for r in lst:
            w.writerow([r["seat_no"], r["student_no"], r["name"]])
        aws.put_text(f"exams/{exam_id}/hall_{hall_id}.csv", out.getvalue())
    when = f"{str(exam['exam_date'])[:10]} at {exam['start_time']}"
    for r in rows:
        aws.notify_user(r["email"], f"Your seat for {exam['course_code']}",
                        f"{exam['course_code']} {exam['title']} on {when}: {r['hall']}, seat {r['seat_no']}.")
    msg = f"Seated {seated} students and emailed each one."
    if flagged:
        msg += f" {len(flagged)} student(s) not seated because they have another exam at the same time: " + \
               ", ".join(s["student_no"] for s in flagged[:10])
    flash(msg, "warning" if flagged else "success")
    return redirect(url_for("exams.detail", exam_id=exam_id))
