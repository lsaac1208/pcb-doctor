import importlib
import importlib.abc
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from types import ModuleType
import unittest

from pcb_doctor.diff import compare
from pcb_doctor.mcp_server import (
    TOOL_DEFINITIONS,
    handle_message,
    serve,
)
from pcb_doctor.repair import project_digest
from pcb_doctor.rules import REPORT_SCHEMA, audit


ROOT = Path(__file__).resolve().parents[1]
USB = ROOT / "examples" / "usb-c-cc"
POWER = ROOT / "examples" / "power-mcu"
SOURCE = USB / "project" / "PCB Doctor USB-C CC Assembly Fixture.eprj3"
TOOL_NAMES = (
    "pcb_doctor_audit",
    "pcb_doctor_plan",
    "pcb_doctor_diff",
    "pcb_doctor_fix_preview",
    "pcb_doctor_report",
    "pcb_doctor_pcb_sync",
    "pcb_doctor_pack_check",
    "pcb_doctor_pre_order",
    "pcb_doctor_pack_fix_preview",
    "pcb_doctor_firmware_check",
    "pcb_doctor_firmware_easyeda",
)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def request(method, params=None, message_id=1):
    message = {"jsonrpc": "2.0", "method": method}
    if message_id is not None:
        message["id"] = message_id
    if params is not None:
        message["params"] = params
    return message


def call_tool(name, arguments, message_id=1):
    return handle_message(request("tools/call", {"name": name, "arguments": arguments}, message_id))


def structured(response):
    result = response["result"]
    parsed = json.loads(result["content"][0]["text"])
    if parsed != result["structuredContent"]:
        raise AssertionError("content text and structuredContent diverged")
    return result["structuredContent"], result["isError"]


class _BlockModule(importlib.abc.MetaPathFinder):
    def __init__(self, fullname):
        self.fullname = fullname

    def find_spec(self, fullname, path, target=None):
        if fullname == self.fullname:
            raise ModuleNotFoundError(fullname, name=fullname)
        return None


class _HideModule:
    def __init__(self, fullname):
        self.fullname = fullname
        self.finder = _BlockModule(fullname)

    def __enter__(self):
        self.previous = sys.modules.pop(self.fullname, None)
        sys.meta_path.insert(0, self.finder)
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            sys.meta_path.remove(self.finder)
        except ValueError:
            pass
        sys.modules.pop(self.fullname, None)
        if self.previous is not None:
            sys.modules[self.fullname] = self.previous
        return False


