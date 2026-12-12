"""Correlate a native EasyEDA flying-probe table, .epcb2 placements and copper flashes.

Only the untransformed EasyEDA Pro coordinate dialect is recognized. This is
a consistency witness, not a certification of routing or copper geometry.
"""

import json
import math
import re
from collections import defaultdict

from . import EvidenceError
from .gerber_geometry import (
    MIL, TOLERANCE as _TOL_MM, compare_outline, compare_plated, coordinate_scale, layer_label,
)
from .pack_check import ANGLE_TOLERANCE, _angle_delta
from .pcb_sync import is_process_mark
from .repair import unique_object

_MM = {"mil": MIL, "mm": 1.0, "inch": 25.4}
_FLASH = re.compile(rb"(?m)^(?:G0?1)?X([+-]?\d{1,12})Y([+-]?\d{1,12})D0?3\*\s*$")


def _rows(table, required):
    fields, rows = table["fields"], table["rows"]
    if (not isinstance(fields, list) or not all(isinstance(f, str) and f for f in fields)
            or len(set(fields)) != len(fields) or not set(required).issubset(fields)
            or not isinstance(rows, list) or not rows):
        raise EvidenceError("飞针表缺少必要字段、字段重复或没有数据行")
    indexes = [fields.index(field) for field in required]
    for row in rows:
        if not isinstance(row, list) or len(row) != len(fields):
            raise EvidenceError("飞针表数据列数与表头不符")
        yield tuple(row[i] for i in indexes)


def _text(value):
    if not isinstance(value, str) or not value.strip():
        raise EvidenceError("飞针表位号、引脚或网络为空")
    return value.strip()


def _number(value):
    if type(value) not in (float, int) or not math.isfinite(value):
        raise EvidenceError("飞针表数值无效")
    return value


def _read_probe(doc):
    scale = _MM[doc["lengthUnit"]]
    components, nets, pads = {}, defaultdict(set), {"T": [], "B": []}
    instances = defaultdict(set)
    for ref, side, x, y, angle in _rows(doc["components"], (
            "COMPONENT_NAME", "LAYER", "X_COORDINATE", "Y_COORDINATE", "ANGLE")):
        ref = _text(ref)
        if ref in components or side not in pads:
            raise EvidenceError("飞针表位号重复或面别无效")
        components[ref] = (side, _number(x) * scale, _number(y) * scale, _number(angle))
    for name, x, y, side, kind, net in _rows(doc["pins"], (
            "PIN_NAME", "PIN_X", "PIN_Y", "LAYER", "PIN_TYPE", "NET_NAME")):
        name = _text(name)
        nets[name].add(_text(net))
        if side not in pads or kind not in ("DIP", "SMD"):
            raise EvidenceError("飞针表焊盘面别或类型无法解释")
        position = (_number(x) * scale, _number(y) * scale)
        # EasyEDA may emit both probe contacts of a single plated hole as
        # identical rows. Keep separate pads sharing a number at different XY.
        layers = ("T", "B") if kind == "DIP" else (side,)
        instance = (position, layers)
        if instance not in instances[name]:
            instances[name].add(instance)
            for layer in layers:
                pads[layer].append((name, *position))
    return components, nets, pads, instances


def _board(probe, pcb):
    parts, nets, _, instances = probe
    if pcb["duplicateDesignators"]:
        raise EvidenceError("PCB 位号重复，无法唯一匹配飞针表")
    expected = {ref: item for ref, item in pcb["components"].items() if not is_process_mark(ref, item)}
    missing = sorted(expected.keys() - parts.keys())
    extras = sorted(parts.keys() - expected.keys())
    positions, pins = [], []
    expected_pins = set()
    unnamed = defaultdict(set)
    live_nets = set(pcb["nets"])
    count = 0
    for ref, item in expected.items():
        if ref in parts:
            side, x, y, angle = parts[ref]
            if (not item.get("hasCenter") or item["layerType"] not in ("TOP", "BOTTOM")
                    or item.get("angle") is None or not all(math.isfinite(item[k]) for k in ("x", "y", "angle"))):
                raise EvidenceError(f"{ref} 的 PCB 位置信息不完整")
            if (side != item["layerType"][0] or _angle_delta(angle, item["angle"]) > ANGLE_TOLERANCE + 1e-6
                    or max(abs(x - item["x"] * _MM["mil"]), abs(y - item["y"] * _MM["mil"])) > _TOL_MM + 1e-10):
                positions.append(ref)
        for number, labels in item["pads"].items():
            key = f"{ref}_{number}"
            if key in expected_pins:
                raise EvidenceError(f"无法唯一映射飞针引脚 {key}")
            expected_pins.add(key)
            expected_count = item["padInstances"][number]
            actual_count = len(instances.get(key, ()))
            found = nets.get(key, set())
            if labels:
                count += 1
                matches = set(labels) == found
            else:
                # Native exports assign isolated pads synthetic NET_<n> names.
                # A shared name or a live PCB net would join an unconnected pad.
                matches = bool(found) and found.isdisjoint(live_nets)
                for label in found:
                    unnamed[label].add(key)
            if not matches or expected_count != actual_count:
                pins.append({"pin": key, "pcb": labels, "probe": sorted(found),
                             "expectedPads": expected_count, "actualPads": actual_count})
    for key in sorted(nets.keys() - expected_pins):
        pins.append({"pin": key, "pcb": None, "probe": sorted(nets[key])})
    for label, keys in sorted(unnamed.items()):
        if len(keys) > 1:
            pins.append({"isolatedPins": sorted(keys), "sharedName": label})
    evidence = {"pinCount": len(nets), "componentCount": len(parts), "pcbComponentCount": len(expected), "connectedPinCount": count,
                "missingRefs": missing[:20], "extraRefs": extras[:20],
                "placementConflicts": positions[:20], "pinConflicts": pins[:20],
                "conflictCount": sum(map(len, (missing, extras, positions, pins)))}
    if evidence["conflictCount"]:
        return "fail", (f"飞针表与 PCB 不符，缺位号 {len(missing)} 个、多位号 {len(extras)} 个，"
                        f"放置冲突 {len(positions)} 处、引脚网络冲突 {len(pins)} 处。"), evidence
    if not count:
        raise EvidenceError("PCB 缺少已联网焊盘，无法核实飞针表归属")
    return "pass", f"飞针表与 PCB 的 {len(expected)} 个器件放置和 {count} 个联网引脚一致。", evidence


