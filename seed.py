"""Create tables + demo accounts, halls and sample CSVs. Safe to run more than once.

    python seed.py

Demo accounts (password for all: pass1234)
    admin@campushub.test      admin
    lecturer@campushub.test   lecturer, teaches CC401 and CC402
    sara@campushub.test       student 20230001
    omar@campushub.test       student 20230002
    mona@campushub.test       student 20230003
"""
import csv
import os

from werkzeug.security import generate_password_hash

import db
from app import app

PASSWORD = "pass1234"
USERS = [
    ("Exam Office Admin", "admin@campushub.test", "admin", None),
    ("Dr. Ahmed Hassan", "lecturer@campushub.test", "lecturer", None),
    ("Sara Mohamed", "sara@campushub.test", "student", "20230001"),
    ("Omar Khaled", "omar@campushub.test", "student", "20230002"),
    ("Mona Ali", "mona@campushub.test", "student", "20230003"),
]
HALLS = [("Hall A", 60), ("Hall B", 60)]
FIRST = ["Ahmed", "Sara", "Omar", "Mona", "Youssef", "Nour", "Karim", "Laila", "Hassan", "Farida", "Mostafa", "Salma", "Ali", "Hana"]
LAST = ["Mohamed", "Ali", "Hassan", "Ibrahim", "Mahmoud", "Saad", "Farouk", "Adel", "Nabil", "Samir"]


def write_csv(path, n):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["student_no", "name", "email"])
        for i in range(1, n + 1):
            if i <= 3:  # the three demo students are in every list
                name, email = USERS[1 + i][0], USERS[1 + i][1]
            else:
                name = f"{FIRST[i % len(FIRST)]} {LAST[(i * 7) % len(LAST)]}"
                email = f"student{20230000 + i}@campushub.test"
            w.writerow([str(20230000 + i), name, email])


def main():
    db.init_db()
    with app.app_context():
        for name, email, role, sno in USERS:
            if not db.query("SELECT id FROM users WHERE email = %s", (email,), one=True):
                try:  # two servers may seed at the same moment on AWS: the second one just skips
                    db.execute("INSERT INTO users (name, email, password_hash, role, student_no) VALUES (%s, %s, %s, %s, %s)",
                               (name, email, generate_password_hash(PASSWORD), role, sno))
                except db.IntegrityError:
                    pass
        lec = db.query("SELECT id FROM users WHERE email = 'lecturer@campushub.test'", one=True)
        for code in ("CC401", "CC402"):
            try:
                db.execute("INSERT INTO lecturer_courses (user_id, course_code) VALUES (%s, %s)", (lec["id"], code))
            except db.IntegrityError:
                pass
        for name, cap in HALLS:
            try:
                db.execute("INSERT INTO halls (name, capacity) VALUES (%s, %s)", (name, cap))
            except db.IntegrityError:
                pass
    here = os.path.dirname(os.path.abspath(__file__))
    write_csv(os.path.join(here, "sample_data", "students_100.csv"), 100)
    write_csv(os.path.join(here, "sample_data", "students_130.csv"), 130)
    print("Seeded. Log in with any demo account, password:", PASSWORD)
    print("Sample CSVs in sample_data/: students_100.csv (fits 120 seats), students_130.csv (10 seats short)")


def reset_local():
    """Delete the local database and uploaded files (local mode only, never touches RDS or S3)."""
    import shutil
    import config
    if config.DB_ENGINE != "sqlite":
        raise SystemExit("--reset only works in local (SQLite) mode.")
    if os.path.exists(config.SQLITE_PATH):
        os.remove(config.SQLITE_PATH)
    shutil.rmtree(config.LOCAL_STORAGE, ignore_errors=True)
    print("Local database and uploaded files deleted.")


if __name__ == "__main__":
    import sys
    if "--reset" in sys.argv:
        reset_local()
    main()
