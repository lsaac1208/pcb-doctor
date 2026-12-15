"""Offline electrical sync checks for EasyEDA Pro folder projects."""

from collections import Counter, defaultdict
import json
import math
from pathlib import Path
import re
from typing import Optional

from . import EvidenceError, SCHEMA, bom_items
from .gerber_geometry import MIL
from .repair import build_plan, read_json, unique_object
from .rules import REPORT_SCHEMA


_OUTLINE_TYPES = {"POLY", "LINE", "ARC", "RECT", "CIRCLE"}
PCB_RECORD_TYPES = {"LAYER", "COMPONENT", "ATTR", "PAD", "PAD_NET", "NET", "VIA"} | _OUTLINE_TYPES


def _meta_wins(incoming_ticket, incoming_client, current_ticket, current_client, *, strict_tie=False):
    if type(current_ticket) is int and type(incoming_ticket) is not int:
        return False
    if type(incoming_ticket) is int and type(current_ticket) is int:
        if incoming_ticket != current_ticket:
            return incoming_ticket > current_ticket
        if incoming_client and current_client and incoming_client != current_client:
            return incoming_client < current_client
        return not strict_tie
    return True


def _pcb_records(path):
    records = {}
    # Retain tombstones until replay finishes so stale writes cannot resurrect pads.
    versioned = {}
    local_pads = defaultdict(dict)
    footprint_pads = defaultdict(dict)
    deleted = {}
    doc_type = doc_uuid = None
    doc_client = ""
    pcb_found = in_pcb = False
    pcb_uuid = None
    line_number = 0
    try:
        with path.open(encoding="utf-8-sig") as stream:
            for raw in stream:
                line_number += 1
                line = raw.strip()
                if not line:
                    continue
                outer, inner = line.split("||", 1)
                head = json.loads(outer, object_pairs_hook=unique_object)
                kind = head["type"]
                if not isinstance(kind, str) or not kind:
                    raise ValueError("记录类型无效")
                inner = inner.removesuffix("|").strip()
                data = json.loads(inner, object_pairs_hook=unique_object) if inner else None
                if kind == "DOCHEAD":
                    doc_type = data["docType"]
                    in_pcb = doc_type == "PCB"
                    doc_client = _text(data.get("client"))
                    doc_uuid = _text(data.get("uuid"))
                    if in_pcb:
                        if pcb_found and (not doc_uuid or pcb_uuid != doc_uuid):
                            raise EvidenceError(f"{path.name} 包含多个 PCB 文档，无法唯一核验。")
                        pcb_found, pcb_uuid = True, doc_uuid
                    continue
                ticket = head.get("ticket")
                if ticket is not None and type(ticket) is not int:
                    raise ValueError("记录 ticket 必须为整数")
                if kind == "DELETE_DOC":
                    target = _text(data.get("uuid")) if isinstance(data, dict) else ""
                    target = target or doc_uuid
                    if target and (target not in deleted or _meta_wins(ticket, doc_client, *deleted[target])):
                        deleted[target] = (ticket, doc_client)
                        for key, (t, client, _) in versioned.items():
                            if key[0] == target and _meta_wins(ticket, doc_client, t, client):
                                versioned[key] = (ticket, doc_client, None)
                    continue
                if not (in_pcb and kind in PCB_RECORD_TYPES
                        or doc_uuid and doc_type == "FOOTPRINT" and kind in ("PAD", "META")
                        or doc_uuid and doc_type == "DEVICE" and kind == "META"):
                    continue
                record_id = head.get("id")
                if record_id is None and kind == "META":
                    record_id = "META"
                if not isinstance(record_id, str) or not record_id:
                    raise ValueError("记录 ID 无效")
                if data == "":
                    data = None
                if data is not None and not isinstance(data, dict):
                    raise ValueError("记录载荷必须为对象、空字符串或 null")
                if kind == "PAD" and data is not None:
                    # Remember that definitions existed even if every pad is later deleted.
                    if in_pcb:
                        parent = _text(data.get("parentId") or data.get("componentId"))
                        if parent:
                            local_pads.setdefault(parent, {})
                    else:
                        footprint_pads.setdefault(doc_uuid, {})
                if kind in ("PAD", "META"):
                    key = doc_uuid, doc_type, kind, record_id
                    if doc_uuid in deleted and not _meta_wins(
                            ticket, doc_client, *deleted[doc_uuid], strict_tie=True):
                        continue
                    previous = versioned.get(key)
                    if previous is None or _meta_wins(ticket, doc_client, *previous[:2]):
                        versioned.pop(key, None)
                        versioned[key] = (ticket, doc_client, data)
                    continue
                key = kind, record_id
                # Reinsertion reflects log order for attributes with different record IDs.
                records.pop(key, None)
                if data is not None:
                    records[key] = data
    except OSError as error:
        raise EvidenceError(f"无法读取 PCB 文件 {path.name}：{error.strerror}") from error
    except (ValueError, TypeError, KeyError) as error:
        raise EvidenceError(f"{path.name} 第 {line_number} 行 PCB 日志格式无效：{error}") from error
    if not pcb_found:
        raise EvidenceError(f"{path.name} 中没有 PCB 文档，工程 PCB 文件可能仍是空骨架。")
    device_footprints, footprint_titles, meta_versions = {}, {}, {}
    for (uuid, document, kind, record_id), (ticket, client, data) in versioned.items():
        if kind == "PAD":
            if document == "FOOTPRINT":
                pads = footprint_pads[uuid]
                if data is not None:
                    pads[record_id] = data
            elif data is not None:
                parent = data.get("parentId") or data.get("componentId")
                if parent:
                    local_pads[parent][record_id] = data
            continue
        if data is None:
            continue
        if document == "DEVICE":
            attrs = data.get("attributes")
            if not isinstance(attrs, dict) or "Footprint" not in attrs:
                continue
        key = document, uuid
        if key not in meta_versions or _meta_wins(ticket, client, *meta_versions[key]):
            meta_versions[key] = ticket, client
            if document == "DEVICE":
                device_footprints[uuid] = attrs["Footprint"]
            else:
                footprint_titles[uuid] = data.get("title")
    return records, footprint_pads, local_pads, device_footprints, footprint_titles, pcb_uuid


