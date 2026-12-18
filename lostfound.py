"""Lost & Found: post items, automatic matching, email both people once per match."""
import re
import uuid
from datetime import date

from flask import Blueprint, abort, flash, g, redirect, render_template, request, url_for
from werkzeug.utils import secure_filename

import aws
import db
from auth import login_required, role_required

bp = Blueprint("lf", __name__, url_prefix="/lost-found")

CATEGORIES = ["Electronics", "ID / Cards", "Keys", "Bags", "Books / Notes", "Clothing", "Bottles", "Other"]
BUILDINGS = ["Main Building", "Engineering", "Library", "Cafeteria", "Labs", "Sports Hall", "Parking", "Other"]
STOPWORDS = {"the", "and", "with", "for", "my", "a", "an", "of", "in", "on", "lost", "found", "near"}
MATCH_DAYS = 7


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", text.lower()) if len(w) >= 3 and w not in STOPWORDS}


def _as_date(v):
    return v if isinstance(v, date) else date.fromisoformat(str(v)[:10])


def find_matches(item):
    """Opposite type, same category and building, dates within 7 days, at least one shared title word."""
    other = "found" if item["type"] == "lost" else "lost"
    candidates = db.query(
        "SELECT * FROM items WHERE type = %s AND category = %s AND building = %s AND status = 'open' AND user_id <> %s",
        (other, item["category"], item["building"], item["user_id"]))
    words, day = _words(item["title"]), _as_date(item["item_date"])
    return [c for c in candidates
            if abs((_as_date(c["item_date"]) - day).days) <= MATCH_DAYS and words & _words(c["title"])]


def record_and_notify(item):
    new = 0
    for c in find_matches(item):
        lost, found = (item, c) if item["type"] == "lost" else (c, item)
        try:
            db.execute("INSERT INTO matches (lost_id, found_id) VALUES (%s, %s)", (lost["id"], found["id"]))
        except db.IntegrityError:
            continue  # this pair was already matched and emailed: no spam
        new += 1
        owner = db.query("SELECT * FROM users WHERE id = %s", (lost["user_id"],), one=True)
        finder = db.query("SELECT * FROM users WHERE id = %s", (found["user_id"],), one=True)
        link = url_for("lf.detail", item_id=found["id"], _external=True)
        aws.notify_user(owner["email"], "Possible match for your lost item",
                        f"Someone found \"{found['title']}\" at {found['building']}. "
                        f"It may be your \"{lost['title']}\". Contact {finder['name']} ({finder['email']}): {link}")
        aws.notify_user(finder["email"], "The owner of an item you found may be here",
                        f"{owner['name']} ({owner['email']}) lost \"{lost['title']}\", which matches what you found.")
    return new


@bp.route("/")
@login_required
def index():
    t = request.args.get("type", "")
    cat = request.args.get("category", "")
    sql, args = "SELECT i.*, u.name AS poster FROM items i JOIN users u ON u.id = i.user_id WHERE i.status = 'open'", []
    if t in ("lost", "found"):
        sql += " AND i.type = %s"; args.append(t)
    if cat:
        sql += " AND i.category = %s"; args.append(cat)
    items = db.query(sql + " ORDER BY i.created_at DESC, i.id DESC", tuple(args))
    for it in items:
        it["photo_url"] = aws.file_url(it["photo_key"])
    return render_template("lf/list.html", items=items, categories=CATEGORIES, t=t, cat=cat)


@bp.route("/new", methods=["GET", "POST"])
@login_required
def new():
    if request.method == "POST":
        f = request.form
        if f["type"] not in ("lost", "found") or f["category"] not in CATEGORIES or f["building"] not in BUILDINGS:
            abort(400)
        photo_key = None
        photo = request.files.get("photo")
        if photo and photo.filename:
            photo_key = f"items/{uuid.uuid4().hex}_{secure_filename(photo.filename)}"
            aws.put_file(photo_key, photo.stream, photo.mimetype)
        item_id, _ = db.execute(
            "INSERT INTO items (user_id, type, title, category, building, item_date, description, photo_key) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, %s)",
            (g.user["id"], f["type"], f["title"].strip(), f["category"], f["building"], f["item_date"],
             f.get("description", "").strip(), photo_key))
        item = db.query("SELECT * FROM items WHERE id = %s", (item_id,), one=True)
        n = record_and_notify(item)
        flash("Posted." + (f" We found {n} possible match(es) and emailed both sides." if n else ""), "success")
        return redirect(url_for("lf.detail", item_id=item_id))
    return render_template("lf/new.html", categories=CATEGORIES, buildings=BUILDINGS, today=date.today().isoformat())


@bp.route("/<int:item_id>")
@login_required
def detail(item_id):
    item = db.query("SELECT i.*, u.name AS poster, u.email AS poster_email FROM items i JOIN users u ON u.id = i.user_id "
                    "WHERE i.id = %s", (item_id,), one=True)
    if item is None:
        abort(404)
    item["photo_url"] = aws.file_url(item["photo_key"])
    col = "found_id" if item["type"] == "lost" else "lost_id"
    me = "lost_id" if item["type"] == "lost" else "found_id"
    matches = db.query(f"SELECT i.* FROM matches m JOIN items i ON i.id = m.{col} WHERE m.{me} = %s", (item_id,))
    return render_template("lf/detail.html", item=item, matches=matches)


@bp.route("/<int:item_id>/returned", methods=["POST"])
@login_required
def returned(item_id):
    item = db.query("SELECT * FROM items WHERE id = %s", (item_id,), one=True)
    if item is None or (item["user_id"] != g.user["id"] and g.user["role"] != "admin"):
        abort(403)
    db.execute("UPDATE items SET status = 'returned' WHERE id = %s", (item_id,))
    flash("Marked as returned. Nice!", "success")
    return redirect(url_for("lf.index"))


@bp.route("/<int:item_id>/delete", methods=["POST"])
@role_required("admin")
def delete(item_id):
    item = db.query("SELECT * FROM items WHERE id = %s", (item_id,), one=True)
    if item:
        aws.delete(item["photo_key"])
        db.execute("DELETE FROM matches WHERE lost_id = %s OR found_id = %s", (item_id, item_id))
        db.execute("DELETE FROM items WHERE id = %s", (item_id,))
        flash("Post removed.", "info")
    return redirect(url_for("lf.index"))
