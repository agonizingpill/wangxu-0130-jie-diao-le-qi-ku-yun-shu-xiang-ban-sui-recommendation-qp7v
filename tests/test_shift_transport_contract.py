"""Dispatch + HTTP contract for the shift allowance commands."""
import json
import os
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from runtime import dispatch
from runtime.web import Handler


class ShiftDispatchTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.path = str(Path(self.directory.name) / "dispatch.sqlite3")

    def tearDown(self):
        self.directory.cleanup()

    def invoke(self, command, body, role="operator", key=None):
        return dispatch.invoke(command, body, role, self.path, key)

    def build_canonical(self, ref="ban-dispatch"):
        for person, score in (("岑号", 9), ("林栖", 8), ("沈声", 7),
                               ("苏弦", 10), ("陆管", 6), ("江鼓", 5)):
            self.invoke("register-trial", {"shift": ref, "person": person, "score": score})
        pairs = [("周卸", "卫阶"), ("吴扛", "蒋梯"), ("郑沉", "沈楼"),
                 ("冯坠", "韩脊"), ("陈竭", "杨背"), ("褚重", "朱负")]
        for index, (mover, carrier) in enumerate(pairs, 1):
            self.invoke("sign-handover", {
                "shift": ref, "slip": f"{ref}-slip-{index}",
                "mover": mover, "carrier": carrier,
            })
        self.invoke("签交接单", {"shift": ref, "slip": f"{ref}-blank-1", "blank": True})
        self.invoke("登记交接", {"shift": ref, "slip": f"{ref}-blank-2", "blank": True})
        return pairs

    def test_alias_commands_drive_the_full_story_and_idempotency(self):
        pairs = self.build_canonical()
        settled = self.invoke("settle-shift", {"shift": "ban-dispatch"}, key="settle-key-1")
        self.assertEqual(settled["allowance"], 120)
        self.assertEqual(len(settled["payouts"]), 12)
        self.assertEqual(settled["amounts"][pairs[0][0]], 10)
        self.assertEqual(settled["amounts"][pairs[0][1]], 10)

        # Same idempotency key + identical body replays the stored outcome.
        replay = self.invoke("settle-shift", {"shift": "ban-dispatch"}, key="settle-key-1")
        self.assertEqual(replay, settled)

        # Same key with a different body is rejected.
        from runtime.errors import BusinessError
        with self.assertRaises(BusinessError) as failure:
            self.invoke("settle-shift", {"shift": "ban-dispatch", "ratio": "2:1"},
                        key="settle-key-1")
        self.assertEqual(failure.exception.status, 409)
        self.assertEqual(failure.exception.code, "business_rule")

        # Retry with the original shift number but no key: domain idempotency.
        retry = self.invoke("settle", {"shift": "ban-dispatch"})
        self.assertTrue(retry["replayed"])
        self.assertEqual(len(retry["payouts"]), 12)

        # Read aliases all reach the frozen report.
        for command in ("inspect-shift", "shift-allowance", "inspect-shift-allowance",
                        "query-shift", "get-shift", "班津贴", "查班津贴"):
            report = self.invoke(command, {"shift": "ban-dispatch"}, role="viewer")
            self.assertEqual(report["allowance"], 120, command)
            self.assertEqual(report["total_paid"], 120, command)

        latest = self.invoke("末班津贴", {}, role="viewer")
        self.assertEqual(latest["shift"], "ban-dispatch")
        self.assertEqual(latest["allowance"], 120)

        listing = self.invoke("list-shift", {"limit": 10}, role="viewer")
        self.assertEqual([entry["shift"] for entry in listing["entries"]], ["ban-dispatch"])

        timeline = self.invoke("history-shift", {"shift": "ban-dispatch"}, role="operator")
        self.assertIn("settlement", [entry["kind"] for entry in timeline["entries"]])

    def test_role_and_unknown_command_enforcement(self):
        from runtime.errors import BusinessError
        with self.assertRaises(BusinessError) as failure:
            self.invoke("settle-shift", {"shift": "ban-role"}, role="viewer")
        self.assertEqual(failure.exception.status, 403)
        self.assertEqual(failure.exception.code, "forbidden")

        # Viewer may read through the read command but the bare write alias is TEAM only.
        with self.assertRaises(BusinessError) as failure:
            self.invoke("shift", {"shift": "ban-role"}, role="viewer")
        self.assertEqual(failure.exception.status, 403)

        with self.assertRaises(BusinessError) as failure:
            self.invoke("no-such-command", {})
        self.assertEqual(failure.exception.status, 404)

    def test_bare_shift_router_dispatches_by_body_shape(self):
        # Trial-shaped body through the bare aggregate command.
        trial = self.invoke("shift", {"shift": "ban-router", "person": "路由甲", "score": 8})
        self.assertTrue(trial["solo"])
        # Handover-shaped body.
        handover = self.invoke("shift", {
            "shift": "ban-router", "slip": "router-1", "mover": "路由甲", "carrier": "路由乙",
        })
        self.assertEqual(handover["status"], "handover_signed")
        # Settle action hint.
        settled = self.invoke("shift", {"shift": "ban-router", "action": "settle"})
        self.assertEqual(settled["allowance"], 120)
        self.assertEqual(settled["amounts"]["路由甲"], 60)
        self.assertEqual(settled["amounts"]["路由乙"], 60)
        # Plain read through the same bare command (operator role).
        viewed = self.invoke("shift", {"shift": "ban-router"})
        self.assertEqual(viewed["status"], "settled")


class ShiftHttpTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.db = str(Path(self.directory.name) / "http.sqlite3")
        self._old_db = os.environ.get("SERVICE_DATABASE")
        os.environ["SERVICE_DATABASE"] = self.db
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]
        self.client = HTTPConnection("127.0.0.1", self.port, timeout=10)

    def tearDown(self):
        self.client.close()
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)
        self.directory.cleanup()
        if self._old_db is None:
            os.environ.pop("SERVICE_DATABASE", None)
        else:
            os.environ["SERVICE_DATABASE"] = self._old_db

    def request(self, method, path, body=None, token=None, key=None):
        headers = {}
        payload = None
        if body is not None:
            payload = json.dumps(body, ensure_ascii=False).encode("utf-8")
            headers["Content-Type"] = "application/json; charset=utf-8"
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if key:
            headers["Idempotency-Key"] = key
        self.client.request(method, path, body=payload, headers=headers)
        response = self.client.getresponse()
        raw = response.read()
        try:
            return response.status, json.loads(raw.decode("utf-8"))
        except json.JSONDecodeError:
            return response.status, raw.decode("utf-8")

    def test_http_session_commands_and_late_record_flow(self):
        status, session = self.request("POST", "/session",
                                      {"role": "operator", "password": "operator-demo"})
        self.assertEqual(status, 200, session)
        token = session["token"]

        status, commands = self.request("GET", "/commands", token=token)
        self.assertEqual(status, 200)
        self.assertIn("settle-shift", commands["commands"])
        self.assertIn("inspect-shift", commands["commands"])

        for person, score in (("岑号", 9), ("林栖", 8), ("沈声", 7),
                              ("苏弦", 10), ("陆管", 6), ("江鼓", 5)):
            status, _ = self.request("POST", "/commands/register-trial",
                                     {"shift": "ban-http", "person": person, "score": score}, token)
            self.assertEqual(status, 200)
        for index, (mover, carrier) in enumerate(
                [("周卸", "卫阶"), ("吴扛", "蒋梯"), ("郑沉", "沈楼"),
                 ("冯坠", "韩脊"), ("陈竭", "杨背"), ("褚重", "朱负")], 1):
            status, _ = self.request("POST", "/commands/sign-handover", {
                "shift": "ban-http", "slip": f"http-slip-{index}",
                "mover": mover, "carrier": carrier,
            }, token)
            self.assertEqual(status, 200)

        status, settled = self.request("POST", "/commands/settle-shift",
                                      {"shift": "ban-http"}, token, key="http-settle-1")
        self.assertEqual(status, 200)
        self.assertEqual(settled["allowance"], 120)
        self.assertEqual(len(settled["payouts"]), 12)

        # Late solo record after settlement.
        status, late = self.request("POST", "/commands/register-trial", {
            "shift": "ban-http", "person": "秦迟", "score": 8,
        }, token)
        self.assertEqual(status, 200)
        self.assertTrue(late["solo"])

        status, report = self.request("POST", "/commands/inspect-shift",
                                     {"shift": "ban-http"}, token)
        self.assertEqual(status, 200)
        self.assertEqual(report["counts"]["trial_count"], 13)
        self.assertEqual(report["counts"]["handover_trier_count"], 6)
        self.assertEqual(report["allowance"], 120)
        self.assertEqual(sum(report["amounts"].values()), 120)

        # Retry settlement over HTTP without a key: no duplicate payment.
        status, retry = self.request("POST", "/commands/settle-shift",
                                     {"shift": "ban-http"}, token)
        self.assertEqual(status, 200)
        self.assertTrue(retry["replayed"])
        self.assertEqual(len(retry["payouts"]), 12)

        # Viewer cannot settle over HTTP.
        status, viewer_session = self.request("POST", "/session",
                                              {"role": "viewer", "password": "viewer-demo"})
        self.assertEqual(status, 200)
        status, denied = self.request("POST", "/commands/settle-shift",
                                      {"shift": "ban-http"}, viewer_session["token"])
        self.assertEqual(status, 403)
        self.assertEqual(denied["error"], "forbidden")

        status, health = self.request("GET", "/health")
        self.assertEqual(status, 200)
        self.assertEqual(health["status"], "ok")


if __name__ == "__main__":
    unittest.main()
