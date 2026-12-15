"""Offline single-page HTML report for PCB Doctor.

The page is self-contained: no external stylesheets, scripts, fonts, or images.
Every string taken from report JSON is HTML-escaped at emit time. Datasheet
links are emitted only for http(s) URLs; other schemes are dropped entirely so
they cannot appear in the document.
"""

from __future__ import annotations

import argparse
import html
import json
import math
import shlex
import sys
from pathlib import Path


PRINCIPLE = "确定性规则引擎本地验算，证据不足拒绝放行"
CONTEST = "#嘉立创EDA AI生态热身赛"
PRODUCT = "PCB Doctor"

GAUGE_RADIUS = 52
GAUGE_CIRC = 2 * math.pi * GAUGE_RADIUS
GAUGE_CIRC_TEXT = f"{GAUGE_CIRC:.3f}"

STATUS_BADGE = {"pass": "PASS", "fail": "FAIL", "unknown": "UNKNOWN"}
STATUS_WORD = {"pass": "通过", "fail": "失败", "unknown": "无法判定"}
SEVERITY_WORD = {"critical": "严重", "warning": "告警", "info": "信息"}

EVIDENCE_FIELDS = (
    ("basisPresent", "基础 BOM 在册"),
    ("effectivePresent", "有效装配在册"),
    ("value", "标称值"),
    ("footprint", "封装"),
    ("supplierPart", "供应商料号"),
    ("datasheet", "数据手册"),
    ("resistors", "候选下拉电阻"),
    ("installedResistors", "已装配下拉电阻"),
    ("capacitors", "候选去耦电容"),
    ("installedCapacitors", "已装配去耦电容"),
    ("nominalVoltage", "供电轨标称电压 (V)"),
    ("minimumVoltage", "耐压筛查阈值 (V)"),
    ("ratedVoltage", "电容额定电压 (V)"),
    ("ratings", "器件耐压属性"),
    ("declaredVoltage", "声明轨压 (V)"),
    ("voltageSource", "轨压判定依据"),
    ("omittedRefs", "声明不装配位号"),
    ("missingFromEffective", "目标 BOM 缺失"),
    ("addedToEffective", "目标 BOM 新增"),
    ("discrepancies", "网表/BOM 差异"),
    ("schematicNet", "原理图网络"),
    ("pcbNets", "PCB 焊盘网络"),
    ("schematicFootprint", "原理图封装 UUID"),
    ("pcbFootprint", "PCB 封装 UUID"),
    ("duplicateDesignators", "PCB 重复位号"),
    ("midX", "贴片中心 X"),
    ("midY", "贴片中心 Y"),
    ("layer", "贴片图层"),
    ("rotation", "贴片旋转角 (°)"),
    ("line", "坐标文件行号"),
    ("bomFootprint", "BOM 封装"),
    ("cplFootprint", "坐标表封装"),
    ("cplRotation", "坐标表旋转角 (°)"),
    ("pcbRotation", "PCB 旋转角 (°)"),
    ("cplLayer", "坐标表图层"),
    ("pcbLayer", "PCB 图层"),
    ("delta", "角度偏差 (°)"),
    ("duplicates", "重复位号"),
    ("malformed", "格式异常行"),
    ("designator", "位号"),
    ("lines", "坐标行号"),
    ("occurrences", "坐标明细"),
    ("rowCount", "坐标总行数"),
    ("encoding", "文件编码"),
    ("unit", "坐标单位"),
    ("files", "归档层文件"),
    ("bytes", "字节数"),
    ("invalidFiles", "格式异常文件"),
    ("limitBytes", "体积上限 (字节)"),
    ("declaredBytes", "声明解压体积 (字节)"),
    ("member", "归档成员"),
    ("pullups", "候选上拉电阻"),
    ("installedPullups", "已装配上拉电阻"),
    ("externalPullup", "跨板连接器核验"),
    ("isConnector", "有效连接器"),
    ("distinctContacts", "独立触点校验"),
    ("loadCapacitors", "候选负载电容"),
    ("installedLoadCapacitors", "已装配负载电容"),
    ("resetCapacitors", "复位对地电容"),
    ("connectedDevices", "复位关联器件"),
    ("seriesResistors", "候选串联限流电阻"),
    ("installedSeriesResistors", "已装配串联限流电阻"),
    ("mustFit", "必须装配"),
    ("mustOmit", "必须不装配"),
    ("requiredChecks", "必过门禁"),
    ("railVoltages", "自定义轨压"),
    ("externalPullups", "跨板外部上拉"),
    ("firmwareAddress", "固件地址"),
    ("hardwareAddress", "硬件地址"),
    ("strapPins", "地址绑定位"),
    ("bus", "总线"),
    ("protocol", "协议"),
    ("equivalentOhms", "等效电阻"),
    ("completeness", "完整性"),
    ("missingStages", "缺失阶段"),
    ("valueSource", "阻值来源"),
    ("lcscPartName", "立创器件名"),
    ("internalResetPullup", "内置复位上拉"),
    ("matchedPart", "匹配型号"),
    ("bridgeResistor", "桥接电阻"),
    ("resistorValueSources", "各电阻阻值来源"),
)

INTENT_LABELS = {
    "mustFit": "必须装配",
    "mustOmit": "必须不装配",
    "requiredChecks": "必过门禁",
    "railVoltages": "自定义轨压",
    "externalPullups": "跨板外部上拉",
    "voltageSource": "轨压判定依据",
    "externalPullup": "跨板连接器核验",
}

__all__ = ["render_html_report"]


def render_html_report(report_data: dict, diff_data: dict | None = None) -> str:
    """将 pcb-doctor/report/v2（及可选 pcb-doctor/diff/v1）渲染为完整自包含的离线单页 HTML5 字符串。"""
    model = build_view(report_data, diff_data)
    parts = [
        "<!DOCTYPE html>\n",
        '<html lang="zh-CN">\n<head>\n',
        '<meta charset="utf-8">\n',
        '<meta name="viewport" content="width=device-width, initial-scale=1">\n',
        '<meta http-equiv="Content-Security-Policy" content="default-src \'none\'; style-src \'unsafe-inline\'; script-src \'unsafe-inline\'; img-src data:;">\n',
        '<meta name="color-scheme" content="light dark">\n',
        '<meta name="generator" content="PCB Doctor">\n',
        f"<title>{h(model['title'])}</title>\n",
        "<style>\n",
        PAGE_CSS,
        "</style>\n",
        "<script>\n",
        THEME_BOOT,
        "</script>\n",
        "</head>\n<body>\n",
        render_header(model),
        "<main>\n",
        render_root_cause(model),
        render_overview(model),
        render_order_scope(report_data),
        render_diff(model),
        render_checks(model),
        render_repair(model),
        "</main>\n",
        render_footer(model),
        '<script type="application/json" id="pcb-data">',
        embed_json(model),
        "</script>\n",
        "<script>\n",
        PAGE_JS,
        "</script>\n",
        "</body>\n</html>\n",
    ]
    return "".join(parts)


def build_view(report_data: dict, diff_data: dict | None) -> dict:
    report = report_data if isinstance(report_data, dict) else {}
    checks = normalize_checks(report.get("checks"))
    summary = normalize_summary(report.get("summary"), checks)
    status = norm_status(report.get("status"))
    score = as_int(report.get("healthScore"))
    project = textify(report.get("project"), fallback="")
    schematic = textify(report.get("schematic"), fallback="")
    variant = variant_text(report.get("variant"))
    eda_version = textify(report.get("edaVersion"), fallback="")
    bom_source = textify(report.get("bomSource"), fallback="")
    schema = textify(report.get("schema"), fallback="")
    title = f"{PRODUCT} · {project} 体检报告" if project else f"{PRODUCT} 体检报告"
    view = {
        "title": title,
        "product": PRODUCT,
        "principle": PRINCIPLE,
        "contest": CONTEST,
        "project": project,
        "schematic": schematic,
        "variant": variant,
        "edaVersion": eda_version,
        "bomSource": bom_source,
        "schema": schema,
        "status": status,
        "badgeTone": status,
        "statusBadge": STATUS_BADGE[status],
        "statusWord": STATUS_WORD[status],
        "healthScore": score,
        "healthText": "—" if score is None else str(score),
        "tone": score_tone(score),
        "band": band_text(score, status),
        "verdict": verdict_text(status),
        "gaugeCirc": GAUGE_CIRC_TEXT,
        "gaugeOffset": gauge_offset(score),
        "summary": summary,
        "checks": checks,
        "diff": normalize_diff(diff_data),
        "repair": normalize_repair(report.get("repairPlan"), project, schematic, variant),
    }
    if "orderFiles" in report:
        verified = report.get("orderVerified") is True and status == "pass"
        view["orderVerified"] = verified
        if status == "pass" and not verified:
            view.update(statusBadge="PARTIAL", statusWord="局部通过，整单未核验",
                        badgeTone="unknown", tone="tone-warn", band="仅统计已检查项目",
                        verdict="发单核验尚不完整")
        elif verified:
            view["statusWord"] = "发单核验通过"
    if verified_release(report, status):
        gate_text, gate_tone = "允许投板 · orderVerified: 是", "good"
    elif status == "pass":
        gate_text, gate_tone = "局部核验 · 整单未核验", "warn"
    else:
        gate_text, gate_tone = "禁止投板 · orderVerified: 否", "bad"
    partial_score = report.get("orderVerified") is False and status == "pass" and score is not None
    if partial_score:
        if view["tone"] == "tone-good":
            view["tone"] = "tone-warn"
        if view["band"] == "通过区间":
            view["band"] = "仅统计已检查项目"
    view["partialScore"] = partial_score
    view["healthDisplay"] = f"{score} (局部)" if partial_score else view["healthText"]
    view["releaseGate"] = {"text": gate_text, "tone": gate_tone}
    view["rootCauses"] = group_root_causes(report, checks)
    return view


def verified_release(report: dict, status: str) -> bool:
    return report.get("orderVerified") is True and status == "pass"


_CAUSE_PLAIN = {
    "R-ORDER-BOM-MISSING": "发单 BOM 缺少该位号",
    "R-ORDER-BOM-EXTRA": "发单 BOM 多出该位号",
    "R-ORDER-BOM-DRIFT": "发单 BOM 的物料属性与目标装配不一致",
    "R-CPL-DNP": "贴片坐标仍残留声明不装配的器件",
    "R-CPL-SYNC": "贴片坐标与有效装配 BOM 不一致",
    "R-USBC-CC": "USB-C CC 下拉与目标装配不一致",
}

