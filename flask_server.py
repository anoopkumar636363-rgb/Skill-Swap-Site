"""Flask web adapter for deploying Skill Swap."""

import hashlib
import hmac
import secrets
import sqlite3
import time
from http import HTTPStatus
from urllib.parse import urlparse

from flask import Flask, jsonify, request, send_file
from werkzeug.exceptions import RequestEntityTooLarge

import server as core


app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = core.MAX_BODY_SIZE
core.initialize_database()


def json_error(message, status):
    return jsonify({"error": message}), status


def json_body():
    if not request.is_json:
        return None
    data = request.get_json(silent=True)
    return data if isinstance(data, dict) else None


def clean_text(value, minimum, maximum):
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if minimum <= len(value) <= maximum else None


def current_user():
    token = request.cookies.get(core.COOKIE_NAME)
    if not token:
        return None
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = int(time.time())
    with core.connect_db() as db:
        row = db.execute(
            """SELECT users.id, users.name, users.email
               FROM sessions JOIN users ON users.id = sessions.user_id
               WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
            (token_hash, now),
        ).fetchone()
        db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
    return dict(row) if row else None


def require_user():
    user = current_user()
    if user is None:
        return None, json_error("Please sign in first.", HTTPStatus.UNAUTHORIZED)
    return user, None


def create_session(user_id):
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    expires_at = int(time.time()) + core.SESSION_SECONDS
    with core.connect_db() as db:
        db.execute(
            "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
            (token_hash, user_id, expires_at),
        )
    return token


def add_session_cookie(response, token, max_age):
    response.set_cookie(
        core.COOKIE_NAME,
        token,
        max_age=max_age,
        path="/",
        httponly=True,
        secure=core.COOKIE_SECURE,
        samesite="Lax",
    )
    return response


@app.before_request
def enforce_same_origin_mutations():
    if request.method not in ("POST", "PATCH", "DELETE") or not request.path.startswith("/api/"):
        return None
    origin = request.headers.get("Origin")
    if not origin:
        return None
    parsed_origin = urlparse(origin)
    if (
        parsed_origin.scheme not in ("http", "https")
        or parsed_origin.netloc.lower() != request.host.lower()
        or parsed_origin.path not in ("", "/")
        or parsed_origin.query
        or parsed_origin.fragment
    ):
        return json_error("Cross-origin requests are not allowed.", HTTPStatus.FORBIDDEN)
    return None


@app.after_request
def set_security_headers(response):
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["Referrer-Policy"] = "same-origin"
    response.headers["Content-Security-Policy"] = (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
        "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'"
    )
    if core.COOKIE_SECURE:
        response.headers["Strict-Transport-Security"] = "max-age=31536000"
    if request.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


@app.errorhandler(RequestEntityTooLarge)
def handle_large_request(_error):
    return json_error("Request body must not exceed 16 KB.", HTTPStatus.REQUEST_ENTITY_TOO_LARGE)


@app.get("/")
@app.get("/index.html")
def index():
    return send_file(core.ROOT / "index.html", mimetype="text/html")


@app.get("/app.js")
def javascript():
    return send_file(core.ROOT / "app.js", mimetype="text/javascript")


@app.get("/api/health")
def health():
    return jsonify({"ok": True})


@app.get("/api/config")
def config():
    result = {"demo_login_enabled": core.DEMO_ENABLED}
    if core.DEMO_ENABLED:
        result["demo_email"] = core.DEMO_EMAIL
        result["demo_password"] = core.DEMO_PASSWORD
    return jsonify(result)


@app.get("/api/me")
def me():
    return jsonify({"user": current_user()})


@app.get("/api/listings")
def listings():
    with core.connect_db() as db:
        rows = db.execute(
            """SELECT id, name, location, avatar, skill, category, description,
                      want, emoji, user_id
               FROM listings ORDER BY created_at DESC, id DESC"""
        ).fetchall()
    return jsonify({"listings": [dict(row) for row in rows]})


@app.get("/api/dashboard")
def dashboard():
    user, error = require_user()
    if error:
        return error
    with core.connect_db() as db:
        rows = db.execute(
            """SELECT r.id, r.offered_skill, r.note, r.status, r.created_at,
                      l.id AS listing_id, l.skill, l.user_id AS listing_owner_id,
                      l.name AS listing_owner_name, requester.name AS requester_name,
                      requester.id AS requester_id,
                      latest_message.body AS last_message,
                      latest_message.sender_id AS last_message_sender_id,
                      (SELECT unread.body FROM swap_messages unread
                       WHERE unread.request_id = r.id
                         AND unread.sender_id != ?
                         AND unread.read_at IS NULL
                       ORDER BY unread.id DESC LIMIT 1) AS unread_message,
                      (SELECT COUNT(*) FROM swap_messages unread
                       WHERE unread.request_id = r.id
                         AND unread.sender_id != ?
                         AND unread.read_at IS NULL) AS unread_count
               FROM swap_requests r
               JOIN listings l ON l.id = r.listing_id
               JOIN users requester ON requester.id = r.requester_id
               LEFT JOIN swap_messages latest_message
                 ON latest_message.id = (
                     SELECT MAX(m.id) FROM swap_messages m WHERE m.request_id = r.id
                 )
               WHERE r.requester_id = ? OR l.user_id = ?
               ORDER BY r.created_at DESC, r.id DESC""",
            (user["id"], user["id"], user["id"], user["id"]),
        ).fetchall()
        skills_count = db.execute(
            "SELECT COUNT(*) AS count FROM listings WHERE user_id = ?",
            (user["id"],),
        ).fetchone()["count"]
    requests = []
    for row in rows:
        result = dict(row)
        result["direction"] = "sent" if row["requester_id"] == user["id"] else "received"
        requests.append(result)
    return jsonify({"user": user, "skills_count": skills_count, "requests": requests})


@app.post("/api/register")
def register():
    data = json_body()
    if data is None:
        return json_error("Request body must be a JSON object.", HTTPStatus.BAD_REQUEST)
    name = clean_text(data.get("name"), 2, 50)
    email = clean_text(data.get("email"), 3, 254)
    password = data.get("password")
    if not name or not email or "@" not in email or email.startswith("@") or email.endswith("@"):
        return json_error("Enter a valid name and email address.", HTTPStatus.BAD_REQUEST)
    if not isinstance(password, str) or not 8 <= len(password) <= 128:
        return json_error("Password must be 8 to 128 characters.", HTTPStatus.BAD_REQUEST)

    email = email.lower()
    salt = secrets.token_bytes(16)
    try:
        with core.connect_db() as db:
            cursor = db.execute(
                """INSERT INTO users (name, email, salt, password_hash, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (name, email, salt, core.password_digest(password, salt), int(time.time())),
            )
            user_id = cursor.lastrowid
    except sqlite3.IntegrityError:
        return json_error("An account with that email already exists.", HTTPStatus.CONFLICT)
    token = create_session(user_id)
    response = jsonify({"user": {"id": user_id, "name": name, "email": email}})
    response.status_code = HTTPStatus.CREATED
    return add_session_cookie(response, token, core.SESSION_SECONDS)


@app.post("/api/login")
def login():
    data = json_body()
    if data is None:
        return json_error("Enter your email and password.", HTTPStatus.BAD_REQUEST)
    email, password = data.get("email"), data.get("password")
    if not isinstance(email, str) or not isinstance(password, str):
        return json_error("Enter your email and password.", HTTPStatus.BAD_REQUEST)
    email = email.strip().lower()
    if email == core.DEMO_EMAIL and not core.DEMO_ENABLED:
        return json_error("Email or password is incorrect.", HTTPStatus.UNAUTHORIZED)
    with core.connect_db() as db:
        row = db.execute(
            "SELECT id, name, email, salt, password_hash FROM users WHERE email = ?",
            (email,),
        ).fetchone()
    if (
        row is None
        or len(password) > 128
        or not hmac.compare_digest(core.password_digest(password, row["salt"]), row["password_hash"])
    ):
        return json_error("Email or password is incorrect.", HTTPStatus.UNAUTHORIZED)
    token = create_session(row["id"])
    response = jsonify({"user": {"id": row["id"], "name": row["name"], "email": row["email"]}})
    return add_session_cookie(response, token, core.SESSION_SECONDS)


@app.post("/api/logout")
def logout():
    token = request.cookies.get(core.COOKIE_NAME)
    if token:
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with core.connect_db() as db:
            db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
    response = jsonify({"ok": True})
    response.delete_cookie(
        core.COOKIE_NAME,
        path="/",
        secure=core.COOKIE_SECURE,
        httponly=True,
        samesite="Lax",
    )
    return response


@app.post("/api/listings")
def create_listing():
    user, error = require_user()
    if error:
        return error
    data = json_body()
    if data is None:
        return json_error("Request body must be a JSON object.", HTTPStatus.BAD_REQUEST)
    skill = clean_text(data.get("skill"), 2, 60)
    want = clean_text(data.get("want"), 2, 50)
    description = clean_text(data.get("description"), 5, 120)
    category = data.get("category")
    if not skill or not want or not description:
        return json_error("Complete all skill listing fields.", HTTPStatus.BAD_REQUEST)
    if category not in ("Creative", "Tech", "Lifestyle"):
        return json_error("Choose a valid skill category.", HTTPStatus.BAD_REQUEST)
    with core.connect_db() as db:
        cursor = db.execute(
            """INSERT INTO listings
               (user_id, name, location, avatar, skill, category, description, want, emoji, created_at)
               VALUES (?, ?, 'Community member', '🙂', ?, ?, ?, ?, '✨', ?)""",
            (
                user["id"], user["name"], skill, category, description, want, int(time.time()),
            ),
        )
        listing_id = cursor.lastrowid
    response = jsonify({"id": listing_id})
    response.status_code = HTTPStatus.CREATED
    return response


@app.post("/api/requests")
def create_request():
    user, error = require_user()
    if error:
        return error
    data = json_body()
    if data is None:
        return json_error("Request body must be a JSON object.", HTTPStatus.BAD_REQUEST)
    listing_id = data.get("listing_id")
    offered_skill = clean_text(data.get("offered_skill"), 2, 60)
    note = clean_text(data.get("note"), 2, 180)
    if not isinstance(listing_id, int) or isinstance(listing_id, bool) or listing_id < 1:
        return json_error("Choose a valid listing.", HTTPStatus.BAD_REQUEST)
    if not offered_skill or not note:
        return json_error("Add your skill and a short note.", HTTPStatus.BAD_REQUEST)

    with core.connect_db() as db:
        listing = db.execute("SELECT id, user_id FROM listings WHERE id = ?", (listing_id,)).fetchone()
        if listing is None:
            return json_error("That skill listing no longer exists.", HTTPStatus.NOT_FOUND)
        if listing["user_id"] == user["id"]:
            return json_error("You cannot request a swap from your own listing.", HTTPStatus.BAD_REQUEST)
        now = int(time.time())
        try:
            cursor = db.execute(
                """INSERT INTO swap_requests
                   (listing_id, requester_id, offered_skill, note, created_at)
                   VALUES (?, ?, ?, ?, ?)""",
                (listing_id, user["id"], offered_skill, note, now),
            )
        except sqlite3.IntegrityError:
            return json_error("You have already requested this swap.", HTTPStatus.CONFLICT)
        request_id = cursor.lastrowid
        db.execute(
            """INSERT INTO swap_messages (request_id, sender_id, body, created_at)
               VALUES (?, ?, ?, ?)""",
            (request_id, user["id"], note, now),
        )
    response = jsonify({"id": request_id})
    response.status_code = HTTPStatus.CREATED
    return response


@app.patch("/api/requests/<int:request_id>/respond")
def respond_to_request(request_id):
    user, error = require_user()
    if error:
        return error
    data = json_body()
    if data is None:
        return json_error("Request body must be a JSON object.", HTTPStatus.BAD_REQUEST)
    status = data.get("status")
    if status not in ("accepted", "declined"):
        return json_error("Choose accepted or declined.", HTTPStatus.BAD_REQUEST)
    with core.connect_db() as db:
        cursor = db.execute(
            """UPDATE swap_requests SET status = ?
               WHERE id = ? AND status = 'pending'
                 AND listing_id IN (SELECT id FROM listings WHERE user_id = ?)""",
            (status, request_id, user["id"]),
        )
        changed = cursor.rowcount
    if changed == 0:
        return json_error("That request cannot be updated.", HTTPStatus.CONFLICT)
    return jsonify({"ok": True})


@app.delete("/api/requests/<int:request_id>")
def cancel_request(request_id):
    user, error = require_user()
    if error:
        return error
    with core.connect_db() as db:
        cursor = db.execute(
            """UPDATE swap_requests SET status = 'cancelled'
               WHERE id = ? AND requester_id = ? AND status = 'pending'""",
            (request_id, user["id"]),
        )
        changed = cursor.rowcount
    if changed == 0:
        return json_error("That request cannot be cancelled.", HTTPStatus.CONFLICT)
    return jsonify({"ok": True})


@app.get("/api/requests/<int:request_id>/conversation")
def get_conversation(request_id):
    user, error = require_user()
    if error:
        return error
    result, payload = core.conversation_for_user(request_id, user["id"])
    if result == "not_found":
        return json_error("Swap conversation not found.", HTTPStatus.NOT_FOUND)
    if result == "not_active":
        return json_error(
            "Chat is available for pending or accepted swaps.",
            HTTPStatus.CONFLICT,
        )
    return jsonify(payload)


@app.post("/api/requests/<int:request_id>/messages")
def send_message(request_id):
    user, error = require_user()
    if error:
        return error
    data = json_body()
    if data is None:
        return json_error("Request body must be a JSON object.", HTTPStatus.BAD_REQUEST)
    body = clean_text(data.get("message"), 1, 1000)
    if body is None:
        return json_error("Message must be 1 to 1000 characters.", HTTPStatus.BAD_REQUEST)
    with core.connect_db() as db:
        swap = db.execute(
            """SELECT r.status, r.requester_id, l.user_id AS listing_owner_id
               FROM swap_requests r JOIN listings l ON l.id = r.listing_id
               WHERE r.id = ?""",
            (request_id,),
        ).fetchone()
        if swap is None or user["id"] not in (swap["requester_id"], swap["listing_owner_id"]):
            return json_error("Swap conversation not found.", HTTPStatus.NOT_FOUND)
        if swap["status"] not in ("pending", "accepted"):
            return json_error(
                "Chat is available for pending or accepted swaps.",
                HTTPStatus.CONFLICT,
            )
        cursor = db.execute(
            """INSERT INTO swap_messages (request_id, sender_id, body, created_at)
               VALUES (?, ?, ?, ?)""",
            (request_id, user["id"], body, int(time.time())),
        )
        message_id = cursor.lastrowid
    response = jsonify({"id": message_id})
    response.status_code = HTTPStatus.CREATED
    return response


@app.post("/api/requests/<int:request_id>/schedule")
def propose_schedule(request_id):
    user, error = require_user()
    if error:
        return error
    data = json_body()
    if data is None:
        return json_error("Request body must be a JSON object.", HTTPStatus.BAD_REQUEST)
    scheduled_at = core.normalize_schedule_time(data.get("starts_at"))
    location = clean_text(data.get("location"), 2, 150)
    if scheduled_at is None:
        return json_error("Choose a future date and time.", HTTPStatus.BAD_REQUEST)
    if location is None:
        return json_error("Enter a meeting place or video-call link.", HTTPStatus.BAD_REQUEST)
    with core.connect_db() as db:
        swap = db.execute(
            """SELECT r.status, r.requester_id, l.user_id AS listing_owner_id
               FROM swap_requests r JOIN listings l ON l.id = r.listing_id
               WHERE r.id = ?""",
            (request_id,),
        ).fetchone()
        if swap is None or user["id"] not in (swap["requester_id"], swap["listing_owner_id"]):
            return json_error("Swap conversation not found.", HTTPStatus.NOT_FOUND)
        if swap["status"] != "accepted":
            return json_error(
                "A meetup can be proposed after a swap is accepted.",
                HTTPStatus.CONFLICT,
            )
        db.execute(
            """UPDATE swap_requests
               SET scheduled_at = ?, meeting_location = ?, schedule_status = 'pending',
                   schedule_by = ?
               WHERE id = ?""",
            (scheduled_at, location, user["id"], request_id),
        )
    return jsonify({"ok": True})


@app.patch("/api/requests/<int:request_id>/schedule/accept")
def accept_schedule(request_id):
    user, error = require_user()
    if error:
        return error
    with core.connect_db() as db:
        swap = db.execute(
            """SELECT r.status, r.schedule_status, r.schedule_by, r.requester_id,
                      l.user_id AS listing_owner_id
               FROM swap_requests r JOIN listings l ON l.id = r.listing_id
               WHERE r.id = ?""",
            (request_id,),
        ).fetchone()
        if swap is None or user["id"] not in (swap["requester_id"], swap["listing_owner_id"]):
            return json_error("Swap conversation not found.", HTTPStatus.NOT_FOUND)
        if (
            swap["status"] != "accepted"
            or swap["schedule_status"] != "pending"
            or swap["schedule_by"] == user["id"]
        ):
            return json_error(
                "Only the other person can confirm a proposed meetup.",
                HTTPStatus.CONFLICT,
            )
        db.execute(
            "UPDATE swap_requests SET schedule_status = 'confirmed' WHERE id = ?",
            (request_id,),
        )
    return jsonify({"ok": True})


if __name__ == "__main__":
    app.run(host=core.HOST, port=core.PORT, debug=False, threaded=True)
