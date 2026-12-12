"""Shared EasyEDA evidence readers for PCB Doctor."""

import csv
import io
import re
from decimal import Decimal, DecimalException
from typing import Optional


SCHEMA = "pcb-doctor/easyeda-assembly/v1"
RD_OHMS = Decimal(5100)
_OHM_EXPONENTS = {"": 0, "r": 0, "R": 0, "k": 3, "K": 3, "m": -3, "M": 6}
_EXPLICIT_OHMS = re.compile(r"(\d+(?:\.\d+)?)\s*([kKmM]?)\s*(?:[ΩΩ]|(?i:ohms?))?")
_RKM_OHMS = re.compile(r"(\d+)\s*([rRkKmM])\s*(\d*)")
_LIBRARY_OHMS = re.compile(
    r"(?<![A-Za-z0-9.])(?<!\d,)(\d+(?:\.\d+)?)\s*([kKmM]?)\s*(?:[ΩΩ]|(?i:ohms?))(?![A-Za-z0-9])"
)
_ALT_BEFORE_SLASH = re.compile(r"(?<![A-Za-z0-9.])(?<!\d,)(?:\d+(?:\.\d+)?[kKmM]|\d+[rRkKmM]\d*)\s*/\s*$")
_ALT_AFTER_SLASH = re.compile(r"^\s*/\s*(?:\d+(?:\.\d+)?[kKmM]|\d+[rRkKmM]\d*)(?![A-Za-z0-9.])")
_DESCRIPTION_FIELD = re.compile(r"阻值[^\S\r\n]*[:：]([^;；\r\n]*)")


class EvidenceError(Exception):
    """The available evidence cannot support a verdict."""


def bom_items(raw):
    if not isinstance(raw, str):
        raise EvidenceError("缺少 BOM 导出证据")
    raw = raw.lstrip("\ufeff")
    if not raw.strip():
        raise EvidenceError("缺少 BOM 导出证据")
    first_line = next((line for line in raw.splitlines() if line.strip()), "")
    if not first_line:
        raise EvidenceError("缺少 BOM 导出证据")
    delimiter = "\t" if "\t" in first_line else ","
    rows = csv.DictReader(io.StringIO(raw), delimiter=delimiter)
    headers = [key.strip().casefold() for key in (rows.fieldnames or [])]
    if len(set(headers)) != len(headers):
        raise EvidenceError("BOM 包含重复表头")
    fields = ("Value", "Footprint", "Manufacturer Part", "Supplier Part")
    required = {"Designator", "Quantity", *fields}
    if not required.issubset(rows.fieldnames or []):
        raise EvidenceError("BOM 缺少位号、数量或器件标识列")
    items = {}
    for row in rows:
        raw_desig = row.get("Designator")
        raw_qty = row.get("Quantity")
        if raw_desig is None or raw_qty is None or None in row or any(row.get(field) is None for field in fields):
            raise EvidenceError("BOM 行缺少必需字段或列数与表头不匹配")
        refs = [ref.strip() for ref in raw_desig.split(",")]
        try:
            qty = int(str(raw_qty).strip())
        except ValueError as exc:
            raise EvidenceError("BOM 行的数量必须是整数") from exc
        if not all(refs) or qty <= 0 or qty != len(refs):
            raise EvidenceError("BOM 行的位号和数量不一致")
        for ref in refs:
            if ref in items:
                raise EvidenceError(f"BOM 位号重复：{ref}")
            items[ref] = {field: row[field].strip() for field in fields}
    if not items:
        raise EvidenceError("BOM 没有任何可核验的装配项")
    return items


def read_ohms(value):
    match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*(k?)\s*(?:Ω|ohms?)?", value, re.IGNORECASE)
    if not match:
        return None
    return Decimal(match[1]) * (1000 if match[2] else 1)


def parse_ohms(value) -> Optional[Decimal]:
    """Parse a complete nominal resistance, preserving case-sensitive SI prefixes."""
    text = str(value if value is not None else "").strip()
    match = _EXPLICIT_OHMS.fullmatch(text)
    if match:
        number, prefix = match.groups()
    else:
        match = _RKM_OHMS.fullmatch(text)
        if not match:
            return None
        whole, prefix, fraction = match.groups()
        number = f"{whole}.{fraction}" if fraction else whole
    try:
        return Decimal(f"{number}e{_OHM_EXPONENTS[prefix]}")
    except DecimalException:
        return None


def resolve_resistor_ohms(bom_row, props=None) -> tuple[Optional[Decimal], Optional[str]]:
    """Resolve a BOM value, or trace a blank value to matching schematic library metadata."""
    value = bom_row.get("Value")
    if value is None:
        return None, None
    value = str(value).strip()
    if value:
        return parse_ohms(value), None
    if not isinstance(props, dict) or str(props.get("Value") or "").strip():
        return None, None
    if any(str(bom_row.get(key) or "").strip() != str(props.get(key) or "").strip()
           for key in ("Supplier Part", "Manufacturer Part")):
        return None, None

    def _extract_unique(texts):
        found = set()
        for text in texts:
            for match in _LIBRARY_OHMS.finditer(text):
                number, prefix = match.groups()
                parsed = parse_ohms(f"{number}{prefix}")
                if parsed is None:
                    return None
                found.add(parsed)
                before = _ALT_BEFORE_SLASH.search(text[:match.start()])
                if before:
                    alt = parse_ohms(before.group(0).rstrip("/ \t"))
                    if alt is not None:
                        found.add(alt)
                after = _ALT_AFTER_SLASH.match(text[match.end():])
                if after:
                    alt = parse_ohms(after.group(0).lstrip("/ \t"))
                    if alt is not None:
                        found.add(alt)
        return found

    part_name = str(props.get("LCSC Part Name") or "")
    values = _extract_unique((part_name,))
    source = "LCSC Part Name"
    if values is not None and not values:
        source = "Description"
        fields = _DESCRIPTION_FIELD.findall(str(props.get(source) or ""))
        values = _extract_unique(fields)
    if values and len(values) == 1:
        return values.pop(), source
    return None, None
