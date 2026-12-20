#!/usr/bin/env python3
"""Small, dependency-free Skill Swap server for a local network prototype."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse


ROOT = Path(__file__).resolve().parent
DATABASE = Path(os.environ.get("SKILLSWAP_DATABASE", ROOT / "skillswap.sqlite3"))
HOST = os.environ.get("SKILLSWAP_HOST", "0.0.0.0")
PORT = int(os.environ.get("PORT", os.environ.get("SKILLSWAP_PORT", "8000")))
COOKIE_NAME = "skillswap_session"
SESSION_SECONDS = 14 * 24 * 60 * 60
PBKDF2_ITERATIONS = 310_000
MAX_BODY_SIZE = 16_384
DEMO_EMAIL = "demo@skillswap.com"
DEMO_PASSWORD = "swap123"
ENVIRONMENT = os.environ.get("SKILLSWAP_ENV", "development").strip().lower()


def env_flag(name, default):
    value = os.environ.get(name)
    if value is None:
        return default
    normalized = value.strip().lower()
    if normalized in ("1", "true", "yes", "on"):
        return True
    if normalized in ("0", "false", "no", "off"):
        return False
    raise ValueError(f"{name} must be a boolean value.")


DEMO_ENABLED = env_flag("SKILLSWAP_DEMO_ENABLED", ENVIRONMENT != "production")
COOKIE_SECURE = env_flag("SKILLSWAP_COOKIE_SECURE", ENVIRONMENT == "production")

SEED_LISTINGS = [
    ("Maya R.", "Brooklyn, NY", "👩🏻‍🍳", "Pasta from scratch", "Lifestyle", "Make fresh pasta together, from dough to dinner.", "Photography", "📷"),
    ("Jordan K.", "Queens, NY", "🧑🏽‍💻", "Build your first website", "Tech", "A friendly intro to HTML, CSS, and the web.", "Guitar basics", "🎸"),
    ("Amara T.", "Brooklyn, NY", "👩🏾‍🎨", "Watercolor for beginners", "Creative", "Relax, play with color, and paint something small.", "Plant care", "🪴"),
    ("Theo M.", "Manhattan, NY", "🧔🏻", "Everyday conversational Spanish", "Lifestyle", "Practice real-life conversation over a cup of coffee.", "Bread baking", "🍞"),
    ("Priya S.", "Brooklyn, NY", "👩🏽‍💼", "Design a simple logo", "Creative", "Learn the basics of thoughtful, clear visual design.", "Excel tips", "📊"),
    ("Noah B.", "Jersey City, NJ", "🧑🏼‍🔧", "Fix a squeaky bike", "Tech", "Get to know your bike and handle a few simple repairs.", "Portrait drawing", "✏️"),
]


@contextmanager
def connect_db():
    connection = sqlite3.connect(DATABASE, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 10000")
    try:
        yield connection
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def password_digest(password, salt):
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PBKDF2_ITERATIONS
    )


def initialize_database():
    with connect_db() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL,
                email TEXT NOT NULL UNIQUE,
                salt BLOB NOT NULL,
                password_hash BLOB NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS listings (
                id INTEGER PRIMARY KEY,
                user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                location TEXT NOT NULL,
                avatar TEXT NOT NULL,
                skill TEXT NOT NULL,
                category TEXT NOT NULL CHECK(category IN ('Creative', 'Tech', 'Lifestyle')),
                description TEXT NOT NULL,
                want TEXT NOT NULL,
                emoji TEXT NOT NULL,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS swap_requests (
                id INTEGER PRIMARY KEY,
                listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
                requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                offered_skill TEXT NOT NULL,
                note TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK(status IN ('pending', 'accepted', 'declined', 'cancelled')),
                created_at INTEGER NOT NULL,
                scheduled_at TEXT,
                meeting_location TEXT,
                schedule_status TEXT NOT NULL DEFAULT 'none'
                    CHECK(schedule_status IN ('none', 'pending', 'confirmed')),
                schedule_by INTEGER REFERENCES users(id)
            );
            CREATE TABLE IF NOT EXISTS swap_messages (
                id INTEGER PRIMARY KEY,
                request_id INTEGER NOT NULL REFERENCES swap_requests(id) ON DELETE CASCADE,
                sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                body TEXT NOT NULL,
                created_at INTEGER NOT NULL,
                read_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at);
            CREATE INDEX IF NOT EXISTS listings_created ON listings(created_at DESC);
            CREATE INDEX IF NOT EXISTS swap_requests_user ON swap_requests(requester_id, status);
            CREATE INDEX IF NOT EXISTS swap_messages_request ON swap_messages(request_id, id);
            CREATE UNIQUE INDEX IF NOT EXISTS one_active_swap_request
                ON swap_requests(listing_id, requester_id)
                WHERE status IN ('pending', 'accepted');
            """
        )

        request_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(swap_requests)")
        }
        migrations = {
            "scheduled_at": "TEXT",
            "meeting_location": "TEXT",
            "schedule_status": (
                "TEXT NOT NULL DEFAULT 'none' "
                "CHECK(schedule_status IN ('none', 'pending', 'confirmed'))"
            ),
            "schedule_by": "INTEGER REFERENCES users(id)",
        }
        for column, definition in migrations.items():
            if column not in request_columns:
                db.execute(
                    f"ALTER TABLE swap_requests ADD COLUMN {column} {definition}"
                )

        message_columns = {
            row["name"] for row in db.execute("PRAGMA table_info(swap_messages)")
        }
        if "read_at" not in message_columns:
            db.execute("ALTER TABLE swap_messages ADD COLUMN read_at INTEGER")

        db.execute(
            """INSERT INTO swap_messages (request_id, sender_id, body, created_at)
               SELECT r.id, r.requester_id, r.note, r.created_at
               FROM swap_requests r
               WHERE r.status IN ('pending', 'accepted')
                 AND NOT EXISTS (
                     SELECT 1 FROM swap_messages m WHERE m.request_id = r.id
                 )"""
        )

        if DEMO_ENABLED:
            demo = db.execute("SELECT id FROM users WHERE email = ?", (DEMO_EMAIL,)).fetchone()
            if demo is None:
                salt = secrets.token_bytes(16)
                cursor = db.execute(
                    "INSERT INTO users (name, email, salt, password_hash, created_at) VALUES (?, ?, ?, ?, ?)",
                    ("Alex Morgan", DEMO_EMAIL, salt, password_digest(DEMO_PASSWORD, salt), int(time.time())),
                )
                demo_user_id = cursor.lastrowid
            else:
                demo_user_id = demo["id"]

            db.execute(
                "UPDATE users SET name = ? WHERE id = ?",
                ("Alex Morgan", demo_user_id),
            )
        else:
            db.execute("DELETE FROM users WHERE email = ?", (DEMO_EMAIL,))

        listing_count = db.execute("SELECT COUNT(*) AS count FROM listings").fetchone()["count"]
        if listing_count == 0:
            now = int(time.time())
            db.executemany(
                """INSERT INTO listings
                   (user_id, name, location, avatar, skill, category, description, want, emoji, created_at)
                   VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                [(*item, now) for item in SEED_LISTINGS],
            )


def normalize_schedule_time(value):
    if not isinstance(value, str) or len(value) > 40:
        return None
    try:
        scheduled = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if scheduled.tzinfo is None or scheduled.utcoffset() is None:
        return None
    scheduled = scheduled.astimezone(timezone.utc)
    if scheduled <= datetime.now(timezone.utc):
        return None
    return scheduled.isoformat(timespec="seconds").replace("+00:00", "Z")


def conversation_for_user(request_id, user_id):
    with connect_db() as db:
        row = db.execute(
            """SELECT r.id, r.status, r.requester_id, r.offered_skill, r.note,
                      r.scheduled_at, r.meeting_location, r.schedule_status, r.schedule_by,
                      l.skill, l.user_id AS listing_owner_id, l.name AS listing_owner_name,
                      requester.name AS requester_name, schedule_user.name AS schedule_by_name
               FROM swap_requests r
               JOIN listings l ON l.id = r.listing_id
               JOIN users requester ON requester.id = r.requester_id
               LEFT JOIN users schedule_user ON schedule_user.id = r.schedule_by
               WHERE r.id = ?""",
            (request_id,),
        ).fetchone()
        if (
            row is None
            or user_id not in (row["requester_id"], row["listing_owner_id"])
        ):
            return "not_found", None
        if row["status"] not in ("pending", "accepted"):
            return "not_active", None
        db.execute(
            """UPDATE swap_messages SET read_at = ?
               WHERE request_id = ? AND sender_id != ? AND read_at IS NULL""",
            (int(time.time()), request_id, user_id),
        )
        messages = db.execute(
            """SELECT m.id, m.sender_id, m.body, m.created_at, sender.name AS sender_name
               FROM swap_messages m
               JOIN users sender ON sender.id = m.sender_id
               WHERE m.request_id = ? ORDER BY m.id""",
            (request_id,),
        ).fetchall()
    return "ok", {"request": dict(row), "messages": [dict(message) for message in messages]}


class SkillSwapHandler(BaseHTTPRequestHandler):
    server_version = "SkillSwap/1.0"

    def log_message(self, fmt, *args):
        # Keep routine local requests quiet and never log request bodies.
        return

    def _send_json(self, status, payload, headers=None):
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        if headers:
            for name, value in headers:
                self.send_header(name, value)
        self.end_headers()
        self.wfile.write(body)

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline'; "
            "script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; base-uri 'none'; frame-ancestors 'none'",
        )
        if COOKIE_SECURE:
            self.send_header("Strict-Transport-Security", "max-age=31536000")

    def _error(self, status, message):
        self._send_json(status, {"error": message})

    def _read_json(self):
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip().lower()
        if content_type != "application/json":
            raise ValueError("Content-Type must be application/json.")
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("Invalid request length.") from exc
        if length < 1 or length > MAX_BODY_SIZE:
            raise ValueError("Request body must be between 1 and 16 KB.")
        try:
            data = json.loads(self.rfile.read(length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValueError("Request body must contain valid JSON.") from exc
        if not isinstance(data, dict):
            raise ValueError("Request body must be a JSON object.")
        return data

    def _check_origin(self):
        origin = self.headers.get("Origin")
        host = self.headers.get("Host")
        if origin and host:
            parsed_origin = urlparse(origin)
            if (
                parsed_origin.scheme not in ("http", "https")
                or parsed_origin.netloc.lower() != host.lower()
                or parsed_origin.path not in ("", "/")
                or parsed_origin.query
                or parsed_origin.fragment
            ):
                self._error(HTTPStatus.FORBIDDEN, "Cross-origin requests are not allowed.")
                return False
        return True

    def _session_cookie(self, token, max_age):
        secure = "; Secure" if COOKIE_SECURE else ""
        return (
            f"{COOKIE_NAME}={token}; Path=/; HttpOnly; SameSite=Lax; "
            f"Max-Age={max_age}{secure}"
        )

    def _current_user(self):
        cookie_header = self.headers.get("Cookie", "")
        cookie = SimpleCookie()
        try:
            cookie.load(cookie_header)
        except Exception:
            return None
        morsel = cookie.get(COOKIE_NAME)
        if morsel is None:
            return None
        token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
        now = int(time.time())
        with connect_db() as db:
            row = db.execute(
                """SELECT users.id, users.name, users.email
                   FROM sessions JOIN users ON users.id = sessions.user_id
                   WHERE sessions.token_hash = ? AND sessions.expires_at > ?""",
                (token_hash, now),
            ).fetchone()
            db.execute("DELETE FROM sessions WHERE expires_at <= ?", (now,))
        return dict(row) if row else None

    def _create_session(self, user_id):
        token = secrets.token_urlsafe(32)
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        expires_at = int(time.time()) + SESSION_SECONDS
        with connect_db() as db:
            db.execute(
                "INSERT INTO sessions (token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (token_hash, user_id, expires_at),
            )
        return token

    def _require_user(self):
        user = self._current_user()
        if user is None:
            self._error(HTTPStatus.UNAUTHORIZED, "Please sign in first.")
            return None
        return user

    def do_GET(self):
        path = urlparse(self.path).path
        if path in ("/", "/index.html"):
            try:
                body = (ROOT / "index.html").read_bytes()
            except OSError:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "The app page could not be read.")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/app.js":
            try:
                body = (ROOT / "app.js").read_bytes()
            except OSError:
                self._error(HTTPStatus.INTERNAL_SERVER_ERROR, "The app script could not be read.")
                return
            self.send_response(HTTPStatus.OK)
            self.send_header("Content-Type", "text/javascript; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-cache")
            self._security_headers()
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/api/health":
            self._send_json(HTTPStatus.OK, {"ok": True})
            return

        if path == "/api/config":
            config = {"demo_login_enabled": DEMO_ENABLED}
            if DEMO_ENABLED:
                config["demo_email"] = DEMO_EMAIL
                config["demo_password"] = DEMO_PASSWORD
            self._send_json(HTTPStatus.OK, config)
            return

        if path == "/api/me":
            user = self._current_user()
            self._send_json(HTTPStatus.OK, {"user": user})
            return

        if path == "/api/listings":
            with connect_db() as db:
                rows = db.execute(
                    """SELECT id, name, location, avatar, skill, category, description,
                              want, emoji, user_id
                       FROM listings ORDER BY created_at DESC, id DESC"""
                ).fetchall()
            self._send_json(
                HTTPStatus.OK,
                {"listings": [dict(row) for row in rows]},
            )
            return

        if path == "/api/dashboard":
            user = self._require_user()
            if user is None:
                return
            with connect_db() as db:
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
                request = dict(row)
                request["direction"] = "sent" if row["requester_id"] == user["id"] else "received"
                requests.append(request)
            self._send_json(
                HTTPStatus.OK,
                {"user": user, "skills_count": skills_count, "requests": requests},
            )
            return

        conversation_id = self._request_id_from_path(path, "/conversation")
        if conversation_id is not None:
            user = self._require_user()
            if user is None:
                return
            result, payload = conversation_for_user(conversation_id, user["id"])
            if result == "not_found":
                self._error(HTTPStatus.NOT_FOUND, "Swap conversation not found.")
            elif result == "not_active":
                self._error(HTTPStatus.CONFLICT, "Chat is available for pending or accepted swaps.")
            else:
                self._send_json(HTTPStatus.OK, payload)
            return

        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_POST(self):
        if not self._check_origin():
            return
        path = urlparse(self.path).path
        try:
            data = self._read_json()
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return

        if path == "/api/register":
            self._register(data)
        elif path == "/api/login":
            self._login(data)
        elif path == "/api/logout":
            self._logout()
        elif path == "/api/listings":
            self._create_listing(data)
        elif path == "/api/requests":
            self._create_request(data)
        elif (request_id := self._request_id_from_path(path, "/messages")) is not None:
            self._create_message(request_id, data)
        elif (request_id := self._request_id_from_path(path, "/schedule")) is not None:
            self._propose_schedule(request_id, data)
        else:
            self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_PATCH(self):
        if not self._check_origin():
            return
        path = urlparse(self.path).path
        try:
            data = self._read_json()
        except ValueError as exc:
            self._error(HTTPStatus.BAD_REQUEST, str(exc))
            return
        prefix = "/api/requests/"
        if path.startswith(prefix) and path.endswith("/respond"):
            request_id = path[len(prefix):-len("/respond")].strip("/")
            if request_id.isdigit():
                self._respond_to_request(int(request_id), data)
                return
        if path.startswith(prefix) and path.endswith("/schedule/accept"):
            request_id = path[len(prefix):-len("/schedule/accept")].strip("/")
            if request_id.isdigit():
                self._accept_schedule(int(request_id))
                return
        self._error(HTTPStatus.NOT_FOUND, "Not found.")

    def do_DELETE(self):
        if not self._check_origin():
            return
        path = urlparse(self.path).path
        prefix = "/api/requests/"
        request_id = path[len(prefix):].strip("/") if path.startswith(prefix) else ""
        if not request_id.isdigit():
            self._error(HTTPStatus.NOT_FOUND, "Not found.")
            return
        user = self._require_user()
        if user is None:
            return
        with connect_db() as db:
            cursor = db.execute(
                """UPDATE swap_requests SET status = 'cancelled'
                   WHERE id = ? AND requester_id = ? AND status = 'pending'""",
                (int(request_id), user["id"]),
            )
        if cursor.rowcount == 0:
            self._error(HTTPStatus.CONFLICT, "That request cannot be cancelled.")
            return
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _register(self, data):
        name = self._clean_text(data.get("name"), "Name", 2, 50)
        email = self._clean_text(data.get("email"), "Email", 3, 254).lower()
        password = data.get("password")
        if name is None or email is None:
            self._error(HTTPStatus.BAD_REQUEST, "Enter a valid name and email address.")
            return
        if "@" not in email or email.startswith("@") or email.endswith("@"):
            self._error(HTTPStatus.BAD_REQUEST, "Enter a valid email address.")
            return
        if not isinstance(password, str) or not 8 <= len(password) <= 128:
            self._error(HTTPStatus.BAD_REQUEST, "Password must be 8 to 128 characters.")
            return

        salt = secrets.token_bytes(16)
        try:
            with connect_db() as db:
                cursor = db.execute(
                    """INSERT INTO users (name, email, salt, password_hash, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (name, email, salt, password_digest(password, salt), int(time.time())),
                )
                user_id = cursor.lastrowid
        except sqlite3.IntegrityError:
            self._error(HTTPStatus.CONFLICT, "An account with that email already exists.")
            return
        token = self._create_session(user_id)
        self._send_json(
            HTTPStatus.CREATED,
            {"user": {"id": user_id, "name": name, "email": email}},
            [("Set-Cookie", self._session_cookie(token, SESSION_SECONDS))],
        )

    def _login(self, data):
        email = data.get("email")
        password = data.get("password")
        if not isinstance(email, str) or not isinstance(password, str):
            self._error(HTTPStatus.BAD_REQUEST, "Enter your email and password.")
            return
        email = email.strip().lower()
        if email == DEMO_EMAIL and not DEMO_ENABLED:
            self._error(HTTPStatus.UNAUTHORIZED, "Email or password is incorrect.")
            return
        with connect_db() as db:
            row = db.execute(
                "SELECT id, name, email, salt, password_hash FROM users WHERE email = ?",
                (email,),
            ).fetchone()
        password_matches = (
            row is not None
            and len(password) <= 128
            and hmac.compare_digest(password_digest(password, row["salt"]), row["password_hash"])
        )
        if not password_matches:
            self._error(HTTPStatus.UNAUTHORIZED, "Email or password is incorrect.")
            return
        token = self._create_session(row["id"])
        self._send_json(
            HTTPStatus.OK,
            {"user": {"id": row["id"], "name": row["name"], "email": row["email"]}},
            [("Set-Cookie", self._session_cookie(token, SESSION_SECONDS))],
        )

    def _logout(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
        except Exception:
            cookie = SimpleCookie()
        morsel = cookie.get(COOKIE_NAME)
        if morsel:
            token_hash = hashlib.sha256(morsel.value.encode("utf-8")).hexdigest()
            with connect_db() as db:
                db.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        self._send_json(
            HTTPStatus.OK,
            {"ok": True},
            [("Set-Cookie", self._session_cookie("", 0))],
        )

    def _create_listing(self, data):
        user = self._require_user()
        if user is None:
            return
        skill = self._clean_text(data.get("skill"), "Skill", 2, 60)
        want = self._clean_text(data.get("want"), "Wanted skill", 2, 50)
        description = self._clean_text(data.get("description"), "Description", 5, 120)
        category = data.get("category")
        if not skill or not want or not description:
            self._error(HTTPStatus.BAD_REQUEST, "Complete all skill listing fields.")
            return
        if category not in ("Creative", "Tech", "Lifestyle"):
            self._error(HTTPStatus.BAD_REQUEST, "Choose a valid skill category.")
            return
        with connect_db() as db:
            cursor = db.execute(
                """INSERT INTO listings
                   (user_id, name, location, avatar, skill, category, description, want, emoji, created_at)
                   VALUES (?, ?, ?, '🙂', ?, ?, ?, ?, '✨', ?)""",
                (
                    user["id"], user["name"], "Community member", skill, category,
                    description, want, int(time.time()),
                ),
            )
            listing_id = cursor.lastrowid
        self._send_json(HTTPStatus.CREATED, {"id": listing_id})

    def _create_request(self, data):
        user = self._require_user()
        if user is None:
            return
        listing_id = data.get("listing_id")
        offered_skill = self._clean_text(data.get("offered_skill"), "Offered skill", 2, 60)
        note = self._clean_text(data.get("note"), "Note", 2, 180)
        if not isinstance(listing_id, int) or isinstance(listing_id, bool) or listing_id < 1:
            self._error(HTTPStatus.BAD_REQUEST, "Choose a valid listing.")
            return
        if not offered_skill or not note:
            self._error(HTTPStatus.BAD_REQUEST, "Add your skill and a short note.")
            return

        with connect_db() as db:
            listing = db.execute(
                "SELECT id, user_id FROM listings WHERE id = ?", (listing_id,)
            ).fetchone()
            if listing is None:
                self._error(HTTPStatus.NOT_FOUND, "That skill listing no longer exists.")
                return
            if listing["user_id"] == user["id"]:
                self._error(HTTPStatus.BAD_REQUEST, "You cannot request a swap from your own listing.")
                return
            now = int(time.time())
            try:
                cursor = db.execute(
                    """INSERT INTO swap_requests
                       (listing_id, requester_id, offered_skill, note, created_at)
                       VALUES (?, ?, ?, ?, ?)""",
                    (listing_id, user["id"], offered_skill, note, now),
                )
            except sqlite3.IntegrityError:
                self._error(HTTPStatus.CONFLICT, "You have already requested this swap.")
                return
            request_id = cursor.lastrowid
            db.execute(
                """INSERT INTO swap_messages (request_id, sender_id, body, created_at)
                   VALUES (?, ?, ?, ?)""",
                (request_id, user["id"], note, now),
            )
        self._send_json(HTTPStatus.CREATED, {"id": request_id})

    def _respond_to_request(self, request_id, data):
        user = self._require_user()
        if user is None:
            return
        status = data.get("status")
        if status not in ("accepted", "declined"):
            self._error(HTTPStatus.BAD_REQUEST, "Choose accepted or declined.")
            return
        with connect_db() as db:
            cursor = db.execute(
                """UPDATE swap_requests SET status = ?
                   WHERE id = ? AND status = 'pending'
                     AND listing_id IN (SELECT id FROM listings WHERE user_id = ?)""",
                (status, request_id, user["id"]),
            )
        if cursor.rowcount == 0:
            self._error(HTTPStatus.CONFLICT, "That request cannot be updated.")
            return
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _create_message(self, request_id, data):
        user = self._require_user()
        if user is None:
            return
        body = self._clean_text(data.get("message"), "Message", 1, 1000)
        if body is None:
            self._error(HTTPStatus.BAD_REQUEST, "Message must be 1 to 1000 characters.")
            return
        with connect_db() as db:
            swap = db.execute(
                """SELECT r.status, r.requester_id, l.user_id AS listing_owner_id
                   FROM swap_requests r JOIN listings l ON l.id = r.listing_id
                   WHERE r.id = ?""",
                (request_id,),
            ).fetchone()
            if swap is None or user["id"] not in (swap["requester_id"], swap["listing_owner_id"]):
                self._error(HTTPStatus.NOT_FOUND, "Swap conversation not found.")
                return
            if swap["status"] not in ("pending", "accepted"):
                self._error(HTTPStatus.CONFLICT, "Chat is available for pending or accepted swaps.")
                return
            cursor = db.execute(
                """INSERT INTO swap_messages (request_id, sender_id, body, created_at)
                   VALUES (?, ?, ?, ?)""",
                (request_id, user["id"], body, int(time.time())),
            )
        self._send_json(HTTPStatus.CREATED, {"id": cursor.lastrowid})

    def _propose_schedule(self, request_id, data):
        user = self._require_user()
        if user is None:
            return
        scheduled_at = normalize_schedule_time(data.get("starts_at"))
        location = self._clean_text(data.get("location"), "Meeting place", 2, 150)
        if scheduled_at is None:
            self._error(HTTPStatus.BAD_REQUEST, "Choose a future date and time.")
            return
        if location is None:
            self._error(HTTPStatus.BAD_REQUEST, "Enter a meeting place or video-call link.")
            return
        with connect_db() as db:
            swap = db.execute(
                """SELECT r.status, r.requester_id, l.user_id AS listing_owner_id
                   FROM swap_requests r JOIN listings l ON l.id = r.listing_id
                   WHERE r.id = ?""",
                (request_id,),
            ).fetchone()
            if swap is None or user["id"] not in (swap["requester_id"], swap["listing_owner_id"]):
                self._error(HTTPStatus.NOT_FOUND, "Swap conversation not found.")
                return
            if swap["status"] != "accepted":
                self._error(HTTPStatus.CONFLICT, "A meetup can be proposed after a swap is accepted.")
                return
            db.execute(
                """UPDATE swap_requests
                   SET scheduled_at = ?, meeting_location = ?, schedule_status = 'pending',
                       schedule_by = ?
                   WHERE id = ?""",
                (scheduled_at, location, user["id"], request_id),
            )
        self._send_json(HTTPStatus.OK, {"ok": True})

    def _accept_schedule(self, request_id):
        user = self._require_user()
        if user is None:
            return
        with connect_db() as db:
            swap = db.execute(
                """SELECT r.status, r.schedule_status, r.schedule_by, r.requester_id,
                          l.user_id AS listing_owner_id
                   FROM swap_requests r JOIN listings l ON l.id = r.listing_id
                   WHERE r.id = ?""",
                (request_id,),
            ).fetchone()
            if swap is None or user["id"] not in (swap["requester_id"], swap["listing_owner_id"]):
                self._error(HTTPStatus.NOT_FOUND, "Swap conversation not found.")
                return
            if (
                swap["status"] != "accepted"
                or swap["schedule_status"] != "pending"
                or swap["schedule_by"] == user["id"]
            ):
                self._error(HTTPStatus.CONFLICT, "Only the other person can confirm a proposed meetup.")
                return
            db.execute(
                """UPDATE swap_requests SET schedule_status = 'confirmed'
                   WHERE id = ?""",
                (request_id,),
            )
        self._send_json(HTTPStatus.OK, {"ok": True})

    @staticmethod
    def _request_id_from_path(path, suffix):
        prefix = "/api/requests/"
        if not path.startswith(prefix) or not path.endswith(suffix):
            return None
        value = path[len(prefix):-len(suffix)].strip("/")
        return int(value) if value.isdigit() else None

    @staticmethod
    def _clean_text(value, label, minimum, maximum):
        if not isinstance(value, str):
            return None
        value = value.strip()
        if not minimum <= len(value) <= maximum:
            return None
        return value

    def _method_not_allowed(self):
        self._error(HTTPStatus.METHOD_NOT_ALLOWED, "Method not allowed.")

    do_PUT = _method_not_allowed


def main():
    initialize_database()
    server = ThreadingHTTPServer((HOST, PORT), SkillSwapHandler)
    print(f"Skill Swap listening on {HOST}:{PORT}")
    if ENVIRONMENT != "production" and HOST == "0.0.0.0":
        print("For a friend on the same Wi-Fi, use this computer's local IP address and the same port.")
    if DEMO_ENABLED:
        print(f"Demo login: {DEMO_EMAIL} / {DEMO_PASSWORD}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping Skill Swap.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
