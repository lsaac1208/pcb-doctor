"""Pick-and-place (CPL) cross-check against the effective assembly BOM and netlist.

EasyEDA Pro ``fileType='csv'`` pick-and-place bytes are UTF-16LE with a BOM and
TAB separators. User uploads may instead be UTF-8 or UTF-8-SIG, comma or TAB,
with English or Chinese headers. This module only uses the Python 3.9+ stdlib.
"""

from __future__ import annotations

import csv
import math
import re
from pathlib import Path

from . import EvidenceError, bom_items
from .pcb_sync import is_process_mark


REPORT_SCHEMA = "pcb-doctor/report/v2"
PLAN_SCHEMA = "pcb-doctor/repair-plan/v1"
CATEGORY = "production-pack"
ANGLE_TOLERANCE = 0.5

RULES = {
    "R-CPL-INTEGRITY": "贴片坐标必须可读，位号唯一，坐标、旋转和图层可解析；基础 BOM、目标 BOM 与 omittedRefs 差集必须一致",
    "R-CPL-DNP": "声明不装配的位号不得残留在贴片坐标中，否则工厂会按坐标误贴",
    "R-CPL-SYNC": "有效装配 BOM 中 Convert to PCB 为 yes 的器件必须出现在贴片坐标中，不得多出幽灵位号；若有封装列则须与有效 BOM 一致",
    "R-CPL-PLACEMENT": "贴片坐标的图层和旋转角必须与 PCB 放置一致；旋转角按 360° 取模，容差 0.5°",
}

_NUMBER = r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?"
_COORD = re.compile(rf"^({_NUMBER})\s*(mm|mil|inch|in)?$", re.IGNORECASE)
_ANGLE = re.compile(rf"^({_NUMBER})\s*(?:°|deg(?:rees)?)?$", re.IGNORECASE)
_DESIGNATOR = re.compile(r"^[A-Za-z][A-Za-z0-9_-]*$")

# Alias lists are priority-ordered. Compact the header before matching so
# "Mid X", "MidX" and "Center-X(mm)" collapse to the same key, while "Ref X"
# and "Pad X" stay distinct and are never taken as the placement center.
_ALIASES = {
    "designator": ("designator", "refdes", "reference", "位号", "元件位号", "器件位号", "参考位号"),
    "x": ("midx", "centerx", "centrex", "posx", "positionx", "中心x", "中间x", "x坐标", "坐标x", "x"),
    "y": ("midy", "centery", "centrey", "posy", "positiony", "中心y", "中间y", "y坐标", "坐标y", "y"),
    "layer": ("layer", "side", "tb", "图层", "层", "板层", "面"),
    "rotation": ("rotation", "rot", "orientation", "angle", "旋转角度", "旋转", "角度", "方向"),
    "footprint": ("footprint", "package", "pattern", "封装"),
    "comment": ("comment", "comments", "注释", "备注", "评论"),
}
_REQUIRED = ("designator", "x", "y", "layer", "rotation")
_REQUIRED_LABELS = {
    "designator": "位号",
    "x": "中心 X",
    "y": "中心 Y",
    "layer": "图层",
    "rotation": "旋转",
}
_TOP = {"t", "top", "toplayer", "front", "fcu", "顶", "顶层", "正面"}
_BOTTOM = {"b", "bot", "bottom", "bottomlayer", "back", "bcu", "底", "底层", "背面"}


def parse_cpl_file(path: Path) -> dict:
    """Read a pick-and-place file from disk and parse it."""
    file_path = Path(path)
    try:
        raw = file_path.read_bytes()
    except OSError as exc:
        raise EvidenceError(f"无法读取贴片坐标文件：{exc.strerror or exc}") from exc
    parsed = parse_cpl_bytes(raw)
    parsed["file"] = str(file_path)
    return parsed


def _logical_rows(text: str, delimiter: str) -> list[tuple[int, list[str], str]]:
    """Split text into logical CSV rows while rejecting unclosed quotes."""
    raw_lines = text.splitlines()
    rows = []
    buf = ""
    start_line = 0
    in_quotes = False
    for index, line in enumerate(raw_lines, 1):
        if not buf:
            if not line.strip():
                continue
            start_line = index
            buf = line
        else:
            buf += "\n" + line
        i = 0
        in_quotes = False
        while i < len(buf):
            ch = buf[i]
            if ch == '"':
                if in_quotes and i + 1 < len(buf) and buf[i + 1] == '"':
                    i += 2
                    continue
                in_quotes = not in_quotes
            i += 1
        if not in_quotes:
            rows.append((start_line, _cells(buf, delimiter), buf))
            buf = ""
    if buf and in_quotes:
        raise EvidenceError(f"贴片坐标第 {start_line} 行存在未闭合引号")
    return rows


