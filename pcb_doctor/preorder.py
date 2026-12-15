"""One-shot pre-order gate: Gerber archive, CPL cleanup, and merged report.

The module is stdlib-only (Python 3.9+) and does not modify the source project.
Gerber bytes stay inside ``zipfile``; cleaned pick-and-place files are written
only after ``clean_cpl(..., approve=True)`` and only outside the source tree.
"""

from __future__ import annotations

import hashlib
import io
import os
import re
import struct
import tempfile
import zipfile
from pathlib import Path

from . import EvidenceError, bom_items
from .gerber_binding import probe_checks
from .gerber_geometry import layer_label, parse_gerber
from .order_bom import COMPARED_FIELDS, check_order_bom
from .order_trace import evaluate_intent, evaluate_order_intent, trace_order, validate_intent
from .pack_check import check_parsed_pack, check_production_pack, parse_cpl_bytes
from .placement_compare import compare_reference_placements
from .pcb_sync import check_inspected_pcb, inspect_project_pcb, is_process_mark
from .repair import read_json, schematic_digest
from .rules import audit


GERBER_RULE_ID = "R-GERBER-PACK"
PREORDER_SCHEMA = "pcb-doctor/report/v2"

MAX_MEMBER_BYTES = 16 * 1024 * 1024
MAX_TOTAL_BYTES = 64 * 1024 * 1024
MAX_ARCHIVE_BYTES = MAX_TOTAL_BYTES
MAX_CENTRAL_DIR_BYTES = 16 * 1024 * 1024
MAX_MEMBERS = 4096

_ALLOWED_COMPRESS_TYPES = (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED)
_DRILL_TOOL_RE = re.compile(rb"T0*\d+[^\r\n]*C\d")
_DRILL_HIT_RE = re.compile(rb"(?m)^[ \t]*[XY][+-]?\d")
_STANDARD_REF = "RS-274X / Excellon；嘉立创 EDA、KiCad 与 Altium 的常规 Gerber 文件名"

# ``TopSolderMaskLayer`` contains the letters top and layer, but it is not the
# copper layer. Require ``top`` + optional separator + ``layer`` as one token.
_TOP_LAYER = re.compile(r"(^|[^a-z0-9])top[._-]?layer([^a-z0-9]|$)")
_BOTTOM_LAYER = re.compile(r"(^|[^a-z0-9])bottom[._-]?layer([^a-z0-9]|$)")

_ROLE_ORDER = (
    ("top-cu", "GERBER-TOP-CU", "顶层铜皮", True, "gerber"),
    ("bot-cu", "GERBER-BOT-CU", "底层铜皮", True, "gerber"),
    ("top-mask", "GERBER-TOP-MASK", "顶层阻焊", True, "gerber"),
    ("bot-mask", "GERBER-BOT-MASK", "底层阻焊", True, "gerber"),
    ("outline", "GERBER-OUTLINE", "板框", True, "gerber"),
    ("drill", "GERBER-DRILL", "钻孔", True, "drill"),
    ("top-silk", "GERBER-TOP-SILK", "顶层丝印", False, "gerber"),
)


class _ArchiveIssue(Exception):
    def __init__(self, status: str, message: str, evidence: dict | None = None):
        super().__init__(message)
        self.status = status
        self.message = message
        self.evidence = evidence or {}


def check_gerber_archive(gerber_path, *, pcb_data=None) -> dict:
    """Check ZIP structure and, when available, the selected native PCB evidence."""
    try:
        path = Path(gerber_path)
    except TypeError:
        return _gerber_report([_archive_check("unknown", "Gerber 路径无效。")])
    try:
        receipt = {"path": str(path)}
        members = _read_archive(path, receipt)
    except _ArchiveIssue as issue:
        hint = "重新导出未加密、路径安全且体积在限制内的 Gerber ZIP。"
        return _gerber_report([
            _archive_check(issue.status, issue.message, evidence=issue.evidence, hint=hint),
        ], path)
    checks = [_role_check(role, members) for role in _ROLE_ORDER]
    if pcb_data is not None:
        checks.append(_stack_check(members, pcb_data))
        titles = {"GERBER-BOARD": "飞针表与 PCB 的关联", "GERBER-PADS": "外层铜焊盘位置",
                  "GERBER-CONTOUR": "板框与开槽轮廓", "GERBER-PTH": "镀通孔位置和孔径"}
        for key, (status, message, evidence) in probe_checks(members, pcb_data).items():
            check = _gerber_check(key, titles[key], status, message, evidence=evidence,
                                  hint="从同一版 PCB 重新导出完整的嘉立创 Gerber 和飞针表。")
            check["standardRef"] = "同版 PCB 的原生放置、飞针表、板框与镀通孔。坐标与尺寸逐项容差 0.001 mm。"
            checks.append(check)
    report = _gerber_report(checks, path)
    report["receipt"] = receipt
    return report


def _stack_check(members, pcb):
    layers = pcb.get("innerCopperLayers")
    inner = [(int(role[6:]), member) for member in members for role in member["roles"]
             if role.startswith("inner-")]
    actual = sorted(n for n, _ in inner)
    expected = list(range(1, len(layers) + 1)) if layers is not None else None
    invalid = [m["name"] for n, m in inner if not _content_ok(m["data"], "gerber")
               or layer_label(m["data"]) not in ("", f"InnerLayer{n}")]
    if expected is None:
        status, message = "unknown", "PCB 未提供可识别的内铜启用状态。"
    elif expected != actual or invalid:
        status, message = "fail", f"PCB 要求的内铜序号为 {expected}，ZIP 中为 {actual}，异常文件 {invalid}。"
    else:
        status, message = "pass", f"PCB 启用 {len(expected) + 2} 层铜，内铜文件数量、序号与格式一致。"
    return _gerber_check("GERBER-STACK", "PCB 层叠与内铜文件", status, message,
                         evidence={"enabledLayerIds": layers, "expected": expected,
                                   "actual": actual, "invalidFiles": invalid},
                         hint="核对 PCB 层叠，重新导出全部 .G1 至 .Gn 内铜文件。")


