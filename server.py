"""Loopback HTTP service for the synthetic staffing workspace."""
import argparse
from collections import deque
from functools import partial
from hmac import compare_digest
from http.cookies import SimpleCookie, CookieError
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import re
from secrets import token_urlsafe
from threading import BoundedSemaphore, Lock
from time import monotonic

from optimizer import PlanningConflict
from planning import integer, key, keys
from workspace import Workspace, encode

ROOT = Path(__file__).resolve().parent
MAX_BODY = 2 * 1024 * 1024
DEMO_USERS = {"planner": ("planner-demo-09", "planner"), "manager": ("manager-demo-09", "manager")}
ASSETS = {"/": ("index.html", "text/html"), "/app.css": ("app.css", "text/css"), "/app.js": ("app.js", "text/javascript")}


class Authentication:
    def __init__(self, users):
        self.users = users
        self.sessions = {}
        self.attempts = deque()
        self.lock = Lock()

    def login(self, user, password):
        with self.lock:
            current = monotonic()
            while self.attempts and self.attempts[0] <= current - 60:
                self.attempts.popleft()
            if len(self.attempts) >= 25:
                raise PermissionError("Too many login attempts. Try again in one minute.")
            self.attempts.append(current)
            expected, role = self.users.get(user, ("unknown", None))
            matches = compare_digest(expected.encode(), password.encode())
            if not (matches and role):
                return None
            self.sessions = {token: value for token, value in self.sessions.items() if value[2] > current}
            if len(self.sessions) >= 100:
                self.sessions.pop(next(iter(self.sessions)))
            token = token_urlsafe(32)
            self.sessions[token] = (user, role, current + 28800)
            return token, role

    def find(self, token):
        with self.lock:
            record = self.sessions.get(token)
            if record and record[2] > monotonic():
                return record[:2]
            self.sessions.pop(token, None)
            return None

    def logout(self, token):
        with self.lock:
            self.sessions.pop(token, None)