def parse_cpl_bytes(raw: bytes) -> dict:
    """Parse pick-and-place bytes, detecting encoding, delimiter and columns."""
    if not isinstance(raw, (bytes, bytearray)) or not bytes(raw).strip(b"\x00"):
        raise EvidenceError("贴片坐标文件为空")
    encoding, text = _decode(bytes(raw))
    if not text.strip():
        raise EvidenceError("贴片坐标文件为空")
    lines = text.splitlines()
    header_index = next((index for index, line in enumerate(lines) if line.strip()), None)
    if header_index is None:
        raise EvidenceError("贴片坐标文件为空")
    delimiter = _delimiter(lines[header_index])
    try:
        logical = _logical_rows(text, delimiter)
    except csv.Error as exc:
        raise EvidenceError(f"贴片坐标 CSV 语法无效：{exc}") from exc
    if not logical:
        raise EvidenceError("贴片坐标文件为空")
    _, header_cells, _ = logical[0]
    roles, header_units = _map_columns(header_cells)
    has_footprint = "footprint" in roles
    rows = []
    for line_number, cells, raw_line in logical[1:]:
        if not any(cell.strip() for cell in cells):
            continue
        rows.append(_parse_row(cells, roles, header_units, has_footprint, line_number, raw_line))
    duplicates = _duplicate_designators(rows)
    malformed = [
        {"line": row["line"], "designator": row["designator"], "reason": row["reason"]}
        for row in rows if not row["ok"]
    ]
    return {
        "encoding": encoding,
        "delimiter": delimiter,
        "unit": _file_unit(rows, header_units),
        "headers": header_cells,
        "hasFootprint": has_footprint,
        "rows": rows,
        "placements": [row for row in rows if row["ok"]],
        "duplicates": duplicates,
        "malformed": malformed,
        "rowCount": len(rows),
    }


def check_production_pack(evidence: dict, cpl_path: Path, *, pcb_data: dict | None = None) -> dict:
    """Cross-check a CPL file against assembly evidence and optional PCB placement."""
    path = Path(cpl_path)
    try:
        parsed = parse_cpl_file(path)
        cpl_error = ""
    except EvidenceError as exc:
        parsed = None
        cpl_error = str(exc)
    return check_parsed_pack(evidence, parsed, path, cpl_error=cpl_error, pcb_data=pcb_data)


def check_parsed_pack(evidence, parsed, path, *, cpl_error="", pcb_data=None, population_only=False):
    """Check one captured set of CPL bytes against an assembly variant."""
    source = evidence if isinstance(evidence, dict) else {}
    report = _blank_report(source)
    report["cplSummary"] = _cpl_summary(parsed, path)
    assembly = _load_assembly(source)
    checks = []
    checks.append(_file_integrity(parsed, cpl_error))
    checks.append(_bom_integrity(assembly))
    checks.extend(_dnp_checks(parsed, assembly))
    checks.extend(_sync_checks(parsed, assembly, source, pcb_data=pcb_data))
    if pcb_data is not None and not population_only:
        checks.extend(_placement_checks(parsed, pcb_data))
        if (isinstance(pcb_data, dict) and pcb_data.get("pcbFile") and not pcb_data.get("duplicateDesignators")
                and parsed and not parsed["malformed"] and not parsed["duplicates"]):
            from .placement_compare import pcb_center_checks
            checks.extend(pcb_center_checks(parsed, pcb_data))
    _finalize(report, checks)
    return report


def _decode(raw: bytes) -> tuple[str, str]:
    if raw.startswith(b"\xff\xfe"):
        encoding, codec = "utf-16-le", "utf-16"
    elif raw.startswith(b"\xfe\xff"):
        encoding, codec = "utf-16-be", "utf-16"
    elif raw.startswith(b"\xef\xbb\xbf"):
        encoding, codec = "utf-8-sig", "utf-8-sig"
    else:
        encoding, codec = "utf-8", "utf-8"
    try:
        return encoding, raw.decode(codec)
    except UnicodeError as exc:
        raise EvidenceError("贴片坐标编码无法解析") from exc


def _delimiter(header_line: str) -> str:
    if "\t" in header_line:
        return "\t"
    if "," in header_line:
        return ","
    raise EvidenceError("贴片坐标无法识别分隔符（需要 TAB 或逗号）")