def _text(value):
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("预期字符串")
    return value


def _composite_id(kind, record_id, size):
    parts = json.loads(record_id, object_pairs_hook=unique_object)
    if not isinstance(parts, list) or len(parts) != size or parts[0] != kind:
        raise ValueError("复合记录 ID 无效")
    return parts


def _pad_centers(definitions, links, placement, layer_type):
    """Validate PAD_NET references and transform local mil coordinates to board mm."""
    centers = defaultdict(list)
    if definitions is None:  # Some exports contain only logical PAD_NET rows.
        return {}
    for number, element in links:
        if not isinstance(element, str) or element not in definitions:
            raise ValueError(f"PAD_NET {number} 引用不存在的 PAD 元素 {element}")
        num = definitions[element].get("num")
        if type(num) not in (str, int) or str(num) != number:
            raise ValueError(f"PAD_NET {number} 与 PAD {element} 编号 {num} 不一致")
    if not all(field in placement for field in ("x", "y", "angle")):
        return {}
    angle = math.radians(placement["angle"])
    cosine, sine = math.cos(angle), math.sin(angle)
    for element, pad in sorted(definitions.items()):
        if "centerX" not in pad and "centerY" not in pad:
            continue
        x, y = pad.get("centerX"), pad.get("centerY")
        if any(type(n) not in (int, float) or not math.isfinite(n) for n in (x, y)):
            raise ValueError(f"PAD {element} 中心坐标无效")
        if layer_type == "BOTTOM":
            y = -y
        world_x = (placement["x"] + x * cosine - y * sine) * MIL
        world_y = (placement["y"] + x * sine + y * cosine) * MIL
        if not math.isfinite(world_x) or not math.isfinite(world_y):
            raise ValueError(f"PAD {element} 变换后坐标无效")
        centers[str(pad.get("num", ""))].append({
            "x": world_x, "y": world_y, "element": element,
            "layerId": pad.get("layerId"), "hole": pad.get("hole"),
        })
    return dict(centers)