_STAGE_PREFIXES = (
    ("R-ORDER-BOM", "发单 BOM"),
    ("R-ORDER-TRACE", "订单变体对照"),
    ("R-ORDER-INTENT", "场景意图"),
    ("R-ORDER-SHIPMENT", "发单意图"),
    ("R-ORDER-COVERAGE", "完整投板覆盖"),
    ("R-ORDER-", "发单核验"),
    ("R-CPL-", "贴片坐标"),
    ("R-GERBER", "Gerber"),
    ("R-USBC", "原理图审查"),
    ("R-PWR", "原理图审查"),
    ("R-BOM", "原理图审查"),
    ("R-EVAR", "装配变体"),
    ("R-BUS", "原理图审查"),
    ("R-I2C", "原理图审查"),
    ("R-XTAL", "原理图审查"),
    ("R-MCU", "原理图审查"),
    ("R-LED", "原理图审查"),
    ("R-PCB", "PCB 同步"),
)


_RAW_STAGES = {
    "audit": "原理图审查",
    "order-bom": "发单 BOM",
    "pack-check": "贴片坐标",
    "pcb-sync": "PCB 同步",
    "gerber": "Gerber",
    "order-review": "订单变体对照",
    "placement-centers": "参考坐标",
}


def group_root_causes(report, checks=None) -> list:
    """Deduplicate blocking checks into one card per designator or order conflict.

    ``rootCauses`` wins when the report already supplies a list of objects.
    Otherwise non-passing checks are grouped by ``target.designator``.
    """
    source = report if isinstance(report, dict) else {}
    normalized = checks if isinstance(checks, list) else normalize_checks(source.get("checks"))
    checks_by_id = {
        item["id"]: item for item in normalized
        if isinstance(item, dict) and item.get("id")
    }
    provided = source.get("rootCauses") if "rootCauses" in source else None
    if isinstance(provided, list) and all(isinstance(item, dict) for item in provided):
        return [normalize_provided_cause(item, checks_by_id=checks_by_id) for item in provided]
    return causes_from_checks(normalized)


def causes_from_checks(checks: list) -> list:
    groups = []
    index = {}
    for check in checks:
        if not isinstance(check, dict) or check.get("status") == "pass":
            continue
        key = cause_key(check)
        slot = index.get(key)
        if slot is None:
            slot = {
                "kind": key[0] if key[0] in ("designator", "order-conflict") else "rule",
                "designator": check.get("designator") or "",
                "label": check.get("ruleId") or check.get("title") or "未命名检查",
                "ruleIds": [],
                "stages": [],
                "messages": [],
                "uncoveredMessages": [],
                "repairableCount": 0,
                "checkCount": 0,
                "repairable": False,
                "blocking": False,
            }
            index[key] = slot
            groups.append(slot)
        rule = check.get("ruleId") or ""
        if rule and rule not in slot["ruleIds"]:
            slot["ruleIds"].append(rule)
        stage = stage_label(check)
        if stage and stage not in slot["stages"]:
            slot["stages"].append(stage)
        message = check.get("message") or ""
        if message and message not in slot["messages"]:
            slot["messages"].append(message)
        if message and rule not in _CAUSE_PLAIN and message not in slot["uncoveredMessages"]:
            slot["uncoveredMessages"].append(message)
        slot["checkCount"] += 1
        if check.get("fixable") is True or check.get("repairable") is True:
            slot["repairable"] = True
            slot["repairableCount"] += 1
        if check.get("status") == "fail":
            slot["blocking"] = True
    return [finish_cause(item) for item in groups]


def cause_key(check: dict):
    designator = check.get("designator") or ""
    if designator:
        return ("designator", designator)
    rule = check.get("ruleId") or ""
    category = check.get("category") or ""
    if rule.startswith("R-ORDER") or category == "order-review":
        return ("order-conflict", "order")
    return ("rule", rule or check.get("id") or check.get("title") or "check")


def stage_label(check: dict) -> str:
    rule = check.get("ruleId") or ""
    for prefix, label in _STAGE_PREFIXES:
        if rule.startswith(prefix):
            return label
    category = check.get("category") or ""
    return {
        "order-bom": "发单 BOM",
        "order-review": "订单变体对照",
        "gerber-pack": "Gerber",
        "usb-c-power": "原理图审查",
        "usb-c": "原理图审查",
        "bom-consistency": "原理图审查",
        "assembly-variant": "装配变体",
    }.get(category, "已执行检查")


def finish_cause(item: dict) -> dict:
    rule_ids = list(item["ruleIds"])
    total = item.get("checkCount") or len(rule_ids) or 1
    fixable_count = item.get("repairableCount") or 0
    if fixable_count == 0:
        repair_scope = "none"
    elif fixable_count < total:
        repair_scope = "partial"
    else:
        repair_scope = "all"
    cause = {
        "kind": item["kind"],
        "designator": item["designator"],
        "label": item["label"],
        "ruleIds": rule_ids,
        "stages": list(item["stages"]),
        "explanation": explain_cause(
            item["designator"],
            rule_ids,
            item["messages"],
            item.get("uncoveredMessages"),
        ),
        "repairable": item["repairable"] is True,
        "repairScope": repair_scope,
        "blocking": item["blocking"] is True,
        "count": max(total, len(rule_ids) or 1),
    }
    return cause


def explain_cause(designator: str, rule_ids: list, messages: list, uncovered_messages: list | None = None) -> str:
    bits = []
    for rule in rule_ids:
        text = _CAUSE_PLAIN.get(rule)
        if text and text not in bits:
            bits.append(text)
    if bits:
        head = f"位号 {designator}：" if designator else ""
        summary = head + "；".join(bits) + "。请先统一这一处装配决定，再重导对应文件。"
        extra = [msg for msg in (uncovered_messages or []) if msg]
        if extra:
            summary += " " + " ".join(extra)
        return summary
    unique = []
    for message in messages:
        if message and message not in unique:
            unique.append(message)
    return " ".join(unique) or "存在未通过检查。"


def normalize_provided_cause(item: dict, checks_by_id: dict | None = None) -> dict:
    target = item.get("target") if isinstance(item.get("target"), dict) else {}
    designator = textify(item.get("designator") or target.get("designator"), fallback="")
    resolved_checks = []
    if checks_by_id and isinstance(item.get("triggeredCheckIds"), list):
        for check_id in item["triggeredCheckIds"]:
            found = checks_by_id.get(textify(check_id, fallback=""))
            if found:
                resolved_checks.append(found)
    raw_rules = item.get("ruleIds")
    if raw_rules is None:
        raw_rules = item.get("rules", item.get("failedRuleIds"))
    if raw_rules is None and item.get("ruleId"):
        raw_rules = [item.get("ruleId")]
    if isinstance(raw_rules, str):
        raw_rules = [raw_rules]
    rule_ids = []
    if isinstance(raw_rules, list):
        for rule in raw_rules:
            text = textify(rule, fallback="")
            if text and text not in rule_ids:
                rule_ids.append(text)
    if not rule_ids and resolved_checks:
        for check in resolved_checks:
            text = textify(check.get("ruleId"), fallback="")
            if text and text not in rule_ids:
                rule_ids.append(text)
    raw_stages = item.get("stages", item.get("affectedStages"))
    if isinstance(raw_stages, str):
        raw_stages = [raw_stages]
    stages = []
    if isinstance(raw_stages, list):
        for stage in raw_stages:
            text = textify(stage, fallback="")
            mapped = _RAW_STAGES.get(text, text)
            if mapped and mapped not in stages:
                stages.append(mapped)
    if not stages and resolved_checks:
        for check in resolved_checks:
            mapped = stage_label(check)
            if mapped and mapped not in stages:
                stages.append(mapped)
    repairable = item.get("repairable")
    if repairable is None:
        repairable = item.get("fixable") is True
    explicit_explain = textify(item.get("explanation") or item.get("message"), fallback="")
    summary_text = textify(item.get("summary"), fallback="")
    uncovered = [
        textify(check.get("message"), fallback="")
        for check in resolved_checks
        if check.get("ruleId") not in _CAUSE_PLAIN and textify(check.get("message"), fallback="")
    ]
    if explicit_explain:
        explanation = explicit_explain
    elif rule_ids and any(rule in _CAUSE_PLAIN for rule in rule_ids):
        explanation = explain_cause(
            designator,
            rule_ids,
            [summary_text] if summary_text else [],
            uncovered,
        )
    else:
        explanation = summary_text or explain_cause(
            designator, rule_ids, [c.get("message") or "" for c in resolved_checks],
        )
    category = textify(item.get("category"), fallback="")
    kind = "designator" if designator else "order-conflict"
    if item.get("kind") in ("designator", "order-conflict", "rule") and not designator:
        kind = item["kind"]
    elif not designator and category and category not in ("order-review", "order-bom"):
        kind = "rule"
    status = textify(item.get("status"), fallback="")
    blocking = status != "unknown"
    triggered_len = len(item.get("triggeredCheckIds")) if isinstance(item.get("triggeredCheckIds"), list) else 0
    count = max(len(rule_ids), triggered_len, as_int(item.get("count")) or 1)
    if resolved_checks:
        fixable_count = sum(1 for check in resolved_checks if check.get("fixable") is True or check.get("repairable") is True)
        repair_scope = "none" if fixable_count == 0 else ("partial" if fixable_count < len(resolved_checks) else "all")
    else:
        repair_scope = "all" if repairable is True else "none"
    label = (
        textify(item.get("label") or item.get("title"), fallback="")
        or (rule_ids[0] if rule_ids else _RAW_STAGES.get(category, category) or "订单冲突")
    )
    return {
        "kind": kind if designator or kind == "order-conflict" else "rule",
        "designator": designator,
        "label": label,
        "ruleIds": rule_ids,
        "stages": stages,
        "explanation": explanation,
        "repairable": repairable is True,
        "repairScope": repair_scope,
        "blocking": blocking,
        "count": count,
    }


def normalize_summary(raw, checks: list) -> dict:
    source = raw if isinstance(raw, dict) else {}
    derived = {
        "totalChecks": len(checks),
        "passed": sum(1 for item in checks if item["status"] == "pass"),
        "failed": sum(1 for item in checks if item["status"] == "fail"),
        "unknown": sum(1 for item in checks if item["status"] == "unknown"),
        "criticalFailures": sum(
            1 for item in checks if item["status"] == "fail" and item["severity"] == "critical"
        ),
        "warnings": sum(
            1 for item in checks if item["status"] == "fail" and item["severity"] == "warning"
        ),
        "fixableCount": sum(1 for item in checks if item["fixable"]),
    }
    summary = {}
    for key, fallback in derived.items():
        if key in source:
            parsed = as_int(source.get(key))
            summary[key] = fallback if parsed is None else parsed
        else:
            summary[key] = fallback
    return summary


def normalize_checks(raw) -> list:
    if not isinstance(raw, list):
        return []
    checks = [normalize_check(item) for item in raw if isinstance(item, dict)]
    priority = {
        ("fail", "critical"): 0,
        ("unknown", "critical"): 1,
        ("unknown", "warning"): 2,
        ("unknown", "info"): 3,
        ("fail", "warning"): 4,
        ("fail", "info"): 5,
        ("pass", "critical"): 6,
        ("pass", "warning"): 7,
        ("pass", "info"): 8,
    }
    return sorted(checks, key=lambda item: priority.get((item["status"], item["severity"]), 9))


