"""Deterministic checks against EasyEDA schematic and assembly evidence."""

from collections import defaultdict, deque
from decimal import Decimal, localcontext
import re

from . import EvidenceError, RD_OHMS, SCHEMA, bom_items, parse_ohms, resolve_resistor_ohms
from .chip_db import is_fuse_or_bead
from .repair import build_plan


REPORT_SCHEMA = "pcb-doctor/report/v2"
RULES = {
    "R-USBC-CC": ("usb-c-power", "USB Type-C Cable and Connector Specification，受电端 UFP 的 CC1/CC2 Rd 终端"),
    "R-PWR-DECOUP": ("power-integrity", "器件 Datasheet 的外接电容要求；本工具采用额定电压 ≥ 1.5 × 供电轨标称电压的筛查阈值"),
    "R-BOM-SYNC": ("bom-consistency", "嘉立创 EDA .enet 2.0.0 器件属性与装配 BOM 的位号、封装和料号字段"),
    "R-EVAR-DIFF": ("assembly-variant", "嘉立创 EDA 装配变体：声明不装配的位号应与基础及目标 BOM 的位号差集一致"),
}
POWER_PIN = re.compile(r"V_?(?:DD[A-Z0-9_]*|CC[A-Z0-9_]*|IN[0-9]*|BUS|BAT)|\+?\d+(?:V\d+|(?:\.\d+)?V)")
GROUND_PIN = re.compile(r"(?:[ADP]?GND|VSS[A-Z0-9]*)(?:[0-9]+)?")
VOLTAGE_FIELDS = ("Voltage-Supply(Max)", "Rated Voltage", "Voltage Rated", "Voltage Rating")
USB_VBUS = re.compile(r"VBUS(?:[_-]?\d+)?", re.IGNORECASE)
VBUS_NET = re.compile(r"(?:^|[_-])VBUS(?:$|[_-])", re.IGNORECASE)
HIGH_VOLTAGE_USB = re.compile(
    r"(?:^|[^A-Z0-9])(?:PD|USB[-_]?PD|FUSB\d*|TPS25\d*|TPS65\d*|"
    r"CH224\w*|IP27\d*|STUSB\d*|SC88\d*|BQ25\d*|QC[23])", re.IGNORECASE
)
NON_PASSIVE = {
    "R": re.compile(r"R_(?:FUSE|PTC|BEAD|NTC|THERM|VARISTOR|TVS)(?:_.*|\d*)"),
    "C": re.compile(r"C_(?:FUSE|PTC|BEAD|NTC|VARISTOR|TVS)(?:_.*|\d*)"),
}


def finding(rule, identifier, title, status, message, *, severity="critical",
            target=None, evidence=None, hint="", fixable=False):
    category, reference = RULES[rule]
    return {
        "id": identifier, "ruleId": rule, "category": category, "title": title,
        "severity": severity, "status": status, "target": target or {},
        "message": message, "evidence": evidence or {}, "standardRef": reference,
        "fixable": fixable, "fixHint": hint,
    }


def variant_check(status, message, **evidence):
    return finding("R-EVAR-DIFF", "EVAR-DIFF", "变体 BOM 差集", status, message,
                   evidence=evidence, hint="重新选择目标变体并导出基础及目标 BOM。" if status != "pass" else "")


def indexed_components(netlist):
    components = {}
    for component in netlist["components"].values():
        ref = component["props"].get("Designator")
        if not ref:
            continue
        if not isinstance(ref, str) or ref in components:
            raise EvidenceError(f"网表位号无效或重复：{ref}")
        for pin in component["pinInfoMap"].values():
            if not all(isinstance(pin[field], str) for field in ("name", "number", "net")):
                raise EvidenceError(f"{ref} 的引脚名称、编号或网络无效")
        components[ref] = component
    return dict(sorted(components.items()))


def pins(component):
    return sorted(component["pinInfoMap"].values(), key=lambda pin: (pin["number"], pin["name"], pin["net"]))