def _collect_component_pads(entries, definitions):
    """Separate verified physical pads from element-less logical pin nets."""
    pad_nets = defaultdict(set)
    logical_nets = defaultdict(set)
    instances = Counter()
    links = []
    count = 0
    if definitions is not None:
        for number, element, net in entries:
            if element is None:
                if net.strip():
                    logical_nets[number].add(net)
                else:
                    logical_nets.setdefault(number, set())
                count += 1
                continue
            # A self-id PAD_NET such as [PAD_NET, ref, "e58", "e58"] points at a pad
            # element that is not in this footprint. It must not prove a connection,
            # and it must not reject the rest of an otherwise valid board.
            if number == element and element not in definitions:
                continue
            instances[number] += 1
            links.append((number, element))
            if net.strip():
                pad_nets[number].add(net)
            else:
                pad_nets.setdefault(number, set())
            count += 1
    else:
        for number, element, net in entries:
            if element is None:
                if net.strip():
                    logical_nets[number].add(net)
                else:
                    logical_nets.setdefault(number, set())
                count += 1
                continue
            if number == element:
                continue
            instances[number] += 1
            links.append((number, element))
            if net.strip():
                pad_nets[number].add(net)
            else:
                pad_nets.setdefault(number, set())
            count += 1
    pads = {number: sorted(names) for number, names in sorted(pad_nets.items())}
    logical_pads = {number: sorted(names) for number, names in sorted(logical_nets.items())}
    return pads, logical_pads, instances, links, count