def normalize_check(item: dict) -> dict:
    status = norm_status(item.get("status"))
    severity = norm_severity(item.get("severity"))
    target = item.get("target") if isinstance(item.get("target"), dict) else {}
    designator = textify(target.get("designator"), fallback="")
    pin = textify(target.get("pin"), fallback="")
    net = textify(target.get("net"), fallback="")
    evidence = evidence_rows(item.get("evidence"))
    check = {
        "id": textify(item.get("id"), fallback=""),
        "ruleId": textify(item.get("ruleId"), fallback=""),
        "category": textify(item.get("category"), fallback=""),
        "title": textify(item.get("title"), fallback="未命名检查"),
        "severity": severity,
        "severityLabel": SEVERITY_WORD[severity],
        "status": status,
        "statusLabel": STATUS_WORD[status],
        "designator": designator,
        "pin": pin,
        "net": net,
        "message": textify(item.get("message"), fallback=""),
        "evidence": evidence,
        "standardRef": textify(item.get("standardRef"), fallback=""),
        "fixable": item.get("fixable") is True,
        "fixHint": textify(item.get("fixHint"), fallback=""),
    }
    check["search"] = search_blob(check)
    return check


def evidence_rows(raw) -> list:
    if isinstance(raw, dict):
        return rows_from_mapping(raw)
    if raw in (None, "", [], {}):
        return []
    return [{"label": "证据", "value": textify(raw), "href": ""}]


def rows_from_mapping(mapping: dict) -> list:
    rows = []
    seen = set()
    for key, label in EVIDENCE_FIELDS:
        if key in mapping:
            seen.add(key)
            rows.append(format_evidence(label, key, mapping.get(key)))
    for key, value in mapping.items():
        if key in seen:
            continue
        rows.append(format_evidence(textify(key, fallback="字段"), key, value))
    return rows


def intent_requirement_label(value) -> str:
    text = textify(value, fallback="")
    return INTENT_LABELS.get(text, text or "—")


def intent_requirement_line(item: dict) -> str:
    parts = [
        intent_requirement_label(item.get("requirement")),
        textify(item.get("key"), fallback="—"),
        textify(item.get("status"), fallback="—"),
    ]
    reason = textify(item.get("reason"), fallback="")
    if reason:
        parts.append(reason)
    return " · ".join(parts)


def format_evidence(label: str, key, value) -> dict:
    if key == "requirements" and isinstance(value, list):
        lines = [intent_requirement_line(item) for item in value if isinstance(item, dict)]
        if lines:
            return {"label": "场景要求" if label in {"requirements", "字段"} else label, "value": "；".join(lines), "href": ""}
    if is_url_key(key):
        raw_url = coerce_url_value(value)
        if raw_url is None:
            return {"label": label, "value": textify(value), "href": ""}
        if not raw_url.strip():
            return {"label": label, "value": "—", "href": ""}
        safe = safe_http_url(raw_url)
        if safe:
            return {"label": label, "value": safe, "href": safe}
        return {"label": label, "value": "已拦截不安全链接", "href": ""}
    return {"label": label, "value": textify(value), "href": ""}


def search_blob(check: dict) -> str:
    parts = [
        check["id"],
        check["ruleId"],
        check["category"],
        check["title"],
        check["severity"],
        check["severityLabel"],
        check["status"],
        check["statusLabel"],
        check["designator"],
        check["pin"],
        check["net"],
        check["message"],
        check["standardRef"],
        check["fixHint"],
    ]
    for row in check["evidence"]:
        parts.append(row["label"])
        parts.append(row["value"])
    return " ".join(part.lower() for part in parts if part)


def normalize_diff(diff_data) -> dict | None:
    if diff_data is None:
        return None
    diff = diff_data if isinstance(diff_data, dict) else {}
    before = diff.get("before") if isinstance(diff.get("before"), dict) else {}
    after = diff.get("after") if isinstance(diff.get("after"), dict) else {}
    before_score = as_int(before.get("healthScore"))
    after_score = as_int(after.get("healthScore"))
    delta, delta_text = format_delta(diff.get("scoreDelta"), before_score, after_score)
    netlist = tri_bool(diff.get("netlistUnchanged"))
    verified = tri_bool(diff.get("verifiedClean"))
    if netlist is True:
        netlist_label, netlist_tone = "网表拓扑零误改", "good"
    elif netlist is False:
        netlist_label, netlist_tone = "网表已变化", "bad"
    else:
        netlist_label, netlist_tone = "网表未核验", "unknown"
    bom = diff.get("bomDiff") if isinstance(diff.get("bomDiff"), dict) else {}
    transitions = []
    for item in as_list(diff.get("checkTransitions")):
        if not isinstance(item, dict):
            continue
        origin = norm_status(item.get("from")) if item.get("from") not in (None, "") else "unknown"
        destination = norm_status(item.get("to")) if item.get("to") not in (None, "") else "unknown"
        transitions.append({
            "id": textify(item.get("id"), fallback=""),
            "ruleId": textify(item.get("ruleId"), fallback=""),
            "from": origin,
            "to": destination,
            "fromLabel": STATUS_WORD[origin],
            "toLabel": STATUS_WORD[destination],
            "arrow": f"{origin} → {destination}",
            "title": textify(item.get("title"), fallback=""),
        })
    if delta is None:
        delta_tone = "unknown"
    elif delta > 0:
        delta_tone = "good"
    elif delta < 0:
        delta_tone = "bad"
    else:
        delta_tone = "unknown"
    verified_label = ""
    if verified is True:
        verified_label = "复核通过"
    elif verified is False:
        verified_label = "复核未通过"
    return {
        "schema": textify(diff.get("schema"), fallback=""),
        "beforeScoreText": "—" if before_score is None else str(before_score),
        "afterScoreText": "—" if after_score is None else str(after_score),
        "beforeTone": score_tone(before_score),
        "afterTone": score_tone(after_score),
        "beforeStatus": STATUS_BADGE[norm_status(before.get("status"))] if before else "UNKNOWN",
        "afterStatus": STATUS_BADGE[norm_status(after.get("status"))] if after else "UNKNOWN",
        "beforeVariant": variant_text(before.get("variant")),
        "afterVariant": variant_text(after.get("variant")),
        "beforeOmitted": text_list(before.get("omittedRefs")),
        "afterOmitted": text_list(after.get("omittedRefs")),
        "deltaText": delta_text,
        "deltaTone": delta_tone,
        "netlistLabel": netlist_label,
        "netlistTone": netlist_tone,
        "verifiedLabel": verified_label,
        "bom": {
            "added": text_list(bom.get("added")),
            "removed": text_list(bom.get("removed")),
            "changed": text_list(bom.get("changed")),
        },
        "transitions": transitions,
        "unrelated": text_list(diff.get("unrelatedChanges")),
    }


def normalize_repair(raw, project: str, schematic: str, variant: str) -> dict | None:
    if not isinstance(raw, dict):
        return None
    actions_raw = raw.get("actions")
    if not isinstance(actions_raw, list):
        return None
    plan_project = textify(raw.get("project"), fallback="") or project
    plan_schematic = textify(raw.get("schematic"), fallback="") or schematic
    plan_variant = variant_text(raw.get("variant")) or variant
    actions = []
    for item in actions_raw:
        if not isinstance(item, dict):
            continue
        action_variant = variant_text(item.get("variant")) or plan_variant
        action_id = textify(item.get("actionId"), fallback="")
        designator = textify(item.get("designator"), fallback="")
        actions.append({
            "actionId": action_id,
            "kind": textify(item.get("kind"), fallback=""),
            "designator": designator,
            "variant": action_variant,
            "reason": textify(item.get("reason"), fallback=""),
            "preconditions": precondition_lines(item.get("preconditions")),
            "effect": textify(item.get("effect"), fallback=""),
            "command": fix_command(plan_project, plan_schematic, action_variant, action_id),
        })
    if not actions:
        return None
    applicable = raw.get("applicable")
    return {
        "schema": textify(raw.get("schema"), fallback=""),
        "project": plan_project,
        "schematic": plan_schematic,
        "variant": plan_variant,
        "applicable": applicable if isinstance(applicable, bool) else None,
        "actions": actions,
    }


def fix_command(project: str, schematic: str, variant: str, action_id: str) -> str:
    parts = ["python3", "scripts/pcb_doctor.py", "fix"]
    if project and ("/" in project or "\\" in project):
        project_arg = project
    elif project:
        project_arg = f"<path/to/{project}>"
    else:
        project_arg = "<path/to/project.eprj3>"
    parts.append(project_arg)
    parts.extend(["--plan", "plan.json", "--out", "repaired"])
    if schematic:
        parts.extend(["--schematic", schematic])
    parts.extend(["--approve", "--verify"])
    return " ".join(shlex.quote(part) for part in parts)


def render_header(model: dict) -> str:
    meta = [
        ("工程", model["project"]),
        ("原理图", model["schematic"]),
        ("装配变体", model["variant"]),
        ("EDA 版本", model["edaVersion"]),
        ("取证来源", model["bomSource"]),
    ]
    meta_html = []
    for label, value in meta:
        shown = value if value else "—"
        meta_html.append(
            f'<div><dt>{label}</dt><dd>{h(shown)}</dd></div>'
        )
    return f"""<a class="skip" href="#diagnostics">跳到诊断明细</a>
<header class="topbar">
  <div class="topbar-inner">
    <div class="brand-row">
      <div class="brand">
        <svg class="logo" viewBox="0 0 32 32" aria-hidden="true">
          <rect x="2.5" y="2.5" width="27" height="27" rx="7"></rect>
          <path d="M7 17h5.2l1.7-4.2 2.4 8.2 1.8-4h6"></path>
          <circle cx="24.2" cy="9" r="1.7"></circle>
        </svg>
        <div>
          <p class="eyebrow">硬件体检报告</p>
          <h1>{h(PRODUCT)}</h1>
        </div>
      </div>
      <div class="brand-side">
        <span class="badge badge-{h(model['badgeTone'])}">{h(model['statusBadge'])}</span>
        <p class="status-word">{h(model['statusWord'])}</p>
      </div>
    </div>
    <div class="toolbar no-print">
      <button type="button" class="btn" id="theme-btn" aria-label="切换亮色或暗色主题">亮 / 暗色</button>
      <button type="button" class="btn" id="export-btn">导出 Markdown 纪要</button>
      <button type="button" class="btn btn-strong" id="print-btn">打印 / 存 PDF</button>
    </div>
    <dl class="meta">
      {''.join(meta_html)}
    </dl>
  </div>
</header>
"""