def between(components, prefix):
    by_nets = {}
    pattern = re.compile(fr"(?:{prefix}\d+[A-Z0-9]*|{prefix}_[A-Z0-9_]+)")
    excluded = NON_PASSIVE.get(prefix)
    for ref, component in components.items():
        terminals = component["pinInfoMap"].values()
        if len(terminals) == 2 and pattern.fullmatch(ref) and not (excluded and excluded.fullmatch(ref)):
            nets = frozenset(pin["net"] for pin in terminals)
            by_nets.setdefault(nets, []).append(ref)
    return by_nets


def bom_evidence(ref, props, basis, effective):
    part = effective.get(ref, basis.get(ref, {}))
    return {
        "basisPresent": ref in basis, "effectivePresent": ref in effective,
        "value": part.get("Value", ""), "footprint": part.get("Footprint", ""),
        "supplierPart": part.get("Supplier Part", ""), "datasheet": props.get("Datasheet", ""),
    }


def bom_fields(props):
    return {
        "Footprint": str(props.get("FootprintName") or "").strip(),
        "Value": str(props.get("Value") or "").strip(),
        "Manufacturer Part": str(props.get("Manufacturer Part") or "").strip(),
        "Supplier Part": str(props.get("Supplier Part") or "").strip(),
    }


def resistor_ohms(value):
    return parse_ohms(value)


def resistor_source_evidence(props, source):
    return {"valueSource": source, "lcscPartName": str(props.get("LCSC Part Name") or "")} if source else {}


def _zero_links(components, effective, resistors):
    links = defaultdict(list)
    for nets, refs in resistors.items():
        if len(nets) != 2 or "" in nets:
            continue
        a, b = sorted(nets)
        for ref in refs:
            if ref in effective:
                value, source = resolve_resistor_ohms(effective[ref], components[ref]["props"])
                if value == 0:
                    links[a].append((b, ref, source))
                    links[b].append((a, ref, source))
    return links


def _cc_conflict(start, other, ground, supply, links, components):
    from .rules_ext import _power_label

    pending = deque([start])
    via = {start: None}
    while pending:
        net = pending.popleft()
        if net == other or net == ground or GROUND_PIN.fullmatch(net.upper()) or net in supply or _power_label(net):
            path, evidence = [], {"conflictingNet": net}
            while via[net]:
                net, ref, source = via[net]
                path.append(ref)
                evidence.update(resistor_source_evidence(components[ref]["props"], source))
            if path:
                evidence.update(bridgeResistor=path[-1], bridgePath=list(reversed(path)))
            return evidence
        for neighbor, ref, source in links.get(net, ()):
            if neighbor not in via:
                via[neighbor] = (net, ref, source)
                pending.append(neighbor)
    return {}


def _usb_connectors(components, connector):
    return [connector] if connector else [
        ref for ref, component in components.items()
        if re.fullmatch(r"USB[ -]?C|(?:USB[ -]?)?TYPE[ -]?C",
                        str(component["props"].get("Connector Type", "")), re.IGNORECASE)
        or (ref.startswith(("J", "CN", "CON", "USB", "P")) and
            {"CC1", "CC2"} <= {pin["name"].upper() for pin in pins(component)})
    ]


