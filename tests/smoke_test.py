"""End-to-end smoke test of every role and module, on a throwaway SQLite database.

    python tests/smoke_test.py
"""
import io
import os
import sys
import tempfile

tmp = tempfile.mkdtemp()
os.environ["SQLITE_PATH"] = os.path.join(tmp, "test.db")
os.environ["LOCAL_STORAGE"] = os.path.join(tmp, "storage")
os.environ.pop("BUCKET", None)
os.environ.pop("ALERTS_ARN", None)
os.environ.pop("DB_ENGINE", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import seed  # noqa: E402
from app import app  # noqa: E402
import db  # noqa: E402

seed.main()
app.config["TESTING"] = True
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ok = 0


def check(cond, label):
    global ok
    assert cond, "FAILED: " + label
    ok += 1
    print("  ✓", label)


def login(c, email):
    c.get("/logout")
    r = c.post("/login", data={"email": email, "password": "pass1234"}, follow_redirects=True)
    assert r.status_code == 200 and b"Log out" in r.data, f"login failed for {email}"


def sql(q, args=(), one=False):
    with app.app_context():
        return db.query(q, args, one=one)


c = app.test_client()

print("Auth and roles")
check(c.get("/").status_code == 302, "home redirects to login when logged out")
r = c.post("/signup", data={"name": "New Student", "email": "new@campushub.test", "student_no": "20239999", "password": "secret1"}, follow_redirects=True)
check(b"Welcome to CampusHub" in r.data, "sign-up works and new user is a student")
c.get("/logout")
r = c.post("/signup", data={"name": "Dup", "email": "new@campushub.test", "student_no": "1", "password": "secret1"}, follow_redirects=True)
check(b"already exists" in r.data, "duplicate email rejected")
r = c.post("/signup", data={"name": "No Number", "email": "nonum@campushub.test", "student_no": "", "password": "secret1"}, follow_redirects=True)
check(b"Student number is required" in r.data, "student number required at sign-up")
login(c, "sara@campushub.test")
check(c.get("/admin/halls", follow_redirects=True).data.count(b"have access") == 1, "student blocked from admin pages")
check(b"have access" in c.get("/exams/new", follow_redirects=True).data, "student blocked from creating exams")
check(c.get("/health").data == b"ok", "/health returns ok")

print("Lost & Found")
login(c, "sara@campushub.test")
r = c.post("/lost-found/new", data={"type": "lost", "title": "Black Casio calculator", "category": "Electronics",
                                    "building": "Library", "item_date": "2026-12-15", "description": "fx-991",
                                    "photo": (io.BytesIO(b"\x89PNG fake"), "calc.png")},
           content_type="multipart/form-data", follow_redirects=True)
check(b"Posted." in r.data and b"match" not in r.data.split(b"Posted.")[1][:30], "lost item posted, no match yet")
login(c, "omar@campushub.test")
r = c.post("/lost-found/new", data={"type": "found", "title": "Casio calculator found", "category": "Electronics",
                                    "building": "Library", "item_date": "2026-12-17"},
           content_type="multipart/form-data", follow_redirects=True)
check(b"1 possible match" in r.data, "found item matches the lost one and emails both")
r = c.post("/lost-found/new", data={"type": "found", "title": "Calculator Casio again", "category": "Electronics",
                                    "building": "Cafeteria", "item_date": "2026-12-17"},
           content_type="multipart/form-data", follow_redirects=True)
check(b"possible match" not in r.data, "different building does not match")
check(sql("SELECT COUNT(*) AS n FROM matches", one=True)["n"] == 1, "exactly one match row stored")
item = sql("SELECT * FROM items WHERE title = 'Black Casio calculator'", one=True)
check(c.get(f"/files/{item['photo_key']}").status_code == 200, "uploaded photo is served")
check(c.post(f"/lost-found/{item['id']}/returned").status_code == 403, "only the owner can mark returned")
login(c, "sara@campushub.test")
c.post(f"/lost-found/{item['id']}/returned")
check(sql("SELECT status FROM items WHERE id = %s", (item["id"],), one=True)["status"] == "returned", "owner marks item returned")

print("Exam seats")
login(c, "lecturer@campushub.test")
r = c.post("/exams/new", data={"course_code": "CC401", "title": "Final", "exam_date": "2027-01-10", "start_time": "09:00"})
exam_id = int(r.headers["Location"].rstrip("/").split("/")[-1])
check(r.status_code == 302, "lecturer creates an exam for own course")
r = c.post("/exams/new", data={"course_code": "XX999", "title": "Nope", "exam_date": "2027-01-10", "start_time": "09:00"}, follow_redirects=True)
check(b"only create exams for your own" in r.data, "lecturer cannot create exams for other courses")
with open(os.path.join(HERE, "sample_data", "students_130.csv"), "rb") as f:
    c.post(f"/exams/{exam_id}/upload", data={"csv": (f, "students_130.csv")}, content_type="multipart/form-data")
check(sql("SELECT COUNT(*) AS n FROM exam_students WHERE exam_id = %s", (exam_id,), one=True)["n"] == 130, "130 students loaded")
r = c.post(f"/exams/{exam_id}/allocate", follow_redirects=True)
check(b"Need 10 more seats" in r.data, "short capacity: lecturer told 10 seats missing")
check(sql("SELECT COUNT(*) AS n FROM seats WHERE exam_id = %s", (exam_id,), one=True)["n"] == 0, "nothing saved when capacity is short")
login(c, "admin@campushub.test")
c.post("/admin/halls", data={"name": "Hall C", "capacity": "40"})
login(c, "lecturer@campushub.test")
r = c.post(f"/exams/{exam_id}/allocate", follow_redirects=True)
check(b"Seated 130 students" in r.data, "after adding a hall all 130 are seated")
dup = sql("SELECT hall_id, seat_no, COUNT(*) AS n FROM seats WHERE exam_id = %s GROUP BY hall_id, seat_no HAVING COUNT(*) > 1", (exam_id,))
check(not dup, "no two students share a seat")
check(all(h in r.data for h in (b"bi-download\"></i> Hall A", b"bi-download\"></i> Hall B", b"bi-download\"></i> Hall C")),
      "download buttons for all three hall lists")
check(os.path.exists(os.path.join(tmp, "storage", "exams", str(exam_id), "hall_1.csv")), "hall CSV saved to storage")
# clash: second exam at the same date/time
r = c.post("/exams/new", data={"course_code": "CC402", "title": "Final", "exam_date": "2027-01-10", "start_time": "09:00"})
exam2 = int(r.headers["Location"].rstrip("/").split("/")[-1])
with open(os.path.join(HERE, "sample_data", "students_100.csv"), "rb") as f:
    c.post(f"/exams/{exam2}/upload", data={"csv": (f, "students_100.csv")}, content_type="multipart/form-data")
r = c.post(f"/exams/{exam2}/allocate", follow_redirects=True)
check(b"100 student(s) not seated because they have another exam" in r.data, "clash at the same time is flagged")
login(c, "sara@campushub.test")
r = c.get("/exams/")
check(b"CC401" in r.data and b"seat" in r.data, "student sees own seat")
r = c.post(f"/exams/{exam_id}/allocate", follow_redirects=True)
check(b"have access" in r.data, "student cannot run seating")

print("Course notes")
login(c, "lecturer@campushub.test")
r = c.post("/notes/upload", data={"course_code": "cc401", "title": "Week 5 slides", "file": (io.BytesIO(b"%PDF-1.4 fake"), "week5.pdf")},
           content_type="multipart/form-data", follow_redirects=True)
check(b"Published." in r.data, "lecturer upload is published at once")
login(c, "omar@campushub.test")
r = c.post("/notes/upload", data={"course_code": "CC401", "title": "My summary", "file": (io.BytesIO(b"%PDF fake"), "summary.pdf")},
           content_type="multipart/form-data", follow_redirects=True)
check(b"once the course lecturer approves" in r.data, "student upload goes to pending")
r = c.post("/notes/upload", data={"course_code": "CC401", "title": "Virus", "file": (io.BytesIO(b"MZ"), "bad.exe")},
           content_type="multipart/form-data", follow_redirects=True)
check(b"not allowed" in r.data, "disallowed file types rejected")
check(b"My summary" not in c.get("/notes/course/CC401").data, "pending notes are hidden")
c.post("/notes/course/CC401/follow")
check(sql("SELECT COUNT(*) AS n FROM follows", one=True)["n"] == 1, "student follows CC401")
login(c, "lecturer@campushub.test")
pend = sql("SELECT * FROM notes WHERE status = 'pending'", one=True)
check(pend["s3_key"].startswith("pending/CC401/"), "pending file stored under pending/")
c.post(f"/notes/{pend['id']}/review", data={"action": "approve"})
pub = sql("SELECT * FROM notes WHERE id = %s", (pend["id"],), one=True)
check(pub["status"] == "published" and pub["s3_key"].startswith("notes/CC401/"), "approval moves file to notes/")
login(c, "omar@campushub.test")
check(b"My summary" in c.get("/notes/course/CC401").data, "approved notes now visible")
c.post(f"/notes/{pub['id']}/vote")
c.post(f"/notes/{pub['id']}/vote")
check(sql("SELECT upvotes FROM notes WHERE id = %s", (pub["id"],), one=True)["upvotes"] == 0, "cannot upvote own upload")
login(c, "sara@campushub.test")
c.post(f"/notes/{pub['id']}/vote")
c.post(f"/notes/{pub['id']}/vote")
check(sql("SELECT upvotes FROM notes WHERE id = %s", (pub["id"],), one=True)["upvotes"] == 1, "one vote per person")
login(c, "omar@campushub.test")
r = c.get(f"/notes/{pub['id']}/download", follow_redirects=True)
check(r.status_code == 200 and r.data == b"%PDF fake", "download works")

print("Admin")
login(c, "admin@campushub.test")
r = c.get("/")
check(b"Admin overview" in r.data and b"Users &amp; roles" in r.data and b"Moderate lost" in r.data, "admin gets own overview with all tools")
check(b"My exams" not in r.data and b"Teaching" not in r.data, "admin menu has no lecturer tabs")
omar = sql("SELECT * FROM users WHERE email = 'omar@campushub.test'", one=True)
c.post("/admin/users", data={"user_id": omar["id"], "action": "role", "role": "lecturer"})
omar = sql("SELECT * FROM users WHERE id = %s", (omar["id"],), one=True)
check(omar["role"] == "lecturer" and omar["student_no"] is None, "promoting to lecturer removes student number")
c.post("/admin/users", data={"user_id": omar["id"], "action": "add_course", "course_code": "cc402"})
check(sql("SELECT COUNT(*) AS n FROM lecturer_courses WHERE user_id = %s AND course_code = 'CC402'", (omar["id"],), one=True)["n"] == 1, "admin assigns a course")
c.post("/admin/users", data={"user_id": omar["id"], "action": "role", "role": "student"})
c.post("/admin/users", data={"user_id": omar["id"], "action": "student_no", "student_no": "20230002"})
omar = sql("SELECT * FROM users WHERE id = %s", (omar["id"],), one=True)
check(omar["role"] == "student" and omar["student_no"] == "20230002" and
      sql("SELECT COUNT(*) AS n FROM lecturer_courses WHERE user_id = %s", (omar["id"],), one=True)["n"] == 0,
      "back to student: courses removed, student number set again")
admin = sql("SELECT * FROM users WHERE email = 'admin@campushub.test'", one=True)
c.post("/admin/users", data={"user_id": admin["id"], "action": "role", "role": "student"})
check(sql("SELECT role FROM users WHERE id = %s", (admin["id"],), one=True)["role"] == "admin", "admin cannot demote themselves")
c.post(f"/notes/{pub['id']}/remove")
check(sql("SELECT COUNT(*) AS n FROM notes WHERE id = %s", (pub["id"],), one=True)["n"] == 0, "admin removes a published note")
login(c, "sara@campushub.test")
check(c.post(f"/notes/1/remove").status_code in (302, 403) and
      sql("SELECT COUNT(*) AS n FROM notes WHERE id = 1", one=True)["n"] == 1, "student cannot remove notes")

print("Pages render for every role")
for email in ("admin@campushub.test", "lecturer@campushub.test", "sara@campushub.test"):
    login(c, email)
    for path in ("/", "/lost-found/", "/lost-found/new", "/exams/", "/notes/", "/notes/upload", "/notes/course/CC401"):
        assert c.get(path).status_code == 200, f"{path} failed for {email}"
    if "sara" not in email:
        for path in ("/notes/pending", f"/exams/{exam_id}", "/exams/new"):
            assert c.get(path).status_code == 200, f"{path} failed for {email}"
    if "admin" in email:
        for path in ("/admin/halls", "/admin/users"):
            assert c.get(path).status_code == 200, f"{path} failed for admin"
check(True, "all pages return 200 for admin, lecturer and student")

print(f"\nAll {ok} checks passed.")