def clean_cpl(evidence, cpl_path, out_path, *, approve=False, project_path=None, pcb_name=None,
              protected_paths=()) -> dict:
    """Preview or write a CPL with DNP leaks and non-BOM ghost rows removed.

    ``approve=False`` never creates or truncates ``out_path``. Invalid evidence,
    a broken CPL, or an unsafe destination returns without writing.
    """
    approve = bool(approve)
    try:
        source = Path(cpl_path)
        destination = Path(out_path)
    except TypeError as exc:
        return _halt(approve, f"贴片坐标路径无效：{exc}")
    if source.is_symlink():
        return _halt(approve, "贴片坐标源文件不能是符号链接。")
    all_protected = [source] + [p for p in (protected_paths or ()) if p is not None]
    resolved_dest, guard = validate_output_path(
        destination, protected_paths=all_protected, project_path=project_path,
    )
    if guard:
        return _halt(approve, guard)
    if resolved_dest.exists():
        return _halt(approve, "输出文件已存在，请为清洗结果指定新路径。")

    try:
        raw = source.read_bytes()
    except OSError as exc:
        return _halt(approve, f"无法读取贴片坐标文件：{exc.strerror or exc}")
    digest = hashlib.sha256(raw).hexdigest()
    try:
        encoding, text = _decode_cpl(raw)
        parsed = parse_cpl_bytes(raw)
        effective, omitted = _assembly_sets(evidence)
    except EvidenceError as exc:
        encoding = ""
        try:
            encoding, _text = _decode_cpl(raw)
        except EvidenceError:
            encoding = ""
        return _halt(approve, str(exc), sourceSha256Before=digest, encoding=encoding)
    if any(not row["ok"] for row in parsed["rows"]):
        return _halt(
            approve, "贴片坐标含非法坐标或无法解析的数据行，拒绝清洗。",
            sourceSha256Before=digest, encoding=encoding,
        )

    pcb_data, inspect_error = _load_pcb(project_path, pcb_name)
    if inspect_error:
        return _halt(approve, f"无法确认 PCB 放置及工艺标记，{inspect_error}", sourceSha256Before=digest)
    removed, remove_lines = _rows_to_remove(parsed["rows"], effective, omitted, pcb_data)
    kept_count = len(parsed["rows"]) - len(removed)
    duplicates = _kept_duplicates(parsed["rows"], removed)
    if duplicates:
        shown = "、".join(duplicates)
        return _halt(
            approve, f"删除目标行后仍有重复位号：{shown}，无法安全清洗。",
            sourceSha256Before=digest, encoding=encoding, keptCount=kept_count, removedRows=removed,
        )
    if not removed:
        message = _idle_message(evidence, source, pcb_data, inspect_error)
        return _halt(
            approve, message, sourceSha256Before=digest, encoding=encoding, keptCount=kept_count,
        )

    context = {"sourceSha256Before": digest, "encoding": encoding,
               "keptCount": kept_count, "removedRows": removed}
    try:
        payload = _encode_cpl(encoding, _drop_lines(text, remove_lines))
        candidate = parse_cpl_bytes(payload)
        after = check_parsed_pack(evidence, candidate, destination, pcb_data=pcb_data)
    except (EvidenceError, ValueError, TypeError) as exc:
        return _halt(approve, f"清洗候选文件无法复检，{exc}", **context)
    context["afterReport"] = after
    if after["status"] != "pass":
        return _halt(approve, "移除目标行后仍有异常或未核验项，未写出文件。", **context)
    if not approve:
        return dict(context, status="dry-run", preconditionsPassed=True, message=_preview_message(removed))

    def verify_source():
        if source.is_symlink() or hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise EvidenceError("源贴片坐标已变化，拒绝写入。")

    try:
        atomic_write_bytes(destination, payload, protected_paths=all_protected, project_path=project_path,
                           suffix=".csv", exclusive=True, before_publish=verify_source)
    except (OSError, EvidenceError, ValueError, RuntimeError) as exc:
        return _halt(True, f"写入清洗后的贴片坐标失败，{exc}", **context)
    shown = "、".join(item["designator"] for item in removed)
    return dict(context, status="pass", preconditionsPassed=True,
                message=f"移除 {len(removed)} 行（{shown}）后复检通过，已新建坐标文件。",
                sourceSha256After=digest, sourceUnchanged=True,
                outputSha256=hashlib.sha256(payload).hexdigest(), outputPath=str(destination))


def _source_digest(evidence, project_path):
    expected = evidence.get("schematicSha256") if isinstance(evidence, dict) else None
    if expected is None or expected == "":
        return "unprovided", None
    if project_path is None:
        return "not-requested", None
    try:
        actual = schematic_digest(Path(project_path).parent)
    except OSError:
        actual = None
    if actual == expected:
        return "matched", None
    state = "mismatch" if actual else "unavailable"
    return state, {
        "id": "SCH-SOURCE-DIGEST", "ruleId": "R-PCB-SYNC", "category": "pcb-sync",
        "title": "原理图源文件摘要", "severity": "critical", "status": "fail" if actual else "unknown",
        "target": {}, "evidence": {"expected": expected, "actual": actual},
        "message": "工程原理图与取证时的摘要不一致。" if actual else "无法读取工程原理图以核验摘要。",
        "standardRef": "EasyEDA .esch2 SHA-256", "fixable": False,
        "fixHint": "请从当前工程重新导出原理图证据。",
    }


def _root_causes(checks, origins):
    """Group related findings without changing the checks used for scoring."""
    groups = {}
    for index, check in enumerate(checks):
        if check["status"] == "pass":
            continue
        ref = check["target"].get("designator")
        key = ("designator", ref) if ref else ("category", check["category"])
        stage = origins[index] if index < len(origins) else "order-review"
        groups.setdefault(key, []).append((stage, check))
    causes = []
    for (field, value), items in groups.items():
        findings = [c for _, c in items]
        status = _strictest(c["status"] for c in findings)
        severity = max((c["severity"] for c in findings), key=("info", "warning", "critical").index)
        causes.append({
            field: value, "status": status, "severity": severity,
            "triggeredCheckIds": [c["id"] for c in findings],
            "stages": list(dict.fromkeys(stage for stage, _ in items)),
            "fixable": any(c["fixable"] for c in findings),
            "summary": next(c["message"] for c in findings if c["status"] == status),
        })
    return causes


