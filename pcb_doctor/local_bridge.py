"""Read-only loopback adapter for the EasyEDA Pro extension (stdlib only)."""

import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import secrets
import socket
import tempfile

from . import EvidenceError
from .mcp_server import SERVER_INFO
from .preorder import run_preorder
from .repair import unique_object
from .report_html import group_root_causes, render_html_report
from .rules import RULES, audit
from .rules_ext import EXT_RULES


VERSION = SERVER_INFO["version"]
RULE_IDS = [*RULES, *EXT_RULES]
MAX_BODY_BYTES = 16 * 1024 * 1024
AUDIT_FIELDS = {"evidence", "connector", "ground", "includeHtml"}
ORDER_FIELDS = AUDIT_FIELDS | {
    "orderBom", "cplText", "referenceCpl", "compareVariants", "intent", "requireFull", "projectPath",
}


def _allowed_origin(origin):
    if origin in (None, "null"):
        return True
    if re.fullmatch(r"(?:app|lceda)://[a-zA-Z0-9._-]+(?::[0-9]{1,5})?", origin):
        return True
    match = re.fullmatch(r"http://(?:127\.0\.0\.1|localhost)(?::([0-9]{1,5}))?", origin)
    return bool(match and int(match[1] or "80") <= 65535)


def _project_path(root, name):
    if name is None:
        return None
    if root is None or not isinstance(name, str):
        raise EvidenceError("projectPath 需要启动时明确指定 --project-root。")
    requested = root / name
    if ".." in requested.parts or root not in requested.parents:
        raise EvidenceError("projectPath 超出 --project-root。")
    path = requested.resolve()
    if root not in path.parents or path.suffix.lower() != ".eprj3" or not path.is_file():
        raise EvidenceError("请选择 --project-root 内的 .eprj3 工程。")
    # The kernel also opens sibling PCB and schematic files. Guard those
    # directories and their contents, not just the index itself.
    for folder in ("pcb", "sch"):
        directory = path.parent / folder
        if directory.is_symlink() or any(entry.is_symlink() for entry in directory.rglob("*")):
            raise EvidenceError("工程 PCB 和原理图目录不能含符号链接。")
    return path


def _stage(folder, name, upload):
    if upload is None:
        return None
    if isinstance(upload, str):
        data = upload.encode("utf-8")
    elif isinstance(upload, dict) and set(upload) == {"base64"} and isinstance(upload["base64"], str):
        data = base64.b64decode(upload["base64"], validate=True)
    else:
        raise EvidenceError(f"{name} 必须是文本或含 base64 的对象。")
    path = Path(folder) / name
    path.write_bytes(data)
    return path


def _preorder(data, options, root):
    variants = data.get("compareVariants", [])
    intent = data.get("intent")
    if not isinstance(variants, list) or any(not isinstance(item, dict) for item in variants):
        raise EvidenceError("compareVariants 必须是快照对象列表。")
    # run_preorder also accepts a local filename for intent. Never pass one.
    if intent is not None and not isinstance(intent, dict):
        raise EvidenceError("intent 必须是 JSON 对象。")
    if not isinstance(data.get("requireFull", False), bool):
        raise EvidenceError("requireFull 必须为布尔值。")
    project = _project_path(root, data.get("projectPath"))
    with tempfile.TemporaryDirectory(prefix="pcb-doctor-") as folder:
        return run_preorder(
            data["evidence"], **options, project_path=project,
            bom_path=_stage(folder, "order.csv", data.get("orderBom")),
            cpl_path=_stage(folder, "shipment.csv", data.get("cplText")),
            reference_cpl=_stage(folder, "reference.csv", data.get("referenceCpl")),
            compare_variants=variants, intent=intent, require_full=data.get("requireFull", False),
        )


def _report(path, data, root):
    if not isinstance(data, dict) or not isinstance(data.get("evidence"), dict):
        raise EvidenceError("需要 evidence 快照对象。")
    allowed = AUDIT_FIELDS if path == "/v1/audit" else ORDER_FIELDS
    if data.keys() - allowed:
        raise EvidenceError("请求包含不支持的字段。")
    options = {"connector": data.get("connector"), "ground": data.get("ground", "GND")}
    if not isinstance(options["ground"], str) or (
            options["connector"] is not None and not isinstance(options["connector"], str)):
        raise EvidenceError("connector 和 ground 应为字符串。")
    if path == "/v1/audit":
        report = audit(data["evidence"], **options)
        report["rootCauses"] = group_root_causes(report)
        report["orderVerified"] = False
        report["missingStages"] = ["pcb-sync", "order-bom", "pack-check", "gerber"]
    else:
        report = _preorder(data, options, root)
    report["exitCode"] = {"pass": 0, "fail": 1, "unknown": 2}[report["status"]]
    report["blockingDesignators"] = sorted({
        check["target"]["designator"] for check in report["checks"]
        if check["status"] == "fail" and check["target"].get("designator")
    })
    if data.get("includeHtml"):
        report["htmlReport"] = render_html_report(report)
    return report


