"""Zero-dependency stdio MCP server for PCB Doctor.

Run with ``python3 -m pcb_doctor.mcp_server``. The process reads JSON-RPC 2.0
from stdin and writes JSON-RPC 2.0 to stdout. Diagnostics go to stderr only.

Input frames may be newline-delimited JSON (MCP stdio) or LSP
``Content-Length`` headers. Responses use the same framing as the request so
both client families can parse stdout.

This server does not expose an approved write-back tool. ``pcb_doctor_fix_preview``
always calls ``repair.fix(..., approve=False, verify=False)``.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True

from . import EvidenceError
from .diff import compare
from .repair import fix
from .rules import REPORT_SCHEMA, audit


PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
DEFAULT_PROTOCOL = PROTOCOL_VERSIONS[0]
SERVER_INFO = {"name": "pcb-doctor", "version": "0.7.1"}
MAX_MESSAGE_BYTES = 32 * 1024 * 1024

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602
INTERNAL_ERROR = -32603

_DOMAIN_ERRORS = (
    EvidenceError,
    OSError,
    subprocess.TimeoutExpired,
    ValueError,
    KeyError,
    TypeError,
    AttributeError,
)


class _InvalidParams(Exception):
    """Tool arguments do not match the published JSON Schema."""


_EOF = object()


class _FrameError(Exception):
    """A stdin frame could not be decoded. ``framing`` selects the error response."""

    def __init__(self, message, framing="ndjson", *, fatal=False):
        super().__init__(message)
        self.framing = framing
        self.fatal = fatal


def _string_prop(description, *, default=None):
    prop = {"type": "string", "minLength": 1, "description": description}
    if default is not None:
        prop["default"] = default
    return prop


def _tool(name, description, properties, required):
    return {
        "name": name,
        "description": description,
        "inputSchema": {
            "type": "object",
            "properties": properties,
            "required": list(required),
            "additionalProperties": False,
        },
    }


TOOL_DEFINITIONS = [
    _tool(
        "pcb_doctor_audit",
        "对嘉立创 EDA 装配证据做确定性审查，返回 pcb-doctor/report/v2。"
        "status 为 fail 或 unknown 表示门禁结论，工具调用本身仍然成功。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "connector": _string_prop("USB-C 受电接口位号。省略时按符号自动识别。"),
            "ground": _string_prop("地网络名称。", default="GND"),
        },
        ["evidence_path"],
    ),
    _tool(
        "pcb_doctor_plan",
        "从装配证据生成修复计划 pcb-doctor/repair-plan/v1。只生成计划，不写盘。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "connector": _string_prop("USB-C 受电接口位号。省略时按符号自动识别。"),
            "ground": _string_prop("地网络名称。", default="GND"),
        },
        ["evidence_path"],
    ),
    _tool(
        "pcb_doctor_diff",
        "比较两份装配证据或审查报告，返回 pcb-doctor/diff/v1。",
        {
            "before_path": _string_prop("修复前证据或 report/v2 JSON 路径。"),
            "after_path": _string_prop("修复后证据或 report/v2 JSON 路径。"),
            "connector": _string_prop("USB-C 受电接口位号。省略时按符号自动识别。"),
            "ground": _string_prop("地网络名称。", default="GND"),
        },
        ["before_path", "after_path"],
    ),
    _tool(
        "pcb_doctor_fix_preview",
        "以 approve=false 且 verify=false 预览 .evar 装配修复。"
        "不修改源工程，也不把补丁写入输出目录。真正写盘只能由人工执行 CLI --approve。",
        {
            "project_path": _string_prop("嘉立创 EDA .eprj3 工程索引路径。"),
            "plan_path": _string_prop("pcb-doctor/repair-plan/v1 JSON 路径。"),
            "out_dir": _string_prop("与源工程隔离的空目录或不存在的目录，仅用于前置条件校验。"),
            "schematic": _string_prop("原理图名称。省略时使用计划中的 schematic。"),
        },
        ["project_path", "plan_path", "out_dir"],
    ),
    _tool(
        "pcb_doctor_report",
        "把 evidence、report/v2 或 fix --verify 产物渲染为离线单页 HTML。"
        "会创建 HTML 父目录。拒绝未开启 --verify 的 fix 产物。",
        {
            "input_path": _string_prop("证据、report/v2 或 fix --verify 产物 JSON 路径。"),
            "out_html_path": _string_prop("要写入的 HTML 路径。"),
            "diff_path": _string_prop("可选 pcb-doctor/diff/v1 JSON 路径。"),
            "connector": _string_prop("当输入是原始证据时使用的 USB-C 接口位号。"),
            "ground": _string_prop("当输入是原始证据时使用的地网络名称。", default="GND"),
        },
        ["input_path", "out_html_path"],
    ),
    _tool(
        "pcb_doctor_pcb_sync",
        "核对原理图装配证据与 .epcb2 PCB 焊盘网络、封装与重复位号。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "project_path": _string_prop("嘉立创 EDA 工程目录或 .eprj3 路径。"),
            "pcb_name": _string_prop("PCB 文档名称。省略时由 pcb_sync 自行选择。"),
        },
        ["evidence_path", "project_path"],
    ),
    _tool(
        "pcb_doctor_pack_check",
        "核验 BOM/CPL 生产包。软调用 pcb_doctor.pack_check.check_production_pack。"
        "若提供 project_path，则再软调用 pcb_doctor.pcb_sync.inspect_project_pcb 取得 pcb_data。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "cpl_path": _string_prop("CPL / 贴片坐标文件路径。"),
            "project_path": _string_prop("可选 .eprj3 工程路径。提供时才读取 PCB 数据。"),
            "pcb_name": _string_prop("PCB 文档名称。仅在提供 project_path 时传给 inspect_project_pcb。"),
        },
        ["evidence_path", "cpl_path"],
    ),
    _tool(
        "pcb_doctor_pre_order",
        "合并设计、发单 BOM、PCB、贴片位置和 Gerber 核验。自动放行须检查 orderVerified 或启用 require_full。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "bom_path": _string_prop("实际准备发单的嘉立创 BOM 文件路径。"),
            "reference_cpl": _string_prop("独立保存的同版同坐标系参考 CPL，用于复核位号、中心、面别与旋转。"),
            "compare_variants": {"type": "array", "items": {"type": "string", "minLength": 1},
                                 "description": "同一设计的其他变体快照路径，配合 bom_path 和 cpl_path。"},
            "intent_path": _string_prop("可选装配和功能意图 JSON。"),
            "project_path": _string_prop("可选 .eprj3 工程路径。"),
            "cpl_path": _string_prop("可选贴片坐标 CPL 文件路径。"),
            "gerber_path": _string_prop("可选 Gerber ZIP 归档路径。"),
            "require_full": {"type": "boolean", "description": "要求完整发单核验。缺项时不返回 pass。"},
            "connector": _string_prop("USB-C 受电接口位号。省略时按符号自动识别。"),
            "ground": _string_prop("地网络名称。", default="GND"),
            "pcb_name": _string_prop("可选 PCB 文档名称。"),
        },
        ["evidence_path"],
    ),
    _tool(
        "pcb_doctor_pack_fix_preview",
        "以 approve=false 只读预览贴片坐标 CPL 清洗计划（移除 DNP 泄漏与非 BOM 幽灵位号）。"
        "绝不修改源 CPL 或写入磁盘；真正写出清洗后副本须由人工执行 CLI `pack-fix --approve`。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "cpl_path": _string_prop("源贴片坐标 CPL 文件路径。"),
            "out_path": _string_prop("拟输出的隔离 CPL 路径（仅用于路径安全校验，预览模式不写盘）。"),
            "project_path": _string_prop("可选 .eprj3 工程路径。"),
            "pcb_name": _string_prop("可选 PCB 文档名称。"),
        },
        ["evidence_path", "cpl_path", "out_path"],
    ),
    _tool(
        "pcb_doctor_firmware_check",
        "只读核验 XIAO BLE Sense v1.1 板载 IMU 的 Zephyr 构建、PCB 与装配，可核对发单 BOM 和待烧录 BIN。",
        {
            "build_dir": _string_prop("Zephyr 构建输出 build/zephyr 目录。"),
            "pcb_path": _string_prop("原厂 v1.1 或基于同版的 .kicad_pcb。"),
            "schematic_path": _string_prop("含 U1、U3 的 KiCad 原理图子页。"),
            "bom_path": _string_prop("可选发单 BOM 文件。"),
            "image_path": _string_prop("可选待烧录原始 BIN。"),
        },
        ["build_dir", "pcb_path", "schematic_path"],
    ),
    _tool(
        "pcb_doctor_firmware_easyeda",
        "纯标准库零依赖核验任意嘉立创原生 .enet 2.0.0 装配证据与固件外设清单（I²C/SPI 总线连通、上拉、硬件地址绑带与协议模式，可选 .eprj3 焊盘交叉验证）。",
        {
            "evidence_path": _string_prop("pcb-doctor/easyeda-assembly/v1 证据 JSON 路径。"),
            "manifest_path": _string_prop("pcb-doctor/firmware-manifest/v1 固件外设清单 JSON 路径。"),
            "project_path": _string_prop("可选 .eprj3 工程路径，交叉核验 .epcb2 焊盘网络。"),
            "pcb_name": _string_prop("可选 PCB 文档名称。"),
            "ground": _string_prop("地网络名称。", default="GND"),
        },
        ["evidence_path", "manifest_path"],
    ),
]


def _error(message_id, code, message, data=None):
    error = {"code": code, "message": message}
    if data is not None:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": message_id, "error": error}


def _success(message_id, result):
    return {"jsonrpc": "2.0", "id": message_id, "result": result}


def _log(message):
    sys.stderr.write(message.rstrip() + "\n")
    sys.stderr.flush()


def _read_json(path_value, label):
    path = Path(path_value).expanduser()
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise EvidenceError(f"无法读取{label}：{path}（{detail}）") from exc
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise EvidenceError(f"{label}不是合法 JSON：{path}（第 {exc.lineno} 行）") from exc
    if not isinstance(payload, dict):
        raise EvidenceError(f"{label}的 JSON 根节点必须是对象：{path}")
    return payload


def _import_optional(module_name):
    import importlib

    try:
        return importlib.import_module(module_name)
    except ModuleNotFoundError as exc:
        missing = exc.name or ""
        if missing == module_name or missing.startswith(module_name + ".") or (
            missing and module_name.startswith(missing + ".")
        ):
            return None
        if not missing:
            return None
        raise


def _missing_module(module_name, caller):
    raise EvidenceError(
        f"模块 {module_name} 尚未合入，{caller} 暂不可用。"
        "合并该模块后无需改 MCP 服务即可自动生效。"
    )


def _callable(module, module_name, attr):
    func = getattr(module, attr, None)
    if not callable(func):
        raise EvidenceError(f"模块 {module_name} 未提供可调用的 {attr}。")
    return func


def _normalize_arguments(schema, arguments):
    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise _InvalidParams("arguments 必须是对象")
    properties = schema.get("properties") or {}
    required = schema.get("required") or []
    unknown = sorted(key for key in arguments if key not in properties)
    if unknown:
        raise _InvalidParams("未知参数：" + "、".join(unknown))
    missing = [key for key in required if key not in arguments or arguments[key] is None]
    if missing:
        raise _InvalidParams("缺少必填参数：" + "、".join(missing))
    normalized = {}
    for key, prop in properties.items():
        if key not in arguments or (arguments[key] is None and prop.get("type") != "boolean"):
            if "default" in prop:
                normalized[key] = prop["default"]
            continue
        value = arguments[key]
        if prop.get("type") == "array" and (not isinstance(value, list) or
                any(not isinstance(v, str) or not v.strip() for v in value)):
            raise _InvalidParams(f"参数 {key} 必须为非空路径字符串组成的数组")
        if prop.get("type") == "boolean" and not isinstance(value, bool):
            raise _InvalidParams(f"参数 {key} 必须是布尔值")
        if prop.get("type") == "string" and not isinstance(value, str):
            raise _InvalidParams(f"参数 {key} 必须是字符串")
        if isinstance(value, str):
            minimum = prop.get("minLength", 0)
            if len(value.strip()) < minimum:
                raise _InvalidParams(f"参数 {key} 不能为空")
        normalized[key] = value
    return normalized


def _tool_audit(arguments):
    evidence = _read_json(arguments["evidence_path"], "证据")
    return audit(evidence, arguments.get("connector"), arguments.get("ground", "GND"))


def _tool_plan(arguments):
    report = _tool_audit(arguments)
    plan = report.get("repairPlan")
    if not isinstance(plan, dict):
        raise EvidenceError("审查结果缺少修复计划")
    return plan


def _tool_diff(arguments):
    before = _read_json(arguments["before_path"], "差分前输入")
    after = _read_json(arguments["after_path"], "差分后输入")
    return compare(before, after, arguments.get("connector"), arguments.get("ground", "GND"))


def _tool_fix_preview(arguments):
    project = Path(arguments["project_path"]).expanduser()
    out = Path(arguments["out_dir"]).expanduser()
    plan = _read_json(arguments["plan_path"], "修复计划")
    # approve and verify are fixed. There is no argument that can turn a preview into a write.
    return fix(
        project,
        plan,
        out,
        schematic=arguments.get("schematic"),
        approve=False,
        verify=False,
    )


def _tool_report(arguments):
    from .report_html import render_html_report

    data = _read_json(arguments["input_path"], "报告输入")
    if "verification" in data and "report" not in data:
        raise EvidenceError("该 fix 结果未开启 --verify，缺少可渲染的审查报告")
    diff_path = arguments.get("diff_path")
    embedded = data.get("report")
    if isinstance(embedded, dict) and embedded.get("schema") == REPORT_SCHEMA:
        report = embedded
        if diff_path:
            difference = _read_json(diff_path, "差分")
        else:
            difference = data.get("diff") if isinstance(data.get("diff"), dict) else None
    else:
        report = data if data.get("schema") == REPORT_SCHEMA else audit(
            data, arguments.get("connector"), arguments.get("ground", "GND")
        )
        difference = _read_json(diff_path, "差分") if diff_path else None
    page = render_html_report(report, diff_data=difference if isinstance(difference, dict) else None)
    out = Path(arguments["out_html_path"]).expanduser()
    if out.suffix.lower() not in (".html", ".htm"):
        raise EvidenceError("MCP 报告输出路径必须以 .html 或 .htm 结尾")
    resolved_out = out.resolve()
    protected = [Path(arguments["input_path"]).expanduser().resolve()]
    if diff_path:
        protected.append(Path(diff_path).expanduser().resolve())
    if resolved_out in protected:
        raise EvidenceError("MCP 报告输出路径不得指向输入文件")
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("x", encoding="utf-8") as handle:
            handle.write(page)
    except FileExistsError as exc:
        raise EvidenceError(f"目标 HTML 文件已存在，MCP 模式禁止覆盖已有文件：{out}") from exc
    except OSError as exc:
        detail = exc.strerror or str(exc)
        raise EvidenceError(f"无法写入 HTML 报告：{out}（{detail}）") from exc
    return {"status": "pass", "reportStatus": report.get("status"), "output": str(out)}


def _tool_pcb_sync(arguments):
    module_name = "pcb_doctor.pcb_sync"
    module = _import_optional(module_name)
    if module is None:
        _missing_module(module_name, "pcb_doctor_pcb_sync")
    evidence = _read_json(arguments["evidence_path"], "证据")
    project = Path(arguments["project_path"]).expanduser()
    return _callable(module, module_name, "check_pcb_sync")(
        evidence, project, pcb_name=arguments.get("pcb_name")
    )


def _tool_pack_check(arguments):
    pack_name = "pcb_doctor.pack_check"
    pack = _import_optional(pack_name)
    if pack is None:
        _missing_module(pack_name, "pcb_doctor_pack_check")
    evidence = _read_json(arguments["evidence_path"], "证据")
    cpl = Path(arguments["cpl_path"]).expanduser()
    pcb_data = None
    project_path = arguments.get("project_path")
    if project_path:
        sync_name = "pcb_doctor.pcb_sync"
        sync = _import_optional(sync_name)
        if sync is None:
            _missing_module(sync_name, "inspect_project_pcb")
        pcb_data = _callable(sync, sync_name, "inspect_project_pcb")(
            Path(project_path).expanduser(), pcb_name=arguments.get("pcb_name")
        )
    return _callable(pack, pack_name, "check_production_pack")(evidence, cpl, pcb_data=pcb_data)


def _tool_pre_order(arguments):
    preorder_name = "pcb_doctor.preorder"
    preorder = _import_optional(preorder_name)
    if preorder is None:
        _missing_module(preorder_name, "pcb_doctor_pre_order")
    evidence = _read_json(arguments["evidence_path"], "证据")
    project = Path(arguments["project_path"]).expanduser() if arguments.get("project_path") else None
    cpl = Path(arguments["cpl_path"]).expanduser() if arguments.get("cpl_path") else None
    gerber = Path(arguments["gerber_path"]).expanduser() if arguments.get("gerber_path") else None
    extra = {}
    if "require_full" in arguments:
        extra["require_full"] = arguments["require_full"]
    for argument in ("bom_path", "reference_cpl"):
        if arguments.get(argument):
            extra[argument] = Path(arguments[argument]).expanduser()
    if "compare_variants" in arguments:
        extra["compare_variants"] = [_read_json(p, "候选变体") for p in arguments["compare_variants"]]
    if arguments.get("intent_path"):
        extra["intent"] = _read_json(arguments["intent_path"], "装配意图")
    return _callable(preorder, preorder_name, "run_preorder")(
        evidence,
        project_path=project,
        cpl_path=cpl,
        gerber_path=gerber,
        connector=arguments.get("connector"),
        ground=arguments.get("ground", "GND"),
        pcb_name=arguments.get("pcb_name"),
        **extra,
    )


def _tool_pack_fix_preview(arguments):
    preorder_name = "pcb_doctor.preorder"
    preorder = _import_optional(preorder_name)
    if preorder is None:
        _missing_module(preorder_name, "pcb_doctor_pack_fix_preview")
    evidence_path = Path(arguments["evidence_path"]).expanduser()
    evidence = _read_json(arguments["evidence_path"], "证据")
    cpl = Path(arguments["cpl_path"]).expanduser()
    out = Path(arguments["out_path"]).expanduser()
    project = Path(arguments["project_path"]).expanduser() if arguments.get("project_path") else None
    # approve is locked to False in MCP so preview never writes disk.
    return _callable(preorder, preorder_name, "clean_cpl")(
        evidence,
        cpl,
        out,
        approve=False,
        project_path=project,
        pcb_name=arguments.get("pcb_name"),
        protected_paths=(evidence_path,),
    )


def _tool_firmware_check(arguments):
    from .firmware_check import check_firmware

    return check_firmware(**{key: Path(value).expanduser() for key, value in arguments.items()})


def _tool_firmware_easyeda(arguments):
    from .firmware_easyeda import check_easyeda_firmware

    evidence = _read_json(arguments["evidence_path"], "证据")
    manifest = _read_json(arguments["manifest_path"], "固件外设清单")
    project = Path(arguments["project_path"]).expanduser() if arguments.get("project_path") else None
    return check_easyeda_firmware(
        evidence,
        manifest,
        project_path=project,
        pcb_name=arguments.get("pcb_name"),
        ground=arguments.get("ground", "GND"),
    )


_HANDLERS = {
    "pcb_doctor_firmware_check": _tool_firmware_check,
    "pcb_doctor_firmware_easyeda": _tool_firmware_easyeda,
    "pcb_doctor_audit": _tool_audit,
    "pcb_doctor_plan": _tool_plan,
    "pcb_doctor_diff": _tool_diff,
    "pcb_doctor_fix_preview": _tool_fix_preview,
    "pcb_doctor_report": _tool_report,
    "pcb_doctor_pcb_sync": _tool_pcb_sync,
    "pcb_doctor_pack_check": _tool_pack_check,
    "pcb_doctor_pre_order": _tool_pre_order,
    "pcb_doctor_pack_fix_preview": _tool_pack_fix_preview,
}


def _schema_for(name):
    for tool in TOOL_DEFINITIONS:
        if tool["name"] == name:
            return tool["inputSchema"]
    return None


def _dump_payload(payload):
    if not isinstance(payload, dict):
        payload = {"result": payload}
    try:
        text = json.dumps(payload, ensure_ascii=False, indent=2)
    except TypeError:
        text = json.dumps(payload, ensure_ascii=False, indent=2, default=str)
    return json.loads(text), text


def _tool_result(payload, is_error):
    structured, text = _dump_payload(payload)
    return {
        "content": [{"type": "text", "text": text}],
        "structuredContent": structured,
        "isError": bool(is_error),
    }


def _domain_payload(exc):
    message = str(exc).strip() or exc.__class__.__name__
    return {"status": "unknown", "errorType": exc.__class__.__name__, "message": message}


def _call_tool(name, arguments):
    schema = _schema_for(name)
    if schema is None:
        raise _InvalidParams(f"未知工具：{name}")
    normalized = _normalize_arguments(schema, arguments)
    try:
        payload = _HANDLERS[name](normalized)
    except _DOMAIN_ERRORS as exc:
        return _tool_result(_domain_payload(exc), True)
    except Exception as exc:
        _log(f"PCB Doctor MCP 工具 {name} 失败：{exc}")
        return _tool_result(_domain_payload(exc), True)
    if payload is None:
        payload = {}
    return _tool_result(payload, False)


def _protocol_version(params):
    requested = params.get("protocolVersion") if isinstance(params, dict) else None
    if isinstance(requested, str) and requested in PROTOCOL_VERSIONS:
        return requested
    return DEFAULT_PROTOCOL


def _valid_id(value) -> bool:
    return value is None or isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def _handle_single(message):
    if not isinstance(message, dict):
        return _error(None, INVALID_REQUEST, "Invalid Request")
    has_id = "id" in message
    raw_id = message.get("id") if has_id else None
    if has_id and not _valid_id(raw_id):
        return _error(None, INVALID_REQUEST, "Invalid Request")
    message_id = raw_id if has_id else None
    method = message.get("method")
    if message.get("jsonrpc") != "2.0" or not isinstance(method, str) or not method:
        return _error(message_id, INVALID_REQUEST, "Invalid Request")
    if not has_id:
        return None
    if method.startswith("notifications/"):
        return _error(message_id, INVALID_REQUEST, "Invalid Request")

    if method == "initialize":
        params = message.get("params")
        if params is None:
            params = {}
        if not isinstance(params, dict):
            return _error(message_id, INVALID_PARAMS, "Invalid params")
        return _success(message_id, {
            "protocolVersion": _protocol_version(params),
            "capabilities": {"tools": {}},
            "serverInfo": dict(SERVER_INFO),
        })
    if method == "ping":
        params = message.get("params")
        if params is not None and not isinstance(params, dict):
            return _error(message_id, INVALID_PARAMS, "Invalid params")
        return _success(message_id, {})
    if method == "tools/list":
        params = message.get("params")
        if params is not None and not isinstance(params, dict):
            return _error(message_id, INVALID_PARAMS, "Invalid params")
        return _success(message_id, {"tools": json.loads(json.dumps(TOOL_DEFINITIONS))})
    if method == "tools/call":
        params = message.get("params")
        if not isinstance(params, dict):
            return _error(message_id, INVALID_PARAMS, "Invalid params")
        name = params.get("name")
        if not isinstance(name, str) or not name:
            return _error(message_id, INVALID_PARAMS, "Invalid params", "缺少工具名称")
        try:
            result = _call_tool(name, params.get("arguments"))
        except _InvalidParams as exc:
            return _error(message_id, INVALID_PARAMS, "Invalid params", str(exc))
        return _success(message_id, result)
    return _error(message_id, METHOD_NOT_FOUND, "Method not found")


def handle_message(message: dict | list) -> dict | list | None:
    """Handle one JSON-RPC object or batch array. Notifications return None."""
    if isinstance(message, list):
        if not message:
            return _error(None, INVALID_REQUEST, "Invalid Request")
        responses = []
        for item in message:
            reply = _handle_single(item)
            if reply is not None:
                responses.append(reply)
        return responses if responses else None
    return _handle_single(message)


class _StdioReader:
    def __init__(self, stream):
        self.stream = stream
        self.buffer = b""

    def _pull(self):
        if hasattr(self.stream, "read1"):
            chunk = self.stream.read1(65536)
        else:
            chunk = self.stream.read(65536)
        if not chunk:
            return False
        self.buffer += chunk
        return True

    def read_message(self):
        while True:
            if self.buffer.startswith(b"\xef\xbb\xbf"):
                self.buffer = self.buffer[3:]
            if self.buffer[:1] in (b" ", b"\t", b"\r", b"\n"):
                self.buffer = self.buffer.lstrip(b" \t\r\n")
                if not self.buffer:
                    if not self._pull():
                        return _EOF, None
                    continue
            if not self.buffer:
                if not self._pull():
                    return _EOF, None
                continue
            if self.buffer[:1] in (b"{", b"["):
                return self._read_ndjson()
            head_prefix = self.buffer[:14].lower()
            if b"content-length".startswith(head_prefix) or head_prefix.startswith(b"content-length"):
                if len(self.buffer) < 14 and b"\n" not in self.buffer:
                    if self._pull():
                        continue
                if self.buffer[:14].lower().startswith(b"content-length"):
                    return self._read_content_length()
            if b"\n" not in self.buffer:
                if len(self.buffer) > MAX_MESSAGE_BYTES:
                    self.buffer = b""
                    raise _FrameError("MCP 帧超出大小上限", "ndjson", fatal=True)
                if not self._pull():
                    bad = self.buffer.strip()
                    self.buffer = b""
                    if not bad:
                        return _EOF, None
                    return self._decode_json(bad, "ndjson"), "ndjson"
                continue
            line, _, rest = self.buffer.partition(b"\n")
            self.buffer = rest
            cleaned = line.strip(b"\r \t")
            if cleaned:
                return self._decode_json(cleaned, "ndjson"), "ndjson"

    def _read_ndjson(self):
        while b"\n" not in self.buffer:
            if len(self.buffer) > MAX_MESSAGE_BYTES:
                self.buffer = b""
                raise _FrameError("NDJSON 行超出大小上限", "ndjson", fatal=True)
            if not self._pull():
                if not self.buffer.strip():
                    self.buffer = b""
                    return _EOF, None
                line = self.buffer
                self.buffer = b""
                return self._decode_json(line.strip(), "ndjson"), "ndjson"
        line, _, self.buffer = self.buffer.partition(b"\n")
        if len(line) > MAX_MESSAGE_BYTES:
            raise _FrameError("NDJSON 行超出大小上限", "ndjson")
        line = line.strip(b"\r \t")
        if not line:
            return self.read_message()
        return self._decode_json(line, "ndjson"), "ndjson"

    def _read_content_length(self):
        while True:
            sep_at, width = self._header_end(self.buffer)
            if sep_at is not None:
                break
            if len(self.buffer) > 16384:
                self.buffer = b""
                raise _FrameError("Content-Length 帧头超出大小上限", "content-length", fatal=True)
            if not self._pull():
                self.buffer = b""
                raise _FrameError("Content-Length 帧头不完整", "content-length", fatal=True)
        header = self.buffer[:sep_at].decode("ascii", "replace")
        start = sep_at + width
        try:
            length = self._content_length(header)
        except _FrameError:
            self.buffer = self.buffer[start:]
            raise
        while len(self.buffer) < start + length:
            if not self._pull():
                self.buffer = b""
                raise _FrameError("Content-Length 正文不完整", "content-length", fatal=True)
        body = self.buffer[start:start + length]
        self.buffer = self.buffer[start + length:]
        return self._decode_json(body, "content-length"), "content-length"

    @staticmethod
    def _header_end(buffer):
        rn = buffer.find(b"\r\n\r\n")
        nn = buffer.find(b"\n\n")
        if rn == -1 and nn == -1:
            return None, 0
        if rn == -1:
            return nn, 2
        if nn == -1 or rn <= nn:
            return rn, 4
        return nn, 2

    @staticmethod
    def _content_length(header):
        length = None
        for line in header.replace("\r\n", "\n").split("\n"):
            if ":" not in line:
                continue
            name, value = line.split(":", 1)
            if name.strip().lower() != "content-length":
                continue
            try:
                length = int(value.strip())
            except ValueError as exc:
                raise _FrameError("Content-Length 不是整数", "content-length", fatal=True) from exc
        if length is None or length < 0:
            raise _FrameError("缺少 Content-Length", "content-length", fatal=True)
        if length > MAX_MESSAGE_BYTES:
            raise _FrameError("Content-Length 超出上限", "content-length", fatal=True)
        return length

    @staticmethod
    def _decode_json(body, framing):
        try:
            message = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise _FrameError("JSON 解析失败", framing) from exc
        return message


def _encode(payload, framing):
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if framing == "content-length":
        return f"Content-Length: {len(body)}\r\n\r\n".encode("ascii") + body
    return body + b"\n"


def _write(stdout, payload, framing):
    stdout.write(_encode(payload, framing))
    stdout.flush()


def serve(stdin=None, stdout=None) -> None:
    """Serve until stdin reaches EOF. Defaults to the process stdio buffers."""
    reader = _StdioReader(sys.stdin.buffer if stdin is None else stdin)
    output = sys.stdout.buffer if stdout is None else stdout
    while True:
        try:
            message, framing = reader.read_message()
        except _FrameError as exc:
            _log(f"PCB Doctor MCP 帧错误：{exc}")
            _write(output, _error(None, PARSE_ERROR, "Parse error", str(exc)), exc.framing)
            if exc.fatal:
                return
            continue
        if message is _EOF:
            return
        framing = framing or "ndjson"
        try:
            response = handle_message(message)
        except Exception as exc:
            _log(f"PCB Doctor MCP 处理消息失败：{exc}")
            message_id = (
                message.get("id")
                if isinstance(message, dict) and "id" in message and _valid_id(message.get("id"))
                else None
            )
            response = _error(message_id, INTERNAL_ERROR, "Internal error")
        if response is not None:
            _write(output, response, framing)


def main() -> int:
    try:
        serve()
    except BrokenPipeError:
        return 0
    except Exception as exc:
        _log(f"PCB Doctor MCP 服务异常退出：{exc}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