def usb_checks(components, basis, effective, omissions, connector, ground):
    rule = "R-USBC-CC"
    resistors = between(components, "R")
    connectors = _usb_connectors(components, connector)
    links = _zero_links(components, effective, resistors)
    supply = {pin["net"] for ref in components if ref in effective for pin in pins(components[ref])
              if pin["net"] and re.fullmatch(r"VBUS(?:[_-]?\d+)?|VCC|VDD|VDDIO", pin["name"].upper())}
    for ref in connectors:
        component = components.get(ref)
        if component is None or ref not in effective:
            yield finding(rule, f"USBC-{ref}", "USB-C 受电接口", "unknown",
                          f"网表或目标 BOM 缺少受电接口 {ref}。", target={"designator": ref},
                          hint="确认接口位号和目标变体的装配 BOM。")
            continue
        terminals = pins(component)
        cc = [[pin for pin in terminals if pin["name"].upper() == role] for role in ("CC1", "CC2")]
        if not all(len(matches) == 1 for matches in cc) or cc[0][0]["number"] == cc[1][0]["number"]:
            yield finding(rule, f"USBC-{ref}", "USB-C CC 引脚识别", "unknown",
                          f"无法在 {ref} 上唯一识别 CC1 和 CC2。", target={"designator": ref},
                          hint="核对连接器符号的 CC 引脚名称和编号。")
            continue
        grounded = any(pin["name"].upper() == "GND" and pin["net"] == ground for pin in terminals)
        for index, matches in enumerate(cc):
            pin = matches[0]
            net, number, role = pin["net"], pin["number"], pin["name"].upper()
            conflict = _cc_conflict(net, cc[1 - index][0]["net"], ground, supply, links, components)
            identifier = f"USBC-CC-{number}" if ref == "J1" else f"USBC-CC-{ref}-{number}"
            target = {"designator": ref, "pin": f"{ref}.{number}", "net": net}
            title = f"{ref} {role} 独立下拉"
            all_resistors = resistors.get(frozenset((net, ground)), [])
            fitted = [candidate for candidate in all_resistors if candidate in effective]
            candidates = fitted or all_resistors
            evidence = {"resistors": all_resistors, "installedResistors": fitted, **conflict}
            fixable = False
            hint = "核对 CC 接线，并为每个 CC 引脚提供独立的 5.1 kΩ 对地下拉。"
            if not net:
                status, message = "fail", f"{role} 没有连接网络。"
            elif conflict:
                status, message = "fail", (f"{role} 与电源、地或另一 CC 导通，"
                                            f"冲突网络为 {conflict['conflictingNet']}。")
            elif not grounded:
                status, message = "unknown", f"接口的 GND 引脚无法与 {ground} 对应。"
            elif len(candidates) != 1:
                status, message = "fail", f"{role} 对地找到 {len(candidates)} 个分立电阻，需要一个独立下拉。"
            else:
                resistor = candidates[0]
                target["designator"] = resistor
                props = components[resistor]["props"]
                evidence.update(bom_evidence(resistor, props, basis, effective))
                net_fields = bom_fields(props)
                part = effective.get(resistor, basis.get(resistor, {}))
                part_value, source = resolve_resistor_ohms(part, props)
                net_value = part_value if source else resistor_ohms(net_fields["Value"])
                evidence.update(resistor_source_evidence(props, source))
                supplier = evidence["supplierPart"]
                if resistor not in basis:
                    status, message = "unknown", f"基础 BOM 缺少下拉电阻 {resistor}。"
                elif resistor not in effective:
                    status, message = "fail", f"{resistor} 未出现在目标 BOM，{role} 下拉无法装配。"
                    fixable = (resistor in omissions and part_value == net_value == RD_OHMS
                               and bool(supplier) and supplier == net_fields["Supplier Part"]
                               and part.get("Manufacturer Part") == net_fields["Manufacturer Part"]
                               and evidence["footprint"] == net_fields["Footprint"])
                    if fixable:
                        hint = f"清除当前变体中 {resistor} 的不装配覆盖。"
                elif part_value is None or net_value is None or not supplier:
                    status, message = "unknown", f"{resistor} 的阻值或料号缺少可核验的记录。"
                elif (part_value != net_value or supplier != net_fields["Supplier Part"]
                      or part.get("Manufacturer Part") != net_fields["Manufacturer Part"]):
                    status, message = "fail", f"{resistor} 的阻值或料号与网表不一致。"
                elif part_value != RD_OHMS:
                    status, message = "fail", f"{resistor} 的下拉标称值应为 5.1 kΩ。"
                else:
                    status, message, hint = "pass", f"已装配独立的 5.1 kΩ 下拉电阻 {resistor}。", ""
            yield finding(rule, identifier, title, status, message, target=target,
                          evidence=evidence, hint=hint, fixable=fixable)


def nominal_voltage(net):
    voltages = set()
    tokens = re.split(r"[_/]+|(?<=[A-Z0-9])-(?=[A-Z0-9])", net.upper())
    for token in tokens:
        label = token.lstrip("+")
        match = re.fullmatch(r"(\d+)V(\d+)", label)
        if match:
            voltages.add(Decimal(f"{match[1]}.{match[2]}"))
        match = re.fullmatch(r"(\d+(?:\.\d+)?)\s*V", label)
        if match:
            voltages.add(Decimal(match[1]))
    return voltages.pop() if len(voltages) == 1 else None