def _invalid_constant(value):
    raise EvidenceError(f"JSON 数值无效：{value}")


class _Handler(BaseHTTPRequestHandler):
    timeout = 10

    def log_message(self, *args):
        # No request paths, tokens or project data in the desktop console.
        pass

    def _send(self, status, data=None):
        payload = b"" if data is None else json.dumps(data, allow_nan=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Vary", "Origin")
        origin = self.headers.get("Origin")
        if origin and status != 403 and _allowed_origin(origin):
            self.send_header("Access-Control-Allow-Origin", origin)
            self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
            self.send_header("Access-Control-Allow-Headers", "Authorization, Content-Type, X-PCB-Doctor-Token")
        self.end_headers()
        if payload:
            self.wfile.write(payload)

    def _error(self, status, message):
        self._send(status, {"ok": False, "message": message})

    def _authorized(self):
        token = self.server.token
        if token is None:
            return True
        bearer = self.headers.get("Authorization", "")
        custom = self.headers.get("X-PCB-Doctor-Token", "")
        return (secrets.compare_digest(bearer.encode(), b"Bearer " + token.encode())
                or secrets.compare_digest(custom.encode(), token.encode()))

    def _dispatch(self):
        if len(self.headers.get_all("Origin", [])) > 1 or not _allowed_origin(self.headers.get("Origin")):
            return self._error(403, "Origin forbidden")
        if self.path not in ("/v1/health", "/v1/audit", "/v1/pre-order"):
            return self._error(404, "Unknown endpoint")
        if self.command == "OPTIONS":
            return self._send(204)
        if self.command == "GET" and self.path == "/v1/health":
            return self._send(200, {"ok": True, "schema": "pcb-doctor/bridge-health/v1",
                                    "version": VERSION, "rules": RULE_IDS, "ruleCount": len(RULE_IDS)})
        if self.command != "POST" or self.path == "/v1/health":
            return self._error(405, "Method not allowed")
        if not self._authorized():
            return self._error(401, "Bridge token required")
        length = self.headers.get("Content-Length", "")
        if ("Transfer-Encoding" in self.headers or len(self.headers.get_all("Content-Length", [])) != 1
                or not re.fullmatch(r"[0-9]+", length)):
            return self._error(400, "Invalid Content-Length")
        if len(length) > 10 or int(length) > MAX_BODY_BYTES:
            return self._error(413, "Request exceeds 16 MiB")
        if (len(self.headers.get_all("Content-Type", [])) != 1 or not re.fullmatch(
                r'application/json(?:\s*;\s*charset=(?:utf-8|"utf-8"))?', self.headers["Content-Type"], re.I)):
            return self._error(400, "Expected application/json")
        try:
            body = self.rfile.read(int(length))
            if len(body) != int(length):
                raise EvidenceError("Incomplete request")
            data = json.loads(body.decode("utf-8"), object_pairs_hook=unique_object, parse_constant=_invalid_constant)
            self._send(200, _report(self.path, data, self.server.project_root))
        except EvidenceError as error:
            self._error(400, str(error))
        except (ValueError, TypeError, LookupError, AttributeError, ArithmeticError, RuntimeError):
            self._error(400, "Invalid JSON or evidence")
        except ConnectionError:
            # The editor may abandon a slow request after its timeout.
            return
        except OSError:
            self._error(500, "Bridge I/O error")

    do_GET = do_POST = do_OPTIONS = _dispatch


class LocalBridgeServer(ThreadingHTTPServer):
    """Use as a context manager. Port zero selects an available local port."""

    def __init__(self, host="127.0.0.1", port=18765, *, token=None, allow_no_token=False, project_root=None):
        if isinstance(host, tuple):
            host, port = host
        if host not in ("127.0.0.1", "::1"):
            raise EvidenceError("仅允许回环地址 127.0.0.1 或 ::1。")
        if not 0 <= port <= 65535:
            raise EvidenceError("端口范围为 0–65535。")
        if token is not None and (allow_no_token or not re.fullmatch(r"[!-~]+", token)):
            raise EvidenceError("请指定非空 ASCII 令牌，不能同时指定 --allow-no-token。")
        self.token = None if allow_no_token else token or secrets.token_urlsafe(24)
        self.project_root = Path(project_root).resolve() if project_root is not None else None
        if self.project_root is not None and not self.project_root.is_dir():
            raise EvidenceError("--project-root 必须是已有目录。")
        self.address_family = socket.AF_INET6 if host == "::1" else socket.AF_INET
        super().__init__((host, port), _Handler)
        self.url = f"http://{'[::1]' if host == '::1' else host}:{self.server_port}"


def serve(**kwargs):
    with LocalBridgeServer(**kwargs) as server:
        startup = {"status": "listening", "url": server.url, "version": VERSION,
                   "tokenRequired": server.token is not None}
        if server.token is not None:
            startup["token"] = server.token
        print(json.dumps(startup), flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
