from functools import partial
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
import json
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Thread
import unittest

from server import Authentication, DEMO_USERS, Handler, ROOT
from workspace import Workspace


class QuietHandler(Handler):
    def log_message(self, *args):
        pass


class HttpTest(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        fixture = json.loads((ROOT / "fixtures" / "acceptance.json").read_text())
        workspace = Workspace(directory.name + "/workspace.db", fixture)
        handler = partial(QuietHandler, workspace=workspace, auth=Authentication(DEMO_USERS),
                          optimizer_slots=BoundedSemaphore(1))
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.server_thread = Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.01})
        self.server_thread.start()
        self.addCleanup(self.stop)
        self.origin = f"http://127.0.0.1:{self.server.server_port}"

    def stop(self):
        self.server.shutdown()
        self.server.server_close()
        self.server_thread.join()

    def request(self, path, data=None, cookie=None, **headers):
        if data is not None:
            headers.setdefault("Origin", self.origin)
            headers.setdefault("Content-Type", "application/json")
        if cookie:
            headers["Cookie"] = cookie
        with_request = HTTPConnection("127.0.0.1", self.server.server_port, timeout=3)
        try:
            with_request.request("GET" if data is None else "POST", path,
                                 None if data is None else json.dumps(data), headers)
            response = with_request.getresponse()
            content = response.read()
            return response.status, json.loads(content), response.getheader("Set-Cookie")
        finally:
            with_request.close()

    def login(self, role):
        status, _, cookie = self.request("/api/login", {"user": role, "password": DEMO_USERS[role][0]})
        self.assertEqual(status, 200)
        self.assertIn("HttpOnly", cookie)
        self.assertIn("SameSite=Strict", cookie)
        return cookie.split(";")[0]

    def test_roles_login_origin_and_logout(self):
        self.assertEqual(self.request("/api/workspace")[0], 401)
        unauthorized = self.request("/api/login", {"user": "planner", "password": "bad"})
        self.assertEqual(unauthorized[0], 401)
        planner = self.login("planner")
        status, payload, _ = self.request("/api/plans", {"revision": 1, "locks": []}, planner)
        self.assertEqual(status, 201)
        path = f"/api/plans/{payload['id']}/approve"
        self.assertEqual(self.request(path, {}, planner)[0], 403)
        manager = self.login("manager")
        self.assertEqual(self.request(path, {}, manager, Origin="http://foreign.example")[0], 403)
        self.assertEqual(self.request(path, {}, manager)[1], {"approved": True, "newApproval": True})
        self.assertEqual(self.request(path, {}, manager)[1], {"approved": True, "newApproval": False})
        self.assertEqual(self.request("/api/logout", {}, manager)[0], 200)
        self.assertEqual(self.request("/api/workspace", cookie=manager)[0], 401)
