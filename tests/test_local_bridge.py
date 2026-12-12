"""Exercise the real HTTP boundary without opening non-loopback sockets."""

import base64
from contextlib import contextmanager
import hashlib
from http.client import HTTPConnection
import json
from pathlib import Path
import subprocess
import sys
import tempfile
from threading import Thread
import unittest
from unittest.mock import patch

from pcb_doctor import EvidenceError
from pcb_doctor.local_bridge import LocalBridgeServer, MAX_BODY_BYTES, VERSION
from pcb_doctor.preorder import run_preorder


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "examples" / "demo-board"
PROJECT = next((DEMO / "project").glob("*.eprj3"))
AUDIT = "/v1/audit"
ORDER = "/v1/pre-order"
HEALTH = "/v1/health"


def snapshot(name="basis"):
    return json.loads((DEMO / (name + ".json")).read_text(encoding="utf-8"))


@contextmanager
def listening(**kwargs):
    with LocalBridgeServer(port=0, **kwargs) as server:
        thread = Thread(target=server.serve_forever, args=(0.02,))
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join(5)


def request(server, path, body=None, *, method="POST", **headers):
    conn = HTTPConnection(*server.server_address[:2], timeout=5)
    try:
        if isinstance(body, dict):
            body = json.dumps(body).encode()
        if method == "POST":
            headers.setdefault("Content-Type", "application/json")
        conn.request(method, path, body, headers)
        reply = conn.getresponse()
        raw = reply.read()
        return reply.status, reply.headers, json.loads(raw) if raw else None
    finally:
        conn.close()


