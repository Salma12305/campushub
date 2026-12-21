"""CampusHub Assistant: a chat box that answers questions from the live database.

It runs inside the Flask app on the EC2 servers and reads RDS, so it works on AWS with no extra
service and costs nothing. It never invents an answer: every reply comes from a database query,
and it only shows what the person asking is allowed to see (students see their own seats,
lecturers see their own exams, the admin sees everything).

Examples:
  student   "where is my exam?"  "my CC401 seat"  "any new notes?"  "did anyone find my calculator?"
  lecturer  "which halls are free?"  "will CC401 fit?"  "my exams"  "pending approvals"
  admin     "what needs my attention?"  "how many seats do we have?"
"""
import re
from datetime import date, datetime

from flask import Blueprint, g, jsonify, render_template, request, url_for

import db
from auth import followed_courses, lecturer_courses, login_required

bp = Blueprint("assistant", __name__, url_prefix="/assistant")

COURSE_RE = re.compile(r"\b([a-z]{2,4})\s?-?(\d{3})\b", re.I)
STOP = {"the", "and", "with", "for", "my", "a", "an", "of", "in", "on", "lost", "found", "near", "anyone", "has",
        "have", "did", "someone", "somebody", "find", "seen", "where", "is", "was", "who", "any", "i", "me", "it",
        "item", "items", "lost&found", "please", "can", "you", "there", "a", "been", "handed"}

SUGGESTIONS = {
    "student": ["Where is my exam?", "Any new notes?", "My lost items", "Has anyone found a calculator?"],
    "lecturer": ["Which halls are free?", "Will CC401 fit?", "My exams", "Pending approvals"],
    "admin": ["What needs my attention?", "How many seats do we have?", "All exams", "Pending approvals"],
}


# ------------------------------------------------------------------ helpers
def _fmt_date(v):
    if isinstance(v, (date, datetime)):
        d = v if isinstance(v, date) else v.date()
    else:
        try:
            d = date.fromisoformat(str(v)[:10])
        except ValueError:
            return str(v)
    return d.strftime("%a %d %b %Y")


def _course(q):
    m = COURSE_RE.search(q)
    return (m.group(1) + m.group(2)).upper() if m else None


def _has(q, *words):
    return any(re.search(r"\b" + re.escape(w), q) for w in words)


def _in_list(values):
    return ", ".join(["%s"] * len(values))


def reply(text, items=None, role=None):
    return {"text": text, "items": items or [], "suggestions": SUGGESTIONS.get(role or g.user["role"], [])}


def _total_seats():
    return db.query("SELECT COALESCE(SUM(capacity), 0) AS n FROM halls", one=True)["n"]


# ------------------------------------------------------------------ answers
def my_seats(course=None):
    u = g.user
    if u["role"] != "student":
        return my_exams(course)
    rows = db.query(
        "SELECT e.course_code, e.title, e.exam_date, e.start_time, h.name AS hall, s.seat_no FROM seats s "
        "JOIN exams e ON e.id = s.exam_id JOIN halls h ON h.id = s.hall_id "
        "JOIN exam_students es ON es.exam_id = s.exam_id AND es.student_no = s.student_no "
        "WHERE es.student_no = %s OR es.email = %s ORDER BY e.exam_date, e.start_time",
        (u["student_no"] or "-", u["email"]))
    if course:
        rows = [r for r in rows if r["course_code"] == course]
    if not rows:
        waiting = db.query(
            "SELECT e.course_code FROM exam_students es JOIN exams e ON e.id = es.exam_id "
            "WHERE (es.student_no = %s OR es.email = %s) AND e.seated_at IS NULL",
            (u["student_no"] or "-", u["email"]))
        if course:
            waiting = [w for w in waiting if w["course_code"] == course]
        if waiting:
            return reply(f"You're on the list for {waiting[0]['course_code']}, but seats haven't been assigned yet. "
                         "You'll get an email as soon as they are.")
        return reply(f"I couldn't find a seat for you{' in ' + course if course else ''} yet. "
                     "When your lecturer seats the exam, it will show up here and you'll get an email.")
    first = rows[0]
    text = (f"Your {first['course_code']} exam is in {first['hall']}, seat {first['seat_no']}, "
            f"on {_fmt_date(first['exam_date'])} at {first['start_time']}.")
    if len(rows) > 1:
        text += f" You have {len(rows)} seated exams in total:"
    items = [{"title": f"{r['course_code']} · {r['hall']}, seat {r['seat_no']}",
              "sub": f"{r['title']} · {_fmt_date(r['exam_date'])} at {r['start_time']}",
              "url": url_for("exams.index")} for r in rows] if len(rows) > 1 else \
        [{"title": "Open My exam seats", "sub": "See all your halls and seats", "url": url_for("exams.index")}]
    return reply(text, items)