def _cells(line: str, delimiter: str) -> list[str]:
    return next(csv.reader([line], delimiter=delimiter, strict=True))


def _compact(text: str) -> tuple[str, str]:
    raw = str(text).strip().lstrip("\ufeff").strip().strip('"').strip()
    match = re.search(r"[(（]\s*(mm|mil|inch|in)\s*[)）]", raw, re.IGNORECASE)
    unit = ""
    if match:
        unit = match.group(1).lower()
        if unit == "in":
            unit = "inch"
    raw = re.sub(r"[(（][^)）]*[)）]", "", raw)
    key = re.sub(r"[\s_\-./\\]+", "", raw.strip().lower())
    return key, unit


def _map_columns(cells: list[str]) -> tuple[dict, dict]:
    compacted = [(index, *_compact(cell)) for index, cell in enumerate(cells)]
    roles = {}
    header_units = {}
    for role, aliases in _ALIASES.items():
        alias_set = set(aliases)
        matches = [item for item in compacted if item[1] in alias_set]
        if len(matches) > 1:
            label = _REQUIRED_LABELS.get(role, role)
            raise EvidenceError(f"贴片坐标存在重复列：{label}")
        if matches:
            found = matches[0]
            roles[role] = found[0]
            if found[2] and role in ("x", "y"):
                header_units[role] = found[2]
    missing = [role for role in _REQUIRED if role not in roles]
    if missing:
        names = "、".join(_REQUIRED_LABELS[role] for role in missing)
        raise EvidenceError(f"贴片坐标缺少必需列：{names}")
    return roles, header_units


def _bad_row(line: str | int, designator: str, reason: str, raw: str) -> dict:
    return {
        "designator": designator,
        "midX": None,
        "midY": None,
        "unit": "",
        "rotation": None,
        "layer": None,
        "layerRaw": "",
        "footprint": None,
        "comment": None,
        "line": line,
        "ok": False,
        "reason": reason,
        "raw": raw,
    }


def _cell(cells: list[str], roles: dict, role: str) -> str:
    index = roles.get(role)
    if index is None or index >= len(cells):
        return ""
    return cells[index].strip()


def _parse_measure(text: str, header_unit: str) -> tuple[float | None, str]:
    match = _COORD.fullmatch(text.strip())
    if match is None:
        return None, ""
    number = float(match.group(1))
    if not math.isfinite(number):
        return None, ""
    suffix = (match.group(2) or "").lower()
    if suffix == "in":
        suffix = "inch"
    unit = suffix or header_unit or ""
    return round(number, 6), unit


def _parse_angle(text: str) -> float | None:
    match = _ANGLE.fullmatch(text.strip())
    if match is None:
        return None
    number = float(match.group(1))
    if not math.isfinite(number):
        return None
    return _normalize_angle(number)


def _normalize_angle(value: float) -> float:
    angle = float(value) % 360.0
    if abs(angle) < 1e-9 or abs(angle - 360.0) < 1e-9:
        return 0.0
    return round(angle, 6)


def _angle_delta(left: float, right: float) -> float:
    delta = abs((left - right) % 360.0)
    return min(delta, 360.0 - delta)


def _normalize_layer(text: str) -> str | None:
    key, _unit = _compact(text)
    if key in _TOP:
        return "TOP"
    if key in _BOTTOM:
        return "BOTTOM"
    return None


def _parse_row(cells, roles, header_units, has_footprint, line_number, raw) -> dict:
    problems = []
    if len(cells) <= max(roles[role] for role in _REQUIRED):
        problems.append("列数不足")
    designator = _cell(cells, roles, "designator")
    if not _DESIGNATOR.fullmatch(designator):
        problems.append("位号为空或非法")
        designator = designator if designator else ""
    mid_x, unit_x = _parse_measure(_cell(cells, roles, "x"), header_units.get("x", ""))
    mid_y, unit_y = _parse_measure(_cell(cells, roles, "y"), header_units.get("y", ""))
    if mid_x is None or mid_y is None:
        problems.append("坐标不是数值")
    rotation = _parse_angle(_cell(cells, roles, "rotation"))
    if rotation is None:
        problems.append("旋转角非法")
    layer_raw = _cell(cells, roles, "layer")
    layer = _normalize_layer(layer_raw) if layer_raw else None
    if layer is None:
        problems.append("图层非法")
    units = {unit for unit in (unit_x, unit_y) if unit}
    if len(units) > 1:
        problems.append("X/Y 单位不一致")
    footprint = _cell(cells, roles, "footprint") if has_footprint else None
    comment = _cell(cells, roles, "comment") if "comment" in roles else None
    return {
        "designator": designator if _DESIGNATOR.fullmatch(designator) else "",
        "midX": mid_x,
        "midY": mid_y,
        "unit": next(iter(units), ""),
        "rotation": rotation,
        "layer": layer,
        "layerRaw": layer_raw,
        "footprint": footprint,
        "comment": comment,
        "line": line_number,
        "ok": not problems,
        "reason": "；".join(problems),
        "raw": raw,
    }