def parse_epcb2(epcb2_path: Path) -> dict:
    """Replay live PCB records and index placed components by designator."""
    path = Path(epcb2_path)
    records, footprint_pads, local_pads, device_footprints, footprint_titles, pcb_uuid = _pcb_records(path)
    layers, placements = {}, {}
    inner_layers = []
    known_stack = False
    ambiguous_stack = False
    attributes = defaultdict(dict)
    pad_entries = defaultdict(list)
    nets = set()
    pad_count = 0
    for (kind, record_id), data in records.items():
        try:
            if kind == "LAYER":
                # Some public logs keep the layer number only in the ["LAYER", n] record id.
                if "layerId" in data:
                    layer_id = data["layerId"]
                else:
                    _, layer_id = _composite_id("LAYER", record_id, 2)
                if type(layer_id) is not int:
                    raise ValueError("layerId 必须为整数")
                layers[layer_id] = {"type": _text(data.get("layerType")), "name": _text(data.get("layerName"))}
                if data.get("layerType") in ("SIGNAL", "PLANE", "POWER"):
                    # The layer catalogue also contains all disabled editor slots.
                    known_stack = True
                    if type(data.get("use")) is not bool:
                        ambiguous_stack = True
                    elif data["use"]:
                        inner_layers.append(layer_id)
            elif kind == "COMPONENT":
                placements[record_id] = data
            elif kind == "ATTR":
                key = data.get("key")
                if key in ("Designator", "Footprint", "Device"):
                    attributes[data["parentId"]][key] = _text(data.get("value"))
            elif kind == "PAD_NET":
                # Four-part ids name a physical footprint pad. Three-part ids are logical
                # pin nets with no pad element, which public boards mix into the same log.
                parts = json.loads(record_id, object_pairs_hook=unique_object)
                if (not isinstance(parts, list) or not parts or parts[0] != kind
                        or len(parts) not in (3, 4)):
                    raise ValueError("复合记录 ID 无效")
                _, component_id, number = parts[:3]
                if not isinstance(component_id, str) or not component_id or type(number) not in (str, int):
                    raise ValueError("焊盘所属器件或编号无效")
                if len(parts) == 4:
                    element = parts[3]
                    if not isinstance(element, str) or not element.strip():
                        raise ValueError("焊盘元素 ID 无效")
                else:
                    element = None
                net = _text(data["padNet"])
                pad_entries[component_id].append((str(number), element, net))
            elif kind == "NET":
                _, name = _composite_id(kind, record_id, 2)
                if _text(name).strip():
                    nets.add(name)
        except (ValueError, TypeError, KeyError) as error:
            raise EvidenceError(f"{path.name} 的 {kind} 记录 {record_id} 无效：{error}") from error

    components, duplicates = {}, set()
    for component_id, data in sorted(placements.items()):
        attrs = attributes.get(component_id, {})
        ref = attrs.get("Designator", "")
        if not ref.strip():
            continue
        if ref in components:
            duplicates.add(ref)
            continue
        try:
            layer_id = data.get("layerId")
            layer = layers.get(layer_id, {}) if type(layer_id) is int else {}
            for field in ("x", "y", "angle"):
                if field in data and (type(data[field]) not in (float, int) or not math.isfinite(data[field])):
                    raise ValueError(f"无效的放置坐标或角度 {field}")
            direct_footprint = attrs.get("Footprint", "")
            device_uuid = attrs.get("Device", "")
            if direct_footprint:
                footprint = direct_footprint
            elif device_uuid in device_footprints:
                footprint = _text(device_footprints[device_uuid])
            else:
                footprint = ""
            definitions = footprint_pads.get(footprint)
            if component_id in local_pads:
                definitions = {**(definitions or {}), **local_pads[component_id]}
            pads, logical_pads, comp_instances, links, comp_pad_count = _collect_component_pads(
                pad_entries.get(component_id, ()),
                definitions,
            )
            centers = _pad_centers(definitions, links, data, layer.get("type"))
            for names in pads.values():
                nets.update(names)
            pad_count += comp_pad_count
            components[ref] = {
                "id": component_id,
                "uniqueId": _text(data.get("attrs", {}).get("Unique ID")),
                "deviceUuid": device_uuid,
                "footprintUuid": footprint,
                "footprintName": _text(footprint_titles.get(footprint)),
                "x": float(data.get("x", 0)),
                "y": float(data.get("y", 0)),
                "hasCenter": all(type(data.get(axis)) in (int, float) for axis in ("x", "y")),
                "angle": float(data["angle"]) if "angle" in data else None,
                "layerId": layer_id,
                "layerName": layer.get("name", ""),
                "layerType": layer.get("type", ""),
                "pads": pads,
                "logicalPads": logical_pads,
                "hasPadDefinitions": definitions is not None,
                "padInstances": dict(comp_instances),
                "padCenters": centers,
                "padCount": len(definitions) if definitions is not None else len({
                    element if isinstance(element, str) and element else number for number, element in links
                }),
                "padConflicts": [number for number, names in pads.items() if len(names) > 1],
            }
        except (ValueError, TypeError, AttributeError, OverflowError) as error:
            raise EvidenceError(f"{path.name} 的器件 {ref} 记录无效：{error}") from error

    outline_layers = {key for key, layer in layers.items() if layer["type"] == "OUTLINE"}
    outlines = []
    vias = []
    for (kind, _), data in records.items():
        if kind in _OUTLINE_TYPES and type(data.get("layerId")) is int and data["layerId"] in outline_layers:
            outlines.append(data.get("path") if kind == "POLY" else None)
        elif kind == "VIA":
            vias.append({k: data.get(k) for k in ("viaType", "centerX", "centerY", "holeDiameter")})
    return {
        "outlinePaths": outlines,
        "vias": vias,
        "pcbFile": str(path),
        "pcbUuid": pcb_uuid,
        "componentCount": len(placements),
        "padNetCount": pad_count,
        "layers": dict(sorted(layers.items())),
        "innerCopperLayers": sorted(inner_layers) if known_stack and not ambiguous_stack else None,
        "nets": sorted(nets),
        "components": dict(sorted(components.items())),
        "duplicateDesignators": sorted(duplicates),
    }


