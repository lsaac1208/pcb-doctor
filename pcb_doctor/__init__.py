"""Shared EasyEDA evidence readers for PCB Doctor."""

import csv
import io
import re
from decimal import Decimal


SCHEMA = "pcb-doctor/easyeda-assembly/v1"
RD_OHMS = Decimal(5100)


class EvidenceError(Exception):
    """The available evidence cannot support a verdict."""


def bom_items(raw):
    if not isinstance(raw, str) or not raw.strip():
        raise EvidenceError("缺少 BOM 导出证据")
    raw = raw.lstrip("\ufeff")
    delimiter = "\t" if "\t" in raw.splitlines()[0] else ","
    rows = csv.DictReader(io.StringIO(raw), delimiter=delimiter)
    fields = ("Value", "Footprint", "Manufacturer Part", "Supplier Part")
    required = {"Designator", "Quantity", *fields}
    if not required.issubset(rows.fieldnames or []):
        raise EvidenceError("BOM 缺少位号、数量或器件标识列")
    items = {}
    for row in rows:
        refs = [ref.strip() for ref in row["Designator"].split(",")]
        if not all(refs) or int(row["Quantity"]) != len(refs):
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