def voltage_result(props, nominal):
    fields = {key: props[key] for key in VOLTAGE_FIELDS if props.get(key) not in (None, "")}
    ratings = []
    for value in fields.values():
        match = re.fullmatch(r"\s*(\d+(?:\.\d+)?)\s*(?:V(?:DC)?)?\s*", str(value), re.IGNORECASE)
        if match:
            ratings.append(Decimal(match[1]))
    if not fields:
        return None
    minimum = None
    if nominal is not None:
        with localcontext() as context:
            context.prec = max(context.prec, len(nominal.as_tuple().digits) + 2)
            minimum = nominal * Decimal("1.5")
    evidence = {"ratings": fields}
    if minimum is not None:
        evidence.update(nominalVoltage=float(nominal), minimumVoltage=float(minimum))
    if ratings:
        evidence["ratedVoltage"] = float(min(ratings))
    if minimum is not None and ratings and min(ratings) < minimum:
        return "fail", f"额定电压 {min(ratings):g} V 低于筛查阈值 {minimum:g} V。", evidence
    if minimum is None or len(ratings) != len(fields):
        return "unknown", "无法从网名和器件属性完整核验耐压裕量。", evidence
    return "pass", f"额定电压满足 {minimum:g} V 的筛查阈值。", evidence


def _usb_5v_rails(components, effective, connector, ground):
    """Recognize VBUS only where every attached USB-C port proves a passive 5V sink."""
    from .rules_ext import _power_label

    connections = defaultdict(list)
    for ref, component in components.items():
        for pin in pins(component):
            connections[pin["net"]].append((ref, pin))
    resistors = between(components, "R")
    eligible, ambiguous = set(), set()
    usb_refs = sorted({
        *_usb_connectors(components, None),
        *([connector] if connector else ()),
        *(ref for ref, component in components.items()
          if not re.match(r"^(?:R|C|L|F|FB)(?:\d|_|$)", ref, re.I)
          and {"CC1", "CC2"} <= {pin["name"].upper() for pin in pins(component)}),
    })
    for ref in usb_refs:
        if ref not in components or ref not in effective:
            continue
        terminals = pins(components[ref])
        vbus = {pin["net"] for pin in terminals if USB_VBUS.fullmatch(pin["name"])
                and VBUS_NET.search(pin["net"])}
        if not vbus:
            continue
        cc = [pin for pin in terminals if pin["name"].upper() in {"CC1", "CC2"}]
        if (len(cc) != 2 or cc[0]["name"].upper() == cc[1]["name"].upper()
                or cc[0]["number"] == cc[1]["number"] or cc[0]["net"] == cc[1]["net"]
                or not any(pin["name"].upper() == "GND" and pin["net"] == ground for pin in terminals)):
            ambiguous.update(vbus)
            continue
        for pin in cc:
            net = pin["net"]
            peers = connections[net]
            if (len(peers) != 2 or not net or net == ground
                    or GROUND_PIN.fullmatch(net.upper()) or _power_label(net)):
                break
            rd = next((other for other, _ in peers if other != ref), None)
            if rd not in resistors.get(frozenset((net, ground)), ()) or rd not in effective:
                break
            props = components[rd]["props"]
            part, schematic = effective[rd], bom_fields(props)
            value, _ = resolve_resistor_ohms(part, props)
            schematic_value, _ = resolve_resistor_ohms(schematic, props)
            if (value != RD_OHMS or schematic_value != RD_OHMS or is_fuse_or_bead(rd, props)
                    or any(part.get(field) != schematic[field] for field in ("Manufacturer Part", "Supplier Part"))):
                break
        else:
            eligible.update(vbus)
            continue
        ambiguous.update(vbus)

    for net in eligible - ambiguous:
        for ref in {ref for ref, _ in connections[net]}:
            part = components[ref]
            if not ref.upper().startswith("U") and len(part["pinInfoMap"]) < 3:
                continue
            identities = (part["props"], effective.get(ref, {}))
            fields = ("Manufacturer Part", "LCSC Part Name", "DeviceName", "Value")
            if any(HIGH_VOLTAGE_USB.search(str(props.get(field) or ""))
                   for props in identities for field in fields):
                break
        else:
            yield net


