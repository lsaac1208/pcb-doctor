"""Replay one captured order against sibling variants of the same design."""

import csv

from . import EvidenceError, bom_items
from .diff import same_netlist
from .order_bom import check_order_bom, expected_assembly, read_order_bom
from .pack_check import check_parsed_pack
from .rules import audit


def validate_intent(intent):
    if not isinstance(intent, dict) or intent.get("schema") != "pcb-doctor/order-intent/v1":
        raise EvidenceError("意图文件需要 pcb-doctor/order-intent/v1 格式。")
    fields = {"mustFit", "mustOmit", "requiredChecks"}
    if set(intent) - fields - {"schema", "name"} or not isinstance(intent.get("name"), str) or not intent["name"].strip():
        raise EvidenceError("意图需要场景名称，且不能包含未知字段。")
    for field in fields:
        vals = intent.get(field, [])
        if (not isinstance(vals, list) or any(not isinstance(v, str) or not v.strip() or v != v.strip() for v in vals)
                or len(vals) != len(set(vals))):
            raise EvidenceError(f"意图字段 {field} 需要唯一且非空的字符串。")
    if not any(intent.get(k) for k in fields):
        raise EvidenceError("请至少声明一项装配或功能要求。")
    if set(intent.get("mustFit", [])) & set(intent.get("mustOmit", [])):
        raise EvidenceError("同一意图不能同时要求同一位号装配与不装配。")


def evaluate_intent(intent, snapshot, design):
    """Evaluate the declared requirements on this snapshot, without modifying its audit."""
    known = {c["id"]: c for c in design["checks"]}
    evidence_error = ""
    try:
        fitted = expected_assembly(snapshot)
        basis = bom_items(snapshot["basisBom"])
    except (EvidenceError, TypeError, AttributeError, ValueError, KeyError) as exc:
        fitted, basis = {}, {}
        evidence_error = str(exc)
    tests = []
    for field in ("mustFit", "mustOmit", "requiredChecks"):
        for key in intent.get(field, []):
            status = "unknown"
            if field == "requiredChecks":
                check = known.get(key)
                if check and not evidence_error:
                    status = check["status"]
                reason = evidence_error or (check["message"] if check else "当前快照缺少此项可核验的检查。")
            else:
                reason = evidence_error or "基础装配证据无法确认此位号。"
                if key in basis:
                    present = key in fitted
                    status = "pass" if present == (field == "mustFit") else "fail"
                    reason = f"目标变体 BOM {'包含' if present else '未包含'} {key}。"
            tests.append({"requirement": field, "key": key, "status": status, "reason": reason})
    statuses = {t["status"] for t in tests}
    status = "unknown" if "unknown" in statuses else ("fail" if "fail" in statuses else "pass")
    return {"name": intent["name"], "scope": "design-snapshot", "status": status, "requirements": tests}


def evaluate_order_intent(design_intent, bom_payload, parsed_cpl, matched_intent):
    """Check population in the supplied files. Electrical evidence needs a matching snapshot."""
    try:
        _, bom_lines = read_order_bom(bom_payload)
    except (EvidenceError, UnicodeError, csv.Error):
        bom_lines = None
    cpl_lines = None
    if parsed_cpl and parsed_cpl["rows"] and not (parsed_cpl["duplicates"] or parsed_cpl["malformed"]):
        cpl_lines = {row["designator"]: row["line"] for row in parsed_cpl["rows"]}
    matched_checks = {r["key"]: r for r in (matched_intent or {}).get("requirements", [])
                      if r["requirement"] == "requiredChecks"}
    tests = []
    for item in design_intent["requirements"]:
        kind, key = item["requirement"], item["key"]
        if kind == "requiredChecks":
            match = matched_checks.get(key)
            tests.append(dict(match) if match else dict(item, status="unknown",
                         reason="实际 BOM 与坐标尚未共同匹配到可核验此检查的快照。"))
            continue
        if item["status"] == "unknown":
            tests.append(dict(item))
            continue
        sources = {}
        for name, lines in (("bom", bom_lines), ("cpl", cpl_lines)):
            if lines is None:
                sources[name] = {"status": "unknown"}
            else:
                present = key in lines
                sources[name] = {"status": "pass" if present == (kind == "mustFit") else "fail",
                                 "present": present, "line": lines.get(key)}
        statuses = {s["status"] for s in sources.values()}
        status = "fail" if "fail" in statuses else ("unknown" if "unknown" in statuses else "pass")
        summary = []
        for name, source in sources.items():
            label = "发单 BOM" if name == "bom" else "发单坐标"
            detail = "无法核验" if source["status"] == "unknown" else (
                f"第 {source['line']} 行含 {key}" if source["present"] else f"缺少 {key}")
            summary.append(f"{label}{detail}")
        tests.append(dict(item, status=status, reason="；".join(summary), sources=sources))
    statuses = {t["status"] for t in tests}
    status = "fail" if "fail" in statuses else ("unknown" if "unknown" in statuses else "pass")
    return {"name": design_intent["name"], "scope": "shipment-files", "status": status, "requirements": tests}