def run_preorder(evidence, *, project_path=None, cpl_path=None, gerber_path=None,
                 connector=None, ground="GND", pcb_name=None, bom_path=None,
                 compare_variants=(), reference_cpl=None, intent=None, require_full=False) -> dict:
    """Run audit plus the optional sync, CPL, and Gerber stages as one report."""
    stages = {}
    checks = []
    origins = []

    def add_stage(name, report):
        stages[name] = _stage_view(report)
        for check in report["checks"]:
            checks.append(check)
            origins.append(name)

    files = {}
    bom_payload = parsed = bom_report = pack_report = None
    if isinstance(intent, (str, Path)):
        intent = read_json(intent)
    if intent is not None:
        validate_intent(intent)
    if compare_variants and (bom_path is None or cpl_path is None):
        raise EvidenceError("变体对照需要实际发单 BOM 与实际贴片坐标。")
    if reference_cpl is not None and cpl_path is None:
        raise EvidenceError("参考坐标需要与实际贴片坐标配对。")
    audit_report = audit(evidence, connector=connector, ground=ground,
                         rail_voltages=intent.get("railVoltages") if intent else None,
                         external_pullups=intent.get("externalPullups") if intent else None)
    add_stage("audit", audit_report)
    digest_state, digest_check = _source_digest(evidence, project_path)

    pcb_data = None
    inspect_error = None
    if project_path is not None:
        pcb_data, inspect_error = _load_pcb(project_path, pcb_name)
        sync_report = check_inspected_pcb(evidence, pcb_data, inspect_error=inspect_error)
        if digest_check:
            sync_report = _with_checks(sync_report, [*sync_report["checks"], digest_check])
        add_stage("pcb-sync", sync_report)

    if bom_path is not None:
        bom_payload = _capture_order_file(bom_path, files, "bom")
        bom_report = check_order_bom(evidence, bom_payload, pcb_data=pcb_data)
        files["bom"]["comparedFields"] = ["Designator", "Quantity", *COMPARED_FIELDS]
        add_stage("order-bom", _with_checks(bom_report, bom_report["checks"]))

    if cpl_path is not None:
        parsed, parse_error = _capture_cpl(cpl_path, files, "cpl")
        pack_report = check_parsed_pack(evidence, parsed, cpl_path, cpl_error=parse_error, pcb_data=pcb_data)
        pack_checks = list(pack_report.get("checks") or [])
        if inspect_error:
            pack_checks.append(_inspect_check(inspect_error))
            pack_report = _with_checks(pack_report, pack_checks)
        add_stage("pack-check", pack_report)

    if reference_cpl is not None:
        if Path(cpl_path).exists() and Path(reference_cpl).exists() and Path(cpl_path).samefile(reference_cpl):
            raise EvidenceError("出货与参考坐标指向同一文件。请选择独立保存的基准导出。")
        reference, reference_error = _capture_cpl(reference_cpl, files, "referenceCpl")
        geometry = compare_reference_placements(parsed, reference)
        if parse_error or reference_error:
            geometry["checks"][0]["message"] = parse_error or reference_error
        add_stage("placement-centers", _with_checks(geometry, geometry["checks"]))
        stages["placement-centers"]["status"] = geometry["status"]
        stages["placement-centers"]["coverage"] = geometry["coverage"]

    if gerber_path is not None:
        gerber_report = check_gerber_archive(gerber_path, pcb_data=pcb_data)
        files["gerber"] = gerber_report.get("receipt", {"path": str(gerber_path),
                                                         "error": gerber_report["checks"][0]["message"]})
        add_stage("gerber", gerber_report)

    report = _identity(audit_report)
    repair_plan = audit_report["repairPlan"]
    trace = None
    if compare_variants:
        trace = trace_order(evidence, compare_variants, bom_payload=bom_payload, parsed_cpl=parsed,
                            target_design=audit_report, target_bom=bom_report,
                            connector=connector, ground=ground, intent=intent, pcb_data=pcb_data)
        report["orderTrace"] = trace
        checks.append(_decision_check("TRACE", "订单变体对照", trace["status"], trace["message"],
                                      {"classification": trace["classification"]}))
    if intent is not None:
        design_intent = evaluate_intent(intent, evidence, audit_report)
        protected = set(intent.get("mustOmit", []))
        blocked = [action for action in repair_plan["actions"] if action["designator"] in protected]
        if blocked or (design_intent["status"] == "unknown" and repair_plan["actions"]):
            # A plan is applied as a unit. Preserve the alternatives for explanation only.
            design_intent["blockedRepairs"] = blocked or repair_plan["actions"]
            repair_plan = dict(repair_plan, applicable=False, actions=[])
            checks = [dict(item, fixable=False, fixHint="请先解决场景约束，再重新生成修复计划。")
                      if item.get("fixable") else item for item in checks]
        report["intent"] = design_intent
        conflicts = [item["key"] for item in design_intent["requirements"] if item["status"] != "pass"]
        message = "所选设计快照满足场景要求。" if not conflicts else "所选设计快照需复核：" + "、".join(conflicts)
        checks.append(_decision_check("INTENT", "所选设计 · " + intent["name"], design_intent["status"], message,
                                      {"requirements": design_intent["requirements"]}))
        if bom_path is not None or cpl_path is not None:
            match = None
            if trace and trace["classification"] in ("target", "other-variant"):
                match = next(r["intent"] for r in trace["candidates"] if r["bom"] == r["cpl"] == "pass")
            elif not trace and bom_report and bom_report["status"] == "pass" and pack_report:
                population_checks = [c for c in pack_report["checks"]
                                     if c["ruleId"] not in ("R-CPL-PLACEMENT", "R-CPL-PCB-CENTER")]
                if population_checks and all(c["status"] == "pass" for c in population_checks):
                    match = design_intent
            shipment = evaluate_order_intent(design_intent, bom_payload, parsed, match)
            report["orderIntent"] = shipment
            unresolved = [r["key"] for r in shipment["requirements"] if r["status"] != "pass"]
            message = "发单文件与场景要求相符。" if not unresolved else "发单文件需复核：" + "、".join(unresolved)
            checks.append(_decision_check("SHIPMENT-INTENT", "待发订单 · " + intent["name"],
                                          shipment["status"], message, {"requirements": shipment["requirements"]}))
    if trace and trace["classification"] != "target":
        hold = "请先确认生产目标并核对订单文件，再重新生成修复建议。"
        repair_plan = dict(repair_plan, applicable=False, actions=[], holdReason=hold)
        independent = {"R-GERBER-PACK", "R-CPL-PLACEMENT", "R-CPL-CENTER", "R-CPL-PCB-CENTER"}
        checks = [dict(c, fixable=False, fixHint=hold)
                  if c["ruleId"] not in independent and c["status"] != "pass" and (c["fixHint"] or c["fixable"])
                  else c for c in checks]
    report["orderFiles"] = files

    def scope(stage, *, rule=None, identifier=None):
        if "pcb-sync" not in stages or stage not in stages:
            return "not-requested"
        return _strictest(c["status"] for c in checks if c["ruleId"] == rule or c["id"] == identifier)

    report["verificationScope"] = {
        "schematicDigest": digest_state,
        "shipmentBom": stages.get("order-bom", {}).get("status", "not-requested"),
        "shipmentCpl": stages.get("pack-check", {}).get("status", "not-requested"),
        "referencePlacement": stages.get("placement-centers", {}).get("status", "not-requested"),
        "pcbOrientation": scope("pack-check", rule="R-CPL-PLACEMENT"),
        "pcbCenters": scope("pack-check", rule="R-CPL-PCB-CENTER"),
        "gerberIdentity": scope("gerber", identifier="GERBER-BOARD"),
        "gerberCopperPads": scope("gerber", identifier="GERBER-PADS"),
        "gerberStack": scope("gerber", identifier="GERBER-STACK"),
        "gerberContour": scope("gerber", identifier="GERBER-CONTOUR"),
        "gerberPlatedHoles": scope("gerber", identifier="GERBER-PTH"),
        "referencePlacementFields": ["Designator", "Mid X", "Mid Y", "Layer", "Rotation"]
                                    if reference_cpl is not None else [],
    }
    required_stages = ("audit", "pcb-sync", "order-bom", "pack-check", "gerber")
    missing = [stage for stage in required_stages if stage not in stages]
    required_scope = ("pcbOrientation", "pcbCenters", "gerberIdentity", "gerberCopperPads",
                      "gerberStack", "gerberContour", "gerberPlatedHoles")
    unmet = [k for k in required_scope if report["verificationScope"][k] != "pass"]
    stage_status = _strictest(item["status"] for item in stages.values())
    if require_full and (missing or (unmet and stage_status == "pass")):
        message = "缺少发单核验阶段：" + "、".join(missing) if missing else "未能完成核验：" + "、".join(unmet)
        checks.append(_decision_check("COVERAGE", "发单证据完整性", "unknown", message,
                                      {"missingStages": missing, "unverifiedScope": unmet}))
    unique = _unique_checks(checks)
    check_status, score, summary = _score(unique)
    status = _strictest((stage_status, check_status))
    report.update(
        schema=PREORDER_SCHEMA,
        status=status,
        healthScore=score,
        summary=summary,
        checks=unique,
        rootCauses=_root_causes(unique, origins),
        stages=stages,
        repairPlan=repair_plan,
        requireFull=require_full,
        completeness="partial" if missing else "full",
        missingStages=missing,
        orderVerified=not missing and status == "pass" and not unmet,
    )
    return report