class ProtocolTests(unittest.TestCase):
    def test_initialize_ping_and_initialized_notification(self):
        response = handle_message(request("initialize", {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        }))
        self.assertEqual(response["jsonrpc"], "2.0")
        self.assertEqual(response["id"], 1)
        self.assertEqual(response["result"], {
            "protocolVersion": "2025-03-26",
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "pcb-doctor", "version": "0.7.0"},
        })
        fallback = handle_message(request("initialize", {"protocolVersion": "2099-01-01"}, 2))
        self.assertEqual(fallback["result"]["protocolVersion"], "2024-11-05")
        self.assertIsNone(handle_message({
            "jsonrpc": "2.0",
            "method": "notifications/initialized",
            "params": {},
        }))
        self.assertEqual(handle_message({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "notifications/initialized",
        })["error"]["code"], -32600)
        ping = handle_message(request("ping", message_id="p"))
        self.assertEqual(ping["result"], {})
        self.assertNotIn("error", ping)

    def test_tools_list_publishes_strict_schemas(self):
        self.assertEqual([tool["name"] for tool in TOOL_DEFINITIONS], list(TOOL_NAMES))
        response = handle_message(request("tools/list"))
        tools = response["result"]["tools"]
        self.assertEqual([tool["name"] for tool in tools], list(TOOL_NAMES))
        for tool in tools:
            self.assertTrue(tool["description"].strip())
            schema = tool["inputSchema"]
            self.assertEqual(schema["type"], "object")
            self.assertIs(schema["additionalProperties"], False)
            self.assertIsInstance(schema["properties"], dict)
            self.assertIsInstance(schema["required"], list)
            for key in schema["required"]:
                self.assertEqual(schema["properties"][key]["type"], "string")
                self.assertGreaterEqual(schema["properties"][key]["minLength"], 1)
            json.dumps(schema)

    def test_unknown_method_and_invalid_tool_arguments(self):
        missing = handle_message(request("shutdown", message_id=7))
        self.assertEqual(missing["error"]["code"], -32601)
        self.assertNotIn("result", missing)
        unknown = call_tool("pcb_doctor_write", {})
        self.assertEqual(unknown["error"]["code"], -32602)
        self.assertIn("未知工具", unknown["error"]["data"])
        invalid = call_tool("pcb_doctor_audit", {"connector": "J1"})
        self.assertEqual(invalid["error"]["code"], -32602)
        self.assertIn("evidence_path", invalid["error"]["data"])
        extra = call_tool("pcb_doctor_fix_preview", {
            "project_path": "board.eprj3",
            "plan_path": "plan.json",
            "out_dir": "out",
            "approve": True,
        })
        self.assertEqual(extra["error"]["code"], -32602)
        self.assertEqual(handle_message({"method": "ping"})["error"]["code"], -32600)
        bad = handle_message({"id": 3, "method": "ping"})
        self.assertEqual(bad["error"]["code"], -32600)

    def test_server_module_has_no_third_party_imports(self):
        source = (ROOT / "pcb_doctor" / "mcp_server.py").read_text(encoding="utf-8")
        for line in source.splitlines():
            stripped = line.strip()
            self.assertFalse(stripped.startswith("import mcp"))
            self.assertFalse(stripped.startswith("from mcp"))
            self.assertFalse(stripped.startswith("import pydantic"))
            self.assertFalse(stripped.startswith("from pydantic"))


