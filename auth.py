"""Sign-up, login and role checks.

Roles live in the users table (student / lecturer / admin). This is app-level access control;
IAM is only used for the servers' own access to S3 and SNS (LabInstanceProfile).
"""
from functools import wraps

from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

import aws
import db

bp = Blueprint("auth", __name__)


@bp.before_app_request
def load_user():
    uid = session.get("user_id")
    g.user = db.query("SELECT * FROM users WHERE id = %s", (uid,), one=True) if uid else None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if g.user is None:
            flash("Please log in first.", "warning")
            return redirect(url_for("auth.login", next=request.path))
        return view(*args, **kwargs)
    return wrapped


def role_required(*roles):
    def decorator(view):
        @wraps(view)
        @login_required
        def wrapped(*args, **kwargs):
            if g.user["role"] not in roles:
                flash("You don't have access to that page.", "danger")
                return redirect(url_for("index"))
            return view(*args, **kwargs)
        return wrapped
    return decorator


def lecturer_courses(user_id):
    return [r["course_code"] for r in db.query(
        "SELECT course_code FROM lecturer_courses WHERE user_id = %s ORDER BY course_code", (user_id,))]


def followed_courses(user_id):
    return [r["course_code"] for r in db.query(
        "SELECT course_code FROM follows WHERE user_id = %s ORDER BY course_code", (user_id,))]


@bp.route("/signup", methods=["GET", "POST"])
def signup():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        name = request.form["name"].strip()
        email = request.form["email"].strip().lower()
        student_no = request.form.get("student_no", "").strip()
        password = request.form["password"]
        if not student_no:
            flash("Student number is required. Lecturer accounts are created by the admin.", "danger")
            return render_template("auth/signup.html")
        if len(password) < 6:
            flash("Password must be at least 6 characters.", "danger")
            return render_template("auth/signup.html")
        try:
            uid, _ = db.execute(
                "INSERT INTO users (name, email, password_hash, role, student_no) VALUES (%s, %s, %s, 'student', %s)",
                (name, email, generate_password_hash(password), student_no))
        except db.IntegrityError:
            flash("An account with that email already exists.", "danger")
            return render_template("auth/signup.html")
        aws.subscribe_user(email)
        session.clear()
        session["user_id"] = uid
        flash("Welcome to CampusHub! Check your inbox and confirm the email subscription to get alerts.", "success")
        return redirect(url_for("index"))
    return render_template("auth/signup.html")


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user:
        return redirect(url_for("index"))
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        user = db.query("SELECT * FROM users WHERE email = %s", (email,), one=True)
        if user is None or not check_password_hash(user["password_hash"], request.form["password"]):
            flash("Wrong email or password.", "danger")
            return render_template("auth/login.html")
        session.clear()
        session["user_id"] = user["id"]
        aws.sync_courses(user["email"], followed_courses(user["id"]))
        nxt = request.args.get("next")
        return redirect(nxt if nxt and nxt.startswith("/") else url_for("index"))
    return render_template("auth/login.html")


@bp.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("auth.login"))