def _decision_check(kind, title, status, message, evidence):
    return {"id": f"ORDER-{kind}", "ruleId": f"R-ORDER-{kind}", "title": title, "status": status,
            "severity": "critical", "category": "order-review", "message": message, "evidence": evidence,
            "target": {}, "standardRef": "用户提供的场景要求和同版工程候选快照",
            "fixable": False, "fixHint": ""}


def _capture_order_file(path, files, role):
    receipt = {"path": str(path)}
    files[role] = receipt
    try:
        data = Path(path).read_bytes()
    except OSError as exc:
        receipt["error"] = str(exc)
        return b""
    receipt.update(sha256=hashlib.sha256(data).hexdigest(), bytes=len(data))
    return data


def _capture_cpl(path, files, role):
    data = _capture_order_file(path, files, role)
    try:
        return parse_cpl_bytes(data), ""
    except EvidenceError as exc:
        return None, files[role].get("error", str(exc))


def _gerber_report(checks: list[dict], path: Path | None = None) -> dict:
    if not checks:
        checks = [_archive_check("unknown", "没有可核验的 Gerber 检查项。")]
    status, score, summary = _score(checks)
    report = {
        "schema": PREORDER_SCHEMA,
        "project": "",
        "schematic": "",
        "variant": "",
        "edaVersion": "",
        "bomSource": "",
        "status": status,
        "healthScore": score,
        "summary": summary,
        "checks": checks,
        "gerberFile": str(path) if path is not None else "",
    }
    return report


def _archive_check(status: str, message: str, *, evidence: dict | None = None, hint: str = "") -> dict:
    return _gerber_check(
        "GERBER-ARCHIVE", "Gerber 压缩包", status, message,
        severity="critical", evidence=evidence, hint=hint or "提供可读且未加密的 Gerber ZIP。",
    )


def _gerber_check(identifier, title, status, message, *, severity="critical", evidence=None, hint=""):
    return {
        "id": identifier,
        "ruleId": GERBER_RULE_ID,
        "category": "gerber-pack",
        "title": title,
        "severity": severity,
        "status": status,
        "target": {},
        "message": message,
        "evidence": evidence or {},
        "standardRef": _STANDARD_REF,
        "fixable": False,
        "fixHint": hint if status != "pass" else "",
    }


def _inspect_eocd(data: bytes) -> None:
    """Inspect ZIP End-of-Central-Directory before ZipFile loads metadata."""
    tail = data[-65557:]
    pos = tail.rfind(b"PK\x05\x06")
    if pos < 0 or pos + 22 > len(tail):
        return
    total_entries = struct.unpack_from("<H", tail, pos + 10)[0]
    cd_size = struct.unpack_from("<I", tail, pos + 12)[0]
    if total_entries != 0xFFFF and total_entries > MAX_MEMBERS:
        raise _ArchiveIssue("unknown", f"ZIP 成员超过 {MAX_MEMBERS} 个，拒绝清点。")
    if cd_size != 0xFFFFFFFF and cd_size > MAX_CENTRAL_DIR_BYTES:
        raise _ArchiveIssue(
            "fail", "ZIP 中央目录体积超过安全上限，拒绝打开。",
            {"limitBytes": MAX_CENTRAL_DIR_BYTES},
        )