class ToolTests(unittest.TestCase):
    def test_audit_plan_and_diff_on_real_fixtures(self):
        usb, usb_error = structured(call_tool("pcb_doctor_audit", {
            "evidence_path": str(USB / "r2-dnp.json"),
            "connector": "J1",
        }))
        self.assertFalse(usb_error)
        self.assertEqual((usb["schema"], usb["status"], usb["healthScore"]),
                         (REPORT_SCHEMA, "fail", 75))
        power, power_error = structured(call_tool("pcb_doctor_audit", {
            "evidence_path": str(POWER / "faulty.json"),
        }))
        self.assertFalse(power_error)
        self.assertEqual((power["status"], power["healthScore"]), ("fail", 55))

        plan, plan_error = structured(call_tool("pcb_doctor_plan", {
            "evidence_path": str(USB / "r2-dnp.json"),
            "connector": "J1",
        }))
        self.assertFalse(plan_error)
        self.assertEqual(plan["schema"], "pcb-doctor/repair-plan/v1")
        self.assertEqual(plan, usb["repairPlan"])
        action, = plan["actions"]
        self.assertEqual(action["designator"], "R2")

        diff, diff_error = structured(call_tool("pcb_doctor_diff", {
            "before_path": str(USB / "r2-dnp.json"),
            "after_path": str(USB / "basis.json"),
            "connector": "J1",
        }))
        self.assertFalse(diff_error)
        self.assertEqual(diff, compare(load(USB / "r2-dnp.json"), load(USB / "basis.json"), "J1"))
        self.assertEqual(diff["schema"], "pcb-doctor/diff/v1")
        self.assertEqual(diff["scoreDelta"], 25)
        self.assertTrue(diff["verifiedClean"])

    def test_audit_file_errors_stay_inside_the_tool_result(self):
        missing, is_error = structured(call_tool("pcb_doctor_audit", {
            "evidence_path": str(ROOT / "examples" / "missing.json"),
        }))
        self.assertTrue(is_error)
        self.assertEqual(missing["errorType"], "EvidenceError")
        self.assertIn("无法读取证据", missing["message"])
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "broken.json"
            path.write_text("{", encoding="utf-8")
            payload, is_error = structured(call_tool("pcb_doctor_audit", {"evidence_path": str(path)}))
        self.assertTrue(is_error)
        self.assertIn("不是合法 JSON", payload["message"])
        ping = handle_message(request("ping", message_id=2))
        self.assertEqual(ping["result"], {})

    def test_fix_preview_reports_preconditions_without_writing(self):
        original = SOURCE.read_bytes()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            shutil.copytree(SOURCE.parent, root / "project")
            project = root / "project" / SOURCE.name
            plan = audit(load(USB / "r2-dnp.json"))["repairPlan"]
            plan_path = root / "plan.json"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            out = root / "preview-out"
            before = project_digest(project.parent)
            payload, is_error = structured(call_tool("pcb_doctor_fix_preview", {
                "project_path": str(project),
                "plan_path": str(plan_path),
                "out_dir": str(out),
                "schematic": "Schematic1",
            }))
            self.assertFalse(is_error)
            self.assertEqual(payload["status"], "dry-run")
            self.assertTrue(payload["preconditionsPassed"])
            action, = payload["actions"]
            self.assertTrue(action["valid"])
            self.assertEqual(action["designator"], "R2")
            self.assertTrue(action["records"])
            self.assertNotIn("outputProject", payload)
            self.assertFalse(out.exists())
            self.assertEqual(project_digest(project.parent), before)

            plan["actions"][0]["designator"] = "R9"
            plan_path.write_text(json.dumps(plan), encoding="utf-8")
            rejected_out = root / "rejected-out"
            rejected, rejected_error = structured(call_tool("pcb_doctor_fix_preview", {
                "project_path": str(project),
                "plan_path": str(plan_path),
                "out_dir": str(rejected_out),
            }))
            self.assertFalse(rejected_error)
            self.assertFalse(rejected["preconditionsPassed"])
            self.assertEqual(rejected["status"], "dry-run")
            self.assertFalse(rejected_out.exists())
            self.assertEqual(project_digest(project.parent), before)
        self.assertEqual(SOURCE.read_bytes(), original)

    def test_report_renders_evidence_report_and_verified_fix_only(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            evidence_html = root / "nested" / "faulty.html"
            payload, is_error = structured(call_tool("pcb_doctor_report", {
                "input_path": str(POWER / "faulty.json"),
                "out_html_path": str(evidence_html),
            }))
            self.assertFalse(is_error)
            self.assertEqual((payload["status"], payload["reportStatus"]), ("pass", "fail"))
            page = evidence_html.read_text(encoding="utf-8")
            self.assertTrue(page.startswith("<!DOCTYPE html>"))
            self.assertIn("default-src 'none'", page)
            self.assertIn('data-health="55"', page)

            report = audit(load(USB / "basis.json"))
            report_path = root / "report.json"
            report_path.write_text(json.dumps(report), encoding="utf-8")
            diff = compare(load(USB / "r2-dnp.json"), load(USB / "basis.json"), "J1")
            diff_path = root / "diff.json"
            diff_path.write_text(json.dumps(diff), encoding="utf-8")
            report_html = root / "report.html"
            rendered, render_error = structured(call_tool("pcb_doctor_report", {
                "input_path": str(report_path),
                "out_html_path": str(report_html),
                "diff_path": str(diff_path),
            }))
            self.assertFalse(render_error)
            self.assertEqual(rendered["reportStatus"], "pass")
            report_page = report_html.read_text(encoding="utf-8")
            self.assertIn("<h2>修复前后闭环</h2>", report_page)

            bundle_path = root / "verified-fix.json"
            bundle_path.write_text(json.dumps({
                "status": "pass",
                "verification": "eda",
                "report": report,
                "diff": diff,
            }), encoding="utf-8")
            bundle_html = root / "bundle.html"
            bundle, bundle_error = structured(call_tool("pcb_doctor_report", {
                "input_path": str(bundle_path),
                "out_html_path": str(bundle_html),
            }))
            self.assertFalse(bundle_error)
            self.assertEqual(bundle["reportStatus"], "pass")
            self.assertIn("<h2>修复前后闭环</h2>", bundle_html.read_text(encoding="utf-8"))

            offline = root / "offline-fix.json"
            offline.write_text(json.dumps({
                "status": "pass",
                "verification": "offline",
                "changedFiles": ["sch/Schematic1/Schematic1.evar"],
            }), encoding="utf-8")
            refused_html = root / "refused.html"
            refused, refused_error = structured(call_tool("pcb_doctor_report", {
                "input_path": str(offline),
                "out_html_path": str(refused_html),
            }))
            self.assertTrue(refused_error)
            self.assertIn("--verify", refused["message"])
            self.assertFalse(refused_html.exists())

            # MCP report must refuse overwriting existing files or non-HTML targets.
            overwrite, overwrite_error = structured(call_tool("pcb_doctor_report", {
                "input_path": str(report_path),
                "out_html_path": str(report_html),
            }))
            self.assertTrue(overwrite_error)
            self.assertIn("禁止覆盖", overwrite["message"])

            bad_ext, bad_ext_error = structured(call_tool("pcb_doctor_report", {
                "input_path": str(report_path),
                "out_html_path": str(report_path),
            }))
            self.assertTrue(bad_ext_error)
            self.assertIn(".html", bad_ext["message"])

    def test_real_pcb_sync_and_pack_check_with_project_end_to_end(self):
        sync_proj = ROOT / "examples" / "pcb-sync" / "project" / "PCB Sync Fixture.eprj3"
        synced, sync_err = structured(call_tool("pcb_doctor_pcb_sync", {
            "evidence_path": str(ROOT / "examples" / "pcb-sync" / "synced.json"),
            "project_path": str(sync_proj),
        }))
        self.assertFalse(sync_err)
        self.assertEqual((synced["status"], synced["healthScore"]), ("pass", 100))

        packed, pack_err = structured(call_tool("pcb_doctor_pack_check", {
            "evidence_path": str(USB / "basis.json"),
            "cpl_path": str(ROOT / "examples" / "pack-cpl" / "usbc-basis-utf16.csv"),
            "project_path": str(sync_proj),
        }))
        self.assertFalse(pack_err)
        # PCB Sync Fixture has J1 angle=0 while usbc-basis-utf16 has J1 angle=180 -> real placement check catches it!
        self.assertEqual(packed["status"], "fail")
        self.assertTrue(any(c["ruleId"] == "R-CPL-PLACEMENT" and c["status"] == "fail" for c in packed["checks"]))

        # Verify v0.5 pre_order and pack_fix_preview tools end-to-end on demo-board!
        demo = ROOT / "examples" / "demo-board"
        demo_proj = demo / "project" / "PCB Doctor USB-C Power Demo.eprj3"
        pre, pre_err = structured(call_tool("pcb_doctor_pre_order", {
            "evidence_path": str(demo / "basis.json"),
            "project_path": str(demo_proj),
            "cpl_path": str(demo / "cpl-basis-utf16.csv"),
            "gerber_path": str(demo / "gerber.zip"),
        }))
        self.assertFalse(pre_err)
        self.assertEqual((pre["status"], pre["healthScore"]), ("pass", 100))

        with tempfile.TemporaryDirectory() as folder:
            preview_out = Path(folder) / "clean.csv"
            cleaned, clean_err = structured(call_tool("pcb_doctor_pack_fix_preview", {
                "evidence_path": str(demo / "r2-dnp.json"),
                "cpl_path": str(demo / "cpl-basis-utf16.csv"),
                "out_path": str(preview_out),
                "project_path": str(demo_proj),
            }))
            self.assertFalse(clean_err)
            self.assertEqual(cleaned["status"], "dry-run")
            self.assertTrue(cleaned["preconditionsPassed"])
            self.assertFalse(preview_out.exists())

    def test_preorder_require_full_rejects_incomplete_or_invalid_parameters(self):
        demo = ROOT / "examples" / "demo-board"
        args = {"evidence_path": str(demo / "basis.json"), "require_full": True}
        data, _ = structured(call_tool("pcb_doctor_pre_order", args))
        self.assertEqual((data["status"], data["orderVerified"]), ("unknown", False))
        for invalid in (None, "false", 1, [], {}):
            reply = call_tool("pcb_doctor_pre_order", dict(args, require_full=invalid))
            self.assertEqual(reply["error"]["code"], -32602)
        args.update(project_path=str(next((demo / "project").glob("*.eprj3"))),
                    bom_path=str(demo / "bom-basis.csv"), cpl_path=str(demo / "cpl-basis-utf16.csv"),
                    gerber_path=str(demo / "gerber.zip"))
        result, error = structured(call_tool("pcb_doctor_pre_order", args))
        self.assertFalse(error)
        self.assertEqual((result["status"], result["orderVerified"]), ("pass", True))

    def test_jsonrpc_envelope_batch_and_bad_frames(self):
        self.assertEqual(handle_message({})["error"]["code"], -32600)
        self.assertEqual(handle_message({"jsonrpc": "2.0", "id": True, "method": "ping"})["error"]["code"], -32600)
        self.assertEqual(handle_message({"jsonrpc": "2.0", "id": 1, "method": "ping", "params": 42})["error"]["code"], -32602)
        self.assertEqual(handle_message([])["error"]["code"], -32600)
        batch = handle_message([request("ping", message_id=10), request("ping", message_id=11)])
        self.assertEqual([item["id"] for item in batch], [10, 11])

        # JSON null must return Invalid Request (not silently treated as EOF).
        out_null = io.BytesIO()
        serve(io.BytesIO(b"null\n"), out_null)
        self.assertEqual(parse_ndjson(out_null.getvalue())[0]["error"]["code"], -32600)

        # Truncated Content-Length must return one Parse error and terminate cleanly (no infinite loop).
        out_trunc = io.BytesIO()
        serve(io.BytesIO(b"Content-Length: 999\r\n\r\n{\"jsonrpc\":\"2.0\"}"), out_trunc)
        trunc_msgs = parse_content_length(out_trunc.getvalue())
        self.assertEqual(len(trunc_msgs), 1)
        self.assertEqual(trunc_msgs[0]["error"]["code"], -32700)


class SoftImportTests(unittest.TestCase):
    def test_pcb_sync_and_pack_check_forward_arguments(self):
        calls = {}
        sync = ModuleType("pcb_doctor.pcb_sync")
        pack = ModuleType("pcb_doctor.pack_check")

        def check_pcb_sync(evidence, project, pcb_name=None):
            calls["sync"] = (evidence, project, pcb_name)
            return {"schema": "pcb-doctor/pcb-sync/v1", "status": "pass", "pcbName": pcb_name}

        def inspect_project_pcb(project, pcb_name=None):
            calls["inspect"] = (project, pcb_name)
            return {"pcbName": pcb_name, "project": str(project)}

        def check_production_pack(evidence, cpl, pcb_data=None):
            calls["pack"] = (evidence, cpl, pcb_data)
            return {"schema": "pcb-doctor/pack-check/v1", "status": "pass", "pcbData": pcb_data}

        sync.check_pcb_sync = check_pcb_sync
        sync.inspect_project_pcb = inspect_project_pcb
        pack.check_production_pack = check_production_pack
        previous = {name: sys.modules.get(name) for name in ("pcb_doctor.pcb_sync", "pcb_doctor.pack_check")}
        sys.modules["pcb_doctor.pcb_sync"] = sync
        sys.modules["pcb_doctor.pack_check"] = pack
        try:
            with tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                evidence_path = USB / "r2-dnp.json"
                project_path = root / "Board.eprj3"
                cpl_path = root / "board.cpl"
                project_path.write_text("project", encoding="utf-8")
                cpl_path.write_text("Designator,Mid X,Mid Y\nR1,1,2\n", encoding="utf-8")
                payload, is_error = structured(call_tool("pcb_doctor_pcb_sync", {
                    "evidence_path": str(evidence_path),
                    "project_path": str(project_path),
                    "pcb_name": "PCB1",
                }))
                self.assertFalse(is_error)
                self.assertEqual(payload["status"], "pass")
                evidence, project, pcb_name = calls["sync"]
                self.assertEqual(evidence["schema"], load(evidence_path)["schema"])
                self.assertEqual(project, project_path)
                self.assertIsInstance(project, Path)
                self.assertEqual(pcb_name, "PCB1")

                packed, pack_error = structured(call_tool("pcb_doctor_pack_check", {
                    "evidence_path": str(evidence_path),
                    "cpl_path": str(cpl_path),
                    "project_path": str(project_path),
                    "pcb_name": "PCB1",
                }))
                self.assertFalse(pack_error)
                self.assertEqual(calls["inspect"], (project_path, "PCB1"))
                packed_evidence, cpl, pcb_data = calls["pack"]
                self.assertEqual(packed_evidence["project"], evidence["project"])
                self.assertEqual(cpl, cpl_path)
                self.assertEqual(pcb_data, {"pcbName": "PCB1", "project": str(project_path)})
                self.assertEqual(packed["pcbData"], pcb_data)

                calls.clear()
                without_pcb, without_error = structured(call_tool("pcb_doctor_pack_check", {
                    "evidence_path": str(evidence_path),
                    "cpl_path": str(cpl_path),
                }))
                self.assertFalse(without_error)
                self.assertNotIn("inspect", calls)
                self.assertIsNone(calls["pack"][2])
                self.assertEqual(without_pcb["status"], "pass")
        finally:
            for name, module in previous.items():
                if module is None:
                    sys.modules.pop(name, None)
                else:
                    sys.modules[name] = module

    def test_missing_optional_modules_return_errors_without_stopping(self):
        with _HideModule("pcb_doctor.pcb_sync"):
            payload, is_error = structured(call_tool("pcb_doctor_pcb_sync", {
                "evidence_path": str(USB / "basis.json"),
                "project_path": str(SOURCE),
            }))
        self.assertTrue(is_error)
        self.assertIn("pcb_doctor.pcb_sync", payload["message"])
        self.assertIn("尚未合入", payload["message"])
        self.assertEqual(handle_message(request("ping", message_id=4))["result"], {})

        with _HideModule("pcb_doctor.pack_check"):
            payload, is_error = structured(call_tool("pcb_doctor_pack_check", {
                "evidence_path": str(USB / "basis.json"),
                "cpl_path": str(USB / "basis.json"),
            }))
        self.assertTrue(is_error)
        self.assertIn("pcb_doctor.pack_check", payload["message"])
        self.assertIn("尚未合入", payload["message"])

        pack = ModuleType("pcb_doctor.pack_check")
        pack.check_production_pack = lambda evidence, cpl, pcb_data=None: {"status": "pass"}
        previous = sys.modules.get("pcb_doctor.pack_check")
        sys.modules["pcb_doctor.pack_check"] = pack
        try:
            with _HideModule("pcb_doctor.pcb_sync"):
                payload, is_error = structured(call_tool("pcb_doctor_pack_check", {
                    "evidence_path": str(USB / "basis.json"),
                    "cpl_path": str(USB / "basis.json"),
                    "project_path": str(SOURCE),
                }))
        finally:
            if previous is None:
                sys.modules.pop("pcb_doctor.pack_check", None)
            else:
                sys.modules["pcb_doctor.pack_check"] = previous
        self.assertTrue(is_error)
        self.assertIn("inspect_project_pcb", payload["message"])
        self.assertIn("尚未合入", payload["message"])


class _ChunkedStream:
    def __init__(self, payload, size):
        self.payload = payload
        self.size = size
        self.offset = 0

    def read(self, _count=-1):
        if self.offset >= len(self.payload):
            return b""
        chunk = self.payload[self.offset:self.offset + self.size]
        self.offset += len(chunk)
        return chunk


def encode_ndjson(message):
    return (json.dumps(message, ensure_ascii=False) + "\n").encode("utf-8")


def encode_content_length(message, extra_header=True):
    body = json.dumps(message, ensure_ascii=False).encode("utf-8")
    header = f"Content-Length: {len(body)}\r\n"
    if extra_header:
        header += "Content-Type: application/vscode-jsonrpc; charset=utf-8\r\n"
    return header.encode("ascii") + b"\r\n" + body


def parse_ndjson(payload):
    messages = []
    for line in payload.splitlines():
        if not line.strip():
            continue
        messages.append(json.loads(line))
    return messages


def parse_content_length(payload):
    messages = []
    buffer = payload
    while buffer.lstrip(b"\r\n"):
        buffer = buffer.lstrip(b"\r\n")
        if not buffer.lower().startswith(b"content-length:"):
            raise AssertionError(buffer[:80])
        sep = buffer.find(b"\r\n\r\n")
        if sep < 0:
            raise AssertionError("missing header terminator")
        header = buffer[:sep].decode("ascii")
        length = None
        for line in header.split("\r\n"):
            name, value = line.split(":", 1)
            if name.lower() == "content-length":
                length = int(value.strip())
        body = buffer[sep + 4:sep + 4 + length]
        if len(body) != length:
            raise AssertionError((len(body), length))
        messages.append(json.loads(body.decode("utf-8")))
        buffer = buffer[sep + 4 + length:]
    return messages


def handshake(evidence_path):
    return [
        request("initialize", {"protocolVersion": "2024-11-05", "capabilities": {}}),
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        request("tools/list", message_id=2),
        request("tools/call", {
            "name": "pcb_doctor_audit",
            "arguments": {"evidence_path": str(evidence_path)},
        }, 3),
    ]


class StdioTests(unittest.TestCase):
    def test_fragmented_frames_round_trip_in_process(self):
        messages = handshake(USB / "r2-dnp.json")
        ndjson = b"".join(encode_ndjson(message) for message in messages)
        content = b"".join(encode_content_length(message, extra_header=False) for message in messages)
        for framing, payload, parser in (
            ("ndjson", ndjson, parse_ndjson),
            ("content-length", content, parse_content_length),
        ):
            stdout = io.BytesIO()
            serve(_ChunkedStream(payload, 7), stdout)
            decoded = parser(stdout.getvalue())
            self.assertEqual([item["id"] for item in decoded], [1, 2, 3], framing)
            self.assertEqual(decoded[2]["result"]["structuredContent"]["healthScore"], 75)
            self.assertNotIn(b"PCB Doctor MCP", stdout.getvalue())

    def test_subprocess_ndjson_and_content_length(self):
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        command = [sys.executable, "-B", "-m", "pcb_doctor.mcp_server"]
        messages = handshake(USB / "r2-dnp.json")
        cases = (
            ("ndjson", b"".join(encode_ndjson(message) for message in messages), parse_ndjson),
            ("content-length", b"".join(encode_content_length(message) for message in messages), parse_content_length),
        )
        for framing, payload, parser in cases:
            with self.subTest(framing=framing):
                completed = subprocess.run(
                    command,
                    input=payload,
                    capture_output=True,
                    cwd=str(ROOT),
                    env=env,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stderr.decode("utf-8", "replace"))
                stdout = completed.stdout
                stderr = completed.stderr.decode("utf-8", "replace")
                self.assertNotIn("jsonrpc", stderr)
                self.assertFalse(stdout.lstrip().startswith(b"PCB"))
                decoded = parser(stdout)
                self.assertEqual([item["id"] for item in decoded], [1, 2, 3])
                self.assertEqual(decoded[0]["result"]["serverInfo"]["name"], "pcb-doctor")
                names = [tool["name"] for tool in decoded[1]["result"]["tools"]]
                self.assertEqual(names, list(TOOL_NAMES))
                audit_result = decoded[2]["result"]
                self.assertFalse(audit_result["isError"])
                self.assertEqual(audit_result["structuredContent"]["healthScore"], 75)
                self.assertEqual(audit_result["structuredContent"]["schema"], REPORT_SCHEMA)
                self.assertEqual(
                    json.loads(audit_result["content"][0]["text"])["healthScore"],
                    75,
                )

    def test_live_open_stdin_handshake_does_not_hang(self):
        env = os.environ.copy()
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
        command = [sys.executable, "-B", "-m", "pcb_doctor.mcp_server"]

        # NDJSON live open-stdin pipe
        proc = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(ROOT), env=env,
        )
        try:
            proc.stdin.write(encode_ndjson(request("initialize", {"protocolVersion": "2024-11-05"}, 1)))
            proc.stdin.flush()
            first_line = proc.stdout.readline()
            self.assertTrue(first_line)
            self.assertEqual(json.loads(first_line.decode("utf-8"))["id"], 1)
            proc.stdin.write(encode_ndjson(request("ping", message_id=2)))
            proc.stdin.flush()
            second_line = proc.stdout.readline()
            self.assertEqual(json.loads(second_line.decode("utf-8")), {"jsonrpc": "2.0", "id": 2, "result": {}})
            proc.stdin.close()
            self.assertEqual(proc.wait(timeout=10), 0)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
            for pipe in (proc.stdin, proc.stdout, proc.stderr):
                if pipe and not pipe.closed:
                    pipe.close()

        # Content-Length live open-stdin pipe
        proc2 = subprocess.Popen(
            command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=str(ROOT), env=env,
        )
        try:
            proc2.stdin.write(encode_content_length(request("initialize", {"protocolVersion": "2025-03-26"}, 1), extra_header=False))
            proc2.stdin.flush()
            header_line = proc2.stdout.readline().decode("ascii")
            self.assertTrue(header_line.lower().startswith("content-length:"))
            length = int(header_line.split(":", 1)[1].strip())
            blank = proc2.stdout.readline()
            self.assertEqual(blank, b"\r\n")
            body = proc2.stdout.read(length)
            msg = json.loads(body.decode("utf-8"))
            self.assertEqual((msg["id"], msg["result"]["protocolVersion"]), (1, "2025-03-26"))
            proc2.stdin.close()
            self.assertEqual(proc2.wait(timeout=10), 0)
        finally:
            if proc2.poll() is None:
                proc2.kill()
                proc2.wait(timeout=5)
            for pipe in (proc2.stdin, proc2.stdout, proc2.stderr):
                if pipe and not pipe.closed:
                    pipe.close()

    def test_firmware_easyeda_tool_checks_badge_manifests(self):
        badge = ROOT / "examples" / "badge-firmware"
        ok, ok_err = structured(call_tool("pcb_doctor_firmware_easyeda", {
            "evidence_path": str(badge / "badge-snapshot.json"),
            "manifest_path": str(badge / "manifest-healthy.json"),
        }))
        self.assertFalse(ok_err)
        self.assertEqual((ok["status"], ok["healthScore"]), ("pass", 100))
        bad, bad_err = structured(call_tool("pcb_doctor_firmware_easyeda", {
            "evidence_path": str(badge / "badge-snapshot.json"),
            "manifest_path": str(badge / "manifest-wrong-addr.json"),
        }))
        self.assertFalse(bad_err)
        self.assertEqual((bad["status"], bad["healthScore"]), ("fail", 75))
        self.assertIn("FW-EEDA-ADDR-U2", [item["id"] for item in bad["checks"] if item["status"] == "fail"])


if __name__ == "__main__":
    unittest.main()