def render_root_cause(model: dict) -> str:
    gate = model["releaseGate"]
    cards = []
    for cause in model["rootCauses"]:
        heading = cause_heading(cause)
        stages = "、".join(cause["stages"]) if cause["stages"] else "未标注"
        repair_scope = cause.get("repairScope")
        if repair_scope == "partial":
            badge = "部分可自动修复（含需人工项）"
        elif repair_scope == "all" or (repair_scope is None and cause["repairable"]):
            badge = "可自动修复"
        else:
            badge = "需人工改单"
        rules = "".join(f"<li><code>{h(rule)}</code></li>" for rule in cause["ruleIds"])
        cards.append(
            f"""<article class="cause-card">
  <h2>{heading}</h2>
  <p class="cause-explain">{h(cause["explanation"])}</p>
  <p class="cause-stages">影响阶段：{h(stages)}</p>
  <p class="repair-badge">{badge}</p>
  <ul class="cause-rules">{rules}</ul>
</article>"""
        )
    if cards:
        extra = ""
    elif model["status"] == "pass":
        extra = '<p class="cause-empty">没有未通过检查。</p>'
    else:
        extra = '<p class="cause-empty">有未通过项，详见下方诊断明细。</p>'
    return f"""<section id="root-cause-summary" class="root-cause" aria-label="投板结论与根因">
  <p class="release-gate release-{h(gate["tone"])}">{h(gate["text"])}</p>
  {''.join(cards)}
  {extra}
</section>
"""


def cause_heading(cause: dict) -> str:
    count = int(cause["count"])
    prefix = "阻断根因" if cause.get("blocking") else "未核验项"
    if cause["kind"] == "designator" and cause["designator"]:
        subject = f'位号 <code>{h(cause["designator"])}</code>'
    elif cause["kind"] == "order-conflict":
        subject = "订单冲突"
    else:
        subject = f'<code>{h(cause["label"])}</code>'
    return f"{prefix}：{subject}（触发 {count} 条互锁拦截）"


def render_overview(model: dict) -> str:
    summary = model["summary"]
    kpis = [
        ("critical", "严重阻断", summary["criticalFailures"], "需处理后方可放行"),
        ("warning", "告警", summary["warnings"], "同样拦截，需复核"),
        ("pass", "通过", summary["passed"], "已通过的检查项"),
        ("unknown", "无法判定", summary["unknown"], f"可自动修复 {summary['fixableCount']}"),
    ]
    cards = []
    for kind, label, value, foot in kpis:
        cards.append(
            f"""<article class="kpi kpi-{kind}">
        <p class="kpi-label">{label}</p>
        <p class="kpi-value">{int(value)}</p>
        <p class="kpi-foot">{h(foot)}</p>
      </article>"""
        )
    score_label = f"健康度 {model['healthDisplay']}"
    score_class = "gauge-score is-partial" if model["partialScore"] else "gauge-score"
    caution = (
        '<p class="partial-caution">这是局部分数，整单未核验，不能据此投板。</p>'
        if model["partialScore"] else ""
    )
    return f"""<section id="overview" class="overview" aria-label="核心指标">
  <article class="gauge-card {h(model['tone'])}">
    <div class="gauge-stack" role="img" aria-label="{h(score_label)}">
      <svg class="gauge" viewBox="0 0 120 120" aria-hidden="true">
        <circle class="gauge-track" cx="60" cy="60" r="{GAUGE_RADIUS}"></circle>
        <circle class="gauge-value" cx="60" cy="60" r="{GAUGE_RADIUS}" transform="rotate(-90 60 60)" style="stroke-dasharray:{model['gaugeCirc']};stroke-dashoffset:{model['gaugeOffset']}"></circle>
      </svg>
      <div class="gauge-copy">
        <p class="{score_class}">{h(model['healthDisplay'])}</p>
        <p class="gauge-unit">健康度</p>
      </div>
    </div>
    <p class="gauge-band">{h(model['band'])}</p>
    {caution}
    <p class="verdict">{h(model['verdict'])}</p>
    <p class="gauge-meta" data-health="{h(model['healthText'] if model['healthScore'] is not None else '')}">未通过 {int(summary['failed'])} · 合计 {int(summary['totalChecks'])}</p>
  </article>
  <div class="kpi-grid">
    {''.join(cards)}
  </div>
</section>
<p class="scale-note">健康度仅统计已执行的检查。任何失败或证据不足项均需处理，分数不能替代核验结论。</p>
"""


def render_order_scope(report) -> str:
    if not isinstance(report, dict) or "orderFiles" not in report:
        return ""
    files = report.get("orderFiles") or {}
    trace = report.get("orderTrace") or {}
    if not isinstance(files, dict) or not isinstance(trace, dict):
        return ""
    def records(source, name):
        value = source.get(name)
        return [row for row in value if isinstance(row, dict)] if isinstance(value, list) else []

    roles = {"bom": "发单 BOM", "cpl": "发单坐标", "gerber": "制板 Gerber", "referenceCpl": "参考坐标"}
    receipts = []
    for role, label in roles.items():
        item = files.get(role)
        if isinstance(item, dict):
            detail = item.get("sha256") or item.get("error") or "文件无法读取"
            receipts.append(f"<li>{label} · {h(item.get('path', ''))} <code>{h(detail)}</code></li>")
        else:
            receipts.append(f"<li>{label} · 未提供</li>")
    body = ["<section class=\"panel\" id=\"order-files\"><h2>待发订单核对</h2>",
            "<details><summary>核验文件与 SHA-256</summary><ul>", *receipts, "</ul></details>"]
    if report.get("orderVerified") is True:
        body.append("<p>订单五项检查均通过。已对照 PCB、飞针表、外层铜焊盘中心、板框和镀通孔。未验证全部布线、铜形、非金属化孔、长槽方向或电路功能。</p>")
    elif report.get("missingStages"):
        labels = {"order-bom": "发单 BOM", "pack-check": "贴片坐标", "gerber": "Gerber", "pcb-sync": "PCB 工程"}
        missing = "、".join(labels.get(key, key) for key in report["missingStages"] if isinstance(key, str))
        body.append(f"<p>订单核验尚不完整，缺少 {h(missing)}。当前分数仅反映已执行的检查。</p>")
    else:
        body.append("<p>订单尚未核验通过，请处理失败项和证据不足项。</p>")
    if "bom" not in files:
        body.append("<p>本次只核验已提供的材料，发给工厂的 BOM 尚未对照。</p>")
    elif isinstance(files["bom"], dict) and files["bom"].get("comparedFields"):
        body.append("<p>发单 BOM 比对位号、数量、Value、Footprint、Manufacturer Part 与 Supplier Part。"
                    "厂商显示名和备注未参与比对。</p>")
    if "cpl" in files and "referenceCpl" not in files:
        scope = report.get("verificationScope")
        if isinstance(scope, dict) and scope.get("pcbCenters") in ("pass", "fail"):
            body.append("<p>贴片中心 X/Y 已与 PCB 工程对照，未提供独立参考坐标。</p>")
        else:
            body.append("<p>贴片中心 X/Y 缺少独立参考坐标，位移尚未核验。</p>")
        if isinstance(scope, dict) and scope.get("pcbOrientation") == "not-requested":
            body.append("<p>本次没有提供 PCB 工程或参考贴片表，旋转与顶底层也尚未对照。</p>")
    if trace:
        body.append(f"<p>{h(trace.get('message', ''))}</p>")
        plan = report.get("repairPlan") or {}
        if isinstance(plan, dict) and plan.get("holdReason"):
            body.append(f"<p>{h(plan['holdReason'])}</p>")
        rows = []
        for row in records(trace, "candidates"):
            intent = row.get("intent") or {}
            findings = [c for field in ("bomFindings", "cplFindings", "designFindings")
                        for c in records(row, field)]
            explain = "".join(f"<li>{h(c.get('message', ''))} <code>{h(c.get('id', ''))}</code></li>"
                              for c in findings)
            notes = (f"<details><summary>查看 {len(findings)} 项依据</summary><ul>{explain}</ul></details>"
                     if findings else "—")
            cells = (row.get("name"), row.get("bom"), row.get("cpl"), row.get("designStatus"),
                     intent.get("status", "—") if isinstance(intent, dict) else "—")
            rows.append("<tr>" + "".join(f"<td>{h(c)}</td>" for c in cells) + f"<td>{notes}</td></tr>")
        if rows:
            body.extend(["<table class=\"grid\"><thead><tr><th>候选装配</th><th>发单 BOM</th><th>坐标表装配</th>"
                         "<th>设计审查</th><th>场景要求</th><th>需复核的检查项</th></tr></thead><tbody>",
                         *rows, "</tbody></table>"])
    for field, label in (("intent", "所选设计快照"), ("orderIntent", "实际发单文件")):
        intent = report.get(field)
        if not isinstance(intent, dict):
            continue
        body.append(f"<h3>{label} · {h(intent.get('name', ''))} · {h(intent.get('status', ''))}</h3><ul>")
        for item in records(intent, "requirements"):
            body.append(f"<li>{h(intent_requirement_line(item))}</li>")
        body.append("</ul>")
        blocked = records(intent, "blockedRepairs")
        if blocked:
            refs = [str(a.get("designator", "")) for a in blocked]
            body.append(f"<p>场景约束已阻止修复计划。涉及位号 {h('、'.join(refs))}。</p>")
    return "".join(body) + "</section>"