def power_checks(components, basis, effective, omissions, ground, *, rail_voltages=None, connector=None):
    from .order_trace import parse_rail_voltage

    rule = "R-PWR-DECOUP"
    capacitors = between(components, "C")
    declared_rails = {net: parse_rail_voltage(value) for net, value in (rail_voltages or {}).items()}
    usb_rails = None
    for ref, component in components.items():
        if not ref.startswith("U") or ref in omissions:
            continue
        terminals = pins(component)
        grounds = [pin for pin in terminals if any(GROUND_PIN.fullmatch(name) for name in pin["name"].upper().split("/"))]
        names = {pin["name"].upper() for pin in terminals}
        supplies = [pin for pin in terminals if any(POWER_PIN.fullmatch(name)
                    for name in pin["name"].upper().split("/"))
                    or (pin["name"].upper() == "VOUT" and "VIN" in names)]
        if not grounds or not supplies:
            continue
        grounded = any(pin["net"] == ground for pin in grounds)
        rails = {}
        for pin in supplies:
            rails.setdefault(pin["net"], pin)
        for pin in rails.values():
            net, number = pin["net"], pin["number"]
            identifier = f"PWR-DECOUP-{ref}-{number}"
            target = {"designator": ref, "pin": f"{ref}.{number}", "net": net}
            props = component["props"]
            evidence = {"datasheet": props.get("Datasheet", "")}
            hint = f"按器件手册在电源轨与 {ground} 之间放置并装配去耦电容。"
            nominal = nominal_voltage(net) or nominal_voltage(pin["name"])
            voltage_source = ""
            declared = declared_rails.get(net)
            inferred = None
            if VBUS_NET.search(net):
                if usb_rails is None:
                    usb_rails = set(_usb_5v_rails(components, effective, connector, ground))
                if net in usb_rails:
                    inferred = Decimal("5")
            baseline = nominal if nominal is not None else inferred
            # A verified 5V USB-C bus can carry higher nominal labels (e.g. VBUS-12V), never < 5V.
            inferred_conflict = nominal is not None and inferred is not None and nominal < inferred
            declared_conflict = (declared is not None and baseline is not None
                                 and ((nominal is not None and declared != nominal)
                                      or (nominal is None and inferred is not None and declared < inferred)))
            conflict = inferred_conflict or declared_conflict
            if conflict:
                nominal = nominal if nominal is not None else inferred
                voltage_source = "order-intent-conflict" if declared_conflict else "vbus-topology-conflict"
            elif declared is not None:
                nominal, voltage_source = declared, "order-intent"
            elif nominal is None and inferred is not None:
                nominal, voltage_source = inferred, "usb-c-5v-only-topology"
            voltage_evidence = {"voltageSource": voltage_source} if voltage_source else {}
            if voltage_source:
                voltage_evidence["nominalVoltage"] = float(nominal)
                evidence.update(voltage_evidence)
            if conflict:
                conflict_message = (
                    "声明轨压与网络名称标称电压冲突。"
                    if declared_conflict else "网络名称标称电压与 USB-C 5V 被动下沉拓扑冲突。"
                )
                extra = {"declaredVoltage": float(declared)} if declared is not None else {}
                yield finding(rule, f"{identifier}-VOLTAGE-CONFLICT", f"{ref} 轨压声明", "unknown",
                              conflict_message, severity="warning", target=target,
                              evidence=dict(voltage_evidence, **extra))
            candidates = capacitors.get(frozenset((net, ground)), []) if net and net != ground else []
            fitted = [cap for cap in candidates if cap in effective]
            evidence.update(capacitors=candidates, installedCapacitors=fitted)
            fixable = False
            if not grounded:
                status, message = "unknown", f"{ref} 的地引脚无法与 {ground} 对应。"
            elif not net or net == ground:
                status, message = "fail", f"{ref} 电源引脚 {number} 悬空或接地。"
            elif not fitted:
                status, message = "fail", f"{ref} 的 {net} 供电轨没有装配对地去耦电容。"
                if len(candidates) == 1 and candidates[0] in omissions:
                    cap = candidates[0]
                    cap_props = components[cap]["props"]
                    evidence.update(bom_evidence(cap, cap_props, basis, effective))
                    voltage = voltage_result(cap_props, nominal)
                    fixable = (not conflict and cap in basis and all(basis[cap][key] == value
                               for key, value in bom_fields(cap_props).items())
                               and (voltage is None or voltage[0] == "pass"))
                    if fixable:
                        target["designator"] = cap
                        hint = f"清除当前变体中 {cap} 的不装配覆盖。"
                    message = f"{ref} 的 {net} 供电轨缺少装配去耦，电容 {cap} 在目标 BOM 中缺失。"
            else:
                status, message, hint = "pass", f"{net} 与 {ground} 之间已装配 {', '.join(fitted)}。", ""
            yield finding(rule, identifier, f"{ref} 电源去耦", status, message, target=target,
                          evidence=evidence, hint=hint, fixable=fixable)
            if not grounded or conflict:
                continue
            for cap in fitted:
                cap_props = components[cap]["props"]
                voltage = voltage_result(cap_props, nominal)
                if voltage is not None:
                    status, message, ratings = voltage
                    yield finding(rule, f"{identifier}-VOLTAGE-{cap}", f"{cap} 去耦耐压裕量", status,
                                  f"{net} 上的 {cap} {message}", severity="warning",
                                  target=dict(target, designator=cap),
                                  evidence={**bom_evidence(cap, cap_props, basis, effective),
                                            **voltage_evidence, **ratings},
                                  hint="按器件手册选用适当耐压的电容，并核对直流偏压下的有效电容。"
                                  if status != "pass" else "")