def halls(course=None):
    rows = db.query("SELECT name, capacity FROM halls ORDER BY name")
    total = sum(r["capacity"] for r in rows)
    if not rows:
        return reply("There are no exam halls yet. The admin can add them under Admin → Exam halls.")
    text = f"There are {len(rows)} exam halls with {total} seats in total."
    if g.user["role"] in ("lecturer", "admin"):
        text += " Each exam uses all the halls, so an exam can seat up to that many students."
    items = [{"title": r["name"], "sub": f"{r['capacity']} seats",
              "url": url_for("admin.halls") if g.user["role"] == "admin" else None} for r in rows]
    if course:
        fit = will_it_fit(course)
        text = fit["text"] + " " + text
    return reply(text, items)


def will_it_fit(course):
    u = g.user
    if u["role"] == "student":
        return reply("Only lecturers and the exam office can check hall capacity for a class.")
    args = [course]
    where = "e.course_code = %s"
    if u["role"] == "lecturer":
        where += " AND e.lecturer_id = %s"
        args.append(u["id"])
    exam = db.query(f"SELECT e.*, (SELECT COUNT(*) FROM exam_students s WHERE s.exam_id = e.id) AS n "
                    f"FROM exams e WHERE {where} ORDER BY e.exam_date DESC, e.id DESC", tuple(args), one=True)
    total = _total_seats()
    if exam is None:
        return reply(f"I couldn't find a {course} exam{' of yours' if u['role'] == 'lecturer' else ''}. "
                     f"Right now there are {total} seats in all halls.")
    if not exam["n"]:
        return reply(f"The {course} exam has no class list yet. Upload the CSV and I'll tell you if it fits "
                     f"in the {total} seats we have.",
                     [{"title": f"Open {course} exam", "sub": "Upload the class list", "url": url_for("exams.detail", exam_id=exam["id"])}])
    if exam["n"] <= total:
        text = (f"Yes. {course} has {exam['n']} student{'s' if exam['n'] != 1 else ''} and there are {total} seats, "
                f"so it fits with {total - exam['n']} to spare.")
    else:
        text = (f"No. {course} has {exam['n']} students but there are only {total} seats, so you need "
                f"{exam['n'] - total} more. Ask the exam office to add a hall.")
    return reply(text, [{"title": f"Open {course} exam", "sub": "Seat the students", "url": url_for("exams.detail", exam_id=exam["id"])}])


def my_exams(course=None):
    u = g.user
    if u["role"] == "student":
        return my_seats(course)
    where, args = ("", ()) if u["role"] == "admin" else ("WHERE e.lecturer_id = %s", (u["id"],))
    rows = db.query("SELECT e.*, (SELECT COUNT(*) FROM exam_students s WHERE s.exam_id = e.id) AS n_students, "
                    "(SELECT COUNT(*) FROM seats s WHERE s.exam_id = e.id) AS n_seated "
                    f"FROM exams e {where} ORDER BY e.exam_date, e.start_time", args)
    if course:
        rows = [r for r in rows if r["course_code"] == course]
    if not rows:
        return reply("There are no exams yet." if u["role"] == "admin" else
                     "You don't have any exams yet. Create one under My exams → New exam.",
                     [{"title": "New exam", "sub": "Create an exam", "url": url_for("exams.new")}])
    unseated = sum(1 for r in rows if not r["seated_at"])
    text = f"{'There are' if u['role'] == 'admin' else 'You have'} {len(rows)} exam{'s' if len(rows) != 1 else ''}"
    text += f", {unseated} still waiting to be seated." if unseated else ", all seated."
    items = [{"title": f"{r['course_code']} · {r['title']}",
              "sub": f"{_fmt_date(r['exam_date'])} at {r['start_time']} · "
                     + (f"{r['n_seated']} of {r['n_students']} seated" if r["seated_at"] else f"{r['n_students']} students, not seated"),
              "url": url_for("exams.detail", exam_id=r["id"])} for r in rows[:6]]
    return reply(text, items)


