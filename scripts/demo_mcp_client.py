#!/usr/bin/env python3
"""Walk a live PCB Doctor MCP server and print a screen-recording summary.

Python 3.9+, standard library only. The child process is
``[sys.executable, "-B", "-m", "pcb_doctor.mcp_server"]``. Its stdin stays
open until every request has been written and answered, then it is closed.

A gate result of ``fail`` is a successful call: the summary shows the block
and the process exits 0. Protocol errors, tool ``isError``, a short tool
list, or a dead server exit non-zero.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
READ_TIMEOUT_SECONDS = 20
PROCESS_TIMEOUT_SECONDS = 15
EXPECTED_TOOLS = (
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

AUDIT_EVIDENCE = ROOT / "examples" / "usb-c-cc" / "r2-dnp.json"
SYNC_EVIDENCE = ROOT / "examples" / "pcb-sync" / "drifted.json"
SYNC_PROJECT = ROOT / "examples" / "pcb-sync" / "project" / "PCB Sync Fixture.eprj3"
PACK_CPL = ROOT / "examples" / "pack-cpl" / "usbc-dnp-leaked.csv"


class DemoFailure(Exception):
    """The live MCP walk could not finish a step."""


class _BytePipe:
    """Background reader so a full stdout or stderr pipe cannot deadlock the child."""

    def __init__(self, stream):
        self._stream = stream
        self._chunks = bytearray()
        self._eof = False
        self._error = None
        self._cond = threading.Condition()
        self._thread = threading.Thread(target=self._read_loop, name="pcb-doctor-demo-pipe", daemon=True)
        self._thread.start()

    def _read_loop(self):
        try:
            while True:
                # read1 returns available bytes. BufferedReader.read(n) waits until n
                # bytes or EOF, which deadlocks a live stdio server.
                read1 = getattr(self._stream, "read1", None)
                chunk = read1(65536) if read1 is not None else self._stream.read(1)
                with self._cond:
                    if not chunk:
                        self._eof = True
                        self._cond.notify_all()
                        return
                    self._chunks.extend(chunk)
                    self._cond.notify_all()
        except Exception as exc:
            with self._cond:
                self._error = exc
                self._eof = True
                self._cond.notify_all()

    def take(self, accept, timeout):
        """Return the next complete frame. ``accept`` yields ``(done, size)``."""
        deadline = time.monotonic() + timeout
        with self._cond:
            while True:
                if self._error is not None:
                    raise DemoFailure("读取 MCP 管道失败：{0}".format(self._error))
                payload = bytes(self._chunks)
                done, size = accept(payload)
                if done:
                    del self._chunks[:size]
                    return payload[:size]
                if self._eof:
                    raise DemoFailure("MCP 服务端提前关闭了输出")
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise DemoFailure("读取 MCP 响应超时")
                self._cond.wait(remaining)

    def drain(self):
        with self._cond:
            payload = bytes(self._chunks)
            self._chunks.clear()
            return payload

    def join(self, timeout):
        self._thread.join(timeout)


def _require_files():
    required = (AUDIT_EVIDENCE, SYNC_EVIDENCE, SYNC_PROJECT, PACK_CPL)
    missing = [str(path) for path in required if not path.is_file()]
    if missing:
        raise DemoFailure("缺少演示输入：" + "、".join(missing))


def _spawn():
    env = os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUNBUFFERED"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    env["PYTHONPATH"] = str(ROOT) + os.pathsep + env.get("PYTHONPATH", "")
    return subprocess.Popen(
        [sys.executable, "-B", "-m", "pcb_doctor.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=str(ROOT),
        env=env,
    )


def _encode(message, framing):
    body = json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "content-length":
        header = "Content-Length: {0}\r\n\r\n".format(len(body)).encode("ascii")
        return header + body
    return body + b"\n"


def _accept_frame(framing):
    def accept(payload):
        if framing == "ndjson":
            newline = payload.find(b"\n")
            if newline < 0:
                return False, 0
            return True, newline + 1
        separator = payload.find(b"\r\n\r\n")
        if separator < 0:
            return False, 0
        header = payload[:separator].decode("ascii", "replace")
        length = None
        for line in header.split("\r\n"):
            if line.lower().startswith("content-length:"):
                try:
                    length = int(line.split(":", 1)[1].strip())
                except ValueError as exc:
                    raise DemoFailure("Content-Length 不是整数") from exc
        if length is None or length < 0:
            raise DemoFailure("响应缺少 Content-Length")
        total = separator + 4 + length
        if len(payload) < total:
            return False, 0
        return True, total

    return accept


def _decode_frame(frame, framing):
    try:
        if framing == "ndjson":
            return json.loads(frame.decode("utf-8").strip())
        body = frame.split(b"\r\n\r\n", 1)[1]
        return json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise DemoFailure("MCP 响应不是 UTF-8 JSON") from exc


def _rpc(method, params=None, message_id=None):
    message = {"jsonrpc": "2.0", "method": method}
    if message_id is not None:
        message["id"] = message_id
    if params is not None:
        message["params"] = params
    return message


class _Session:
    def __init__(self, process, framing):
        self.process = process
        self.framing = framing
        self.stdout = _BytePipe(process.stdout)
        self.stderr = _BytePipe(process.stderr)
        self._accept = _accept_frame(framing)

    def send(self, message):
        if self.process.poll() is not None:
            raise DemoFailure("MCP 服务端已退出，退出码 {0}".format(self.process.returncode))
        try:
            self.process.stdin.write(_encode(message, self.framing))
            self.process.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            raise DemoFailure("写入 MCP 请求失败：{0}".format(exc)) from exc

    def read(self):
        frame = self.stdout.take(self._accept, READ_TIMEOUT_SECONDS)
        return _decode_frame(frame, self.framing)

    def request(self, method, params, message_id):
        self.send(_rpc(method, params, message_id))
        return self.read()


def _expect_result(response, message_id):
    if not isinstance(response, dict):
        raise DemoFailure("MCP 响应不是对象")
    if response.get("jsonrpc") != "2.0" or response.get("id") != message_id:
        raise DemoFailure("MCP 响应信封不符，id={0}".format(response.get("id")))
    if "error" in response:
        error = response.get("error") if isinstance(response.get("error"), dict) else {}
        raise DemoFailure("JSON-RPC 错误 {0}：{1}".format(error.get("code"), error.get("message")))
    result = response.get("result")
    if not isinstance(result, dict):
        raise DemoFailure("MCP 响应缺少 result")
    return result


def _blocker(check):
    if not isinstance(check, dict) or check.get("status") != "fail":
        return None
    target = check.get("target") if isinstance(check.get("target"), dict) else {}
    evidence = check.get("evidence") if isinstance(check.get("evidence"), dict) else {}
    item = {
        "id": check.get("id") or "",
        "ruleId": check.get("ruleId") or "",
        "title": check.get("title") or "",
        "designator": target.get("designator") or "",
        "pin": target.get("pin") or "",
        "message": check.get("message") or "",
    }
    if isinstance(evidence.get("schematicNet"), str):
        item["schematicNet"] = evidence["schematicNet"]
    pcb_nets = evidence.get("pcbNets")
    if isinstance(pcb_nets, list):
        item["pcbNets"] = [str(net) for net in pcb_nets]
    return item


def _headline(blocker):
    rule_id = blocker.get("ruleId") or ""
    pin = blocker.get("pin") or ""
    designator = blocker.get("designator") or ""
    message = blocker.get("message") or ""
    if rule_id == "R-PCB-SYNC" and blocker.get("schematicNet"):
        pcb_nets = "、".join(blocker.get("pcbNets") or [])
        where = pin or designator or blocker.get("id") or "PCB"
        return "漂移 {0}：原理图 {1}，PCB {2}".format(where, blocker["schematicNet"], pcb_nets)
    if rule_id == "R-CPL-DNP":
        return "DNP 泄漏 {0}：{1}".format(designator or blocker.get("id") or "位号", message)
    if pin and designator:
        return "阻断 {0} → {1}：{2}".format(pin, designator, message)
    if designator:
        return "阻断 {0}：{1}".format(designator, message)
    title = blocker.get("title") or blocker.get("id") or "未命名检查"
    return "阻断 {0}：{1}".format(title, message)


def _tool_step(name, payload):
    blockers = [item for item in (_blocker(check) for check in payload.get("checks") or []) if item]
    headlines = [_headline(item) for item in blockers]
    health = payload.get("healthScore")
    if not isinstance(health, int) or isinstance(health, bool):
        raise DemoFailure("{0} 缺少整数健康度".format(name))
    status = payload.get("status")
    if status not in ("pass", "fail", "unknown"):
        raise DemoFailure("{0} 返回了无法展示的状态".format(name))
    return {
        "name": name,
        "ok": True,
        "isError": False,
        "status": status,
        "healthScore": health,
        "blockers": blockers,
        "headlines": headlines,
    }


def _empty_summary(framing):
    return {
        "ok": False,
        "framing": framing,
        "server": {},
        "toolCount": 0,
        "tools": [],
        "steps": [],
    }


def _close_pipe(stream):
    if stream is None or stream.closed:
        return
    try:
        stream.close()
    except OSError:
        pass


def _shutdown(process, session):
    if process is None:
        return
    _close_pipe(process.stdin)
    try:
        process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
    except subprocess.TimeoutExpired:
        process.kill()
        process.wait(timeout=5)
    if session is not None:
        session.stdout.join(5)
        session.stderr.join(5)
    _close_pipe(process.stdout)
    _close_pipe(process.stderr)
    if process.poll() is None:
        process.kill()
        process.wait(timeout=5)


def run_demo(framing):
    """Run the fixed six-step walk. Return a JSON-ready summary."""
    summary = _empty_summary(framing)
    _require_files()
    process = None
    session = None
    try:
        process = _spawn()
        session = _Session(process, framing)
        initialized = _expect_result(session.request("initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "pcb-doctor-demo", "version": "1"},
        }, 1), 1)
        server_info = initialized.get("serverInfo") if isinstance(initialized.get("serverInfo"), dict) else {}
        summary["server"] = {
            "name": server_info.get("name") or "",
            "version": server_info.get("version") or "",
            "protocolVersion": initialized.get("protocolVersion") or "",
        }
        summary["steps"].append({
            "name": "initialize",
            "ok": True,
            "server": dict(summary["server"]),
        })

        session.send(_rpc("notifications/initialized"))
        summary["steps"].append({"name": "notifications/initialized", "ok": True, "response": None})

        listed = _expect_result(session.request("tools/list", None, 2), 2)
        tools = listed.get("tools")
        if not isinstance(tools, list):
            raise DemoFailure("tools/list 没有返回工具数组")
        names = [item.get("name") for item in tools if isinstance(item, dict)]
        summary["tools"] = names
        summary["toolCount"] = len(names)
        summary["steps"].append({
            "name": "tools/list",
            "ok": names == list(EXPECTED_TOOLS),
            "toolCount": len(names),
            "tools": names,
        })
        if names != list(EXPECTED_TOOLS):
            raise DemoFailure("tools/list 返回了 {0} 个工具，与约定的 {1} 个工具不一致".format(len(names), len(EXPECTED_TOOLS)))

        calls = (
            (3, "pcb_doctor_audit", {
                "evidence_path": str(AUDIT_EVIDENCE),
                "connector": "J1",
            }),
            (4, "pcb_doctor_pcb_sync", {
                "evidence_path": str(SYNC_EVIDENCE),
                "project_path": str(SYNC_PROJECT),
            }),
            (5, "pcb_doctor_pack_check", {
                "evidence_path": str(AUDIT_EVIDENCE),
                "cpl_path": str(PACK_CPL),
            }),
        )
        for message_id, name, arguments in calls:
            result = _expect_result(session.request("tools/call", {
                "name": name,
                "arguments": arguments,
            }, message_id), message_id)
            if result.get("isError"):
                detail = result.get("structuredContent")
                message = detail.get("message") if isinstance(detail, dict) else ""
                raise DemoFailure("{0} 调用失败：{1}".format(name, message or "isError"))
            structured = result.get("structuredContent")
            if not isinstance(structured, dict):
                raise DemoFailure("{0} 缺少 structuredContent".format(name))
            summary["steps"].append(_tool_step(name, structured))

        _close_pipe(process.stdin)
        return_code = process.wait(timeout=PROCESS_TIMEOUT_SECONDS)
        if return_code != 0:
            stderr = session.stderr.drain().decode("utf-8", "replace").strip()
            raise DemoFailure("MCP 服务端退出码 {0}。{1}".format(return_code, stderr))
        summary["ok"] = True
        return summary
    except DemoFailure as exc:
        if process is not None and session is not None:
            if process.poll() is None:
                try:
                    process.wait(timeout=0.5)
                except subprocess.TimeoutExpired:
                    pass
            if process.poll() is not None:
                session.stderr.join(0.5)
            stderr = session.stderr.drain().decode("utf-8", "replace").strip()
            details = []
            if process.poll() not in (None, 0):
                details.append("退出码 {0}".format(process.returncode))
            if stderr:
                details.append(stderr)
            if details and not any(item in str(exc) for item in details):
                raise DemoFailure("{0}（{1}）".format(exc, "；".join(details))) from exc
        raise
    finally:
        _shutdown(process, session)


def _step_lines(index, total, step):
    name = step.get("name") or ""
    lines = ["[{0}/{1}] {2}".format(index, total, name)]
    if name == "initialize":
        server = step.get("server") or {}
        lines.append("      状态 就绪 · 服务 {0} {1} · 协议 {2}".format(
            server.get("name") or "",
            server.get("version") or "",
            server.get("protocolVersion") or "",
        ))
        return lines
    if name == "notifications/initialized":
        lines.append("      状态 已发送 · 该通知无响应")
        return lines
    if name == "tools/list":
        tools = step.get("tools") or []
        lines.append("      状态 就绪 · 共 {0} 个工具".format(step.get("toolCount")))
        lines.append("      " + "、".join(tools))
        return lines
    lines.append("      调用成功 · 门禁 {0} · 健康度 {1}".format(step.get("status"), step.get("healthScore")))
    headlines = step.get("headlines") or []
    if headlines:
        for headline in headlines:
            lines.append("      " + headline)
    else:
        lines.append("      未返回 fail 级阻断条目")
    return lines


def render_text(summary):
    """Render the Chinese on-screen summary."""
    lines = [
        "PCB Doctor MCP 演示",
        "帧协议 {0}".format(summary.get("framing") or ""),
    ]
    steps = summary.get("steps") or []
    total = len(steps)
    for index, step in enumerate(steps, start=1):
        lines.extend(_step_lines(index, total, step))
    if summary.get("ok"):
        lines.append("演示完成 · 三道门禁调用成功")
    else:
        lines.append("演示中断 · {0}".format(summary.get("error") or "未知错误"))
    return "\n".join(lines) + "\n"


def _emit(text):
    buffer = getattr(sys.stdout, "buffer", None)
    if buffer is None:
        sys.stdout.write(text)
        sys.stdout.flush()
        return
    buffer.write(text.encode("utf-8"))
    buffer.flush()


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if callable(reconfigure):
            try:
                reconfigure(encoding="utf-8", errors="replace")
            except (OSError, ValueError):
                pass
    parser = argparse.ArgumentParser(description="用活管道演示 PCB Doctor 的 stdio MCP 门禁")
    parser.add_argument("--json", action="store_true", help="向 stdout 输出结构化摘要")
    parser.add_argument(
        "--framing",
        choices=("ndjson", "content-length"),
        default="ndjson",
        help="请求与响应帧，默认 ndjson",
    )
    args = parser.parse_args(argv)
    try:
        summary = run_demo(args.framing)
    except DemoFailure as exc:
        summary = _empty_summary(args.framing)
        summary["error"] = str(exc)
    except Exception as exc:
        summary = _empty_summary(args.framing)
        summary["error"] = "演示客户端异常：{0}".format(exc)
    if args.json:
        _emit(json.dumps(summary, ensure_ascii=False, indent=2) + "\n")
    else:
        _emit(render_text(summary))
    return 0 if summary.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())