class Handler(BaseHTTPRequestHandler):
    def __init__(self, *args, workspace, auth, optimizer_slots, **kwargs):
        self.workspace = workspace
        self.auth = auth
        self.optimizer_slots = optimizer_slots
        super().__init__(*args, **kwargs)

    def setup(self):
        super().setup()
        self.connection.settimeout(15)

    def reply(self, status, value, mime="application/json", cookie=None):
        data = value if isinstance(value, bytes) else encode(value).encode()
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
        if cookie is not None:
            age = 28800 if cookie else 0
            self.send_header("Set-Cookie", f"staff_session={cookie}; Path=/; HttpOnly; SameSite=Strict; Max-Age={age}")
        self.end_headers()
        self.wfile.write(data)

    def error(self, status, message):
        self.reply(status, {"error": message})

    def allowed_host(self):
        port = self.server.server_port
        return self.headers.get_all("Host") in ([f"127.0.0.1:{port}"], [f"localhost:{port}"])

    def token(self):
        try:
            cookie = SimpleCookie(self.headers.get("Cookie", ""))
        except CookieError:
            return ""
        return cookie["staff_session"].value if "staff_session" in cookie else ""

    def do_GET(self):
        if not self.allowed_host():
            return self.error(403, "Open the application on localhost.")
        if self.path in ASSETS:
            file, mime = ASSETS[self.path]
            return self.reply(200, (ROOT / "static" / file).read_bytes(), mime)
        if self.path == "/health":
            return self.reply(200, {"status": "up"})
        actor = self.auth.find(self.token())
        if actor is None:
            return self.error(401, "Sign in to open the staffing workspace.")
        if self.path == "/api/workspace":
            return self.reply(200, {**self.workspace.snapshot(), "user": actor[0], "role": actor[1]})
        if match := re.fullmatch(r"/api/plans/([0-9]{1,12})", self.path):
            plan = self.workspace.get_plan(int(match[1]))
            if plan:
                return self.reply(200, plan)
        return self.error(404, "Record not found.")

    def body(self):
        lengths = self.headers.get_all("Content-Length", [])
        if (self.headers.get("Transfer-Encoding") or len(lengths) != 1 or
                not re.fullmatch(r"[0-9]{1,12}", lengths[0])):
            raise ValueError("Specify a valid body length.")
        length = int(lengths[0])
        if not 1 <= length <= MAX_BODY:
            raise OverflowError("Use a JSON body up to 2 MiB.")
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def do_POST(self):
        host = self.headers.get("Host")
        if not self.allowed_host() or self.headers.get_all("Origin") != [f"http://{host}"]:
            return self.error(403, "Use a same-origin request from the staffing workspace.")
        if self.headers.get_content_type() != "application/json":
            return self.error(415, "Use application/json.")
        try:
            if self.path == "/api/login":
                body = self.body()
                keys(body, "user password")
                if any(not isinstance(field, str) or len(field) > 128 for field in body.values()):
                    raise ValueError("Invalid sign-in data.")
                result = self.auth.login(body["user"], body["password"])
                if result is None:
                    return self.error(401, "Unknown username or password.")
                self.auth.logout(self.token())
                token, role = result
                return self.reply(200, {"role": role}, cookie=token)
            actor = self.auth.find(self.token())
            if actor is None:
                return self.error(401, "Sign in to make changes.")
            user, role = actor
            body = self.body()
            if self.path == "/api/logout":
                keys(body, "")
                self.auth.logout(self.token())
                return self.reply(200, {"signedOut": True}, cookie="")
            if self.path == "/api/scenario":
                keys(body, "revision scenario")
                revision = self.workspace.revise(integer(body["revision"], 1, 10**12), body["scenario"], user)
                return self.reply(200, {"revision": revision})
            if self.path == "/api/plans":
                keys(body, "revision locks")
                if not isinstance(body["locks"], list) or len(body["locks"]) > 180:
                    raise ValueError("Specify up to 180 locked slot IDs.")
                locks = [key(item) for item in body["locks"]]
                if not self.optimizer_slots.acquire(blocking=False):
                    return self.error(503, "Another solve is in progress. Try again shortly.")
                try:
                    plan_id = self.workspace.propose(integer(body["revision"], 1, 10**12), locks, user)
                finally:
                    self.optimizer_slots.release()
                return self.reply(201, {"id": plan_id})
            if match := re.fullmatch(r"/api/plans/([0-9]{1,12})/approve", self.path):
                if role != "manager":
                    return self.error(403, "A manager must approve the plan.")
                keys(body, "")
                accepted = self.workspace.approve(int(match[1]), user)
                return self.reply(200, {"approved": True, "newApproval": accepted})
            return self.error(404, "Route not found.")
        except PlanningConflict as error:
            return self.error(409, str(error))
        except PermissionError as error:
            return self.error(429, str(error))
        except OverflowError as error:
            return self.error(413, str(error))
        except (UnicodeError, json.JSONDecodeError, RecursionError):
            return self.error(400, "Provide well-formed UTF-8 JSON.")
        except ValueError as error:
            return self.error(400, str(error))
        except TimeoutError:
            return self.error(408, "The request body timed out.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=ROOT / "var" / "workspace.sqlite3")
    parser.add_argument("--port", type=int, default=8309)
    parser.add_argument("--demo", action="store_true", help="Enable documented credentials for local synthetic data.")
    args = parser.parse_args()
    if args.demo:
        users = DEMO_USERS
    else:
        users = {}
        for role in ("planner", "manager"):
            password = os.environ.get(f"STAFF_{role.upper()}_PASSWORD", "")
            if not 16 <= len(password) <= 128:
                parser.error(f"Set STAFF_{role.upper()}_PASSWORD to 16–128 characters or run --demo.")
            users[role] = (password, role)
        if users["planner"][0] == users["manager"][0]:
            parser.error("Choose distinct planner and manager passwords.")
    os.umask(0o077)
    args.db.parent.mkdir(parents=True, exist_ok=True)
    workspace = Workspace(args.db, json.loads((ROOT / "fixtures" / "acceptance.json").read_text()))
    handler = partial(Handler, workspace=workspace, auth=Authentication(users), optimizer_slots=BoundedSemaphore(1))
    with ThreadingHTTPServer(("127.0.0.1", args.port), handler) as server:
        print(f"Staffing workspace at http://127.0.0.1:{server.server_port}", flush=True)
        server.serve_forever()


if __name__ == "__main__":
    main()