def _pin_holes(doc):
    scale = _MM[doc["lengthUnit"]]
    holes = {}
    for name, x, y, kind, size, length in _rows(doc["pins"], (
            "PIN_NAME", "PIN_X", "PIN_Y", "PIN_TYPE", "HOLE_SIZE", "HOLE_LEN")):
        if kind != "DIP":
            continue
        hole = tuple(_number(n) * scale for n in (x, y, size, length))
        key = (_text(name), *hole[:2])
        if hole[2] <= 0 or hole[3] < hole[2] or (key in holes and holes[key] != hole):
            raise EvidenceError("飞针表的器件通孔尺寸冲突或无效")
        holes[key] = hole
    return list(holes.values())


def _flashes(data):
    scale = coordinate_scale(data)
    grid = defaultdict(list)
    for m in _FLASH.finditer(data):
        x, y = int(m[1]) / scale, int(m[2]) / scale
        grid[math.floor(x / _TOL_MM), math.floor(y / _TOL_MM)].append((x, y))
    return grid


def _has_flash(grid, x, y):
    ix, iy = math.floor(x / _TOL_MM), math.floor(y / _TOL_MM)
    return any(max(abs(px - x), abs(py - y)) <= _TOL_MM + 1e-10
               for a in range(ix - 1, ix + 2) for b in range(iy - 1, iy + 2)
               for px, py in grid.get((a, b), ()))


def _copper(probe, members):
    missing = []
    count = 0
    for side, role, label in (("T", "top-cu", "TopLayer"), ("B", "bot-cu", "BottomLayer")):
        copper = [m for m in members if role in m["roles"]]
        if len(copper) != 1:
            raise EvidenceError("外层铜文件缺失或不唯一")
        data = copper[0]["data"]
        if layer_label(data) != label:
            raise EvidenceError("外层铜文件与图层标识不一致")
        flashes = _flashes(data)
        for name, x, y in probe[2][side]:
            count += 1
            if not _has_flash(flashes, x, y):
                missing.append({"pin": name, "layer": side, "centerMm": [x, y]})
    evidence = {"compared": count, "missing": len(missing), "examples": missing[:20]}
    if missing:
        return "fail", f"{len(missing)} 个飞针焊盘位置未找到对应外层铜 D03 闪光，请核查错版或特殊焊盘。", evidence
    return "pass", f"{count} 个飞针焊盘面与外层铜 D03 闪光中心一致。未核验走线与完整铜形。", evidence


def probe_checks(members, pcb):
    """Keep independent evidence intact when an optional file is unreadable."""
    inputs = [m for m in members if "probe" in m["roles"]]
    issues = (EvidenceError, KeyError, TypeError, ValueError, OverflowError, RecursionError)

    def checked(label, check):
        try:
            return check()
        except issues as exc:
            return "unknown", f"无法核验{label}，{exc}。", {}

    checks = {"GERBER-CONTOUR": checked("板框轮廓", lambda: compare_outline(members, pcb))}
    try:
        if len(inputs) != 1:
            raise EvidenceError("需要唯一的 FlyingProbeTesting.json 才能核实工程归属与焊盘位置")
        doc = json.loads(inputs[0]["data"], object_pairs_hook=unique_object)
        probe = _read_probe(doc)
    except issues as exc:
        checks["GERBER-BOARD"] = ("unknown", f"无法核验 Gerber 与 PCB 的关联，{exc}。", {})
        return checks
    checks["GERBER-BOARD"] = checked("飞针表与 PCB 的关联", lambda: _board(probe, pcb))
    checks["GERBER-PADS"] = checked("外层铜焊盘位置", lambda: _copper(probe, members))
    checks["GERBER-PTH"] = checked("镀通孔", lambda: compare_plated(members, pcb, _pin_holes(doc)))
    return checks