def render_diff(model: dict) -> str:
    diff = model["diff"]
    if not diff:
        return ""
    bom_html = []
    for key, label in (("added", "新增"), ("removed", "移除"), ("changed", "变更")):
        values = diff["bom"][key]
        if values:
            tags = "".join(f'<span class="tag">{h(item)}</span>' for item in values)
        else:
            tags = '<span class="tag tag-empty">无</span>'
        bom_html.append(f'<div class="bom-group"><p>{label}</p><div class="tags">{tags}</div></div>')
    if diff["transitions"]:
        rows = []
        for item in diff["transitions"]:
            rows.append(
                "<tr>"
                f"<td>{h(item['id'] or '—')}</td>"
                f"<td><code>{h(item['ruleId'] or '—')}</code></td>"
                f"<td><span class=\"chip chip-{h(item['from'])}\">{h(item['fromLabel'])}</span>"
                f" <span class=\"arrow\" aria-hidden=\"true\">→</span> "
                f"<span class=\"chip chip-{h(item['to'])}\">{h(item['toLabel'])}</span>"
                f" <code class=\"transition-code\">{h(item['arrow'])}</code></td>"
                f"<td>{h(item['title'] or '—')}</td>"
                "</tr>"
            )
        table = (
            "<table class=\"grid\"><thead><tr>"
            "<th scope=\"col\">检查项</th><th scope=\"col\">规则 ID</th>"
            "<th scope=\"col\">状态翻转</th><th scope=\"col\">标题</th>"
            "</tr></thead><tbody>"
            + "".join(rows)
            + "</tbody></table>"
        )
    else:
        table = '<p class="muted">无状态翻转。</p>'
    verified = ""
    if diff["verifiedLabel"]:
        tone = "good" if diff["verifiedLabel"] == "复核通过" else "bad"
        verified = f'<span class="pill pill-{tone}">{h(diff["verifiedLabel"])}</span>'
    omitted = render_omitted(diff)
    unrelated = ""
    if diff["unrelated"]:
        items = "".join(f"<li>{h(item)}</li>" for item in diff["unrelated"])
        unrelated = f'<div class="subblock"><h3>未纳入闭环的其他变更</h3><ul>{items}</ul></div>'
    return f"""<section id="diff" class="panel diff tone-line-{h(diff['deltaTone'])}" aria-label="修复前后闭环">
  <div class="section-head">
    <h2>修复前后闭环</h2>
    <div class="pill-row">
      <span class="pill pill-{h(diff['netlistTone'])}">{h(diff['netlistLabel'])}</span>
      {verified}
    </div>
  </div>
  <div class="diff-scores">
    <div class="diff-score {h(diff['beforeTone'])}">
      <p>修复前</p>
      <strong>{h(diff['beforeScoreText'])}</strong>
      <span class="badge badge-{h(diff['beforeStatus'].lower())}">{h(diff['beforeStatus'])}</span>
    </div>
    <div class="diff-arrow" aria-hidden="true">→</div>
    <div class="diff-score {h(diff['afterTone'])}">
      <p>修复后</p>
      <strong>{h(diff['afterScoreText'])}</strong>
      <span class="badge badge-{h(diff['afterStatus'].lower())}">{h(diff['afterStatus'])}</span>
    </div>
    <div class="delta pill pill-{h(diff['deltaTone'])}" data-delta="{h(diff['deltaText'])}">{h(diff['deltaText'])}</div>
  </div>
  <div class="subblock">
    <h3>BOM 恢复项</h3>
    <div class="bom-grid">{''.join(bom_html)}</div>
  </div>
  {omitted}
  <div class="subblock">
    <h3>检查项状态翻转</h3>
    {table}
  </div>
  {unrelated}
</section>
"""


def render_omitted(diff: dict) -> str:
    if not diff["beforeOmitted"] and not diff["afterOmitted"] and not diff["beforeVariant"] and not diff["afterVariant"]:
        return ""
    return f"""<div class="subblock omit-grid">
    <div>
      <h3>修复前漏装</h3>
      <p class="muted">变体 {h(diff['beforeVariant'] or '—')}</p>
      {tag_list(diff['beforeOmitted'])}
    </div>
    <div>
      <h3>修复后漏装</h3>
      <p class="muted">变体 {h(diff['afterVariant'] or '—')}</p>
      {tag_list(diff['afterOmitted'])}
    </div>
  </div>
"""


def tag_list(values: list) -> str:
    if not values:
        return '<div class="tags"><span class="tag tag-empty">无</span></div>'
    return '<div class="tags">' + "".join(f'<span class="tag">{h(item)}</span>' for item in values) + "</div>"


def render_checks(model: dict) -> str:
    checks = model["checks"]
    cards = "".join(render_check(item) for item in checks)
    if checks:
        static_empty = ""
    else:
        static_empty = '<p class="empty-static">本次没有诊断项。</p>'
    return f"""<section id="diagnostics" class="panel" aria-label="诊断明细">
  <div class="section-head">
    <h2>诊断明细</h2>
    <p class="muted" id="check-count">{len(checks)} / {len(checks)}</p>
  </div>
  <div class="filters no-print">
    <button type="button" class="filter is-active" data-mode="all" aria-pressed="true">全部</button>
    <button type="button" class="filter" data-mode="critical" aria-pressed="false">严重失败</button>
    <button type="button" class="filter" data-mode="unknown" aria-pressed="false">无法判定</button>
    <button type="button" class="filter" data-mode="pass" aria-pressed="false">通过</button>
    <button type="button" class="filter" data-mode="fixable" aria-pressed="false">可自动修复</button>
    <label class="search">
      <span class="sr-only">搜索位号、网络、规则 ID 或描述</span>
      <input id="search" type="search" placeholder="搜索位号、网络、规则 ID 或描述" autocomplete="off">
    </label>
  </div>
  <div class="check-list">
    {cards}
  </div>
  {static_empty}
  <p id="check-empty" class="empty-static" hidden>没有符合筛选条件的诊断项。</p>
</section>
"""


def render_check(check: dict) -> str:
    chips = [
        f'<span class="chip chip-{h(check["status"])}">{h(check["statusLabel"])}</span>',
        f'<span class="chip chip-{h(check["severity"])}">{h(check["severityLabel"])}</span>',
    ]
    if check["ruleId"]:
        chips.append(f'<code class="rule">{h(check["ruleId"])}</code>')
    if check["category"]:
        chips.append(f'<span class="chip chip-neutral">{h(check["category"])}</span>')
    if check["fixable"]:
        chips.append('<span class="chip chip-fix">可自动修复</span>')
    locs = []
    if check["designator"]:
        locs.append(f'<span class="chip chip-loc">位号 {h(check["designator"])}</span>')
    if check["pin"]:
        locs.append(f'<span class="chip chip-loc">引脚 {h(check["pin"])}</span>')
    if check["net"]:
        locs.append(f'<span class="chip chip-loc">网络 {h(check["net"])}</span>')
    evidence = render_evidence(check["evidence"])
    standard = ""
    if check["standardRef"]:
        standard = f'<p class="standard"><span>规范依据</span> {h(check["standardRef"])}</p>'
    hint = ""
    if check["fixHint"]:
        hint = f'<p class="hint"><span>修复提示</span> {h(check["fixHint"])}</p>'
    message = check["message"] or "（无诊断说明）"
    ident = f'<p class="check-id">{h(check["id"])}</p>' if check["id"] else ""
    return f"""<article class="check" data-check="1" data-status="{h(check['status'])}" data-severity="{h(check['severity'])}" data-fixable="{'1' if check['fixable'] else '0'}" data-q="{h(check['search'])}">
  <div class="check-top">{''.join(chips)}</div>
  <h3>{h(check['title'])}</h3>
  {ident}
  <div class="locs">{''.join(locs)}</div>
  <p class="message">{h(message)}</p>
  {evidence}
  {standard}
  {hint}
</article>
"""


def render_evidence(rows: list) -> str:
    if not rows:
        return '<p class="muted evidence-empty">无确定性证据字段。</p>'
    body = []
    for row in rows:
        if row["href"]:
            value = (
                f'<a href="{h(row["href"])}" target="_blank" rel="noopener noreferrer" '
                f'referrerpolicy="no-referrer">{h(row["value"])}</a>'
            )
        else:
            value = h(row["value"])
        body.append(f"<tr><th scope=\"row\">{h(row['label'])}</th><td>{value}</td></tr>")
    return (
        '<table class="evidence"><tbody>'
        + "".join(body)
        + "</tbody></table>"
    )


def render_repair(model: dict) -> str:
    repair = model["repair"]
    if not repair:
        return ""
    note = ""
    if repair["applicable"] is False:
        note = '<p class="hint">修复方案标记为当前不可直接套用，下列动作仍可审核。</p>'
    elif repair["applicable"] is True:
        note = '<p class="muted">方案标记为可套用。下方为整份计划的命令模板（需先通过 plan 生成 plan.json 并替换工程路径；无 EDA 客户端时可省略 --verify），报告本身不会改动工程。</p>'
    else:
        note = '<p class="muted">下方为整份计划的命令模板，报告本身不会改动工程。</p>'
    cards = []
    for action in repair["actions"]:
        if action["preconditions"]:
            items = "".join(f"<li>{h(line)}</li>" for line in action["preconditions"])
            pre = f"<ul class=\"preconditions\">{items}</ul>"
        else:
            pre = '<p class="muted">无额外前置条件。</p>'
        meta_bits = []
        if action["kind"]:
            meta_bits.append(f'<span class="chip chip-neutral">{h(action["kind"])}</span>')
        if action["designator"]:
            meta_bits.append(f'<span class="chip chip-loc">位号 {h(action["designator"])}</span>')
        if action["variant"]:
            meta_bits.append(f'<span class="chip chip-neutral">变体 {h(action["variant"])}</span>')
        reason = f'<p class="message">{h(action["reason"])}</p>' if action["reason"] else ""
        effect = (
            f'<p class="effect"><span>变更影响</span> {h(action["effect"])}</p>'
            if action["effect"] else '<p class="effect"><span>变更影响</span> —</p>'
        )
        cards.append(
            f"""<article class="action">
      <div class="check-top">
        <code class="rule">{h(action['actionId'] or '—')}</code>
        {''.join(meta_bits)}
      </div>
      {reason}
      <h3>前置条件</h3>
      {pre}
      {effect}
      <div class="cmd">
        <code>{h(action['command'])}</code>
        <button type="button" class="btn btn-on-dark" data-command="{h(action['command'])}">复制命令</button>
      </div>
    </article>"""
        )
    plan_meta = (
        f"工程 {h(repair['project'] or '—')} · 原理图 {h(repair['schematic'] or '—')} · "
        f"变体 {h(repair['variant'] or '—')}"
    )
    return f"""<section id="repair" class="panel" aria-label="可审核修复方案">
  <div class="section-head">
    <h2>可审核修复方案</h2>
  </div>
  <p class="plan-meta">{plan_meta}</p>
  {note}
  {''.join(cards)}
</section>
"""


def render_footer(model: dict) -> str:
    schema_bits = []
    if model["schema"]:
        schema_bits.append(model["schema"])
    diff = model["diff"]
    if diff and diff["schema"]:
        schema_bits.append(diff["schema"])
    schema_line = ""
    if schema_bits:
        schema_line = f'<p class="fine">{h(" · ".join(schema_bits))}</p>'
    return f"""<footer class="colophon">
  <p>{h(PRINCIPLE)}</p>
  <p class="contest">{h(CONTEST)}</p>
  <p class="fine">{h(PRODUCT)} · 离线体检报告 · 页面资源全部内联，不依赖外部网络</p>
  {schema_line}
</footer>
"""


def h(value) -> str:
    return html.escape(str(value), quote=True)