def _read_archive(path: Path, receipt: dict) -> list[dict]:
    try:
        if not path.is_file():
            raise _ArchiveIssue("unknown", "找不到 Gerber 压缩包，或路径不是文件。")
        size = path.stat().st_size
        if size == 0:
            raise _ArchiveIssue("unknown", "Gerber 压缩包为空。")
        if size > MAX_ARCHIVE_BYTES:
            raise _ArchiveIssue(
                "fail", "Gerber 压缩包体积超过 64 MiB 上限，拒绝打开。",
                {"limitBytes": MAX_ARCHIVE_BYTES},
            )
    except _ArchiveIssue:
        raise
    except OSError as exc:
        raise _ArchiveIssue("unknown", f"无法读取 Gerber 压缩包：{exc.strerror or exc}") from exc
    try:
        with path.open("rb") as stream:
            data = stream.read(MAX_ARCHIVE_BYTES + 1)
        if len(data) != size:
            raise _ArchiveIssue("unknown", "读取时 Gerber 压缩包大小发生变化。")
        receipt.update(sha256=hashlib.sha256(data).hexdigest(), bytes=size)
        _inspect_eocd(data)
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            infos = archive.infolist()
            if len(infos) > MAX_MEMBERS:
                raise _ArchiveIssue("unknown", f"ZIP 成员超过 {MAX_MEMBERS} 个，拒绝清点。")
            _reject_hostile_metadata(infos)
            loaded = []
            consumed = 0
            for info in infos:
                if info.is_dir() or _ignored_member(info.filename):
                    continue
                roles = _classify(_basename(info.filename))
                if not roles:
                    continue
                payload = _read_member(archive, info)
                consumed += len(payload)
                if consumed > MAX_TOTAL_BYTES:
                    raise _ArchiveIssue(
                        "fail", "ZIP 解压体积超过 64 MiB 上限，拒绝继续解压。",
                        {"limitBytes": MAX_TOTAL_BYTES},
                    )
                loaded.append({"name": info.filename, "data": payload, "roles": roles})
            return loaded
    except _ArchiveIssue:
        raise
    except zipfile.BadZipFile as exc:
        raise _ArchiveIssue("unknown", "不是有效的 ZIP 压缩包。") from exc
    except zipfile.LargeZipFile as exc:
        raise _ArchiveIssue("unknown", "ZIP 声明的体积异常，拒绝解压。") from exc
    except RuntimeError as exc:
        raise _ArchiveIssue("unknown", f"ZIP 无法读取：{exc}") from exc
    except OSError as exc:
        raise _ArchiveIssue("unknown", f"无法读取 Gerber 压缩包：{exc.strerror or exc}") from exc


def _reject_hostile_metadata(infos: list[zipfile.ZipInfo]) -> None:
    total = 0
    for info in infos:
        name = info.filename
        if _is_zip_slip(name):
            raise _ArchiveIssue(
                "fail", f"ZIP 成员路径越界（{name}），拒绝解压。", {"member": name},
            )
        if info.flag_bits & 0x1:
            raise _ArchiveIssue(
                "unknown", f"ZIP 成员已加密（{name}），无法核验 Gerber 内容。", {"member": name},
            )
        mode = (info.external_attr >> 16) & 0xFFFF
        if mode and stat_is_link(mode):
            raise _ArchiveIssue(
                "fail", f"ZIP 包含符号链接成员（{name}），拒绝解压。", {"member": name},
            )
        if not info.is_dir() and info.compress_type not in _ALLOWED_COMPRESS_TYPES:
            raise _ArchiveIssue(
                "fail",
                f"ZIP 成员 {name} 使用不受支持的压缩算法（method={info.compress_type}，仅允许 Stored/Deflate），拒绝解压。",
                {"member": name},
            )
        size = info.file_size
        if size < 0 or size > MAX_MEMBER_BYTES:
            raise _ArchiveIssue(
                "fail",
                f"成员 {name} 声明的解压大小超过 16 MiB 上限，拒绝解压。",
                {"member": name, "declaredBytes": size, "limitBytes": MAX_MEMBER_BYTES},
            )
        total += size
        if total > MAX_TOTAL_BYTES:
            raise _ArchiveIssue(
                "fail", "ZIP 声明的解压总体积超过 64 MiB 上限，拒绝解压。",
                {"declaredBytes": total, "limitBytes": MAX_TOTAL_BYTES},
            )


def stat_is_link(mode: int) -> bool:
    return (mode & 0o170000) == 0o120000


def _read_member(archive: zipfile.ZipFile, info: zipfile.ZipInfo) -> bytes:
    chunks = []
    total = 0
    try:
        with archive.open(info, "r") as handle:
            while True:
                block = handle.read(64 * 1024)
                if not block:
                    break
                total += len(block)
                if total > MAX_MEMBER_BYTES:
                    raise _ArchiveIssue(
                        "fail", f"成员 {info.filename} 解压后超过 16 MiB 上限，拒绝继续解压。",
                        {"member": info.filename, "limitBytes": MAX_MEMBER_BYTES},
                    )
                chunks.append(block)
    except _ArchiveIssue:
        raise
    except RuntimeError as exc:
        raise _ArchiveIssue("unknown", f"ZIP 成员无法读取（{info.filename}）：{exc}") from exc
    except zipfile.BadZipFile as exc:
        raise _ArchiveIssue("unknown", f"ZIP 成员损坏（{info.filename}）。") from exc
    return b"".join(chunks)


def _is_zip_slip(name: str) -> bool:
    if not isinstance(name, str) or not name or "\x00" in name:
        return True
    if name.startswith(("/", "\\")) or name.startswith("//"):
        return True
    if re.match(r"^[A-Za-z]:", name):
        return True
    parts = re.split(r"[\\/]", name)
    return any(part == ".." for part in parts)


def _ignored_member(name: str) -> bool:
    normalized = name.replace("\\", "/")
    if normalized.startswith("__MACOSX/"):
        return True
    base = _basename(normalized)
    return base in {".DS_Store", "Thumbs.db"} or base.startswith("._")


def _basename(name: str) -> str:
    return name.replace("\\", "/").rsplit("/", 1)[-1]