def is_process_mark(ref, component):
    return (isinstance(component, dict) and component.get("padCount") == 0
            and not component.get("pads") and not component.get("logicalPads")
            and not component.get("uniqueId")
            and not (component.get("deviceUuid") and not component.get("footprintUuid"))
            and not re.fullmatch(r"TP\d+", ref, re.I))


def inspect_project_pcb(project_eprj3: Path, pcb_name: Optional[str] = None) -> dict:
    """Resolve one PCB from the folder project index and read it."""
    project = Path(project_eprj3)
    if project.suffix.lower() != ".eprj3":
        raise EvidenceError("请选择嘉立创 EDA 的 .eprj3 工程索引。")
    try:
        index = read_json(project)
        pcbs = index.get("profile", {}).get("pcbs", {})
        candidates = []
        for uuid, entry in pcbs.items():
            title = entry["title"]
            if not isinstance(title, str) or not title.strip() or Path(title).name != title or title in (".", ".."):
                raise ValueError("PCB 标题无效")
            expected = entry.get("uuid", uuid)
            if not isinstance(expected, str) or not expected.strip():
                raise ValueError("PCB UUID 无效")
            candidates.append((title, uuid, expected))
    except OSError as error:
        raise EvidenceError(f"无法读取工程索引 {project.name}：{error.strerror}") from error
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise EvidenceError(f"工程索引 {project.name} 的 PCB 数据无效：{error}") from error

    directory = project.parent / "pcb"
    if not candidates:
        candidates = [(path.stem, None, None) for path in directory.glob("*.epcb2") if path.is_file()]
    if not candidates:
        raise EvidenceError(f"工程 {project.name} 中找不到 .epcb2 PCB 文件。")
    available = '、'.join(sorted({title for title, _, _ in candidates}))
    if pcb_name is not None:
        candidates = [(title, uuid, document_uuid) for title, uuid, document_uuid in candidates
                      if pcb_name in (title, f"{title}.epcb2", uuid, document_uuid)]
        if not candidates:
            raise EvidenceError(f"工程中找不到指定的 PCB：{pcb_name}。可选 PCB：{available}。")
    if len(candidates) != 1:
        raise EvidenceError(f"无法唯一定位 PCB，请使用 pcb_name 指定唯一的 PCB。候选：{available}。")
    title, _, expected = candidates[0]
    path = directory / f"{title}.epcb2"
    if not path.is_file():
        raise EvidenceError(f"PCB 文件不存在：{path}。")
    parsed = parse_epcb2(path)
    if expected is not None and parsed["pcbUuid"] != expected:
        raise EvidenceError(f"{path.name} 的 PCB UUID 与工程索引不一致。")
    return parsed


