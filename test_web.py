import copy
import unittest
import urllib.error
from unittest.mock import patch

import app as web

ORIGIN = "https://tracker.example"


class FakeSupabase:
    """Simulate the functions in schema.sql without contacting Supabase."""
    def __init__(self):
        self.sessions = {}
        self.portfolios = {}
        self.conflicts = 0

    def rpc(self, name, access_token=None, **values):
        user = self.sessions.get(values["token"])
        if name == "tracker_sign_in":
            self.sessions[values["token"]] = access_token
        elif name == "tracker_sign_out":
            self.sessions.pop(values["token"], None)
        elif name == "tracker_load":
            empty = {"version": 0, "holdings": [], "history": {}, "chart_cache": {}}
            return copy.deepcopy(self.portfolios.setdefault(user, empty)) if user else None
        elif name == "tracker_save":
            data = self.portfolios[user]
            if self.conflicts:
                self.conflicts -= 1
                data["version"] += 1
            if values["version"] != data["version"]:
                return False
            data.update(copy.deepcopy(values["changes"]), version=data["version"] + 1)
            return True


class WebTests(unittest.TestCase):
    def test_private_portfolios_and_signout(self):
        database = FakeSupabase()
        with patch.object(web, "rpc", database.rpc), patch.object(web, "verify_password", side_effect=lambda email, _: email):
            alice = web.app.test_client()
            bob = web.app.test_client()
            self.assertEqual(alice.get("/api/holdings", base_url=ORIGIN).status_code, 401)
            self.assertEqual(alice.get("/", base_url=ORIGIN).location, "/signin")
            for client, name in ((alice, "alice"), (bob, "bob")):
                response = client.post("/signin", base_url=ORIGIN, headers={"Origin": ORIGIN},
                                       json={"email": name + "@example.com", "password": "test"})
                self.assertEqual(response.status_code, 200)
                self.assertIn("HttpOnly", response.headers["Set-Cookie"])
                self.assertIn("Secure", response.headers["Set-Cookie"])
            record = {"name": "Private investment", "type": "manual", "principal": 100, "value": 150}
            denied = alice.post("/api/holdings", base_url=ORIGIN, headers={"Origin": "https://other.example"},
                                json=record)
            self.assertEqual(denied.status_code, 403)
            created = alice.post("/api/holdings", base_url=ORIGIN, headers={"Origin": ORIGIN}, json=record)
            self.assertEqual(created.status_code, 200)
            self.assertEqual(alice.get("/api/holdings", base_url=ORIGIN).json[0]["name"], record["name"])
            self.assertEqual(bob.get("/api/holdings", base_url=ORIGIN).json, [])
            result = bob.delete("/api/holdings/" + created.json["id"], base_url=ORIGIN,
                                headers={"Origin": ORIGIN}, json={})
            self.assertEqual(result.status_code, 404)
            self.assertEqual(alice.post("/signout", base_url=ORIGIN, headers={"Origin": ORIGIN}).status_code, 200)
            self.assertEqual(alice.get("/api/holdings", base_url=ORIGIN).status_code, 401)

    def signed_in(self, database):
        client = web.app.test_client()
        client.post("/signin", base_url=ORIGIN, headers={"Origin": ORIGIN}, json={"email": "a@example.com", "password": "x"})
        return client

    def test_change_is_repeated_when_another_tab_saved_first(self):
        database = FakeSupabase()
        with patch.object(web, "rpc", database.rpc), patch.object(web, "verify_password", return_value="alice"):
            client = self.signed_in(database)
            record = {"name": "A", "type": "manual", "value": 1}
            database.conflicts = 1
            self.assertEqual(client.post("/api/holdings", base_url=ORIGIN, headers={"Origin": ORIGIN}, json=record).status_code, 200)
            self.assertEqual(len(database.portfolios["alice"]["holdings"]), 1)
            database.conflicts = 9
            self.assertEqual(client.post("/api/holdings", base_url=ORIGIN, headers={"Origin": ORIGIN}, json=record).status_code, 409)
            self.assertEqual(len(database.portfolios["alice"]["holdings"]), 1)

    def test_storage_outage_is_reported(self):
        client = web.app.test_client()
        client.set_cookie(web.COOKIE, "t" * 43, domain="tracker.example", secure=True)
        with patch.object(web.urllib.request, "urlopen", side_effect=urllib.error.URLError("down")):
            response = client.get("/api/holdings", base_url=ORIGIN)
        self.assertEqual(response.status_code, 503)
        self.assertIn("temporarily unavailable", response.json["error"])


if __name__ == "__main__":
    unittest.main()
