import http.client
import json
import os
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path
from http.server import ThreadingHTTPServer


_import_directory = tempfile.TemporaryDirectory()
os.environ["SKILLSWAP_DATABASE"] = str(Path(_import_directory.name) / "import.sqlite3")
os.environ["SKILLSWAP_ENV"] = "production"
os.environ["SKILLSWAP_DEMO_ENABLED"] = "false"

import server as core
import flask_server


class ConversationApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        core.DATABASE = Path(self.directory.name) / "skillswap.sqlite3"
        self.create_legacy_database()
        core.initialize_database()

        self.owner = flask_server.app.test_client()
        self.requester = flask_server.app.test_client()
        self.outsider = flask_server.app.test_client()
        self.register(self.owner, "Owner")
        self.register(self.requester, "Requester")
        self.register(self.outsider, "Outsider")

        listing = self.owner.post(
            "/api/listings",
            json={
                "skill": "Guitar lessons",
                "want": "Photography",
                "description": "Learn a few beginner guitar chords.",
                "category": "Creative",
            },
        )
        self.assertEqual(listing.status_code, 201)
        request = self.requester.post(
            "/api/requests",
            json={
                "listing_id": listing.get_json()["id"],
                "offered_skill": "Photography",
                "note": "I can teach you portrait photography.",
            },
        )
        self.assertEqual(request.status_code, 201)
        self.request_id = request.get_json()["id"]
        pending_chat = self.requester.get(
            f"/api/requests/{self.request_id}/conversation"
        )
        self.assertEqual(pending_chat.status_code, 200)
        self.assertEqual(
            pending_chat.get_json()["messages"][0]["body"],
            "I can teach you portrait photography.",
        )
        reply = self.owner.post(
            f"/api/requests/{self.request_id}/messages",
            json={"message": "Thanks for reaching out!"},
        )
        self.assertEqual(reply.status_code, 201)
        accepted = self.owner.patch(
            f"/api/requests/{self.request_id}/respond",
            json={"status": "accepted"},
        )
        self.assertEqual(accepted.status_code, 200)

    def create_legacy_database(self):
        with sqlite3.connect(core.DATABASE) as db:
            db.executescript(
                """
                CREATE TABLE users (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE listings (
                    id INTEGER PRIMARY KEY,
                    user_id INTEGER REFERENCES users(id) ON DELETE CASCADE,
                    name TEXT NOT NULL,
                    location TEXT NOT NULL,
                    avatar TEXT NOT NULL,
                    skill TEXT NOT NULL,
                    category TEXT NOT NULL,
                    description TEXT NOT NULL,
                    want TEXT NOT NULL,
                    emoji TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE swap_requests (
                    id INTEGER PRIMARY KEY,
                    listing_id INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
                    requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    offered_skill TEXT NOT NULL,
                    note TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'pending',
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE swap_messages (
                    id INTEGER PRIMARY KEY,
                    request_id INTEGER NOT NULL REFERENCES swap_requests(id) ON DELETE CASCADE,
                    sender_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                    body TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                INSERT INTO users VALUES
                    (1, 'Legacy Owner', 'legacy-owner@example.com', X'00', X'00', 1),
                    (2, 'Legacy Requester', 'legacy-requester@example.com', X'00', X'00', 1);
                INSERT INTO listings VALUES
                    (1, 1, 'Legacy Owner', 'Town', '🙂', 'Legacy skill',
                     'Creative', 'An existing listing.', 'Legacy offer', '✨', 1);
                INSERT INTO swap_requests
                    (id, listing_id, requester_id, offered_skill, note, status, created_at)
                    VALUES (1, 1, 2, 'Existing skill', 'Existing request', 'accepted', 1);
                """
            )

    @staticmethod
    def register(client, name):
        response = client.post(
            "/api/register",
            json={
                "name": name,
                "email": f"{name.lower()}@example.com",
                "password": "test-password-123",
            },
        )
        if response.status_code != 201:
            raise AssertionError(response.get_json())
        return response.get_json()["user"]["id"]

    def test_migration_preserves_existing_swap_data(self):
        with core.connect_db() as db:
            user = db.execute(
                "SELECT name FROM users WHERE email = ?",
                ("legacy-owner@example.com",),
            ).fetchone()
            listing = db.execute(
                "SELECT skill FROM listings WHERE id = 1"
            ).fetchone()
            swap = db.execute(
                "SELECT status, schedule_status FROM swap_requests WHERE id = 1"
            ).fetchone()
            message_table = db.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table' AND name = 'swap_messages'"
            ).fetchone()
            message_columns = {
                row["name"] for row in db.execute("PRAGMA table_info(swap_messages)")
            }
        self.assertEqual(user["name"], "Legacy Owner")
        self.assertEqual(listing["skill"], "Legacy skill")
        self.assertEqual(swap["status"], "accepted")
        self.assertEqual(swap["schedule_status"], "none")
        self.assertIsNotNone(message_table)
        self.assertIn("read_at", message_columns)

    def test_chat_and_meetup_confirmation_require_swap_participation(self):
        inbox = self.owner.get("/api/dashboard").get_json()
        chat = next(item for item in inbox["requests"] if item["id"] == self.request_id)
        self.assertEqual(chat["last_message"], "Thanks for reaching out!")
        self.assertEqual(chat["unread_count"], 1)
        self.assertEqual(chat["unread_message"], "I can teach you portrait photography.")
        requester_inbox = self.requester.get("/api/dashboard").get_json()
        requester_chat = next(
            item for item in requester_inbox["requests"] if item["id"] == self.request_id
        )
        self.assertEqual(requester_chat["unread_count"], 1)
        self.assertEqual(requester_chat["unread_message"], "Thanks for reaching out!")

        self.assertEqual(
            self.owner.get(f"/api/requests/{self.request_id}/conversation").status_code,
            200,
        )
        refreshed = self.owner.get("/api/dashboard").get_json()
        chat = next(item for item in refreshed["requests"] if item["id"] == self.request_id)
        self.assertEqual(chat["unread_count"], 0)
        self.assertEqual(
            self.outsider.get(f"/api/requests/{self.request_id}/conversation").status_code,
            404,
        )

        sent = self.requester.post(
            f"/api/requests/{self.request_id}/messages",
            json={"message": "Hello! Let's plan our swap."},
        )
        self.assertEqual(sent.status_code, 201)
        self.assertEqual(
            self.owner.get(
                f"/api/requests/{self.request_id}/conversation"
            ).get_json()["messages"][-1]["body"],
            "Hello! Let's plan our swap.",
        )
        self.assertEqual(
            self.requester.post(
                f"/api/requests/{self.request_id}/messages",
                json={"message": "x" * 1001},
            ).status_code,
            400,
        )

        starts_at = "2099-06-15T16:30:00Z"
        proposal = self.requester.post(
            f"/api/requests/{self.request_id}/schedule",
            json={"starts_at": starts_at, "location": "Community café"},
        )
        self.assertEqual(proposal.status_code, 200)
        self.assertEqual(
            self.requester.patch(
                f"/api/requests/{self.request_id}/schedule/accept",
                json={},
            ).status_code,
            409,
        )
        self.assertEqual(
            self.outsider.patch(
                f"/api/requests/{self.request_id}/schedule/accept",
                json={},
            ).status_code,
            404,
        )
        confirmed = self.owner.patch(
            f"/api/requests/{self.request_id}/schedule/accept",
            json={},
        )
        self.assertEqual(confirmed.status_code, 200)
        conversation = self.requester.get(
            f"/api/requests/{self.request_id}/conversation"
        ).get_json()
        self.assertEqual(conversation["request"]["schedule_status"], "confirmed")
        self.assertEqual(conversation["request"]["meeting_location"], "Community café")

    def test_schedule_rejects_past_times_and_overlong_locations(self):
        endpoint = f"/api/requests/{self.request_id}/schedule"
        self.assertEqual(
            self.requester.post(
                endpoint,
                json={"starts_at": "2000-01-01T00:00:00Z", "location": "Café"},
            ).status_code,
            400,
        )
        self.assertEqual(
            self.requester.post(
                endpoint,
                json={"starts_at": "2099-06-15T16:30:00Z", "location": "x" * 151},
            ).status_code,
            400,
        )


class LocalConversationApiTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        core.DATABASE = Path(self.directory.name) / "skillswap.sqlite3"
        core.initialize_database()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), core.SkillSwapHandler)
        self.addCleanup(self.server.server_close)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join, 5)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]
        self.cookies = {}
        self.owner = self.register("Owner")
        self.requester = self.register("Requester")

        status, listing = self.request(self.owner, "POST", "/api/listings", {
            "skill": "Guitar lessons",
            "want": "Photography",
            "description": "Learn a few beginner guitar chords.",
            "category": "Creative",
        })
        self.assertEqual(status, 201)
        status, swap = self.request(self.requester, "POST", "/api/requests", {
            "listing_id": listing["id"],
            "offered_skill": "Photography",
            "note": "I can teach you portrait photography.",
        })
        self.assertEqual(status, 201)
        self.request_id = swap["id"]
        status, pending = self.request(
            self.requester,
            "GET",
            f"/api/requests/{self.request_id}/conversation",
        )
        self.assertEqual(status, 200)
        self.assertEqual(
            pending["messages"][0]["body"],
            "I can teach you portrait photography.",
        )
        status, _ = self.request(
            self.owner,
            "POST",
            f"/api/requests/{self.request_id}/messages",
            {"message": "Thanks for reaching out!"},
        )
        self.assertEqual(status, 201)
        status, _ = self.request(
            self.owner,
            "PATCH",
            f"/api/requests/{self.request_id}/respond",
            {"status": "accepted"},
        )
        self.assertEqual(status, 200)

    def register(self, name):
        status, response = self.request(None, "POST", "/api/register", {
            "name": name,
            "email": f"{name.lower()}@local.example",
            "password": "test-password-123",
        })
        self.assertEqual(status, 201, response)
        user_id = response["user"]["id"]
        self.cookies[user_id] = self.response_cookie
        return user_id

    def request(self, user_id, method, path, body=None):
        self.response_cookie = None
        headers = {"Content-Type": "application/json"}
        if user_id in self.cookies:
            headers["Cookie"] = self.cookies[user_id]
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        connection.request(
            method,
            path,
            body=json.dumps(body) if body is not None else None,
            headers=headers,
        )
        response = connection.getresponse()
        payload = response.read()
        set_cookie = response.getheader("Set-Cookie")
        if set_cookie:
            self.response_cookie = set_cookie.split(";", 1)[0]
            if user_id is not None:
                self.cookies[user_id] = self.response_cookie
        connection.close()
        return response.status, json.loads(payload) if payload else None

    def test_local_http_chat_and_schedule_workflow(self):
        status, sent = self.request(
            self.requester,
            "POST",
            f"/api/requests/{self.request_id}/messages",
            {"message": "Hello from the local server."},
        )
        self.assertEqual(status, 201, sent)
        status, conversation = self.request(
            self.owner,
            "GET",
            f"/api/requests/{self.request_id}/conversation",
        )
        self.assertEqual(status, 200)
        self.assertEqual(conversation["messages"][-1]["body"], "Hello from the local server.")

        status, _ = self.request(
            self.requester,
            "POST",
            f"/api/requests/{self.request_id}/schedule",
            {"starts_at": "2099-06-15T16:30:00Z", "location": "Community café"},
        )
        self.assertEqual(status, 200)
        status, _ = self.request(
            self.requester,
            "PATCH",
            f"/api/requests/{self.request_id}/schedule/accept",
            {},
        )
        self.assertEqual(status, 409)
        status, _ = self.request(
            self.owner,
            "PATCH",
            f"/api/requests/{self.request_id}/schedule/accept",
            {},
        )
        self.assertEqual(status, 200)


if __name__ == "__main__":
    unittest.main()