def bom_checks(components, basis, effective, omissions):
    eligible = {ref for ref, component in components.items()
                if all(component["props"].get(key) == "yes" for key in ("Convert to PCB", "Add into BOM"))}
    for ref in sorted(eligible | basis.keys() | effective.keys()):
        props = components.get(ref, {}).get("props", {})
        evidence = bom_evidence(ref, props, basis, effective)
        fields = bom_fields(props)
        discrepancies = {}
        messages = []
        if ref not in components:
            messages.append("BOM 位号在网表中不存在")
        else:
            if ref not in eligible:
                messages.append("网表的 Add into BOM 或 Convert to PCB 装配标志与 BOM 冲突")
            if ref not in basis:
                messages.append("基础 BOM 缺少该位号")
            if ref not in effective and ref not in omissions:
                messages.append("目标 BOM 缺少该位号且没有不装配声明")
            for name, bom in (("basisBom", basis), ("effectiveBom", effective)):
                if ref in bom:
                    drift = {field: {"netlist": value, "bom": bom[ref][field]}
                             for field, value in fields.items() if bom[ref][field] != value}
                    if drift:
                        discrepancies[name] = drift
                        messages.append(f"{'基础' if name == 'basisBom' else '目标'} BOM 的 {'、'.join(drift)} 与网表不一致")
        target = {"designator": ref}
        yield finding("R-BOM-SYNC", f"BOM-SYNC-{ref}", f"{ref} BOM 一致性",
                      "fail" if messages else "pass",
                      "，".join(messages) + "。" if messages else "位号、封装、取值和料号与装配声明一致。",
                      severity="warning", target=target, evidence=dict(evidence, discrepancies=discrepancies),
                      hint="核对位号、封装、取值和采购料号，再重新导出装配 BOM。" if messages else "")
        if ref in eligible:
            entries = [fields["Supplier Part"]]
            entries.extend(bom[ref]["Supplier Part"] for bom in (basis, effective) if ref in bom)
            missing_part = any(not re.fullmatch(r"C\d+", part) for part in entries)
            missing_datasheet = not str(props.get("Datasheet") or "").strip()
            severity, status, hint = "warning", "pass", ""
            if missing_part:
                status = "fail"
                suffix = "、Datasheet" if missing_datasheet else "（已记录 Datasheet）"
                message = f"缺少有效的立创料号{suffix}。"
                hint = "补充并核对元件库属性，重新导出 BOM。"
            elif missing_datasheet:
                severity = "info"
                message = "已记录立创料号，但缺少 Datasheet 链接（仅作追溯提示，不阻断投板）。"
            else:
                message = "已记录立创料号和 Datasheet。"
            yield finding("R-BOM-SYNC", f"BOM-TRACE-{ref}", f"{ref} 物料追溯",
                          status, message, severity=severity, target=target, evidence=evidence, hint=hint)