def _variant_id(snapshot):
    variant = snapshot.get("variant")
    value = variant.get("value") if isinstance(variant, dict) else None
    if not isinstance(value, str) or not value.strip():
        raise EvidenceError("快照缺少有效的变体标识。")
    return value


def _validate_family(target, alternatives):
    seen = {_variant_id(target)}
    basis = bom_items(target.get("basisBom"))
    for other in alternatives:
        if not isinstance(other, dict):
            raise EvidenceError("候选快照必须是对象。")
        value = _variant_id(other)
        if value in seen:
            raise EvidenceError("候选与目标之间的变体标识必须唯一。")
        seen.add(value)
        if (other.get("project") != target.get("project")
                or other.get("schematic") != target.get("schematic")
                or not same_netlist(target.get("netlist"), other.get("netlist"))
                or basis != bom_items(other.get("basisBom"))):
            raise EvidenceError("候选来自不同的工程、原理图、网表修订或基础 BOM。请提供同一版设计的变体。")


def _exceptions(report):
    return [{k: item[k] for k in ("id", "status", "target", "message")}
            for item in report["checks"] if item["status"] != "pass"]


def _row(snapshot, design, bom, cpl):
    cpl_status = cpl["status"]
    if any(item["status"] != "pass" for item in cpl["checks"]
           if item["ruleId"] == "R-CPL-INTEGRITY"):
        cpl_status = "unknown"
    assembly_check = next(item for item in design["checks"] if item["ruleId"] == "R-EVAR-DIFF")
    statuses = {"bom": bom["status"], "cpl": cpl_status}
    if (assembly_check["status"] != "pass" or
            any(c["ruleId"] == "R-ORDER-BOM-EVIDENCE" for c in bom["checks"])):
        statuses = dict.fromkeys(statuses, "unknown")
    return {
        "id": _variant_id(snapshot), "name": design["variant"], **statuses,
        "filesToReview": [key for key, status in statuses.items() if status == "fail"],
        "bomFindings": _exceptions(bom), "cplFindings": _exceptions(cpl),
        "designStatus": design["status"], "designFindings": _exceptions(design),
    }


def trace_order(target, alternatives, *, bom_payload, parsed_cpl, target_design,
                target_bom, connector=None, ground="GND", intent=None, pcb_data=None):
    """Report compatibility within the supplied candidate set, independently of design health."""
    result = {"status": "unknown", "classification": "inconclusive", "candidates": []}
    try:
        _validate_family(target, alternatives)
    except (EvidenceError, AttributeError) as exc:
        return dict(result, message=str(exc))

    for index, snapshot in enumerate([target, *alternatives]):
        design = target_design if index == 0 else audit(snapshot, connector=connector, ground=ground)
        bom = target_bom if index == 0 else check_order_bom(snapshot, bom_payload, pcb_data=pcb_data)
        cpl = check_parsed_pack(snapshot, parsed_cpl, "", pcb_data=pcb_data, population_only=True)
        row = _row(snapshot, design, bom, cpl)
        if intent is not None:
            row["intent"] = evaluate_intent(intent, snapshot, design)
        result["candidates"].append(row)

    rows = result["candidates"]
    result["compatibleWith"] = {
        field: [r["id"] for r in rows if r[field] == "pass"] for field in ("bom", "cpl")
    }
    if any("unknown" in (r["bom"], r["cpl"]) for r in rows):
        return dict(result, message="有文件或变体证据无法核验，现有候选不足以得出唯一结论。")
    matched = [r for r in rows if r["bom"] == r["cpl"] == "pass"]
    if len(matched) > 1:
        return dict(result, classification="ambiguous",
                    message="多个候选同时符合这份 BOM 和坐标表，需要能区分变体的额外证据。")
    if matched:
        name = matched[0]["name"]
        if matched[0]["id"] == rows[0]["id"]:
            return dict(result, status="pass", classification="target",
                        message=f"在给定候选中，两份文件仅与目标变体 {name} 的装配内容相符。")
        return dict(result, status="fail", classification="other-variant",
                    message=f"在给定候选中，两份文件共同符合 {name}，与所选目标不符。")
    if all(result["compatibleWith"].values()):
        return dict(result, status="fail", classification="mixed",
                    message="BOM 和坐标表分别与不同的候选变体相符。没有一个候选同时符合两份文件。")
    return dict(result, status="fail", classification="unmatched",
                message="至少一份文件与所有已提供的候选变体均有差异。请核对差异位号或补充其他候选。")