def _duplicate_designators(rows: list[dict]) -> list[str]:
    counts = {}
    for row in rows:
        ref = row["designator"]
        if ref:
            counts[ref] = counts.get(ref, 0) + 1
    return sorted(ref for ref, count in counts.items() if count > 1)


def _file_unit(rows: list[dict], header_units: dict) -> str:
    units = {row["unit"] for row in rows if row.get("unit")}
    units.update(unit for unit in header_units.values() if unit)
    if not units:
        return ""
    if len(units) == 1:
        return next(iter(units))
    return "mixed"


def _blank_report(evidence: dict) -> dict:
    report = {"schema": REPORT_SCHEMA}
    for key in ("project", "schematic", "edaVersion", "bomSource"):
        value = evidence.get(key)
        report[key] = value if isinstance(value, str) else ""
    variant = evidence.get("variant")
    if isinstance(variant, dict):
        text = variant.get("text", "")
        report["variant"] = text if isinstance(text, str) else ""
    elif isinstance(variant, str):
        report["variant"] = variant
    else:
        report["variant"] = ""
    return report


def _cpl_summary(parsed: dict | None, path: Path) -> dict:
    if parsed is None:
        return {"file": str(path), "encoding": "", "delimiter": "", "rowCount": 0, "unit": ""}
    delimiter = parsed.get("delimiter")
    return {
        "file": str(path),
        "encoding": parsed.get("encoding") or "",
        "delimiter": "tab" if delimiter == "\t" else "comma" if delimiter == "," else "",
        "rowCount": parsed.get("rowCount") or 0,
        "unit": parsed.get("unit") or "",
    }


def _load_assembly(evidence: dict) -> dict:
    failed = {
        "ok": False, "consistent": False, "basis": {}, "effective": {},
        "omitted": [], "removed": [], "added": [], "message": "",
    }
    if not evidence:
        failed["message"] = "证据不是有效的装配记录。"
        return failed
    try:
        basis = bom_items(evidence.get("basisBom"))
        effective = bom_items(evidence.get("effectiveBom"))
        raw = evidence.get("omittedRefs")
        if not isinstance(raw, list) or any(not isinstance(ref, str) or not ref.strip() for ref in raw):
            raise EvidenceError("omittedRefs 必须是非空位号字符串组成的列表。")
        omitted = [ref.strip() for ref in raw]
        omitted_set = set(omitted)
        removed = basis.keys() - effective.keys()
        added = effective.keys() - basis.keys()
        variant = evidence.get("variant")
        variant_value = variant.get("value") if isinstance(variant, dict) else ""
        consistent = (
            removed == omitted_set
            and not added
            and len(omitted) == len(omitted_set)
            and not (variant_value == "basis" and omitted_set)
        )
    except (EvidenceError, ValueError, TypeError, KeyError, IndexError) as exc:
        failed["message"] = str(exc)
        return failed
    return {
        "ok": True,
        "consistent": consistent,
        "basis": basis,
        "effective": effective,
        "omitted": omitted,
        "removed": sorted(removed),
        "added": sorted(added),
        "message": "基础和目标 BOM 的位号差集与不装配声明一致。" if consistent
        else "目标 BOM 的位号变化与不装配声明不一致，或声明包含重复位号。",
    }


def _make_check(rule, identifier, title, status, message, *, severity="critical",
                target=None, evidence=None, hint=""):
    return {
        "id": identifier,
        "ruleId": rule,
        "category": CATEGORY,
        "title": title,
        "severity": severity,
        "status": status,
        "target": target or {},
        "message": message,
        "evidence": evidence or {},
        "standardRef": RULES[rule],
        "fixable": False,
        "fixHint": hint if status != "pass" else "",
    }