def _classify(basename: str) -> set[str]:
    """Map one archive member name to at most one fabrication role.

    A known Gerber/Excellon extension wins over fuzzy layer words, so
    ``TopSolderMaskLayer.GTS`` stays a solder-mask file. Ambiguous fuzzy names
    matching multiple layers are rejected rather than satisfying multiple roles.
    """
    name = basename.lower()
    extension = name.rsplit(".", 1)[-1] if "." in name else ""
    if name == "flyingprobetesting.json":
        return {"probe"}
    if re.fullmatch(r"g\d{1,3}", extension):
        return {f"inner-{int(extension[1:])}"}
    if extension == "gtl":
        return {"top-cu"}
    if extension == "gbl":
        return {"bot-cu"}
    if extension == "gts":
        return {"top-mask"}
    if extension == "gbs":
        return {"bot-mask"}
    if extension == "gto":
        return {"top-silk"}
    if extension in {"gko", "gm1"}:
        return {"outline"}
    if extension in {"drl", "xln"} or (extension == "txt" and "drill" in name):
        return {"drill"}
    roles = set()
    if "f_cu" in name or _TOP_LAYER.search(name):
        roles.add("top-cu")
    if "b_cu" in name or _BOTTOM_LAYER.search(name):
        roles.add("bot-cu")
    if "f_mask" in name:
        roles.add("top-mask")
    if "b_mask" in name:
        roles.add("bot-mask")
    if "edge_cuts" in name or "boardoutline" in name:
        roles.add("outline")
    if "f_silk" in name:
        roles.add("top-silk")
    return roles if len(roles) == 1 else set()


def _role_check(spec: tuple, members: list[dict]) -> dict:
    role, identifier, title, required, kind = spec
    matched = [item for item in members if role in item["roles"]]
    names = [item["name"] for item in matched]
    evidence = {"files": names, "bytes": sum(len(item["data"]) for item in matched)}
    if len(matched) > 1 and role != "drill":
        return _gerber_check(identifier, title, "unknown", f"{title}有多个候选，无法确认要生产的文件。",
                             evidence=evidence, hint="请只保留同一块板的唯一一份图层文件。")
    if not matched:
        if required:
            return _gerber_check(
                identifier, title, "fail", _missing_message(role),
                evidence=evidence, hint=_role_hint(role),
            )
        return _gerber_check(
            identifier, title, "fail",
            "缺少可选的顶层丝印（.gto 或文件名包含 f_silk）。工厂可能没有丝印字符。",
            severity="warning", evidence=evidence,
            hint="如需丝印，补上顶层丝印 Gerber 后重新打包。",
        )
    expected_label = {"top-cu": "TopLayer", "bot-cu": "BottomLayer", "top-mask": "TopSolderMaskLayer",
                      "bot-mask": "BottomSolderMaskLayer", "outline": "BoardOutlineLayer",
                      "top-silk": "TopSilkscreenLayer"}.get(role)
    is_easyeda_native = b"G04 EasyEDA Pro " in matched[0]["data"]
    if expected_label and is_easyeda_native:
        actual_label = layer_label(matched[0]["data"])
        if actual_label != expected_label:
            return _gerber_check(identifier, title, "fail" if actual_label else "unknown",
                                 f"{title}的文件名与原生图层标记无法对应。",
                                 evidence=dict(evidence, expectedLayer=expected_label, actualLayer=actual_label),
                                 hint="核对图层名称、面别与导出文件，重新打包。")
    # General Gerber artwork can be drawn without flashes. Native EasyEDA
    # outer copper must also supply pad evidence, even in an archive-only check.
    native_copper = role in ("top-cu", "bot-cu") and is_easyeda_native
    bad = [item["name"] for item in matched
           if not _content_ok(item["data"], kind, require_flash=native_copper)]
    if bad:
        shown = "、".join(bad)
        if kind == "drill":
            detail = f"{title}文件 {shown} 为空或不是有效的 Excellon 钻孔文件（需同时含 M48、INCH/METRIC 与 M30/M00）。"
        else:
            detail = f"{title}文件 {shown} 为空、缺少图形指令或不是有效的 RS-274X Gerber（需含 %FS、%MO、绘图指令与 M02*）。"
        return _gerber_check(
            identifier, title, "fail", detail,
            severity="critical" if required else "warning",
            evidence=dict(evidence, invalidFiles=bad),
            hint="重新从 EDA 导出该层，不要用空文件、仅结束标记或普通文本改后缀。",
        )
    if kind == "drill" and not any(_drill_has_holes(item["data"]) for item in matched):
        shown = "、".join(names)
        return _gerber_check(
            identifier, title, "fail",
            f"{title}文件 {shown} 缺少有效钻刀定义或钻孔坐标，疑似空钻孔文件。",
            severity="critical",
            evidence=dict(evidence, invalidFiles=names),
            hint="重新从 EDA 导出含有效钻刀与孔位的 Excellon 钻孔文件。",
        )
    shown = "、".join(names)
    if kind == "drill":
        message = f"已找到{title}文件 {shown}，且包含有效 Excellon 头部与孔位数据。"
    else:
        message = f"已找到{title} {shown}，且包含有效 RS-274X 头部、图形与结束标记。"
    return _gerber_check(identifier, title, "pass", message, severity="info" if not required else "critical", evidence=evidence)


def _missing_message(role: str) -> str:
    text = {
        "top-cu": "缺少顶层铜皮（需要 .gtl，或文件名包含 f_cu / TopLayer）。",
        "bot-cu": "缺少底层铜皮（需要 .gbl，或文件名包含 b_cu / BottomLayer）。",
        "top-mask": "缺少顶层阻焊（需要 .gts，或文件名包含 f_mask）。",
        "bot-mask": "缺少底层阻焊（需要 .gbs，或文件名包含 b_mask）。",
        "outline": "缺少板框（需要 .gko、.gm1，或文件名包含 edge_cuts / boardoutline）。",
        "drill": "缺少钻孔文件（需要 .drl、.xln，或文件名含 drill 的 .txt）。",
    }
    return text[role]


def _role_hint(role: str) -> str:
    if role == "drill":
        return "把 Excellon 钻孔文件放进 ZIP 后重新投板。"
    if role == "outline":
        return "补上板框层后重新导出 Gerber。"
    return "按嘉立创 / KiCad / Altium 的常规层名重新导出该层。"


def _drill_has_holes(payload: bytes) -> bool:
    return bool(_DRILL_TOOL_RE.search(payload) and _DRILL_HIT_RE.search(payload))


def _content_ok(payload: bytes, kind: str, *, require_flash=False) -> bool:
    if not payload:
        return False
    if kind == "drill":
        return (
            b"M48" in payload
            and (b"INCH" in payload or b"METRIC" in payload)
            and (b"M30" in payload or b"M00" in payload)
        )
    try:
        parse_gerber(payload, require_flash=require_flash)
    except EvidenceError:
        return False
    return True