def notes(course=None):
    u = g.user
    if course:
        codes = [course]
    elif u["role"] == "lecturer":
        codes = lecturer_courses(u["id"])
    else:
        codes = followed_courses(u["id"])
    if codes:
        rows = db.query(f"SELECT n.*, us.name AS uploader FROM notes n JOIN users us ON us.id = n.uploader_id "
                        f"WHERE n.status = 'published' AND n.course_code IN ({_in_list(codes)}) "
                        "ORDER BY n.created_at DESC, n.id DESC LIMIT 5", tuple(codes))
    else:
        rows = db.query("SELECT n.*, us.name AS uploader FROM notes n JOIN users us ON us.id = n.uploader_id "
                        "WHERE n.status = 'published' ORDER BY n.created_at DESC, n.id DESC LIMIT 5")
    if not rows:
        where = course or ("your courses" if codes else "any course")
        return reply(f"There are no published notes for {where} yet.",
                     [{"title": "Browse course notes", "sub": "Follow a course to get an email for new notes", "url": url_for("notes.index")}])
    label = course or (", ".join(codes) if codes else "all courses")
    text = f"Here are the latest notes for {label}:"
    if not codes and u["role"] == "student":
        text += " (Tip: follow a course and I'll show just yours, and you'll get an email when new notes are up.)"
    items = [{"title": f"{r['course_code']} · {r['title']}", "sub": f"by {r['uploader']}",
              "url": url_for("notes.course", code=r["course_code"])} for r in rows]
    return reply(text, items)


def pending():
    u = g.user
    if u["role"] == "student":
        return reply("Note approvals are for lecturers. Your own uploads show up in the course once a lecturer approves them.")
    from notes import pending_count
    n = pending_count(u)
    if not n:
        return reply("Nothing is waiting for approval. All caught up!")
    return reply(f"{n} student upload{'s are' if n != 1 else ' is'} waiting for your approval.",
                 [{"title": "Open approvals", "sub": "Approve or reject student notes", "url": url_for("notes.pending")}])


def lost_found(q):
    u = g.user
    words = {w for w in re.findall(r"[a-z0-9]+", q) if len(w) >= 3 and w not in STOP}
    wants_mine = _has(q, "my item", "my lost", "my post", "my found", "my things") or not words
    if wants_mine:
        rows = db.query("SELECT i.*, (SELECT COUNT(*) FROM matches m WHERE m.lost_id = i.id OR m.found_id = i.id) AS n "
                        "FROM items i WHERE i.user_id = %s AND i.status = 'open' ORDER BY i.created_at DESC", (u["id"],))
        if not rows:
            return reply("You don't have any open Lost & Found posts.",
                         [{"title": "Post a lost or found item", "sub": "Lost & Found", "url": url_for("lf.new")}])
        matched = sum(1 for r in rows if r["n"])
        text = f"You have {len(rows)} open post{'s' if len(rows) != 1 else ''}"
        text += f", and {matched} {'has' if matched == 1 else 'have'} a possible match." if matched else ", no matches yet."
        items = [{"title": f"{r['type'].title()}: {r['title']}",
                  "sub": f"{r['building']} · " + (f"{r['n']} possible match{'es' if r['n'] != 1 else ''}" if r["n"] else "no match yet"),
                  "url": url_for("lf.detail", item_id=r["id"])} for r in rows[:6]]
        return reply(text, items)
    rows = db.query("SELECT * FROM items WHERE status = 'open' ORDER BY created_at DESC, id DESC")
    hits = [r for r in rows if words & set(re.findall(r"[a-z0-9]+", (r["title"] + " " + (r["description"] or "")).lower()))]
    want = "found" if _has(q, "found", "find", "seen", "handed") else None
    if want:
        hits = [r for r in hits if r["type"] == want]
    if not hits:
        return reply(f"No open {want + ' ' if want else ''}posts mention \"{' '.join(sorted(words))}\" yet. "
                     "Post it and you'll get an email the moment a match turns up.",
                     [{"title": "Post a lost or found item", "sub": "Lost & Found", "url": url_for("lf.new")}])
    items = [{"title": f"{r['type'].title()}: {r['title']}", "sub": f"{r['building']} · {r['category']}",
              "url": url_for("lf.detail", item_id=r["id"])} for r in hits[:6]]
    return reply(f"I found {len(hits)} open post{'s' if len(hits) != 1 else ''} that could be it:", items)


