import os
import uuid
from datetime import datetime
from functools import wraps
from flask import (
    Flask, render_template, request, redirect, url_for,
    session, flash, g
)
from werkzeug.security import generate_password_hash, check_password_hash

from database import get_db_connection, init_db
from ai_matcher import extract_image_signature, evaluate_match

app = Flask(__name__)
app.secret_key = os.environ.get("SECRET_KEY") or os.urandom(24)

UPLOAD_FOLDER = os.path.join("static", "uploads")
ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp", "gif"}
app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"

os.makedirs(UPLOAD_FOLDER, exist_ok=True)
init_db()


def get_db():
    """Reuse a single SQLite connection per request."""
    if "db" not in g:
        g.db = get_db_connection()
    return g.db


@app.teardown_appcontext
def close_db(exception=None):
    db = g.pop("db", None)
    if db is not None:
        db.close()


@app.after_request
def add_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "SAMEORIGIN"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    return response


def allowed_file(filename):
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def login_required(f):
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if "user_id" not in session:
            flash("Please log in to access that page.", "warning")
            return redirect(url_for("login"))
        return f(*args, **kwargs)
    return decorated_function


@app.context_processor
def inject_user_context():
    if "user_id" in session:
        conn = get_db()
        unread = conn.execute(
            "SELECT COUNT(*) AS cnt FROM notifications WHERE user_id = ? AND is_read = 0",
            (session["user_id"],)
        ).fetchone()["cnt"]
        return {"current_user_name": session.get("user_name"), "unread_count": unread}
    return {"current_user_name": None, "unread_count": 0}


def create_notification(conn, user_id, message, link="/dashboard"):
    conn.execute(
        "INSERT INTO notifications (user_id, message, link, created_at) VALUES (?, ?, ?, ?)",
        (user_id, message, link, datetime.now().strftime("%Y-%m-%d %H:%M"))
    )


def run_ai_matching_for_item(conn, new_item_id):
    """Matches a newly reported item against open opposite-type items without N+1 queries."""
    new_item = conn.execute("SELECT * FROM items WHERE id = ?", (new_item_id,)).fetchone()
    if not new_item:
        return

    opposite_type = "found" if new_item["report_type"] == "lost" else "lost"
    candidates = conn.execute(
        "SELECT * FROM items WHERE report_type = ? AND status != 'recovered' AND user_id != ?",
        (opposite_type, new_item["user_id"])
    ).fetchall()

    if not candidates:
        return

    existing_rows = conn.execute(
        "SELECT lost_item_id, found_item_id FROM matches WHERE lost_item_id = ? OR found_item_id = ?",
        (new_item_id, new_item_id)
    ).fetchall()
    existing_pairs = {(r["lost_item_id"], r["found_item_id"]) for r in existing_rows}

    now_str = datetime.now().strftime("%Y-%m-%d %H:%M")
    matches_to_insert = []
    notifications_to_insert = []
    matched_item_ids = set()

    for cand in candidates:
        lost_item = new_item if new_item["report_type"] == "lost" else cand
        found_item = cand if new_item["report_type"] == "lost" else new_item

        if (lost_item["id"], found_item["id"]) in existing_pairs:
            continue

        score, reasons = evaluate_match(lost_item, found_item)
        if score >= 40.0:
            matches_to_insert.append((lost_item["id"], found_item["id"], score, reasons, now_str))
            matched_item_ids.update((lost_item["id"], found_item["id"]))
            notifications_to_insert.append((
                lost_item["user_id"],
                f"AI Match ({score}%): A found item '{found_item['title']}' matches your lost '{lost_item['title']}'!",
                "/dashboard",
                now_str
            ))
            notifications_to_insert.append((
                found_item["user_id"],
                f"AI Match ({score}%): Someone reported losing '{lost_item['title']}', matching your found '{found_item['title']}'!",
                "/dashboard",
                now_str
            ))

    if matches_to_insert:
        conn.executemany(
            """
            INSERT INTO matches (lost_item_id, found_item_id, similarity_score, match_reasons, created_at)
            VALUES (?, ?, ?, ?, ?)
            """,
            matches_to_insert
        )
        placeholders = ",".join("?" for _ in matched_item_ids)
        conn.execute(
            f"UPDATE items SET status = 'matched' WHERE id IN ({placeholders}) AND status = 'open'",
            tuple(matched_item_ids)
        )
        conn.executemany(
            "INSERT INTO notifications (user_id, message, link, created_at) VALUES (?, ?, ?, ?)",
            notifications_to_insert
        )