def validate_output_path(destination: Path, *, protected_paths=(), project_path=None) -> tuple[Path | None, str]:
    """Validate that ``destination`` is safe to write outside inputs and source project."""
    try:
        dest = Path(destination)
    except TypeError as exc:
        return None, f"输出路径无效：{exc}"
    try:
        if dest.is_symlink():
            return None, "输出路径不能是符号链接。"
        if dest.exists() and dest.is_dir():
            return None, "输出路径不能是目录。"
        resolved_dest = dest.resolve()
    except (OSError, RuntimeError) as exc:
        return None, f"无法解析输出路径：{exc}"
    for item in protected_paths or ():
        if item is None:
            continue
        try:
            protected = Path(item)
            resolved_protected = protected.resolve()
            if resolved_protected == resolved_dest:
                return None, f"禁止覆盖输入文件（{protected.name}）。"
            if protected.exists() and dest.exists() and protected.samefile(dest):
                return None, f"禁止覆盖输入文件（{protected.name}，检测到同文件或硬链接）。"
        except (OSError, RuntimeError) as exc:
            return None, f"无法解析受保护的输入路径：{exc}"
    if project_path is not None:
        if _inside_project(resolved_dest, project_path):
            return None, "输出路径必须位于源工程目录之外。"
        if _hardlinks_project_file(resolved_dest, project_path):
            return None, "输出路径与源工程内文件存在硬链接，拒绝覆盖。"
    return resolved_dest, ""


def _hardlinks_project_file(resolved_dest: Path, project_path) -> bool:
    try:
        if not resolved_dest.exists() or not resolved_dest.is_file():
            return False
        if resolved_dest.stat().st_nlink <= 1:
            return False
        root = _project_root(project_path).resolve()
        if not root.exists() or not root.is_dir():
            return False
        for entry in root.rglob("*"):
            try:
                if entry.is_file() and resolved_dest.samefile(entry):
                    return True
            except OSError:
                continue
    except (OSError, RuntimeError):
        return True
    return False


def _project_root(project_path) -> Path:
    project = Path(project_path)
    if project.suffix.lower() == ".eprj3" or (project.exists() and project.is_file()):
        return project.parent
    return project


def _inside_project(destination: Path, project_path) -> bool:
    try:
        root = _project_root(project_path).resolve()
        target = destination.resolve()
    except (OSError, RuntimeError):
        return True
    if target == root or root in target.parents:
        return True
    cursor = target
    while True:
        if cursor.exists():
            try:
                if cursor.samefile(root):
                    return True
            except OSError:
                return True
        if cursor.parent == cursor:
            return False
        cursor = cursor.parent


def _decode_cpl(raw: bytes) -> tuple[str, str]:
    try:
        if raw.startswith(b"\xff\xfe"):
            return "utf-16-le", raw.decode("utf-16")
        if raw.startswith(b"\xfe\xff"):
            return "utf-16-be", raw.decode("utf-16")
        if raw.startswith(b"\xef\xbb\xbf"):
            return "utf-8-sig", raw.decode("utf-8-sig")
        return "utf-8", raw.decode("utf-8")
    except UnicodeError as exc:
        raise EvidenceError("贴片坐标编码无法解析") from exc


def _encode_cpl(encoding: str, text: str) -> bytes:
    if encoding == "utf-16-le":
        return b"\xff\xfe" + text.encode("utf-16-le")
    if encoding == "utf-16-be":
        return b"\xfe\xff" + text.encode("utf-16-be")
    if encoding == "utf-8-sig":
        return b"\xef\xbb\xbf" + text.encode("utf-8")
    return text.encode("utf-8")


def _assembly_sets(evidence) -> tuple[dict, set]:
    if not isinstance(evidence, dict):
        raise EvidenceError("缺少装配证据。")
    try:
        basis = bom_items(evidence.get("basisBom"))
        effective = bom_items(evidence.get("effectiveBom"))
    except EvidenceError as exc:
        raise EvidenceError(f"装配 BOM 无效：{exc}") from exc
    raw = evidence.get("omittedRefs")
    if not isinstance(raw, list) or any(not isinstance(ref, str) or not ref.strip() for ref in raw):
        raise EvidenceError("omittedRefs 必须是非空位号字符串组成的列表。")
    omitted = [ref.strip() for ref in raw]
    if len(set(omitted)) != len(omitted):
        raise EvidenceError("omittedRefs 包含重复位号。")
    variant = evidence.get("variant")
    variant_value = variant.get("value") if isinstance(variant, dict) else ""
    if variant_value == "basis" and omitted:
        raise EvidenceError("基础变体（basis）不允许声明不装配位号（omittedRefs）。")
    removed = set(basis) - set(effective)
    added = set(effective) - set(basis)
    if removed != set(omitted) or added:
        raise EvidenceError("目标 BOM 的位号变化与不装配声明不一致。")
    return effective, set(omitted)


def _rows_to_remove(rows: list[dict], effective: dict, omitted: set, pcb_data=None) -> tuple[list[dict], set]:
    removed = []
    lines = set()
    for row in rows:
        ref = row["designator"]
        if ref in omitted:
            reason = "不装配位号残留（omittedRefs）"
        elif ref not in effective and not is_process_mark(ref, (pcb_data or {}).get("components", {}).get(ref)):
            reason = "有效 BOM 中不存在的幽灵位号"
        else:
            continue
        removed.append({"line": row["line"], "designator": ref, "reason": reason})
        span = str(row.get("raw") or "").count("\n") + 1
        for offset in range(span):
            lines.add(int(row["line"]) + offset)
    return removed, lines


def _kept_duplicates(rows: list[dict], removed: list[dict]) -> list[str]:
    starts = {item["line"] for item in removed}
    counts = {}
    for row in rows:
        if row["line"] in starts:
            continue
        ref = row["designator"]
        if ref:
            counts[ref] = counts.get(ref, 0) + 1
    return sorted(ref for ref, count in counts.items() if count > 1)


def _drop_lines(text: str, line_numbers: set) -> str:
    # Use splitlines(keepends=True) so line numbering matches pack_check._logical_rows()
    # identically even when Unicode line separators (e.g. U+2028) appear in the file.
    return "".join(
        line
        for number, line in enumerate(text.splitlines(keepends=True), 1)
        if number not in line_numbers
    )


