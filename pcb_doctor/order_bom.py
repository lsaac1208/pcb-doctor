"""Compare the EasyEDA BOM selected for upload with the target assembly snapshot."""

import csv
import io

from . import SCHEMA, EvidenceError, bom_items
from .pack_check import _DESIGNATOR, _load_assembly
from .pcb_sync import is_process_mark
from .rules import bom_checks, indexed_components


_REQUIRED = {"Designator", "Quantity", "Value", "Footprint", "Manufacturer Part", "Supplier Part"}
_COLUMNS = _REQUIRED | {"No.", "Comment", "Manufacturer", "Supplier"}
COMPARED_FIELDS = ("Value", "Footprint", "Manufacturer Part", "Supplier Part")
_TITLES = {
    "EVIDENCE": "目标装配证据",
    "FILE": "发单 BOM 文件",
    "MISSING": "发单 BOM 缺料",
    "EXTRA": "发单 BOM 多料",
    "DRIFT": "发单 BOM 物料属性偏差",
    "MATCH": "发单 BOM 核对",
    "MARK": "PCB 非采购工艺标记",
}


def _check(kind, status, message, details, ref=None):
    identifier = f"ORDER-BOM-{kind}"
    return {
        "id": f"{identifier}-{ref}" if ref else identifier,
        "ruleId": f"R-{identifier}",
        "category": "order-bom",
        "title": _TITLES[kind],
        "status": status,
        "severity": "critical",
        "target": {"designator": ref} if ref else {},
        "message": message,
        "evidence": details,
        "standardRef": "EasyEDA 当前变体的位号、数量、Value、Footprint、Manufacturer Part、Supplier Part",
        "fixable": False,
        "fixHint": "" if status == "pass" else "核对当前变体，重新导出装配证据和待上传 BOM。",
    }


def _row_lines(raw):
    """Check CSV structure before DictReader can discard duplicate column names."""
    if not isinstance(raw, str) or not raw.strip():
        raise EvidenceError("缺少 BOM 导出内容。")
    if "\x00" in raw:
        raise EvidenceError("BOM 包含无效的空字符。")
    raw = raw.lstrip("\ufeff")
    stream = io.StringIO(raw, newline="")
    delimiter = "\t" if "\t" in stream.readline() else ","
    stream.seek(0)
    rows = csv.reader(stream, delimiter=delimiter, strict=True)
    lines = {}
    folded_refs = {}
    try:
        header = next(rows, [])
        names = {name.strip().casefold() for name in header}
        if len(names) != len(header):
            raise EvidenceError("BOM 第 1 行包含重复表头。")
        if not _REQUIRED <= set(header) <= _COLUMNS:
            raise EvidenceError("BOM 表头不是支持的 EasyEDA 英文列。")
        ref_col = header.index("Designator")
        previous_end = rows.line_num
        for row in rows:
            start = previous_end + 1
            previous_end = rows.line_num
            if not row:
                continue
            if len(row) != len(header):
                raise EvidenceError(f"BOM 第 {start} 行列数与表头不匹配。")
            for cell in row[ref_col].split(","):
                ref = cell.strip()
                if not _DESIGNATOR.fullmatch(ref):
                    raise EvidenceError(f"BOM 第 {start} 行位号无效：{ref}。")
                key = ref.casefold()
                if key in folded_refs:
                    raise EvidenceError(f"BOM 第 {start} 行位号 {ref} 与第 {folded_refs[key]} 行重复。")
                lines[ref] = folded_refs[key] = start
    except csv.Error as exc:
        raise EvidenceError(f"BOM 第 {rows.line_num} 行 CSV 无法解析：{exc}") from exc
    return lines