@app.route("/")
def index():
    conn = get_db()
    recent_items = conn.execute(
        """
        SELECT items.*, users.full_name AS reporter_name
        FROM items JOIN users ON items.user_id = users.id
        ORDER BY items.id DESC LIMIT 8
        """
    ).fetchall()
    row = conn.execute(
        """
        SELECT
            COALESCE(SUM(CASE WHEN report_type = 'lost' THEN 1 ELSE 0 END), 0) AS lost,
            COALESCE(SUM(CASE WHEN report_type = 'found' THEN 1 ELSE 0 END), 0) AS found,
            COALESCE(SUM(CASE WHEN status = 'recovered' THEN 1 ELSE 0 END), 0) AS recovered
        FROM items
        """
    ).fetchone()
    stats = {"lost": row["lost"], "found": row["found"], "recovered": row["recovered"]}
    return render_template("index.html", recent_items=recent_items, stats=stats)


@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        full_name = request.form.get("full_name", "").strip()
        email = request.form.get("email", "").strip().lower()
        phone = request.form.get("phone", "").strip()
        password = request.form.get("password", "")

        if not full_name or not email or not phone or not password:
            flash("All fields are required.", "danger")
            return redirect(url_for("register"))

        conn = get_db()
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (email,)).fetchone()
        if existing:
            flash("An account with this email already exists.", "danger")
            return redirect(url_for("register"))

        pw_hash = generate_password_hash(password)
        cursor = conn.execute(
            "INSERT INTO users (full_name, email, phone, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
            (full_name, email, phone, pw_hash, datetime.now().strftime("%Y-%m-%d %H:%M"))
        )
        conn.commit()
        session["user_id"] = cursor.lastrowid
        session["user_name"] = full_name

        flash("Welcome to The Lost & Found Detective!", "success")
        return redirect(url_for("dashboard"))

    return render_template("register.html")


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form.get("email", "").strip().lower()
        password = request.form.get("password", "")

        conn = get_db()
        user = conn.execute("SELECT * FROM users WHERE email = ?", (email,)).fetchone()

        if user and check_password_hash(user["password_hash"], password):
            session["user_id"] = user["id"]
            session["user_name"] = user["full_name"]
            flash(f"Welcome back, {user['full_name']}!", "success")
            return redirect(url_for("dashboard"))

        flash("Invalid email or password.", "danger")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    flash("You have been logged out.", "info")
    return redirect(url_for("index"))


