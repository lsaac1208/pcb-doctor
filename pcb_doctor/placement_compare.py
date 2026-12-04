"""Compare Mid X/Y in two parsed CPL exports, in the user's approved frame."""

import csv
import math
import re

from . import EvidenceError
from .pack_check import _cell, _cells, _map_columns, _parse_measure


# parse_cpl_bytes retains six decimal places in each input unit. The smallest
# conversion factor (mil) has four decimal places, hence ten places in mm.
_MM = {"mm": 1.0, "mil": 0.0254, "inch": 25.4}
_TOL_MM = 0.001
_STANDARD = (
    "参考须由使用者提供，为同版本、同坐标系的已批准 EDA 原始导出 CPL。"
    "按位号比较 Mid X/Y，逐轴允许 0.001 mm 导出舍入差；此值不代表装配工艺允差。"
)


def _check(identifier, status, message, evidence, ref=None):
    return {
        "id": f"CPL-CENTER-{identifier}", "ruleId": "R-CPL-CENTER",
        "category": "production-pack", "title": "出货 CPL 与参考 CPL 的中心坐标",
        "severity": "critical", "status": status, "message": message,
        "target": {"designator": ref} if ref else {}, "evidence": evidence,
        "standardRef": _STANDARD, "fixable": False,
        "fixHint": "" if status == "pass" else "核对参考版本、导出单位、坐标系及所列原始坐标。",
    }


def _centers(parsed):
    """Recover axis-specific units, which the parser merges in row['unit']."""
    roles, header_units = _map_columns(parsed["headers"])
    for axis in ("x", "y"):
        annotations = re.findall(r"[(（]([^）)]*)[）)]", parsed["headers"][roles[axis]])
        if annotations and (len(annotations) != 1 or axis not in header_units):
            raise EvidenceError(f"中心 {axis.upper()} 表头单位不明确")
    centers = {}
    for row in parsed["rows"]:
        ref, line = row["designator"], row["line"]
        if not row["ok"]:
            raise EvidenceError(f"第 {line} 行 {ref}：{row['reason']}")
        if ref in centers:
            raise EvidenceError(f"位号 {ref} 重复（第 {centers[ref][0]}、{line} 行）")
        cells = _cells(row["raw"], parsed["delimiter"])
        point = []
        for axis, key in (("x", "midX"), ("y", "midY")):
            value, suffix = _parse_measure(_cell(cells, roles, axis), "")
            header = header_units.get(axis)
            unit = suffix or header
            if unit not in _MM or (suffix and header and suffix != header):
                raise EvidenceError(f"第 {line} 行 {ref} 中心 {axis.upper()} 单位缺失或冲突")
            if value is None or value != row[key] or not math.isfinite(value * _MM[unit]):
                raise EvidenceError(f"第 {line} 行 {ref} 中心 {axis.upper()} 数值无效")
            point.append(round(value * _MM[unit], 10))
        centers[ref] = (line, point)
    return centers


def compare_placement_centers(actual: dict, reference: dict) -> dict:
    """Return v2 findings. Deltas are shipment minus reference in millimetres."""
    coverage = {"common": [], "missingFromActual": [], "extraInActual": [], "known": False}
    explanation = _STANDARD + "仅比较双方共有位号，缺少或额外位号由装配覆盖检查处理。"

    def result(status, checks):
        return {"status": status, "checks": checks, "coverage": coverage,
                "explanation": explanation, "toleranceMm": _TOL_MM}

    # Inventory the original rows, including those rejected by the parser.
    # Missing designators make the inventory itself incomplete.
    try:
        actual_refs, reference_refs = (
            {row["designator"] for row in parsed["rows"]} for parsed in (actual, reference)
        )
        common = sorted((actual_refs & reference_refs) - {""})
        coverage.update(common=common, known="" not in (actual_refs | reference_refs),
                        missingFromActual=sorted(reference_refs - actual_refs - {""}),
                        extraInActual=sorted(actual_refs - reference_refs - {""}))
    except (TypeError, KeyError):
        return result("unknown", [_check("INPUT", "unknown", "缺少已解析的 CPL 位号行。", {})])

    points = []
    for side, parsed in (("出货", actual), ("参考", reference)):
        try:
            points.append(_centers(parsed))
        except (EvidenceError, KeyError, TypeError, ValueError, csv.Error) as exc:
            return result("unknown", [_check("INPUT", "unknown", f"{side} CPL 无法核验：{exc}", {})])
    if not common:
        return result("unknown", [_check("NO-COMMON", "unknown", "双方没有共有位号可比较。", coverage)])

    shipped, approved = points
    changes = []
    for ref in common:
        actual_line, actual_mm = shipped[ref]
        reference_line, reference_mm = approved[ref]
        delta = [round(a - b, 10) for a, b in zip(actual_mm, reference_mm)]
        if not all(map(math.isfinite, delta)):
            return result("unknown", [_check("INPUT", "unknown", f"{ref} 坐标差值超出数值范围。", {}, ref)])
        if max(map(abs, delta)) > _TOL_MM:
            changes.append({"designator": ref, "actualLine": actual_line, "referenceLine": reference_line,
                            "actualMm": actual_mm, "referenceMm": reference_mm, "deltaMm": delta})

    if not changes:
        return result("pass", [_check("MATCH", "pass", f"{len(common)} 个共有位号的中心坐标均在舍入差内。", coverage)])

    if len(changes) >= 3 and len(changes) == len(actual_refs) == len(reference_refs):
        # Require the entire range of deltas to agree per axis, independent of order.
        axes = zip(*(change["deltaMm"] for change in changes))
        if all(round(max(axis) - min(axis), 10) <= _TOL_MM for axis in axes):
            message = (f"全部 {len(changes)} 个位号的位移一致，首个位移向量为 {changes[0]['deltaMm']} mm。"
                       "仅凭两份 CPL 无法区分整板误挪与合法的原点变化，请确认导出坐标系。")
            return result("unknown", [_check("TRANSLATION", "unknown", message, {"changes": changes})])

    checks = []
    for change in changes:
        ref = change["designator"]
        message = (f"{ref} 出货第 {change['actualLine']} 行 {change['actualMm']} mm，"
                   f"参考第 {change['referenceLine']} 行 {change['referenceMm']} mm，"
                   f"位移（出货减参考）{change['deltaMm']} mm。")
        checks.append(_check(f"DIFF-{ref}", "fail", message, change, ref))
    return result("fail", checks)