def _schematic_components(evidence):
    if evidence.get("schema") != SCHEMA:
        raise EvidenceError("原理图证据格式不受支持。")
    netlist = evidence.get("netlist")
    if not isinstance(netlist, dict) or netlist.get("version") != "2.0.0":
        raise EvidenceError("缺少受支持的嘉立创 2.0.0 原理图网表。")
    rows = netlist.get("components")
    if not isinstance(rows, dict):
        raise EvidenceError("原理图网表的器件记录必须是对象。")
    omitted = evidence.get("omittedRefs", [])
    if not isinstance(omitted, list) or any(not isinstance(ref, str) or not ref.strip() for ref in omitted):
        raise EvidenceError("omittedRefs 必须是非空位号字符串组成的列表。")
    if len(set(omitted)) != len(omitted):
        raise EvidenceError("omittedRefs 包含重复位号。")

    components = {}
    for component in rows.values():
        props = component.get("props") if isinstance(component, dict) else None
        if not isinstance(props, dict):
            raise EvidenceError("网表器件缺少有效属性。")
        ref = props.get("Designator", "")
        convert = props.get("Convert to PCB", "")
        if not isinstance(ref, str) or not isinstance(convert, str):
            raise EvidenceError("网表器件的位号或 Convert to PCB 属性格式无效。")
        if not ref.strip():
            if convert == "yes":
                raise EvidenceError("需转入 PCB 的网表器件缺少有效位号。")
            continue
        if ref in components:
            raise EvidenceError(f"网表位号重复：{ref}。")
        footprint = props.get("Footprint")
        pins = component.get("pinInfoMap")
        if (footprint is not None and not isinstance(footprint, str)) or not isinstance(pins, dict):
            raise EvidenceError(f"{ref} 的封装 UUID 或引脚记录格式无效。")
        pin_nets = {}
        for pin in pins.values():
            number = pin.get("number") if isinstance(pin, dict) else None
            net = pin.get("net") if isinstance(pin, dict) else None
            if not isinstance(number, str) or not isinstance(net, str) or (net.strip() and not number.strip()):
                raise EvidenceError(f"{ref} 的引脚编号或网络格式无效。")
            if not number.strip():
                continue
            net_clean = net.strip()
            existing = pin_nets.get(number)
            if existing is None:
                pin_nets[number] = net_clean
            elif existing != net_clean:
                if not existing and net_clean:
                    pin_nets[number] = net_clean
                elif existing and not net_clean:
                    continue
                else:
                    raise EvidenceError(f"网表引脚 {ref}.{number} 对应多个网络。")
        components[ref] = (props, pin_nets)

    if not components:
        raise EvidenceError("网表中没有带位号的器件可供 PCB 同步核验。")
    omitted = set(omitted)
    unknown_omitted = sorted(omitted - components.keys())
    if unknown_omitted:
        raise EvidenceError(f"omittedRefs 包含网表中不存在的位号：{'、'.join(unknown_omitted)}。")
    if "effectiveBom" in evidence:
        try:
            effective = bom_items(evidence["effectiveBom"]).keys()
        except (EvidenceError, ValueError, TypeError, AttributeError) as error:
            raise EvidenceError(f"目标 BOM 格式无效：{error}") from error
    else:
        effective = {ref for ref, (props, _) in components.items() if props.get("Add into BOM") != "no"}
    return components, effective - omitted, omitted


def _finding(identifier, title, status, message, *, severity="critical", target=None, evidence=None, hint=""):
    return {
        "id": f"PCB-SYNC-{identifier}", "ruleId": "R-PCB-SYNC", "category": "pcb-sync",
        "title": title, "severity": severity, "status": status, "target": target or {},
        "message": message, "evidence": evidence or {}, "standardRef": "嘉立创 EDA .enet 2.0.0 与 .epcb2",
        "fixable": False, "fixHint": hint,
    }


def _pin_check(ref, number, net, pcb_nets):
    pin = f"{ref}.{number}"
    status = "fail"
    if len(pcb_nets) > 1:
        message = f"PCB 焊盘 {pin} 的多个元素分配了不同网络。"
    elif not net:
        if not pcb_nets:
            return None
        message = f"原理图引脚 {pin} 未连接网络，但 PCB 焊盘被分配了网络 {pcb_nets[0]}。"
    elif not pcb_nets:
        message = f"PCB 焊盘 {pin} 缺少原理图网络 {net}。"
    elif net == pcb_nets[0]:
        return None
    elif net.startswith("$") or pcb_nets[0].startswith("$"):
        status = "unknown"
        message = f"{pin} 的网名不同，且包含自动生成的网名，无法仅凭网名确认连接是否一致。"
    else:
        message = f"{pin} 的 PCB 网络为 {pcb_nets[0]}，与原理图网络 {net} 不一致。"
    return _finding(f"PIN-{pin}", f"{pin} 焊盘网络", status, message,
                    target={"designator": ref, "pin": pin, "net": net or (pcb_nets[0] if pcb_nets else "")},
                    evidence={"schematicNet": net, "pcbNets": pcb_nets},
                    hint="核对原理图和 PCB 的引脚连接，再执行原理图更新到 PCB。")