@app.route("/report/<report_type>", methods=["GET", "POST"])
@login_required
def report_item(report_type):
    if report_type not in ("lost", "found"):
        return redirect(url_for("index"))

    if request.method == "POST":
        title = request.form.get("title", "").strip()
        category = request.form.get("category", "").strip()
        description = request.form.get("description", "").strip()
        location = request.form.get("location", "").strip()
        event_time = request.form.get("event_time", "").strip()
        verification_question = request.form.get("verification_question", "").strip()
        verification_answer = request.form.get("verification_answer", "").strip()

        if not title or not category or not description or not location:
            flash("Please complete all required item fields.", "danger")
            return redirect(url_for("report_item", report_type=report_type))

        image_filename = None
        ai_signature = None

        file = request.files.get("image")
        if file and file.filename and allowed_file(file.filename):
            ext = file.filename.rsplit(".", 1)[1].lower()
            unique_name = f"{uuid.uuid4().hex}.{ext}"
            save_path = os.path.join(app.config["UPLOAD_FOLDER"], unique_name)
            file.save(save_path)
            image_filename = unique_name
            ai_signature = extract_image_signature(save_path)

        conn = get_db()
        cursor = conn.execute(
            """
            INSERT INTO items (
                user_id, report_type, title, category, description, location,
                event_time, image_filename, ai_color_signature,
                verification_question, verification_answer, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                session["user_id"], report_type, title, category, description,
                location, event_time, image_filename, ai_signature,
                verification_question, verification_answer,
                datetime.now().strftime("%Y-%m-%d %H:%M")
            )
        )
        new_id = cursor.lastrowid
        run_ai_matching_for_item(conn, new_id)
        conn.commit()

        flash(f"{report_type.capitalize()} item reported! Our AI Detective scanned for matches.", "success")
        return redirect(url_for("dashboard"))

    return render_template("report.html", report_type=report_type)


@app.route("/browse")
def browse():
    q = request.args.get("q", "").strip().lower()
    filter_type = request.args.get("type", "all")

    conn = get_db()
    query = """
        SELECT items.*, users.full_name AS reporter_name
        FROM items JOIN users ON items.user_id = users.id
        WHERE 1=1
    """
    params = []
    if filter_type in ("lost", "found"):
        query += " AND items.report_type = ?"
        params.append(filter_type)
    if q:
        query += " AND (LOWER(items.title) LIKE ? OR LOWER(items.description) LIKE ? OR LOWER(items.location) LIKE ?)"
        like_q = f"%{q}%"
        params.extend([like_q, like_q, like_q])

    query += " ORDER BY items.id DESC LIMIT 100"
    items = conn.execute(query, params).fetchall()
    return render_template("browse.html", items=items, q=q, filter_type=filter_type)


@app.route("/dashboard")
@login_required
def dashboard():
    uid = session["user_id"]
    conn = get_db()

    my_items = conn.execute(
        "SELECT * FROM items WHERE user_id = ? ORDER BY id DESC", (uid,)
    ).fetchall()

    matches = conn.execute(
        """
        SELECT
            m.*,
            l.title AS lost_title, l.description AS lost_desc, l.location AS lost_loc,
            l.image_filename AS lost_img, l.user_id AS lost_user_id,
            f.title AS found_title, f.description AS found_desc, f.location AS found_loc,
            f.image_filename AS found_img, f.user_id AS found_user_id,
            f.verification_question,
            lu.full_name AS lost_owner_name, lu.phone AS lost_owner_phone, lu.email AS lost_owner_email,
            fu.full_name AS finder_name, fu.phone AS finder_phone, fu.email AS finder_email
        FROM matches m
        JOIN items l ON m.lost_item_id = l.id
        JOIN items f ON m.found_item_id = f.id
        JOIN users lu ON l.user_id = lu.id
        JOIN users fu ON f.user_id = fu.id
        WHERE l.user_id = ? OR f.user_id = ?
        ORDER BY m.similarity_score DESC
        """,
        (uid, uid)
    ).fetchall()

    notifications = conn.execute(
        "SELECT * FROM notifications WHERE user_id = ? ORDER BY id DESC LIMIT 15",
        (uid,)
    ).fetchall()

    conn.execute("UPDATE notifications SET is_read = 1 WHERE user_id = ? AND is_read = 0", (uid,))
    conn.commit()

    return render_template(
        "dashboard.html",
        my_items=my_items,
        matches=matches,
        notifications=notifications
    )


@app.route("/verify_match/<int:match_id>", methods=["POST"])
@login_required
def verify_match(match_id):
    answer = request.form.get("claimant_answer", "").strip()
    conn = get_db()
    match = conn.execute(
        """
        SELECT m.*, l.user_id AS lost_user_id, l.title AS lost_title,
               f.user_id AS found_user_id, f.title AS found_title,
               f.verification_answer
        FROM matches m
        JOIN items l ON m.lost_item_id = l.id
        JOIN items f ON m.found_item_id = f.id
        WHERE m.id = ?
        """,
        (match_id,)
    ).fetchone()

    if not match or match["lost_user_id"] != session["user_id"]:
        flash("Unauthorized action.", "danger")
        return redirect(url_for("dashboard"))

    expected = (match["verification_answer"] or "").strip().lower()
    provided = answer.lower()

    is_correct = (expected in provided or provided in expected) if expected else True
    new_status = "verified" if is_correct else "rejected"

    conn.execute(
        "UPDATE matches SET claimant_answer = ?, verification_status = ? WHERE id = ?",
        (answer, new_status, match_id)
    )

    if is_correct:
        create_notification(
            conn,
            match["found_user_id"],
            f"Ownership Verified! The owner correctly answered your verification question for '{match['found_title']}'. Contact details unlocked!",
            "/dashboard"
        )
        flash("Ownership verified! Finder contact details are now unlocked below.", "success")
    else:
        flash("Verification answer did not match the finder's secret detail. Please double-check and try again.", "danger")

    conn.commit()
    return redirect(url_for("dashboard"))


@app.route("/mark_recovered/<int:match_id>", methods=["POST"])
@login_required
def mark_recovered(match_id):
    conn = get_db()
    match = conn.execute(
        """
        SELECT m.*, l.user_id AS lost_user_id, f.user_id AS found_user_id, l.title AS lost_title
        FROM matches m
        JOIN items l ON m.lost_item_id = l.id
        JOIN items f ON m.found_item_id = f.id
        WHERE m.id = ?
        """,
        (match_id,)
    ).fetchone()

    if match and session["user_id"] in (match["lost_user_id"], match["found_user_id"]):
        conn.execute("UPDATE matches SET verification_status = 'recovered' WHERE id = ?", (match_id,))
        conn.execute("UPDATE items SET status = 'recovered' WHERE id IN (?, ?)",
                     (match["lost_item_id"], match["found_item_id"]))
        other_user = match["found_user_id"] if session["user_id"] == match["lost_user_id"] else match["lost_user_id"]
        create_notification(
            conn,
            other_user,
            f"Case Closed: '{match['lost_title']}' has been marked as RECOVERED!",
            "/dashboard"
        )
        conn.commit()
        flash("Awesome! Item marked as Recovered.", "success")

    return redirect(url_for("dashboard"))


if __name__ == "__main__":
    app.run(debug=os.environ.get("FLASK_DEBUG", "false").lower() == "true")