def _file_integrity(parsed: dict | None, cpl_error: str) -> dict:
    rule = "R-CPL-INTEGRITY"
    if parsed is None:
        return _make_check(
            rule, "CPL-FILE", "贴片坐标可读性", "unknown",
            cpl_error or "贴片坐标文件无法解析，拒绝放行。",
            hint="重新导出嘉立创贴片坐标。CSV 实际为 UTF-16LE + TAB，或提供 UTF-8 逗号/TAB 坐标表。",
        )
    problems = []
    if parsed["duplicates"]:
        problems.append("重复位号：" + "、".join(parsed["duplicates"]))
    if parsed["malformed"]:
        details = "；".join(
            f"第 {item['line']} 行{item['designator'] or ''} {item['reason']}"
            for item in parsed["malformed"]
        )
        problems.append(details)
    if parsed["unit"] == "mixed":
        problems.append("同一坐标文件混用了多种长度单位")
    if problems:
        return _make_check(
            rule, "CPL-FILE", "贴片坐标可读性", "fail",
            "贴片坐标不能放行：" + "。".join(problems) + "。",
            evidence={"duplicates": parsed["duplicates"], "malformed": parsed["malformed"],
                      "unit": parsed["unit"]},
            hint="修正重复位号、非数值坐标、非法旋转或非法图层后再投板。",
        )
    return _make_check(
        rule, "CPL-FILE", "贴片坐标可读性", "pass",
        "坐标文件可读，位号唯一，坐标、旋转和图层均可解析。",
        evidence={"rowCount": parsed["rowCount"], "encoding": parsed["encoding"], "unit": parsed["unit"]},
    )


def _bom_integrity(assembly: dict) -> dict:
    rule = "R-CPL-INTEGRITY"
    evidence = {
        "omittedRefs": assembly.get("omitted") or [],
        "missingFromEffective": assembly.get("removed") or [],
        "addedToEffective": assembly.get("added") or [],
    }
    if not assembly["ok"] or not assembly["consistent"]:
        return _make_check(
            rule, "CPL-BOM", "装配 BOM 一致性", "unknown",
            assembly["message"] or "装配 BOM 与不装配声明无法核对，拒绝放行。",
            evidence=evidence,
            hint="重新导出基础 BOM、目标 BOM，并核对变体不装配位号。",
        )
    return _make_check(
        rule, "CPL-BOM", "装配 BOM 一致性", "pass", assembly["message"], evidence=evidence,
    )


def _rows_for(parsed: dict, designator: str, *, valid_only: bool) -> list[dict]:
    return [
        row for row in parsed["rows"]
        if row["designator"] == designator and (row["ok"] or not valid_only)
    ]


def _fmt_coord(value, unit: str) -> str:
    if value is None:
        return "无效坐标"
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return f"{text}{unit}" if unit else text


def _fmt_deg(value) -> str:
    if value is None:
        return "无效角度"
    text = f"{float(value):.3f}".rstrip("0").rstrip(".")
    return text if text else "0"


def _locate(row: dict) -> str:
    return (
        f"第 {row['line']} 行（中心 {_fmt_coord(row['midX'], row['unit'])}, "
        f"{_fmt_coord(row['midY'], row['unit'])}，图层 {row['layer'] or row['layerRaw'] or '未知'}）"
    )


def _dnp_checks(parsed: dict | None, assembly: dict) -> list[dict]:
    rule = "R-CPL-DNP"
    if parsed is None or not assembly["consistent"]:
        return [_make_check(
            rule, "CPL-DNP", "不装配位号残留", "unknown",
            "坐标或装配 BOM 无法核验，不能确认 DNP 位号已从贴片坐标移除。",
            hint="补齐坐标文件和变体 BOM 后再判断不装配位号。",
        )]
    checks = []
    for ref in sorted(set(assembly["omitted"])):
        hits = _rows_for(parsed, ref, valid_only=False)
        if not hits:
            continue
        places = "、".join(_locate(row) for row in hits)
        checks.append(_make_check(
            rule, f"CPL-DNP-{ref}", f"{ref} 不装配位号残留", "fail",
            f"{ref} 已声明不装配，但仍残留在贴片坐标{places}。请从贴片坐标移除 {ref}，以免工厂误贴。",
            target={"designator": ref},
            evidence={
                "designator": ref,
                "lines": [row["line"] for row in hits],
                "occurrences": [
                    {"line": row["line"], "midX": row["midX"], "midY": row["midY"],
                     "unit": row["unit"], "layer": row["layer"], "rotation": row["rotation"]}
                    for row in hits
                ],
            },
            hint=f"从贴片坐标中删除 {ref} 后重新投板，避免工厂误贴。",
        ))
    if checks:
        return checks
    return [_make_check(
        rule, "CPL-DNP", "不装配位号残留", "pass",
        "声明不装配的位号没有残留在贴片坐标中。" if assembly["omitted"]
        else "当前变体没有声明不装配的位号。",
        evidence={"omittedRefs": list(assembly["omitted"])},
    )]