def embed_json(payload) -> str:
    # Keep the data island from closing the surrounding script element.
    text = json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return (
        text.replace("&", "\\u0026")
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def textify(value, fallback: str = "—") -> str:
    if value is None:
        return fallback
    if isinstance(value, bool):
        return "是" if value else "否"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value != value:
            return fallback
        return str(value)
    if isinstance(value, str):
        text = value.strip()
        return text if text else fallback
    if isinstance(value, (list, tuple)):
        parts = [textify(item, fallback="") for item in value]
        parts = [part for part in parts if part]
        return "、".join(parts) if parts else fallback
    if isinstance(value, dict):
        try:
            return json.dumps(value, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            return fallback
    text = str(value).strip()
    return text if text else fallback


def variant_text(value) -> str:
    if isinstance(value, dict):
        for key in ("text", "value", "name", "id"):
            raw = value.get(key)
            if isinstance(raw, str) and raw.strip():
                return raw.strip()
        return textify(value, fallback="")
    return textify(value, fallback="")


def as_int(value):
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if value != value:
            return None
        return int(value)
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped:
            return None
        try:
            return int(stripped, 10)
        except ValueError:
            try:
                return int(float(stripped))
            except ValueError:
                return None
    return None


def as_list(value) -> list:
    if value is None:
        return []
    if isinstance(value, list):
        return list(value)
    if isinstance(value, tuple):
        return list(value)
    return [value]


def text_list(value) -> list:
    items = []
    for item in as_list(value):
        if isinstance(item, dict):
            label = bom_item_label(item)
        else:
            label = textify(item, fallback="")
        if label:
            items.append(label)
    return items


def bom_item_label(item: dict) -> str:
    who = ""
    for key in ("designator", "ref", "supplierPart", "part", "name", "id"):
        raw = item.get(key)
        if isinstance(raw, str) and raw.strip():
            who = raw.strip()
            break
    if "before" in item or "after" in item:
        change = f"{textify(item.get('before'), fallback='—')} → {textify(item.get('after'), fallback='—')}"
        return f"{who} {change}".strip()
    extra = ""
    for key in ("value", "footprint", "change", "field"):
        if key in item and item.get(key) not in (None, "", [], {}):
            extra = textify(item.get(key), fallback="")
            break
    if who and extra:
        return f"{who} {extra}"
    if who:
        return who
    if extra:
        return extra
    return textify(item, fallback="")


def precondition_lines(value) -> list:
    if value is None:
        return []
    if isinstance(value, str):
        text = value.strip()
        return [text] if text else []
    if isinstance(value, dict):
        lines = []
        for key, item in value.items():
            lines.append(f"{textify(key, fallback='条件')}：{textify(item)}")
        return lines
    if isinstance(value, (list, tuple)):
        lines = []
        for item in value:
            if isinstance(item, dict):
                lines.extend(precondition_lines(item))
            else:
                text = textify(item, fallback="")
                if text:
                    lines.append(text)
        return lines
    text = textify(value, fallback="")
    return [text] if text else []


def norm_status(value) -> str:
    text = str(value or "").strip().lower()
    if text in STATUS_BADGE:
        return text
    return "unknown"


def norm_severity(value) -> str:
    text = str(value or "").strip().lower()
    if text in SEVERITY_WORD:
        return text
    return "info"


def tri_bool(value):
    if isinstance(value, bool):
        return value
    return None


def format_delta(value, before, after):
    number = as_int(value)
    if number is None and before is not None and after is not None:
        number = after - before
    if number is None:
        return None, "—"
    if number > 0:
        return number, f"+{number}"
    return number, str(number)


def score_tone(score) -> str:
    if score is None:
        return "tone-unknown"
    if score >= 90:
        return "tone-good"
    if score >= 60:
        return "tone-warn"
    return "tone-bad"


def band_text(score, status: str = "") -> str:
    if score is None:
        return "未给出分数"
    if status == "fail":
        return "阻断区间" if score < 60 else "存在未通过项（需复核）"
    if status == "unknown":
        return "证据不足（拒绝放行）"
    if score >= 90:
        return "通过区间"
    if score >= 60:
        return "复核区间"
    return "阻断区间"


def verdict_text(status: str) -> str:
    if status == "pass":
        return "已覆盖检查通过"
    if status == "fail":
        return "存在未通过项"
    return "证据不足，拒绝放行"


def gauge_offset(score) -> str:
    if score is None:
        ratio = 0.0
    else:
        ratio = max(0.0, min(100.0, float(score))) / 100.0
    return f"{GAUGE_CIRC * (1.0 - ratio):.3f}"


def is_url_key(key) -> bool:
    token = "".join(ch for ch in str(key).lower() if ch.isalnum())
    if not token:
        return False
    if token in {"datasheet", "url", "href", "link", "datasheeturl"}:
        return True
    return token.endswith("url") or token.endswith("datasheet") or token.endswith("href")


def coerce_url_value(value):
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("url", "href", "datasheet", "link"):
            raw = value.get(key)
            if isinstance(raw, str):
                return raw
    return None


def safe_http_url(value):
    if not isinstance(value, str):
        return None
    candidate = value.strip()
    if not candidate:
        return None
    if any(ch.isspace() or ord(ch) < 32 for ch in candidate):
        return None
    lowered = candidate.lower()
    if "javascript:" in lowered or "vbscript:" in lowered or lowered.startswith("data:"):
        return None
    if lowered.startswith("https://"):
        rest = candidate[8:]
    elif lowered.startswith("http://"):
        rest = candidate[7:]
    else:
        return None
    if not rest or any(ch in rest for ch in "<>\"'\\"):
        return None
    return candidate


def read_json(path: Path):
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        print(f"无法读取 {path}: {exc}", file=sys.stderr)
        return None
    try:
        payload = json.loads(raw)
    except json.JSONDecodeError as exc:
        print(f"JSON 无法解析 {path}: {exc}", file=sys.stderr)
        return None
    if not isinstance(payload, dict):
        print(f"JSON 根节点必须是对象: {path}", file=sys.stderr)
        return None
    return payload


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        prog="python3 -m pcb_doctor.report_html",
        description="把 PCB Doctor 体检报告渲染成离线单页 HTML。",
    )
    parser.add_argument("report", help="pcb-doctor/report/v2 JSON 路径")
    parser.add_argument("--out", required=True, help="输出 HTML 路径")
    parser.add_argument("--diff", help="可选 pcb-doctor/diff/v1 JSON 路径")
    args = parser.parse_args(argv)
    report = read_json(Path(args.report))
    if report is None:
        return 1
    diff = None
    if args.diff:
        diff = read_json(Path(args.diff))
        if diff is None:
            return 1
    page = render_html_report(report, diff)
    destination = Path(args.out)
    try:
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(page, encoding="utf-8")
    except OSError as exc:
        print(f"无法写入 {destination}: {exc}", file=sys.stderr)
        return 1
    print(destination)
    return 0


PAGE_CSS = """
:root {
  --bg: #f3f1ea;
  --glow: #dceee4;
  --surface: #fffcf7;
  --surface-2: #f7f4ec;
  --ink: #17211c;
  --muted: #5e6b63;
  --line: #ddd6c8;
  --accent: #0f6e56;
  --accent-ink: #0b5340;
  --accent-soft: rgba(15, 110, 86, 0.12);
  --copper: #b86a32;
  --good: #0c7a4b;
  --good-bg: #e5f6ee;
  --warn: #9a5b00;
  --warn-bg: #fff1d6;
  --bad: #b42318;
  --bad-bg: #fdecea;
  --info: #1d5f99;
  --info-bg: #e7f1fa;
  --unknown: #52606d;
  --unknown-bg: #eef1f4;
  --shadow: 0 12px 32px rgba(23, 33, 28, 0.06);
  --mono: ui-monospace, "SFMono-Regular", Menlo, Consolas, monospace;
  --sans: "Segoe UI", "PingFang SC", "Hiragino Sans GB", "Noto Sans SC", "Microsoft YaHei", sans-serif;
  --topbar: rgba(243, 241, 234, 0.92);
  color-scheme: light;
}
[data-theme="dark"] {
  --bg: #101613;
  --glow: #16382c;
  --surface: #18211c;
  --surface-2: #202a24;
  --ink: #e7f0ea;
  --muted: #a3b5ab;
  --line: #314038;
  --accent: #3dcb9a;
  --accent-ink: #b9ffe2;
  --accent-soft: rgba(61, 203, 154, 0.16);
  --copper: #e0a15a;
  --good: #3dcb9a;
  --good-bg: #123228;
  --warn: #f0b429;
  --warn-bg: #3a2c12;
  --bad: #ff8d84;
  --bad-bg: #3c1c1c;
  --info: #79b8ff;
  --info-bg: #16283a;
  --unknown: #c5d0da;
  --unknown-bg: #24303b;
  --shadow: 0 14px 36px rgba(0, 0, 0, 0.35);
  --topbar: rgba(16, 22, 19, 0.92);
  color-scheme: dark;
}
* { box-sizing: border-box; }
html { scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: var(--sans);
  color: var(--ink);
  background:
    radial-gradient(900px 420px at 0% -10%, var(--glow), transparent 55%),
    var(--bg);
  line-height: 1.55;
  font-size: 15px;
}
a { color: var(--accent-ink); }
code, .rule, .transition-code { font-family: var(--mono); }
.skip {
  position: absolute;
  left: 12px;
  top: -40px;
  background: var(--surface);
  color: var(--ink);
  padding: 8px 12px;
  border-radius: 8px;
  z-index: 30;
}
.skip:focus { top: 12px; }
.topbar {
  position: sticky;
  top: 0;
  z-index: 20;
  backdrop-filter: blur(16px);
  background: var(--topbar);
  border-bottom: 1px solid var(--line);
}
.topbar-inner, main, .colophon, .scale-note {
  width: min(1120px, calc(100% - 32px));
  margin-left: auto;
  margin-right: auto;
}
.topbar-inner { padding: 16px 0 14px; }
.brand-row, .toolbar, .section-head, .pill-row, .check-top, .locs, .filters, .tags {
  display: flex;
  flex-wrap: wrap;
  gap: 8px;
  align-items: center;
}
.brand-row, .section-head { justify-content: space-between; align-items: flex-end; }
.brand { display: flex; gap: 12px; align-items: center; }
.logo { width: 36px; height: 36px; flex: none; }
.logo rect { fill: var(--accent-soft); stroke: var(--accent); stroke-width: 1.6; }
.logo path { fill: none; stroke: var(--accent); stroke-width: 1.8; stroke-linecap: round; stroke-linejoin: round; }
.logo circle { fill: var(--copper); }
.eyebrow, .kpi-label, .kpi-foot, .gauge-unit, .gauge-band, .gauge-meta, .muted, .fine, .plan-meta, .status-word {
  color: var(--muted);
}
.eyebrow { margin: 0; font-size: 12px; letter-spacing: 0.08em; text-transform: uppercase; }
h1, h2, h3, p { margin: 0; }
h1 { font-size: 28px; letter-spacing: -0.04em; line-height: 1.1; }
h2 { font-size: 20px; letter-spacing: -0.03em; }
h3 { font-size: 16px; }
.brand-side { text-align: right; }
.status-word { margin-top: 4px; font-size: 12px; }
.badge {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 700;
  letter-spacing: 0.08em;
}
.badge-pass { background: var(--good-bg); color: var(--good); }
.badge-fail { background: var(--bad-bg); color: var(--bad); }
.badge-unknown { background: var(--unknown-bg); color: var(--unknown); }
.toolbar { margin-top: 12px; }
.btn, .filter {
  appearance: none;
  font: inherit;
  cursor: pointer;
  border-radius: 999px;
  border: 1px solid var(--line);
  background: var(--surface);
  color: var(--ink);
  padding: 7px 12px;
  font-size: 13px;
}
.btn:hover, .filter:hover { border-color: var(--accent); }
.btn-strong { background: var(--ink); color: var(--bg); border-color: var(--ink); }
.btn-on-dark { background: transparent; color: #e7f6ef; border-color: rgba(231, 246, 239, 0.35); }
.meta {
  display: grid;
  grid-template-columns: repeat(5, minmax(0, 1fr));
  gap: 10px;
  margin: 14px 0 0;
}
.meta div {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 12px;
  padding: 8px 10px;
  min-width: 0;
}
.meta dt { color: var(--muted); font-size: 11px; }
.meta dd { margin: 2px 0 0; font-size: 13px; overflow-wrap: anywhere; }
main { padding-bottom: 28px; }
.root-cause { margin-top: 18px; display: grid; gap: 12px; }
.release-gate { margin: 0; padding: 12px 14px; border-radius: 14px; font-size: 18px; font-weight: 720; }
.release-bad { background: var(--bad-bg); color: var(--bad); }
.release-warn { background: var(--warn-bg); color: var(--warn); }
.release-good { background: var(--good-bg); color: var(--good); }
.cause-card {
  background: var(--surface);
  border: 1px solid var(--bad);
  border-radius: 18px;
  padding: 14px 16px;
  box-shadow: var(--shadow);
}
.cause-card h2 { margin: 0 0 8px; font-size: 18px; }
.cause-explain, .cause-stages, .cause-empty { margin: 6px 0; }
.repair-badge {
  display: inline-block;
  margin-top: 6px;
  padding: 2px 8px;
  border-radius: 999px;
  background: var(--warn-bg);
  color: var(--warn);
  font-size: 12px;
  font-weight: 650;
}
.cause-rules { margin: 8px 0 0; padding-left: 18px; }
.partial-caution {
  margin: 10px 0 0;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--warn-bg);
  color: var(--warn);
  font-weight: 650;
}
.gauge-score.is-partial { font-size: 28px; letter-spacing: -0.03em; }
.overview {
  display: grid;
  grid-template-columns: 260px 1fr;
  gap: 14px;
  margin-top: 22px;
}
.gauge-card, .kpi, .panel, .check, .action {
  background: var(--surface);
  border: 1px solid var(--line);
  border-radius: 18px;
  box-shadow: var(--shadow);
}
.gauge-card { padding: 16px 16px 18px; text-align: center; }
.gauge-stack {
  width: 196px;
  height: 196px;
  margin: 0 auto;
  display: grid;
  place-items: center;
}
.gauge-stack > * { grid-area: 1 / 1; }
.gauge { width: 196px; height: 196px; }
.gauge-track, .gauge-value { fill: none; stroke-width: 10; }
.gauge-track { stroke: var(--line); }
.gauge-value { stroke-linecap: round; }
.tone-good .gauge-value, .tone-good .gauge-score { stroke: var(--good); color: var(--good); }
.tone-warn .gauge-value, .tone-warn .gauge-score { stroke: var(--warn); color: var(--warn); }
.tone-bad .gauge-value, .tone-bad .gauge-score { stroke: var(--bad); color: var(--bad); }
.tone-unknown .gauge-value, .tone-unknown .gauge-score { stroke: var(--muted); color: var(--muted); }
.gauge-copy { text-align: center; }
.gauge-score {
  font-size: 52px;
  font-weight: 720;
  letter-spacing: -0.05em;
  line-height: 0.9;
  font-variant-numeric: tabular-nums;
}
.gauge-unit { font-size: 12px; margin-top: 2px; }
.gauge-band { margin-top: 4px; font-weight: 650; }
.verdict { margin-top: 4px; }
.gauge-meta { margin-top: 4px; font-size: 12px; }
.kpi-grid { display: grid; grid-template-columns: 1fr 1fr; gap: 12px; }
.kpi { padding: 16px 16px 14px; }
.kpi-label { font-size: 13px; }
.kpi-value {
  margin: 6px 0 2px;
  font-size: 40px;
  line-height: 1;
  font-weight: 720;
  letter-spacing: -0.05em;
  font-variant-numeric: tabular-nums;
}
.kpi-critical .kpi-value { color: var(--bad); }
.kpi-warning .kpi-value { color: var(--warn); }
.kpi-pass .kpi-value { color: var(--good); }
.kpi-unknown .kpi-value { color: var(--info); }
.kpi-foot { font-size: 12px; }
.scale-note { margin-top: 10px; color: var(--muted); font-size: 12px; }
.panel { margin-top: 16px; padding: 16px; }
.diff { border-top: 4px solid var(--accent); }
.tone-line-good { border-top-color: var(--good); }
.tone-line-bad { border-top-color: var(--bad); }
.tone-line-unknown { border-top-color: var(--copper); }
.diff-scores {
  display: flex;
  flex-wrap: wrap;
  gap: 16px;
  align-items: center;
  margin-top: 14px;
}
.diff-score {
  min-width: 140px;
  padding: 12px 14px;
  border-radius: 14px;
  background: var(--surface-2);
}
.diff-score strong {
  display: block;
  font-size: 52px;
  line-height: 0.95;
  letter-spacing: -0.05em;
  font-variant-numeric: tabular-nums;
}
.diff-score.tone-good strong { color: var(--good); }
.diff-score.tone-warn strong { color: var(--warn); }
.diff-score.tone-bad strong { color: var(--bad); }
.diff-score.tone-unknown strong { color: var(--muted); }
.diff-arrow { font-size: 32px; color: var(--muted); }
.delta { font-size: 22px; font-weight: 720; font-variant-numeric: tabular-nums; }
.pill {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 700;
}
.pill-good { background: var(--good-bg); color: var(--good); }
.pill-bad { background: var(--bad-bg); color: var(--bad); }
.pill-unknown { background: var(--unknown-bg); color: var(--unknown); }
.subblock { margin-top: 16px; }
.subblock h3 { margin-bottom: 8px; }
.bom-grid, .omit-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 10px; }
.omit-grid { grid-template-columns: 1fr 1fr; }
.bom-group {
  background: var(--surface-2);
  border-radius: 12px;
  padding: 10px;
}
.bom-group p { font-size: 12px; color: var(--muted); margin-bottom: 6px; }
.tag {
  display: inline-flex;
  border-radius: 8px;
  padding: 3px 8px;
  background: var(--accent-soft);
  color: var(--accent-ink);
  font-family: var(--mono);
  font-size: 12px;
  overflow-wrap: anywhere;
}
.tag-empty { background: var(--surface); color: var(--muted); border: 1px dashed var(--line); }
.grid, .evidence { width: 100%; border-collapse: collapse; }
.grid th, .grid td, .evidence th, .evidence td {
  text-align: left;
  padding: 8px 8px;
  border-bottom: 1px solid var(--line);
  vertical-align: top;
  overflow-wrap: anywhere;
}
.grid th, .evidence th { color: var(--muted); font-weight: 650; font-size: 12px; }
.evidence th { width: 9.5rem; }
.filters { margin: 12px 0; }
.filter.is-active { background: var(--ink); color: var(--bg); border-color: var(--ink); }
.search { flex: 1; min-width: 220px; }
.search input {
  width: 100%;
  font: inherit;
  color: var(--ink);
  background: var(--surface-2);
  border: 1px solid var(--line);
  border-radius: 999px;
  padding: 8px 12px;
}
.check-list { display: grid; gap: 12px; }
.check, .action { padding: 14px 14px 14px 16px; box-shadow: none; }
.check { border-left: 4px solid var(--unknown); }
.check[data-status="pass"] { border-left-color: var(--good); }
.check[data-status="fail"] { border-left-color: var(--bad); }
.check[data-status="unknown"] { border-left-color: var(--copper); }
.check h3, .action h3 { margin: 8px 0 4px; }
.check-id { color: var(--muted); font-family: var(--mono); font-size: 12px; }
.message { white-space: pre-wrap; overflow-wrap: anywhere; }
.chip {
  display: inline-flex;
  align-items: center;
  border-radius: 999px;
  padding: 2px 8px;
  font-size: 12px;
  font-weight: 650;
  background: var(--surface-2);
}
.chip-pass { background: var(--good-bg); color: var(--good); }
.chip-fail, .chip-critical { background: var(--bad-bg); color: var(--bad); }
.chip-warning { background: var(--warn-bg); color: var(--warn); }
.chip-info, .chip-unknown { background: var(--info-bg); color: var(--info); }
.chip-fix { background: var(--accent-soft); color: var(--accent-ink); }
.chip-loc { font-family: var(--mono); }
.chip-neutral { color: var(--muted); }
.rule {
  font-size: 12px;
  background: var(--surface-2);
  border-radius: 8px;
  padding: 2px 6px;
}
.standard, .hint, .effect {
  margin-top: 8px;
  padding: 8px 10px;
  border-radius: 10px;
  background: var(--surface-2);
  overflow-wrap: anywhere;
}
.standard span, .hint span, .effect span {
  display: block;
  color: var(--muted);
  font-size: 11px;
  font-weight: 700;
  letter-spacing: 0.04em;
}
.hint { background: var(--warn-bg); }
.evidence { margin-top: 10px; }
.evidence a { overflow-wrap: anywhere; }
.empty-static { margin-top: 8px; color: var(--muted); }
.plan-meta { margin: 8px 0; font-size: 13px; }
.action { margin-top: 12px; }
.preconditions { margin: 6px 0 0; padding-left: 18px; }
.cmd {
  margin-top: 10px;
  display: flex;
  gap: 8px;
  align-items: flex-start;
  background: #10211c;
  color: #d7f5e8;
  border-radius: 12px;
  padding: 10px;
}
.cmd code {
  flex: 1;
  white-space: pre-wrap;
  word-break: break-all;
  font-size: 12.5px;
}
.cmd code::before { content: "$ "; color: #7dcea0; }
.colophon {
  padding: 8px 0 36px;
  text-align: center;
}
.colophon p + p { margin-top: 6px; }
.contest { font-weight: 720; color: var(--accent-ink); }
.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  border: 0;
}
:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }
@media (max-width: 860px) {
  .overview, .meta, .bom-grid, .omit-grid { grid-template-columns: 1fr 1fr; }
  .overview { grid-template-columns: 1fr; }
  h1 { font-size: 24px; }
  .gauge-score, .diff-score strong { font-size: 44px; }
}
@media (max-width: 560px) {
  .meta, .kpi-grid, .bom-grid, .omit-grid { grid-template-columns: 1fr; }
}
@media (prefers-reduced-motion: reduce) {
  html { scroll-behavior: auto; }
}
@media print {
  :root, [data-theme="dark"] {
    --bg: #fff;
    --surface: #fff;
    --surface-2: #fff;
    --ink: #111;
    --muted: #333;
    --line: #ccc;
    --shadow: none;
    --topbar: #fff;
    --good: #0c7a4b;
    --warn: #9a5b00;
    --bad: #b42318;
    --accent-ink: #0b5340;
  }
  .no-print, .skip { display: none !important; }
  .topbar { position: static; }
  .check, .action, .kpi, .gauge-card, .cause-card { break-inside: avoid; }
  [data-check][hidden] { display: block !important; }
  #check-empty { display: none !important; }
  body { background: #fff; }
}
"""

THEME_BOOT = """
(function () {
  var theme = "light";
  try {
    var saved = localStorage.getItem("pcb-doctor-theme");
    if (saved === "dark" || saved === "light") {
      theme = saved;
    } else if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      theme = "dark";
    }
  } catch (err) {
    theme = "light";
  }
  document.documentElement.setAttribute("data-theme", theme);
})();
"""

PAGE_JS = """
(function () {
  var root = document.documentElement;
  var themeBtn = document.getElementById("theme-btn");

  function currentTheme() {
    return root.getAttribute("data-theme") === "dark" ? "dark" : "light";
  }

  function applyTheme(theme) {
    root.setAttribute("data-theme", theme);
    if (themeBtn) {
      themeBtn.setAttribute("aria-label", theme === "dark" ? "切换为亮色主题" : "切换为暗色主题");
    }
    try {
      localStorage.setItem("pcb-doctor-theme", theme);
    } catch (err) {}
  }

  if (themeBtn) {
    themeBtn.addEventListener("click", function () {
      applyTheme(currentTheme() === "dark" ? "light" : "dark");
    });
  }
  applyTheme(currentTheme());

  var filters = document.querySelectorAll("[data-mode]");
  var search = document.getElementById("search");
  var empty = document.getElementById("check-empty");
  var counter = document.getElementById("check-count");
  var active = "all";

  function applyFilter() {
    var query = "";
    if (search && search.value) {
      query = search.value.trim().toLowerCase();
    }
    var cards = document.querySelectorAll("[data-check]");
    var visible = 0;
    for (var i = 0; i < cards.length; i++) {
      var card = cards[i];
      var show = true;
      var status = card.getAttribute("data-status") || "";
      var severity = card.getAttribute("data-severity") || "";
      var fixable = card.getAttribute("data-fixable") || "";
      if (active === "critical") {
        show = status === "fail" && severity === "critical";
      } else if (active === "unknown") {
        show = status === "unknown";
      } else if (active === "pass") {
        show = status === "pass";
      } else if (active === "fixable") {
        show = fixable === "1";
      }
      if (show && query) {
        var hay = card.getAttribute("data-q") || "";
        show = hay.toLowerCase().indexOf(query) !== -1;
      }
      card.hidden = !show;
      if (show) {
        visible += 1;
      }
    }
    if (empty) {
      empty.hidden = cards.length === 0 ? true : visible !== 0;
    }
    if (counter) {
      counter.textContent = String(visible) + " / " + String(cards.length);
    }
  }

  for (var f = 0; f < filters.length; f++) {
    filters[f].addEventListener("click", function (event) {
      var button = event.currentTarget;
      active = button.getAttribute("data-mode") || "all";
      for (var j = 0; j < filters.length; j++) {
        var on = filters[j] === button;
        filters[j].classList.toggle("is-active", on);
        filters[j].setAttribute("aria-pressed", on ? "true" : "false");
      }
      applyFilter();
    });
  }
  if (search) {
    search.addEventListener("input", applyFilter);
  }
  applyFilter();

  function copyText(text, button) {
    var previous = button.textContent;
    function done() {
      button.textContent = "已复制";
      window.setTimeout(function () {
        button.textContent = previous;
      }, 1400);
    }
    function fallback() {
      var area = document.createElement("textarea");
      area.value = text;
      area.setAttribute("readonly", "readonly");
      area.style.position = "fixed";
      area.style.left = "-9999px";
      document.body.appendChild(area);
      area.select();
      try {
        document.execCommand("copy");
      } catch (err) {}
      document.body.removeChild(area);
      done();
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(text).then(done, fallback);
    } else {
      fallback();
    }
  }

  var copyButtons = document.querySelectorAll("[data-command]");
  for (var c = 0; c < copyButtons.length; c++) {
    copyButtons[c].addEventListener("click", function (event) {
      var button = event.currentTarget;
      copyText(button.getAttribute("data-command") || "", button);
    });
  }

  var printBtn = document.getElementById("print-btn");
  if (printBtn) {
    printBtn.addEventListener("click", function () {
      window.print();
    });
  }

  var exportBtn = document.getElementById("export-btn");
  if (exportBtn) {
    exportBtn.addEventListener("click", function () {
      var payload = {};
      var node = document.getElementById("pcb-data");
      if (node) {
        try {
          payload = JSON.parse(node.textContent || "{}");
        } catch (err) {
          payload = {};
        }
      }
      downloadMarkdown(buildMarkdown(payload));
    });
  }

  function downloadMarkdown(markdown) {
    var blob = new Blob([markdown], { type: "text/markdown;charset=utf-8" });
    var link = document.createElement("a");
    var url = URL.createObjectURL(blob);
    link.href = url;
    link.download = "pcb-doctor-report.md";
    document.body.appendChild(link);
    link.click();
    document.body.removeChild(link);
    window.setTimeout(function () {
      URL.revokeObjectURL(url);
    }, 1000);
  }

  function cell(value) {
    if (value === null || value === undefined) {
      return "";
    }
    return String(value).split("|").join("\\\\|").split("\\n").join(" ");
  }

  function line(label, value) {
    return "- " + label + "：" + cell(value) + "\\n";
  }

  function buildMarkdown(data) {
    var summary = data.summary || {};
    var lines = [];
    lines.push("# PCB Doctor 体检纪要");
    lines.push("");
    lines.push(line("工程", data.project || "—").trimEnd());
    lines.push(line("原理图", data.schematic || "—").trimEnd());
    lines.push(line("装配变体", data.variant || "—").trimEnd());
    lines.push(line("EDA 版本", data.edaVersion || "—").trimEnd());
    lines.push(line("取证来源", data.bomSource || "—").trimEnd());
    lines.push(line("状态", data.statusBadge || "—").trimEnd());
    if (typeof data.orderVerified === "boolean") {
      lines.push(line("发单核验", data.orderVerified ? "通过" : "尚未通过完整核验").trimEnd());
    }
    lines.push(line("健康度", data.healthText || "—").trimEnd());
    lines.push("");
    lines.push("## 指标");
    lines.push("");
    lines.push("| 项 | 数量 |");
    lines.push("| --- | --- |");
    lines.push("| 严重阻断 | " + cell(summary.criticalFailures) + " |");
    lines.push("| 告警 | " + cell(summary.warnings) + " |");
    lines.push("| 通过 | " + cell(summary.passed) + " |");
    lines.push("| 无法判定 | " + cell(summary.unknown) + " |");
    lines.push("| 可自动修复 | " + cell(summary.fixableCount) + " |");
    lines.push("");
    lines.push("## 诊断");
    lines.push("");
    var checks = data.checks || [];
    if (!checks.length) {
      lines.push("本次没有诊断项。");
      lines.push("");
    }
    for (var i = 0; i < checks.length; i++) {
      var item = checks[i];
      lines.push("### " + cell(item.statusLabel) + " · " + cell(item.ruleId) + " · " + cell(item.title));
      lines.push("");
      lines.push(line("位号", item.designator || "—").trimEnd());
      lines.push(line("引脚", item.pin || "—").trimEnd());
      lines.push(line("网络", item.net || "—").trimEnd());
      lines.push(line("严重度", item.severityLabel || "—").trimEnd());
      lines.push("");
      lines.push(cell(item.message || "（无诊断说明）"));
      lines.push("");
      var evidence = item.evidence || [];
      if (evidence.length) {
        lines.push("| 证据 | 值 |");
        lines.push("| --- | --- |");
        for (var e = 0; e < evidence.length; e++) {
          lines.push("| " + cell(evidence[e].label) + " | " + cell(evidence[e].value) + " |");
        }
        lines.push("");
      }
      if (item.standardRef) {
        lines.push("规范依据：" + cell(item.standardRef));
        lines.push("");
      }
      if (item.fixHint) {
        lines.push("修复提示：" + cell(item.fixHint));
        lines.push("");
      }
    }
    if (data.diff) {
      var diff = data.diff;
      lines.push("## 修复前后闭环");
      lines.push("");
      lines.push(cell(diff.beforeScoreText) + " → " + cell(diff.afterScoreText) + " (" + cell(diff.deltaText) + ")");
      lines.push("");
      lines.push(cell(diff.netlistLabel));
      lines.push("");
      lines.push("### BOM 恢复项");
      lines.push("");
      lines.push("- 新增：" + cell((diff.bom && diff.bom.added || []).join("、") || "无"));
      lines.push("- 移除：" + cell((diff.bom && diff.bom.removed || []).join("、") || "无"));
      lines.push("- 变更：" + cell((diff.bom && diff.bom.changed || []).join("、") || "无"));
      lines.push("");
      var transitions = diff.transitions || [];
      if (transitions.length) {
        lines.push("| 规则 | 翻转 | 标题 |");
        lines.push("| --- | --- | --- |");
        for (var t = 0; t < transitions.length; t++) {
          lines.push("| " + cell(transitions[t].ruleId) + " | " + cell(transitions[t].arrow) + " | " + cell(transitions[t].title) + " |");
        }
        lines.push("");
      }
    }
    if (data.repair && data.repair.actions) {
      lines.push("## 可审核修复方案");
      lines.push("");
      var actions = data.repair.actions;
      for (var a = 0; a < actions.length; a++) {
        var action = actions[a];
        lines.push("### " + cell(action.actionId || "动作"));
        lines.push("");
        lines.push(line("位号", action.designator || "—").trimEnd());
        lines.push(line("影响", action.effect || "—").trimEnd());
        var pres = action.preconditions || [];
        for (var p = 0; p < pres.length; p++) {
          lines.push("- [ ] " + cell(pres[p]));
        }
        lines.push("");
        lines.push("```");
        lines.push(String(action.command || ""));
        lines.push("```");
        lines.push("");
      }
    }
    lines.push("---");
    lines.push("");
    lines.push(data.principle || "");
    lines.push("");
    lines.push(data.contest || "");
    lines.push("");
    return lines.join("\\n");
  }
})();
"""


if __name__ == "__main__":
    sys.exit(main())