class LocalBridgeTests(unittest.TestCase):
    def test_bind_and_cli(self):
        for host in ("0.0.0.0", "localhost", "::", "127.0.0.2", "example.org"):
            with self.subTest(host=host), self.assertRaises(EvidenceError):
                LocalBridgeServer(host=host, port=0)
        with self.assertRaises(EvidenceError):
            LocalBridgeServer(port=0, token="")
        for args in ([], ["--allow-no-token"], ["--token", "provided"]):
            with self.subTest(args=args), subprocess.Popen(
                [sys.executable, "-B", "-m", "pcb_doctor", "serve", "--port", "0", *args],
                cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            ) as process:
                try:
                    startup = json.loads(process.stdout.readline())
                    self.assertEqual(startup["status"], "listening")
                    self.assertEqual(startup["version"], VERSION)
                    self.assertRegex(startup["url"], r"^http://127\.0\.0\.1:[1-9]\d*$")
                    self.assertEqual(startup["tokenRequired"], "--allow-no-token" not in args)
                    if not args:
                        self.assertGreaterEqual(len(startup["token"]), 32)
                    elif "--token" in args:
                        self.assertEqual(startup["token"], "provided")
                    else:
                        self.assertNotIn("token", startup)
                finally:
                    process.terminate()
                    out, err = process.communicate(timeout=5)
                self.assertEqual((out, err), ("", ""))

    def test_ipv6(self):
        try:
            server = LocalBridgeServer(host="::1", port=0)
        except OSError as exc:
            self.skipTest(str(exc))
        with server:
            self.assertEqual(server.url, f"http://[::1]:{server.server_port}")
            self.assertEqual(server.server_address[0], "::1")

    def test_auth_and_cors(self):
        with listening() as server:
            status, _, info = request(server, HEALTH, method="GET")
            self.assertEqual(status, 200)
            self.assertEqual(info["schema"], "pcb-doctor/bridge-health/v1")
            self.assertTrue(info["ok"])
            self.assertEqual(info["ruleCount"], 9)
            self.assertEqual(len(set(info["rules"])), 9)
            self.assertNotIn(server.token, json.dumps(info))
            for origin in (f"http://127.0.0.1:{server.server_port}", f"http://localhost:{server.server_port}",
                           "app://eda", "lceda://editor"):
                status, headers, _ = request(server, AUDIT, method="OPTIONS", Origin=origin)
                self.assertEqual(status, 204)
                self.assertEqual(headers["Access-Control-Allow-Origin"], origin)
                self.assertIn("X-PCB-Doctor-Token", headers["Access-Control-Allow-Headers"])
            for origin in ("null", "http://localhost:123", "https://example.org",
                           "http://localhost.evil", "http://127.0.0.1:8@evil", "app://x/evil"):
                for method in ("GET", "POST", "OPTIONS"):
                    status, headers, _ = request(server, HEALTH, method=method, Origin=origin)
                    self.assertEqual(status, 403)
                    self.assertNotIn("Access-Control-Allow-Origin", headers)
            status, _, _ = request(server, HEALTH, method="GET", Host="attacker.example:18765")
            self.assertEqual(status, 403)
            for path in (AUDIT, ORDER):
                for auth in ({}, {"Authorization": "Bearer wrong"}, {"X-PCB-Doctor-Token": "wrong"}):
                    self.assertEqual(request(server, path, {}, **auth)[0], 401)
                for auth in ({"Authorization": "Bearer " + server.token}, {"X-PCB-Doctor-Token": server.token}):
                    self.assertEqual(request(server, path, {"evidence": {}}, **auth)[0], 200)

    def test_bad_input_rejected_before_kernel(self):
        with listening(allow_no_token=True) as server:
            self.assertEqual(request(server, "/v1/fix", {})[0], 404)
            self.assertEqual(request(server, ORDER, method="GET")[0], 405)
            for bad in (b'{"evidence":{"a":1,"a":2}}', b'{"evidence":{},"evidence":{}}',
                        b'{"evidence":{"a":NaN}}', b'{"evidence":{"a":1e309}}', b'{', b'[]', b'\xff', {}):
                self.assertEqual(request(server, AUDIT, bad)[0], 400)
            for headers, expected in (({"Content-Type": "text/plain"}, 400),
                                      ({"Content-Type": "application/jsonp"}, 400),
                                      ({"Transfer-Encoding": "chunked"}, 400),
                                      ({"Content-Length": "-1"}, 400),
                                      ({"Content-Length": str(MAX_BODY_BYTES + 1)}, 413)):
                self.assertEqual(request(server, AUDIT, {"evidence": {}}, **headers)[0], expected)
            with patch("pcb_doctor.local_bridge.run_preorder") as kernel:
                for fields in ({"projectPath": str(PROJECT)}, {"intent": str(PROJECT)},
                               {"orderBom": {"path": str(PROJECT)}}, {"compareVariants": [str(PROJECT)]},
                               {"htmlOutput": str(PROJECT)}, {"cplText": {"base64": "!!!"}},
                               {"requireFull": "false"}):
                    self.assertEqual(request(server, ORDER, dict(fields, evidence={}))[0], 400)
                kernel.assert_not_called()

    def test_audit_verdicts_are_successful_http_responses(self):
        with listening(allow_no_token=True) as server:
            for evidence, expected, code in ((snapshot(), "pass", 0), (snapshot("r2-dnp"), "fail", 1), ({}, "unknown", 2)):
                status, _, report = request(server, AUDIT, {"evidence": evidence, "includeHtml": code == 1})
                self.assertEqual(status, 200)
                self.assertEqual(report["schema"], "pcb-doctor/report/v2")
                self.assertEqual((report["status"], report["exitCode"]), (expected, code))
                self.assertFalse(report["orderVerified"])
                if code == 1:
                    self.assertTrue(report["rootCauses"])
                    self.assertIn("R2", report["blockingDesignators"])
                    self.assertIn("<!DOCTYPE html>", report["htmlReport"])
                else:
                    self.assertNotIn("htmlReport", report)

    def test_preorder_in_memory_evidence_and_cleanup(self):
        cpl = (DEMO / "cpl-basis-utf16.csv").read_bytes()
        data = {
            "evidence": snapshot(), "compareVariants": [snapshot("r2-dnp")],
            "intent": snapshot("reversible-usbc.intent"), "orderBom": snapshot()["basisBom"],
            "cplText": {"base64": base64.b64encode(cpl).decode()}, "referenceCpl": cpl.decode("utf-16"),
            "requireFull": True, "includeHtml": True,
        }
        with listening(allow_no_token=True) as server, patch(
            "pcb_doctor.local_bridge.run_preorder", wraps=run_preorder,
        ) as kernel:
            status, _, report = request(server, ORDER, data)
            self.assertEqual(status, 200, report.get("message"))
            kernel.assert_called_once()
            self.assertEqual((report["status"], report["exitCode"]), ("unknown", 2))
            self.assertEqual(report["orderTrace"]["classification"], "target")
            self.assertEqual(report["missingStages"], ["pcb-sync", "gerber"])
            self.assertEqual(report["orderFiles"]["cpl"]["sha256"], hashlib.sha256(cpl).hexdigest())
            self.assertEqual(report["stages"]["placement-centers"]["status"], "pass")
            self.assertIn("<!DOCTYPE html>", report["htmlReport"])
            for receipt in report["orderFiles"].values():
                self.assertFalse(Path(receipt["path"]).parent.exists())
            kernel.side_effect = EvidenceError("invalid")
            self.assertEqual(request(server, ORDER, data)[0], 400)
            self.assertFalse(kernel.call_args.kwargs["bom_path"].parent.exists())

    def test_project_root_opt_in_and_containment(self):
        with self.assertRaises(EvidenceError):
            listening(allow_no_token=True, project_root=DEMO).__enter__()
        with listening(token="root-secret", project_root=DEMO) as server:
            headers = {"Authorization": "Bearer " + server.token}
            data = {"evidence": snapshot(), "projectPath": str(PROJECT.relative_to(DEMO))}
            status, _, report = request(server, ORDER, data, **headers)
            self.assertEqual(status, 200)
            self.assertIn("pcb-sync", report["stages"])
            other = next((DEMO.parent / "pcb-sync" / "project").glob("*.eprj3"))
            self.assertEqual(request(server, ORDER, dict(data, projectPath=str(other)), **headers)[0], 400)
        with tempfile.TemporaryDirectory() as folder, listening(token="root-secret", project_root=folder) as server:
            headers = {"Authorization": "Bearer " + server.token}
            index = Path(folder) / "unsafe.eprj3"
            index.write_text("{}")
            (index.parent / "pcb").symlink_to(PROJECT.parent / "pcb", target_is_directory=True)
            status, _, err = request(server, ORDER, dict(data, projectPath=index.name), **headers)
            self.assertEqual(status, 400)
            self.assertNotIn(folder, err["message"])
            sym_idx = Path(folder) / "alias.eprj3"
            sym_idx.symlink_to(PROJECT)
            self.assertEqual(request(server, ORDER, dict(data, projectPath=sym_idx.name), **headers)[0], 400)

    def test_cors_opt_in_and_concurrency_cap(self):
        import socket
        import threading

        with listening(allow_no_token=True, cors_origins=("http://127.0.0.1:4321",), max_concurrency=1) as server:
            status, headers, _ = request(server, HEALTH, method="GET", Origin="http://127.0.0.1:4321")
            self.assertEqual(status, 200)
            self.assertEqual(headers["Access-Control-Allow-Origin"], "http://127.0.0.1:4321")
            blocked = threading.Event()
            release = threading.Event()
            from pcb_doctor import local_bridge as bridge_mod
            real_report = bridge_mod._report

            def slow_report(path, data, root):
                blocked.set()
                release.wait(2)
                return real_report(path, data, root)

            with patch.object(bridge_mod, "_report", slow_report):
                results = []
                first = threading.Thread(target=lambda: results.append(request(server, AUDIT, {"evidence": {}})[0]))
                first.start()
                self.assertTrue(blocked.wait(2))
                with socket.create_connection(("127.0.0.1", server.server_port), timeout=2) as sock:
                    sock.sendall(f"GET /v1/health HTTP/1.1\r\nHost: 127.0.0.1:{server.server_port}\r\n\r\n".encode())
                    raw = sock.recv(256)
                release.set()
                first.join(2)
                self.assertIn(b"503 Service Unavailable", raw)
                self.assertEqual(results, [200])