def _netlist_convert(evidence: dict) -> tuple[dict | None, str]:
    netlist = evidence.get("netlist")
    if not isinstance(netlist, dict):
        return None, "证据缺少原理图网表，无法按 Convert to PCB 核对应贴装器件。"
    if netlist.get("version") != "2.0.0":
        return None, "原理图网表版本不受支持。"
    components = netlist.get("components")
    if not isinstance(components, dict):
        return None, "原理图网表缺少器件表。"
    found = {}
    for component in components.values():
        if not isinstance(component, dict):
            return None, "原理图网表器件记录无效。"
        props = component.get("props")
        if not isinstance(props, dict):
            return None, "原理图网表器件属性无效。"
        ref = props.get("Designator")
        if not isinstance(ref, str) or not ref.strip():
            continue
        ref = ref.strip()
        if ref in found:
            return None, f"网表位号重复：{ref}"
        found[ref] = (props.get("Convert to PCB"), props.get("Add into BOM"))
    return found, ""


def _sync_checks(parsed: dict | None, assembly: dict, evidence: dict, *, pcb_data=None) -> list[dict]:
    rule = "R-CPL-SYNC"
    if parsed is None or not assembly["consistent"]:
        return [_make_check(
            rule, "CPL-SYNC", "贴片坐标与有效 BOM", "unknown",
            "坐标或有效 BOM 无法核验，拒绝按齐套放行。",
            hint="提供可读的贴片坐标和有效装配 BOM。",
        )]
    converts, netlist_error = _netlist_convert(evidence)
    if converts is None:
        return [_make_check(
            rule, "CPL-SYNC", "贴片坐标与有效 BOM", "unknown", netlist_error,
            hint="重新导出 2.0.0 原理图网表。",
        )]
    checks = []
    omitted_set = set(assembly["omitted"])
    for ref, (convert_flag, add_bom) in sorted(converts.items()):
        if convert_flag == "yes" and add_bom == "yes" and ref not in assembly["basis"]:
            checks.append(_make_check(
                rule, f"CPL-SYNC-NETLIST-MISSING-{ref}", f"{ref} 基础 BOM 缺失", "fail",
                f"原理图网表中应贴装的 {ref}（Convert to PCB = yes 且 Add into BOM = yes）未出现在基础 BOM 中。",
                target={"designator": ref},
                evidence={"designator": ref},
                hint=f"重新导出基础 BOM，确认 {ref} 未被意外遗漏后再核验生产包。",
            ))
    for ref in sorted(assembly["effective"]):
        pair = converts.get(ref)
        flag = pair[0] if pair is not None else None
        if flag != "yes":
            shown = "缺失" if ref not in converts else repr(flag)
            checks.append(_make_check(
                rule, f"CPL-SYNC-CONVERT-{ref}", f"{ref} 是否应贴装", "unknown",
                f"有效 BOM 含 {ref}，但网表 Convert to PCB 为 {shown}，无法确认它必须出现在贴片坐标中。",
                target={"designator": ref},
                hint="核对原理图 Convert to PCB 属性后再判断该位号是否应贴装。",
            ))
            continue
        present = _rows_for(parsed, ref, valid_only=True)
        if not present:
            checks.append(_make_check(
                rule, f"CPL-SYNC-MISSING-{ref}", f"{ref} 漏贴", "fail",
                f"有效 BOM 中应贴装的 {ref}（Convert to PCB = yes）没有出现在贴片坐标中。",
                target={"designator": ref},
                evidence={"designator": ref, "footprint": assembly["effective"][ref]["Footprint"]},
                hint=f"把 {ref} 加回贴片坐标，或确认该位号确实不应装配并同步变体 BOM。",
            ))
            continue
        if parsed["hasFootprint"]:
            expected = assembly["effective"][ref]["Footprint"]
            for row in present:
                actual = row["footprint"] if row["footprint"] is not None else ""
                if actual != expected:
                    checks.append(_make_check(
                        rule, f"CPL-SYNC-FOOTPRINT-{ref}", f"{ref} 封装不一致", "fail",
                        f"{ref} 封装不一致：贴片坐标为 {actual or '空'}，有效 BOM 为 {expected or '空'}。",
                        severity="warning", target={"designator": ref},
                        evidence={"designator": ref, "cplFootprint": actual, "bomFootprint": expected,
                                  "line": row["line"]},
                        hint="使贴片坐标封装与有效 BOM 的 Footprint 一致后重新导出。",
                    ))
                    break
    for ref in sorted(ref for ref, (c, a) in converts.items() if c == "yes" and a == "yes" and ref not in omitted_set):
        if ref in assembly["basis"] and ref not in assembly["effective"]:
            checks.append(_make_check(
                rule, f"CPL-SYNC-UNDECLARED-OMIT-{ref}", f"{ref} 未声明漏装", "fail",
                f"原理图要求装配的 {ref} 未出现在目标有效 BOM 中，且没有装配变体 DNP 声明。",
                target={"designator": ref},
                evidence={"designator": ref},
                hint="核对变体设置并重新导出有效 BOM 与贴片坐标。",
            ))
    known = set(assembly["effective"])
    pcb_components = pcb_data.get("components") if isinstance(pcb_data, dict) else None
    if not isinstance(pcb_components, dict):
        pcb_components = {}
    seen = set()
    for row in parsed["rows"]:
        ref = row["designator"]
        if not ref or ref in known or ref in seen:
            continue
        seen.add(ref)
        if ref not in omitted_set and is_process_mark(ref, pcb_components.get(ref)):
            checks.append(_make_check(
                rule, f"CPL-PROCESS-MARK-{ref}", f"{ref} 工艺/丝印标记", "pass",
                f"贴片坐标含 PCB 工艺/丝印标记 {ref}（{_locate(row)}）。投板贴片前请确认该标记无需贴装。",
                severity="info", target={"designator": ref},
                evidence={"designator": ref, "line": row["line"], "layer": row["layer"]},
            ))
            continue
        checks.append(_make_check(
            rule, f"CPL-SYNC-GHOST-{ref}", f"{ref} 幽灵位号", "fail",
            f"贴片坐标含有效 BOM 中不存在的幽灵位号 {ref}（{_locate(row)}）。",
            target={"designator": ref},
            evidence={"designator": ref, "line": row["line"], "layer": row["layer"]},
            hint=f"从贴片坐标删除 {ref}，或把它补进当前变体的有效装配 BOM。",
        ))
    if checks:
        return checks
    footprint_note = "封装与有效 BOM 一致。" if parsed["hasFootprint"] else "坐标文件没有封装列，已跳过封装比对。"
    return [_make_check(
        rule, "CPL-SYNC", "贴片坐标与有效 BOM", "pass",
        f"应贴装器件均出现在贴片坐标中，没有多余位号。{footprint_note}",
        evidence={"designators": sorted(known)},
    )]


