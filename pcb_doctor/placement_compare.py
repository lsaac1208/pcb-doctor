"""Compare shipment centers against a native EasyEDA placement or an approved CPL."""

import csv
import math
import re

from . import EvidenceError
from .pack_check import ANGLE_TOLERANCE, _angle_delta, _cell, _cells, _map_columns, _parse_measure


# parse_cpl_bytes retains six decimal places in each input unit. The smallest
# conversion factor (mil) has four decimal places, hence ten places in mm.
_MM = {"mm": 1.0, "mil": 0.0254, "inch": 25.4}
_TOL_MM = 0.001
_STANDARD = (
    "参考须由使用者提供，为同版本、同坐标系的已批准 EDA 原始导出 CPL。"
    "中心逐轴允许 0.001 mm 导出舍入差。"
)


def _check(identifier, status, message, evidence, ref=None):
    return {
        "id": f"CPL-CENTER-{identifier}", "ruleId": "R-CPL-CENTER",
        "category": "production-pack", "title": "出货 CPL 与已批准贴片表对照",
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


def _frame_explanation(common, shipped, approved, changes):
    """Look for a common convention; a fitted transform is never used to pass a file."""
    if len(changes) < 2:
        return None
    pairs = [(approved[r][1], shipped[r][1]) for r in common]
    # A translation is detectable with two rows, although its cause remains unknown.
    models = [("整体平移", False, 1, 1, 1)]
    if len({tuple(p) for p, _ in pairs}) >= 3:
        for swap in (False, True):
            for sx, sy in ((1, 1), (1, -1), (-1, 1), (-1, -1)):
                if swap or sx != 1 or sy != 1:
                    models.append(("轴向或镜像变化", swap, sx, sy, 1))
        for scale in (25.4, 1 / 25.4, 0.0254, 1 / 0.0254, 1000, 0.001):
            models.append(("单位比例变化", False, 1, 1, scale))
    for label, swap, sx, sy, scale in models:
        offsets = []
        for (px, py), (x, y) in pairs:
            if swap:
                px, py = py, px
            offsets.append((x - sx * scale * px, y - sy * scale * py))
        if all(max(axis) - min(axis) <= _TOL_MM + 1e-10 for axis in zip(*offsets)):
            return {"pattern": label, "swapXY": swap, "axisSigns": [sx, sy], "scale": scale,
                    "offsetMm": list(offsets[0])}
    return None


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

    return _compare_points(common, *points, coverage, result)


def pcb_center_checks(parsed, pcb):
    """Check exported positions in the native .epcb2 frame, including DNP-aware subsets."""
    standard = ("嘉立创专业版 .epcb2 放置中心以 mil 换算。按相同原点及轴向逐轴比较，"
                "允许 0.001 mm 舍入差。整板坐标系变化需人工确认。")

    def result(status, checks):
        return [dict(c, id=c["id"].replace("CPL-CENTER-", "CPL-PCB-CENTER-", 1),
                     ruleId="R-CPL-PCB-CENTER", title="出货 CPL 与 PCB 放置中心对照",
                     standardRef=standard) for c in checks]

    try:
        shipped = _centers(parsed)
        components = pcb["components"]
        approved = {}
        for ref in sorted(shipped.keys() & components.keys()):
            item = components[ref]
            point = [round(item[k] * _MM["mil"], 10) for k in ("x", "y")]
            if not item.get("hasCenter") or not all(map(math.isfinite, point)):
                raise EvidenceError(f"{ref} 缺少有效的 PCB 放置坐标")
            approved[ref] = (None, point)
    except (EvidenceError, KeyError, TypeError, ValueError, OverflowError, csv.Error) as exc:
        return result("unknown", [_check("INPUT", "unknown", f"无法核对贴片中心位置，{exc}", {})])
    if not approved:
        return result("unknown", [_check("NO-COMMON", "unknown", "出货 CPL 与 PCB 无共有位号。", {})])
    common = list(approved)
    return _compare_points(common, shipped, approved, {"common": common, "source": "epcb2"}, result)


def _compare_points(common, shipped, approved, coverage, result):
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

    frame = _frame_explanation(common, shipped, approved, changes)
    if frame:
        message = (f"{len(common)} 个共有位号的坐标与同一{frame['pattern']}相容。"
                   "请确认导出原点、单位及轴向后重新核对。")
        return result("unknown", [_check("FRAME", "unknown", message, {"changes": changes, "transform": frame})])

    checks = []
    for change in changes:
        ref = change["designator"]
        label = "PCB 放置中心" if change["referenceLine"] is None else f"参考第 {change['referenceLine']} 行"
        message = (f"{ref} 出货第 {change['actualLine']} 行 {change['actualMm']} mm，"
                   f"{label} {change['referenceMm']} mm，"
                   f"位移（出货减参考）{change['deltaMm']} mm。")
        checks.append(_check(f"DIFF-{ref}", "fail", message, change, ref))
    return result("fail", checks)


def compare_reference_placements(actual, reference):
    """Compare inventory, side and angle as well as centers to an approved export."""
    report = compare_placement_centers(actual, reference)
    checks = report["checks"]
    coverage = report["coverage"]
    if not coverage["known"] or any(p["duplicates"] or p["malformed"] for p in (actual, reference)):
        return report
    for field, status, message in (
        ("missingFromActual", "fail", "参考坐标中存在、出货表中缺少的位号"),
        ("extraInActual", "unknown", "缺少参考位置的出货位号"),
    ):
        if coverage[field]:
            checks.append(_check(field, status, message + "：" + "、".join(coverage[field]), {field: coverage[field]}))
    actual_rows = {r["designator"]: r for r in actual["rows"]}
    ref_rows = {r["designator"]: r for r in reference["rows"]}
    for ref in coverage["common"]:
        row, base = actual_rows[ref], ref_rows[ref]
        angle = _angle_delta(row["rotation"], base["rotation"])
        if row["layer"] != base["layer"] or angle > ANGLE_TOLERANCE + 1e-6:
            msg = (f"{ref} 发单第 {row['line']} 行为 {row['layer']}、{row['rotation']}°，"
                   f"参考第 {base['line']} 行为 {base['layer']}、{base['rotation']}°。")
            checks.append(_check(f"ORIENTATION-{ref}", "fail", msg, {
                "actualLine": row["line"], "referenceLine": base["line"], "angleDifferenceDeg": angle,
                "actualAngleDeg": row["rotation"], "referenceAngleDeg": base["rotation"],
                "actualSide": row["layer"], "referenceSide": base["layer"]}, ref))
    statuses = {c["status"] for c in checks}
    report["status"] = "fail" if "fail" in statuses else ("unknown" if "unknown" in statuses else "pass")
    report["explanation"] = "对照同版已批准贴片表，检查位号清单、中心 X/Y、面别与旋转。"
    for check in checks:
        check["standardRef"] = _STANDARD + "出货位号应与批准表相符，面别一致，旋转差按 360° 归一后最多 0.5°。"
    return report