def expected_assembly(evidence):
    if not isinstance(evidence, dict) or evidence.get("schema") != SCHEMA:
        raise EvidenceError("缺少或不支持的 EasyEDA 装配证据 schema。")
    source = evidence.get("bomSource", "")
    if source not in ("easyeda-basis", "easyeda-scratch-project"):
        raise EvidenceError("目标 BOM 来源无效，需提供当前变体的实际导出记录。")
    variant = evidence.get("variant")
    if not isinstance(variant, dict) or not all(
        isinstance(value, str) and value.strip() for value in
        (variant.get("value"), variant.get("text"), evidence.get("project"), evidence.get("schematic"))
    ):
        raise EvidenceError("证据缺少工程、原理图或目标变体。")
    netlist = evidence.get("netlist")
    if not isinstance(netlist, dict) or netlist.get("version") != "2.0.0":
        raise EvidenceError("缺少或不支持的 EasyEDA 网表。")
    for name in ("basisBom", "effectiveBom"):
        try:
            _row_lines(evidence.get(name))
        except EvidenceError as exc:
            raise EvidenceError(f"{name}：{exc}") from exc
    assembly = _load_assembly(evidence)
    if not assembly["consistent"]:
        raise EvidenceError(assembly["message"])
    if source == "easyeda-basis" and assembly["omitted"]:
        raise EvidenceError("基础装配的导出记录不能证明变体漏装。")
    expected = assembly["effective"]
    basis = assembly["basis"]
    components = indexed_components(netlist)
    for ref in basis.keys() & components.keys():
        props = components[ref]["props"]
        if props.get("Add into BOM") != "yes" or props.get("Convert to PCB") != "yes":
            raise EvidenceError(f"{ref} 的网表装配标志与基础 BOM 不一致。")
    for item in bom_checks(components, basis, expected, set(assembly["omitted"])):
        if item["id"].startswith("BOM-SYNC-") and item["status"] != "pass":
            raise EvidenceError(f'{item["title"]}：{item["message"]}')
    for ref, fields in expected.items():
        if fields != basis[ref]:
            raise EvidenceError(f"{ref} 的物料属性与基础 BOM 不符。")
    return expected


def read_order_bom(payload):
    if not isinstance(payload, bytes):
        raise EvidenceError("待上传 BOM 必须为文件字节。")
    encoding = "utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    raw = payload.decode(encoding)
    lines = _row_lines(raw)
    return bom_items(raw), lines


def check_order_bom(evidence: dict, payload: bytes, *, pcb_data=None) -> dict:
    """Return pass/fail for a comparable order file, unknown for unusable inputs."""
    try:
        expected = expected_assembly(evidence)
    except (EvidenceError, KeyError, TypeError, AttributeError, ValueError, csv.Error) as exc:
        return {"status": "unknown", "checks": [_check("EVIDENCE", "unknown", str(exc), {"source": "evidence"})]}

    try:
        actual, lines = read_order_bom(payload)
    except (EvidenceError, UnicodeError, csv.Error) as exc:
        return {"status": "unknown", "checks": [_check("FILE", "unknown", str(exc), {"source": "orderBom"})]}

    checks = []
    pcb = pcb_data or {}
    omitted = set(evidence["omittedRefs"])
    for ref in sorted(expected.keys() | actual.keys()):
        if ref not in actual:
            checks.append(_check("MISSING", "fail", f"待上传 BOM 缺少 {ref}。",
                                 {"source": "expected-only", "expected": expected[ref]}, ref))
        elif ref not in expected:
            part = pcb.get("components", {}).get(ref)
            if (ref not in omitted and ref not in pcb.get("duplicateDesignators", ())
                    and is_process_mark(ref, part) and part.get("footprintName") == actual[ref]["Footprint"]
                    and actual[ref]["Footprint"] and not any(actual[ref][k] for k in
                                                           ("Value", "Manufacturer Part", "Supplier Part"))):
                mark = _check("MARK", "pass", f"第 {lines[ref]} 行 {ref} 与 PCB 零焊盘工艺标记一致，"
                              "未计入采购件。请确认工厂接受该行。",
                              {"line": lines[ref], "actual": actual[ref], "padCount": 0}, ref)
                checks.append(dict(mark, severity="info"))
                continue
            checks.append(_check("EXTRA", "fail", f"待上传 BOM 第 {lines[ref]} 行多出 {ref}。",
                                 {"source": "orderBom", "line": lines[ref], "actual": actual[ref]}, ref))
        elif actual[ref] != expected[ref]:
            drift = {key: {"expected": value, "actual": actual[ref][key]}
                     for key, value in expected[ref].items() if actual[ref][key] != value}
            checks.append(_check("DRIFT", "fail", f"待上传 BOM 第 {lines[ref]} 行 {ref} 的{'、'.join(drift)} 不符。",
                                 {"source": "orderBom", "line": lines[ref], "differences": drift}, ref))
    if any(c["status"] == "fail" for c in checks):
        return {"status": "fail", "checks": checks}
    checks.append(_check("MATCH", "pass", f"{len(expected)} 个位号、数量以及 {', '.join(COMPARED_FIELDS)} 与目标一致。",
                         {"comparedRefs": len(expected), "comparedFields": list(COMPARED_FIELDS)}))
    return {"status": "pass", "checks": checks}