def atomic_write_bytes(destination: Path, payload: bytes, *, protected_paths=(),
                       project_path=None, suffix: str = ".tmp", exclusive=False, before_publish=None) -> Path:
    resolved_dest, guard = validate_output_path(
        destination, protected_paths=protected_paths, project_path=project_path,
    )
    if guard or resolved_dest is None:
        raise EvidenceError(guard or "输出路径无效。")
    resolved_dest.parent.mkdir(parents=True, exist_ok=True)
    # Re-resolve and re-validate after mkdir to close parent symlink substitution windows.
    resolved_after, guard_after = validate_output_path(
        destination, protected_paths=protected_paths, project_path=project_path,
    )
    if guard_after or resolved_after is None:
        raise EvidenceError(guard_after or "输出路径在写入前发生变化。")
    resolved_parent = resolved_after.parent.resolve()
    resolved_target = resolved_parent / resolved_after.name
    if resolved_target.is_symlink():
        raise EvidenceError("输出路径不能是符号链接。")
    temp_name = None
    try:
        fd, temp_name = tempfile.mkstemp(prefix=".pcb-doctor-", suffix=suffix, dir=str(resolved_parent))
        with os.fdopen(fd, "wb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        if resolved_target.is_symlink():
            raise EvidenceError("输出路径不能是符号链接。")
        if before_publish:
            before_publish()
        if exclusive:
            # Atomic no-replace even if someone creates the name after preview.
            # When the filesystem cannot link files, fail without falling back to replace.
            os.link(temp_name, resolved_target)
        else:
            os.replace(temp_name, resolved_target)
            temp_name = None
    finally:
        if temp_name is not None:
            try:
                os.unlink(temp_name)
            except OSError:
                pass
    return resolved_target


def _load_pcb(project_path, pcb_name):
    if project_path is None:
        return None, None
    try:
        return inspect_project_pcb(Path(project_path), pcb_name=pcb_name), None
    except (EvidenceError, OSError, ValueError) as exc:
        return None, str(exc)


def _idle_message(evidence, source: Path, pcb_data, inspect_error: str | None) -> str:
    if inspect_error:
        return f"贴片坐标没有需要移除的行，且 PCB 放置证据无法读取（{inspect_error}），未写出文件。"
    try:
        report = check_production_pack(evidence, source, pcb_data=pcb_data)
    except (EvidenceError, OSError, ValueError, TypeError):
        return "贴片坐标没有需要移除的不装配位号或幽灵位号，未写出文件。"
    pending = [item["ruleId"] for item in report.get("checks") or [] if item.get("status") != "pass"]
    if not pending:
        return "贴片坐标已经不含需要移除的不装配位号或幽灵位号，无需清洗。"
    shown = "、".join(sorted(set(pending)))
    return f"贴片坐标没有可以通过删除行修复的不装配或幽灵位号。剩余问题（{shown}）无法靠删行修复，未写出文件。"


def _preview_message(removed: list[dict]) -> str:
    shown = "、".join(f"{item['designator']}@第{item['line']}行" for item in removed)
    return f"将移除 {len(removed)} 行（{shown}）。这是预览，未写入文件。"


def _halt(approve: bool, message: str, **extra) -> dict:
    result = {
        "status": "rejected" if approve else "dry-run",
        "preconditionsPassed": False,
        "message": message,
        "sourceSha256Before": extra.pop("sourceSha256Before", ""),
        "encoding": extra.pop("encoding", ""),
        "keptCount": extra.pop("keptCount", 0),
        "removedRows": extra.pop("removedRows", []),
    }
    result.update(extra)
    return result


def _inspect_check(message: str) -> dict:
    return {
        "id": "CPL-PCB-INSPECT",
        "ruleId": "R-CPL-PLACEMENT",
        "category": "production-pack",
        "title": "PCB 放置证据",
        "severity": "critical",
        "status": "unknown",
        "target": {},
        "message": f"无法读取 PCB 放置证据，拒绝放行旋转和图层：{message}",
        "evidence": {},
        "standardRef": "嘉立创 EDA .epcb2 器件放置（angle 与 layerType）",
        "fixable": False,
        "fixHint": "确认 .eprj3 工程索引和 PCB 名称后再投板。",
    }


def _with_checks(report: dict, checks: list[dict]) -> dict:
    status, score, summary = _score(checks)
    updated = dict(report)
    updated.update(status=status, healthScore=score, summary=summary, checks=checks)
    return updated


def _stage_view(report: dict) -> dict:
    summary = report.get("summary") if isinstance(report.get("summary"), dict) else {}
    return {
        "status": report.get("status") if report.get("status") in {"pass", "fail", "unknown"} else "unknown",
        "healthScore": report.get("healthScore") if isinstance(report.get("healthScore"), int) else 0,
        "summary": dict(summary),
    }


def _identity(report: dict) -> dict:
    found = {}
    for key in ("project", "schematic", "variant", "edaVersion", "bomSource"):
        value = report.get(key) if isinstance(report, dict) else ""
        found[key] = value if isinstance(value, str) else ""
    return found


def _unique_checks(checks: list[dict]) -> list[dict]:
    seen = set()
    unique = []
    for check in checks:
        if not isinstance(check, dict):
            continue
        item = dict(check)
        identifier = str(item.get("id") or "CHECK")
        if identifier in seen:
            suffix = 2
            while f"{identifier}@{suffix}" in seen:
                suffix += 1
            identifier = f"{identifier}@{suffix}"
            item["id"] = identifier
        seen.add(identifier)
        unique.append(item)
    return unique


def _score(checks: list[dict]) -> tuple[str, int, dict]:
    passed = sum(item.get("status") == "pass" for item in checks)
    failed = sum(item.get("status") == "fail" for item in checks)
    unknown = len(checks) - passed - failed
    critical = sum(item.get("status") == "fail" and item.get("severity") == "critical" for item in checks)
    warnings = sum(item.get("status") == "fail" and item.get("severity") == "warning" for item in checks)
    if failed:
        status = "fail"
    elif unknown:
        status = "unknown"
    else:
        status = "pass"
    score = 100 - 25 * critical - 10 * warnings - 15 * unknown
    score = max(0, min(100, score))
    summary = {
        "totalChecks": len(checks),
        "passed": passed,
        "failed": failed,
        "unknown": unknown,
        "criticalFailures": critical,
        "warnings": warnings,
        "fixableCount": sum(bool(item.get("fixable")) for item in checks),
    }
    return status, score, summary


def _strictest(statuses) -> str:
    rank = {"pass": 0, "unknown": 1, "fail": 2}
    chosen = "pass"
    seen = False
    for status in statuses:
        seen = True
        if rank.get(status, 1) >= rank.get(chosen, 1):
            chosen = status if status in rank else "unknown"
    return chosen if seen else "unknown"