def attention():
    u = g.user
    if u["role"] != "admin":
        if u["role"] == "lecturer":
            exams = my_exams()
            p = pending()
            return reply(exams["text"] + " " + p["text"], exams["items"][:3] + p["items"])
        return my_seats()
    c = lambda sql: db.query(sql, one=True)["n"]  # noqa: E731
    unseated = c("SELECT COUNT(*) AS n FROM exams WHERE seated_at IS NULL")
    pend = c("SELECT COUNT(*) AS n FROM notes WHERE status = 'pending'")
    no_courses = c("SELECT COUNT(*) AS n FROM users u WHERE role = 'lecturer' AND NOT EXISTS "
                   "(SELECT 1 FROM lecturer_courses lc WHERE lc.user_id = u.id)")
    items = []
    if unseated:
        items.append({"title": f"{unseated} exam{'s' if unseated != 1 else ''} not seated", "sub": "All exams", "url": url_for("exams.index")})
    if pend:
        items.append({"title": f"{pend} note{'s' if pend != 1 else ''} waiting for approval", "sub": "Note approvals", "url": url_for("notes.pending")})
    if no_courses:
        items.append({"title": f"{no_courses} lecturer{'s' if no_courses != 1 else ''} without courses", "sub": "Users & roles", "url": url_for("admin.users")})
    text = "Here's what needs your attention:" if items else "Nothing needs your attention right now. All caught up!"
    return reply(text, items)


def help_reply():
    role = g.user["role"]
    first = g.user["name"].split()[0]
    what = {
        "student": "your exam hall and seat, new notes for your courses, and your Lost & Found posts",
        "lecturer": "exam halls and capacity, whether a class fits, your exams, and notes waiting for approval",
        "admin": "what needs attention, halls and seats, all exams, and pending approvals",
    }[role]
    return reply(f"Hi {first}! I'm the CampusHub Assistant. I answer from CampusHub's live data, so you can ask me about {what}.")


def answer(question):
    q = (question or "").strip().lower()
    if not q:
        return help_reply()
    course = _course(q)
    if re.search(r"\b(hello|hi|hey|help|salam)\b", q) or _has(q, "what can you", "who are you"):
        return help_reply()
    if g.user["role"] == "student" and _has(q, "my exam", "my seat", "where is my", "where's my", "which hall",
                                              "next exam", "when is my", "seat"):
        return my_seats(course)
    if _has(q, "attention", "summary", "overview", "to do", "todo", "anything new"):
        return attention()
    if _has(q, "approv", "pending", "review"):
        return pending()
    if _has(q, "fit", "enough seat", "enough room", "big enough", "capacity for"):
        return will_it_fit(course) if course else halls()
    if _has(q, "hall", "capacity", "how many seats", "seats do we", "room"):
        return halls(course)
    if _has(q, "seat", "where is my", "where's my", "which hall", "my exam", "next exam", "when is my"):
        return my_seats(course) if g.user["role"] == "student" else my_exams(course)
    if _has(q, "exam"):
        return my_exams(course)
    if _has(q, "note", "slide", "lecture", "material", "upload", "pdf"):
        return notes(course)
    if _has(q, "lost", "found", "find", "missing", "match", "calculator", "wallet", "key", "card", "bag",
            "phone", "bottle", "id ", "my item", "my post", "seen"):
        return lost_found(q)
    if course:
        return notes(course)
    return reply("Sorry, I didn't get that. I can help with exam halls and seats, course notes, approvals and "
                 "Lost & Found. Try one of these:")


# ------------------------------------------------------------------ routes
@bp.route("/")
@login_required
def page():
    return render_template("assistant.html", suggestions=SUGGESTIONS[g.user["role"]])


@bp.route("/ask", methods=["POST"])
@login_required
def ask():
    data = request.get_json(silent=True) or request.form
    question = str(data.get("q", ""))[:300]
    try:
        return jsonify(answer(question))
    except Exception:  # never show a stack trace in the chat
        return jsonify(reply("Sorry, something went wrong looking that up. Please try again.")), 200