def _identity_check(ref, props, placed):
    # A shared footprint and unchanged pad nets do not identify the fitted
    # device. Unique ID links the symbol instance, Device links its library part.
    changed, missing = {}, []
    for field, key in (("Device", "deviceUuid"), ("Unique ID", "uniqueId"), ("Footprint", "footprintUuid")):
        schematic, board = props.get(field), placed.get(key)
        if not all(isinstance(value, str) and value.strip() for value in (schematic, board)):
            missing.append(field)
        elif schematic != board:
            changed[field] = {"schematic": schematic, "pcb": board}
    if not changed and not missing:
        return None
    detail = [f"{'、'.join(changed)} 不一致"] if changed else []
    if missing:
        detail.append(f"{'、'.join(missing)} 证据不完整")
    return _finding(f"IDENTITY-{ref}", f"{ref} 器件身份", "fail" if changed else "unknown",
                    f"{ref} 的原理图与 PCB 核对发现" + "，".join(detail) + "。",
                    target={"designator": ref}, evidence={"differences": changed, "missingFields": missing},
                    hint="核对器件和图元的对应关系，重新同步 PCB 后导出。")


def check_pcb_sync(evidence: dict, project_eprj3: Path, *, pcb_name: Optional[str] = None) -> dict:
    """Check schematic evidence against a local PCB without changing the project."""
    try:
        pcb = inspect_project_pcb(project_eprj3, pcb_name)
    except (EvidenceError, OSError, ValueError) as error:
        return check_inspected_pcb(evidence, None, inspect_error=str(error))
    return check_inspected_pcb(evidence, pcb)