def _pcb_angle(spec: dict):
    if "angle" not in spec:
        return None
    value = spec.get("angle")
    if isinstance(value, str):
        return _parse_angle(value)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(float(value)):
        return None
    return _normalize_angle(float(value))


def _pcb_layer(spec: dict) -> str | None:
    value = spec.get("layerType")
    if not isinstance(value, str):
        return None
    return _normalize_layer(value)


def _placement_issues(row: dict, expected_layer: str, expected_angle: float) -> list[str]:
    issues = []
    if row["layer"] != expected_layer:
        issues.append(f"图层为 {row['layer']}，PCB 为 {expected_layer}，顶底层翻转")
    delta = _angle_delta(row["rotation"], expected_angle)
    if delta > ANGLE_TOLERANCE + 1e-6:
        issues.append(
            f"旋转角 {_fmt_deg(row['rotation'])}° 与 PCB 的 {_fmt_deg(expected_angle)}° "
            f"相差 {_fmt_deg(delta)}°，超过 {ANGLE_TOLERANCE:g}° 容差"
        )
    return issues


def _placement_checks(parsed: dict | None, pcb_data) -> list[dict]:
    rule = "R-CPL-PLACEMENT"
    if not isinstance(pcb_data, dict):
        return [_make_check(
            rule, "CPL-PLACEMENT", "PCB 放置一致性", "unknown",
            "PCB 放置证据不是器件字典，拒绝放行旋转和图层。",
            hint="提供 parse 后的 PCB 器件字典（angle 与 layerType）。",
        )]
    if "components" in pcb_data and isinstance(pcb_data["components"], dict):
        dup_refs = pcb_data.get("duplicateDesignators") or []
        if dup_refs:
            return [_make_check(
                rule, "CPL-PLACEMENT-DUPLICATE", "PCB 位号唯一性", "unknown",
                f"PCB 存在重复位号：{'、'.join(str(r) for r in dup_refs)}，拒绝放行放置核验。",
                evidence={"duplicateDesignators": list(dup_refs)},
                hint="修正 PCB 中的重复位号后重新核验。",
            )]
        components = pcb_data["components"]
    else:
        components = pcb_data
    if parsed is None:
        return [_make_check(
            rule, "CPL-PLACEMENT", "PCB 放置一致性", "unknown",
            "贴片坐标无法解析，不能核对旋转和图层。",
            hint="先修正坐标文件。",
        )]
    grouped = {}
    for row in parsed["placements"]:
        ref = row["designator"]
        grouped.setdefault(ref, []).append(row)
    checks = []
    unknown = False
    for ref in sorted(grouped):
        rows = grouped[ref]
        if ref not in components:
            checks.append(_make_check(
                rule, f"CPL-PLACE-MISSING-{ref}", f"{ref} PCB 缺失", "fail",
                f"贴片坐标中的 {ref}（第 {rows[0]['line']} 行）在 PCB 放置记录中不存在，无法核对图层与旋转角。",
                target={"designator": ref},
                evidence={"designator": ref, "line": rows[0]["line"], "cplLayer": rows[0]["layer"],
                          "cplRotation": rows[0]["rotation"]},
                hint="确认贴片坐标与目标 PCB 版本一致，避免混用旧版坐标。",
            ))
            continue
        spec = components[ref]
        if not isinstance(spec, dict):
            unknown = True
            checks.append(_make_check(
                rule, f"CPL-PLACE-{ref}", f"{ref} PCB 放置", "unknown",
                f"PCB 中 {ref} 的放置记录无效。",
                target={"designator": ref},
                hint="提供该位号的 angle 与 layerType。",
            ))
            continue
        expected_layer = _pcb_layer(spec)
        expected_angle = _pcb_angle(spec)
        if expected_layer is None or expected_angle is None:
            unknown = True
            checks.append(_make_check(
                rule, f"CPL-PLACE-{ref}", f"{ref} PCB 放置", "unknown",
                f"PCB 中 {ref} 缺少可核对的图层或旋转角。",
                target={"designator": ref},
                evidence={"layerType": spec.get("layerType"), "angle": spec.get("angle")},
                hint="补齐 PCB 的 layerType（TOP/BOTTOM）和 angle。",
            ))
            continue
        row = next((item for item in rows if _placement_issues(item, expected_layer, expected_angle)), rows[0])
        issues = _placement_issues(row, expected_layer, expected_angle)
        if not issues:
            continue
        delta = _angle_delta(row["rotation"], expected_angle)
        checks.append(_make_check(
            rule, f"CPL-PLACE-{ref}", f"{ref} 放置偏置", "fail",
            f"{ref}（第 {row['line']} 行）：" + "；".join(issues) + "。",
            target={"designator": ref},
            evidence={
                "designator": ref, "line": row["line"],
                "cplLayer": row["layer"], "pcbLayer": expected_layer,
                "cplRotation": row["rotation"], "pcbRotation": expected_angle,
                "delta": round(delta, 6),
            },
            hint="按 PCB 放置修正贴片坐标的图层和旋转，重点核对 90°/180° 芯片偏置和顶底层翻转。",
        ))
    if unknown:
        return checks
    if checks:
        return checks
    if not grouped:
        return [_make_check(
            rule, "CPL-PLACEMENT", "PCB 放置一致性", "unknown",
            "贴片坐标和 PCB 没有可核对的公共位号，拒绝放行旋转和图层。",
            hint="确认坐标位号与 PCB 器件位号一致。",
        )]
    return [_make_check(
        rule, "CPL-PLACEMENT", "PCB 放置一致性", "pass",
        "贴片坐标的图层和旋转与 PCB 一致。",
        evidence={"designators": sorted(grouped)},
    )]


def _finalize(report: dict, checks: list[dict]) -> None:
    passed = sum(item["status"] == "pass" for item in checks)
    failed = sum(item["status"] == "fail" for item in checks)
    unknown = len(checks) - passed - failed
    critical = sum(item["status"] == "fail" and item["severity"] == "critical" for item in checks)
    warnings = sum(item["status"] == "fail" and item["severity"] == "warning" for item in checks)
    report.update(
        status="fail" if failed else "unknown" if unknown else "pass",
        healthScore=max(0, 100 - 25 * critical - 10 * warnings - 15 * unknown),
        summary={
            "totalChecks": len(checks),
            "passed": passed,
            "failed": failed,
            "unknown": unknown,
            "criticalFailures": critical,
            "warnings": warnings,
            "fixableCount": 0,
        },
        checks=checks,
        repairPlan={
            "schema": PLAN_SCHEMA,
            "project": report["project"],
            "schematic": report["schematic"],
            "variant": report["variant"],
            "applicable": False,
            "actions": [],
        },
    )