def audit(evidence, connector=None, ground="GND", *, rail_voltages=None, external_pullups=None):
    if not isinstance(evidence, dict):
        evidence = {}
    report = {"schema": REPORT_SCHEMA}
    for key in ("project", "schematic", "edaVersion", "bomSource"):
        report[key] = evidence.get(key) if isinstance(evidence.get(key), str) else ""
    variant = evidence.get("variant")
    report["variant"] = variant.get("text", "") if isinstance(variant, dict) else ""
    if not isinstance(report["variant"], str):
        report["variant"] = ""
    omissions = set()
    variant_valid = False
    try:
        if evidence.get("schema") != SCHEMA or evidence["netlist"]["version"] != "2.0.0":
            raise EvidenceError("证据或嘉立创原理图网表格式不受支持。")
        if not all(report[key] for key in ("project", "schematic", "variant")):
            raise EvidenceError("证据缺少工程、原理图或变体名称。")
        components = indexed_components(evidence["netlist"])
        basis, effective = bom_items(evidence.get("basisBom")), bom_items(evidence.get("effectiveBom"))
        raw_omissions = evidence["omittedRefs"]
        if not isinstance(raw_omissions, list) or any(not isinstance(ref, str) or not ref for ref in raw_omissions):
            raise EvidenceError("omittedRefs 必须是非空位号字符串组成的列表。")
        declared = set(raw_omissions)
        removed, added = basis.keys() - effective.keys(), effective.keys() - basis.keys()
        variant_valid = (removed == declared and not added and len(raw_omissions) == len(declared)
                         and not (variant.get("value") == "basis" and declared))
        omissions = declared & removed
        checks = [variant_check("pass" if variant_valid else "unknown",
                                "基础和目标 BOM 的位号差集与不装配声明一致。" if variant_valid
                                else "目标 BOM 的位号变化与不装配声明不一致，或声明包含重复位号。",
                                omittedRefs=sorted(declared), missingFromEffective=sorted(removed),
                                addedToEffective=sorted(added))]
    except (EvidenceError, ValueError, KeyError, TypeError, AttributeError) as error:
        checks = [variant_check("unknown", str(error))]
    else:
        checks.extend(usb_checks(components, basis, effective, omissions, connector, ground))
        checks.extend(power_checks(components, basis, effective, omissions, ground,
                                   rail_voltages=rail_voltages, connector=connector))
        checks.extend(bom_checks(components, basis, effective, omissions))
        from .rules_ext import extended_checks
        checks.extend(extended_checks(components, basis, effective, omissions, ground,
                                      external_pullups=external_pullups))
        if not variant_valid or (isinstance(variant, dict) and variant.get("value") == "basis"):
            for item in checks:
                if item["fixable"]:
                    item.update(fixable=False, fixHint="核对变体声明后重新取证。")
    passed = sum(item["status"] == "pass" for item in checks)
    failed = sum(item["status"] == "fail" for item in checks)
    unknown = len(checks) - passed - failed
    critical = sum(item["status"] == "fail" and item["severity"] == "critical" for item in checks)
    warnings = sum(item["status"] == "fail" and item["severity"] == "warning" for item in checks)
    report.update(
        status="unknown" if unknown else "fail" if failed else "pass",
        healthScore=max(0, 100 - 25 * critical - 10 * warnings - 15 * unknown),
        summary={"totalChecks": len(checks), "passed": passed, "failed": failed, "unknown": unknown,
                 "criticalFailures": critical, "warnings": warnings,
                 "fixableCount": sum(item["fixable"] for item in checks)},
        checks=checks,
    )
    report["repairPlan"] = build_plan(report, evidence, connector=connector, ground=ground)
    return report