def check_inspected_pcb(evidence: dict, pcb: Optional[dict], *, inspect_error=None) -> dict:
    """Use the same PCB snapshot as the assembly, placement and archive checks."""
    evidence = evidence if isinstance(evidence, dict) else {}
    report = {"schema": REPORT_SCHEMA}
    for key in ("project", "schematic", "edaVersion", "bomSource"):
        report[key] = evidence[key] if isinstance(evidence.get(key), str) else ""
    variant = evidence.get("variant")
    variant_text = variant.get("text") if isinstance(variant, dict) else None
    report["variant"] = variant_text if isinstance(variant_text, str) else ""
    pcb_summary = {"pcbFile": "", "componentCount": 0, "padNetCount": 0, "matchedComponents": 0, "checkedPins": 0}
    checks = []

    try:
        if pcb is None:
            raise EvidenceError(inspect_error or "未能读取 PCB。")
        pcb_summary.update({key: pcb[key] for key in ("pcbFile", "componentCount", "padNetCount")})
        placed = pcb["components"]
        if pcb["duplicateDesignators"]:
            refs = pcb["duplicateDesignators"]
            checks.append(_finding("DUPLICATE", "PCB 位号唯一性", "unknown",
                                   f"PCB 存在重复位号：{'、'.join(refs)}。",
                                   evidence={"duplicateDesignators": refs}))
        elif not placed:
            raise EvidenceError("PCB 未找到带位号的已放置器件，无法核验同步。")
        elif pcb["componentCount"] != len(placed):
            raise EvidenceError("PCB 部分已放置器件缺少位号，无法完成同步核验。")
        schematic, effective, omitted = _schematic_components(evidence)
    except (EvidenceError, OSError, ValueError) as error:
        checks.append(_finding("INPUT", "原理图与 PCB 证据", "unknown", str(error)))

    if not checks:
        pcb_summary["matchedComponents"] = len(placed.keys() & schematic.keys())
        for ref, (props, pins) in sorted(schematic.items()):
            target = {"designator": ref}
            on_pcb = placed.get(ref)
            required = props.get("Convert to PCB") == "yes" and ref in effective
            if on_pcb is None:
                if required:
                    checks.append(_finding(f"MISSING-{ref}", f"{ref} 器件缺失", "fail",
                                           f"当前装配需要的器件 {ref} 未放置到 PCB。", target=target))
                continue
            footprint_missing_failed = False
            footprint, pcb_footprint = props.get("Footprint"), on_pcb["footprintUuid"]
            if required and footprint and footprint != pcb_footprint:
                detail = (
                    f"{ref} 的 PCB 缺少封装 UUID（原理图为 {footprint}）。"
                    if not pcb_footprint
                    else f"{ref} 的 PCB 封装 UUID 与原理图不一致。"
                )
                checks.append(_finding(f"FOOTPRINT-{ref}", f"{ref} 封装漂移", "fail",
                                       detail, target=target,
                                       evidence={"schematicFootprint": footprint, "pcbFootprint": pcb_footprint}))
                footprint_missing_failed = not pcb_footprint
            elif required:
                identity = _identity_check(ref, props, on_pcb)
                if identity:
                    checks.append(identity)
            if (not footprint_missing_failed and not on_pcb.get("hasPadDefinitions", False)
                    and (required or pins or on_pcb["pads"] or on_pcb.get("logicalPads"))):
                checks.append(_finding(
                    f"PADS-{ref}", f"{ref} 封装焊盘定义", "unknown",
                    f"PCB 器件 {ref} 缺少封装 PAD 定义，仅凭逻辑 PAD_NET 无法确认物理焊盘连接。",
                    target=target,
                    hint="请在嘉立创 EDA 中重新同步完整封装与焊盘后导出 .epcb2。",
                ))
                continue
            pcb_summary["checkedPins"] += sum(1 for net_name in pins.values() if net_name)
            # An omitted pin record must not hide a live PCB connection. Ignore
            # mechanical/NC pads with no net and no schematic counterpart.
            connected = {n for n, nets in on_pcb["pads"].items() if nets}
            for number in sorted(pins.keys() | connected):
                item = _pin_check(ref, number, pins.get(number, ""), on_pcb["pads"].get(number, []))
                if item:
                    if number not in pins:
                        item["message"] = f"PCB 焊盘 {ref}.{number} 带有网络，但原理图缺少对应引脚记录。"
                        item["evidence"]["missingSchematicPin"] = True
                    checks.append(item)
        for ref in sorted(placed.keys() & omitted):
            checks.append(_finding(f"DNP-{ref}", f"{ref} 保留 PCB 焊盘", "pass",
                                   f"{ref} 在当前变体中不装配，PCB 仍保留其焊盘。",
                                   severity="info", target={"designator": ref}))
        for ref in sorted(placed.keys() - schematic.keys()):
            if is_process_mark(ref, placed[ref]):
                checks.append(_finding(f"PROCESS-MARK-{ref}", f"{ref} 工艺/丝印标记", "pass",
                                       f"PCB 位号 {ref} 为零焊盘工艺/丝印标记（无电气焊盘且无原理图关联），不计为同步冲突。",
                                       severity="info", target={"designator": ref}))
                continue
            checks.append(_finding(f"EXTRA-{ref}", f"{ref} 为 PCB 多余器件", "fail",
                                   f"PCB 器件 {ref} 未出现在原理图网表中。",
                                   severity="warning", target={"designator": ref}))
        if all(item["status"] == "pass" for item in checks):
            checks.append(_finding("MATCH", "原理图与 PCB 同步", "pass",
                                   f"核验了 {pcb_summary['matchedComponents']} 个对应器件及 "
                                   f"{pcb_summary['checkedPins']} 个有网络的原理图引脚。",
                                   severity="info"))

    passed = sum(item["status"] == "pass" for item in checks)
    failed = sum(item["status"] == "fail" for item in checks)
    unknown = len(checks) - passed - failed
    critical = sum(item["status"] == "fail" and item["severity"] == "critical" for item in checks)
    warnings = failed - critical
    status = "fail" if failed else "unknown" if unknown else "pass"
    report.update(
        status=status, exitCode={"pass": 0, "fail": 1, "unknown": 2}[status],
        healthScore=max(0, 100 - 25 * critical - 10 * warnings - 15 * unknown),
        summary={"totalChecks": len(checks), "passed": passed, "failed": failed, "unknown": unknown,
                 "criticalFailures": critical, "warnings": warnings, "fixableCount": 0},
        checks=checks, pcbSummary=pcb_summary,
    )
    report["repairPlan"] = build_plan(report)
    return report
