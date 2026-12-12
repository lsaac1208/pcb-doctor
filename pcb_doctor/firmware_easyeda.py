"""Compare declared firmware peripherals with EasyEDA Pro assembly evidence."""

from collections import defaultdict
from decimal import Decimal, DecimalException
from fractions import Fraction
import re

from . import EvidenceError, SCHEMA, bom_items, resolve_resistor_ohms
from .pcb_sync import inspect_project_pcb
from .rules import GROUND_PIN, POWER_PIN, between, bom_fields, indexed_components, pins, resistor_source_evidence


MANIFEST_SCHEMA = "pcb-doctor/firmware-manifest/v1"
REPORT_SCHEMA = "pcb-doctor/report/v2"
RULE_ID = "R-FW-HW-SYNC"

_SIGNALS = {"i2c": ("sda", "scl"), "spi": ("sck", "miso", "mosi")}
_VOLTAGE_PREFIX = re.compile(r"\+?\d+(?:V\d+|(?:\.\d+)?V)(?:$|[_/.-])")
_REGULATOR = re.compile(r"\b(?:LDO|voltage regulator|buck regulator|boost regulator)\b|稳压器|稳压芯片", re.I)
_REGULATOR_OUTPUTS = {"OUT", "OUTPUT", "VOUT", "VO", "V_OUT"}


def _mapping(value, label):
    if not isinstance(value, dict):
        raise EvidenceError(f"{label} 必须是对象。")
    return value


def _name(value, label):
    if not isinstance(value, str) or not value.strip() or value != value.strip():
        raise EvidenceError(f"{label} 必须是非空字符串，且首尾不能有空白。")
    return value


def _list(value, label):
    if not isinstance(value, list):
        raise EvidenceError(f"{label} 必须是列表。")
    return value


def _selector(value, label):
    if type(value) is int and value >= 0:
        return str(value)
    return _name(value, label)


def _address(value):
    if isinstance(value, str) and re.fullmatch(r"(?:0[xX][0-9a-fA-F]+|[0-9]+)", value):
        value = int(value, 16 if value.lower().startswith("0x") else 10)
    if type(value) is not int or not 0 <= value <= 127:
        raise EvidenceError("I²C 地址必须是 0–127 的整数或对应的十六进制字符串。")
    return value


def _limits(bus):
    value = _list(bus.get("pullupOhms", [1000, 22000]), "pullupOhms")
    if len(value) != 2 or any(type(limit) not in (int, float) for limit in value):
        raise EvidenceError("pullupOhms 必须包含最小和最大阻值。")
    low, high = [Decimal(str(limit)) for limit in value]
    if not low.is_finite() or not high.is_finite() or not 0 < low <= high:
        raise EvidenceError("pullupOhms 必须是有序的正有限阻值。")
    return Fraction(low), Fraction(high)


def _manifest(manifest):
    manifest = _mapping(manifest, "固件清单")
    if manifest.get("schema") != MANIFEST_SCHEMA:
        raise EvidenceError("固件清单 schema 不受支持。")
    for field in ("board", "firmwareSource"):
        if field in manifest:
            _name(manifest[field], field)
    mcu = _name(_mapping(manifest.get("mcu"), "mcu").get("designator"), "MCU 位号")
    if "part" in manifest["mcu"]:
        _name(manifest["mcu"]["part"], "mcu.part")
    buses = _mapping(manifest.get("buses"), "buses")
    if not buses:
        raise EvidenceError("未声明任何总线，无法验证软硬件连接。")
    for bus_name, bus in buses.items():
        _name(bus_name, "总线名称")
        bus = _mapping(bus, bus_name)
        protocol = bus.get("type")
        if protocol not in ("i2c", "spi"):
            raise EvidenceError(f"{bus_name} 的总线类型不受支持。")
        selectors = _mapping(bus.get("mcuPins"), f"{bus_name}.mcuPins")
        for signal in _SIGNALS[protocol]:
            _selector(selectors.get(signal), f"{bus_name}.mcuPins.{signal}")
        if protocol == "i2c":
            _limits(bus)

    devices = _list(manifest.get("devices"), "devices")
    if not devices:
        raise EvidenceError("未声明任何外设，无法验证软硬件连接。")
    seen = {mcu}
    for device in devices:
        device = _mapping(device, "外设")
        ref = _name(device.get("designator"), "外设位号")
        if "part" in device:
            _name(device["part"], f"{ref}.part")
        if ref in seen:
            raise EvidenceError(f"固件清单位号重复：{ref}。")
        seen.add(ref)
        bus_name = _name(device.get("bus"), f"{ref}.bus")
        protocol = device.get("protocol")
        if bus_name not in buses or protocol not in ("i2c", "spi"):
            raise EvidenceError(f"{ref} 的总线或协议无法识别。")
        selectors = _mapping(device.get("pins"), f"{ref}.pins")
        for signal in _SIGNALS[protocol]:
            _selector(selectors.get(signal), f"{ref}.pins.{signal}")
        for field, data in (("cs", selectors), ("mcuCsPin", device)):
            if field in data:
                _selector(data[field], f"{ref}.{field}")
        if "modeStrap" in device:
            mode = _mapping(device["modeStrap"], f"{ref}.modeStrap")
            _selector(mode.get("pin"), f"{ref}.modeStrap.pin")
            if mode.get("expect") not in ("rail", "ground", "mcu-gpio"):
                raise EvidenceError(f"{ref} 的模式绑带期望值无效。")
        if "address" in device:
            _address(device["address"])
        if "addressStrap" in device:
            strap = _mapping(device["addressStrap"], f"{ref}.addressStrap")
            base = _address(strap.get("baseAddress"))
            bits = set()
            selectors = set()
            entries = _list(strap.get("bits"), f"{ref}.addressStrap.bits")
            if not entries:
                raise EvidenceError(f"{ref}.addressStrap.bits 不能为空。")
            for entry in entries:
                entry = _mapping(entry, f"{ref} 地址位")
                selector = _selector(entry.get("pin"), f"{ref} 地址引脚")
                bit = entry.get("bit")
                if type(bit) is not int or not 0 <= bit <= 6 or bit in bits or base & (1 << bit):
                    raise EvidenceError(f"{ref} 的地址位重复、超范围或与基地址重叠。")
                if selector.casefold() in selectors:
                    raise EvidenceError(f"{ref} 的地址引脚重复。")
                bits.add(bit)
                selectors.add(selector.casefold())
    return mcu, buses, devices


def _assembly(evidence):
    evidence = _mapping(evidence, "装配证据")
    netlist = _mapping(evidence.get("netlist"), "netlist")
    if evidence.get("schema") != SCHEMA or netlist.get("version") != "2.0.0":
        raise EvidenceError("装配证据或嘉立创 .enet 网表版本不受支持。")
    rows = _mapping(netlist.get("components"), "netlist.components")
    for row in rows.values():
        props = _mapping(_mapping(row, "网表器件").get("props"), "器件属性")
        if props.get("Designator") or props.get("Convert to PCB") == "yes":
            _name(props.get("Designator"), "网表位号")
        _mapping(row.get("pinInfoMap"), "pinInfoMap")
    components = indexed_components(netlist)
    basis = bom_items(evidence.get("basisBom"))
    effective = bom_items(evidence.get("effectiveBom"))
    declared = _list(evidence.get("omittedRefs"), "omittedRefs")
    omissions = {_name(ref, "DNP 位号") for ref in declared}
    if (len(omissions) != len(declared) or basis.keys() - effective.keys() != omissions
            or effective.keys() - basis.keys() or basis.keys() - components.keys()):
        raise EvidenceError("基础 BOM、目标 BOM、DNP 声明或网表位号不一致。")
    return components, basis, effective, omissions


def _pin_nets(component, number):
    return {pin["net"] for pin in pins(component) if pin["number"] == number and pin["net"]}


def _pin(component, selector):
    if component is None or selector is None:
        return None
    selector = str(selector).casefold()
    rows = pins(component)
    # A full name or number takes precedence over matching one of a pin's aliases.
    exact = {pin["number"] for pin in rows
             if selector in (pin["number"].casefold(), pin["name"].casefold())}
    requested_aliases = {name.strip() for name in selector.split("/") if name.strip()}
    matches = exact or {pin["number"] for pin in rows
                        if requested_aliases.intersection(
                            name.strip() for name in pin["name"].casefold().split("/"))}
    if len(matches) != 1 or not next(iter(matches)).strip():
        return None
    number = matches.pop()
    nets = _pin_nets(component, number)
    return {"number": number, "net": next(iter(nets), "")} if len(nets) <= 1 else None


def _pad(pcb, ref, pin):
    if pcb is None or pin is None:
        return "pass"
    placement = pcb["components"].get(ref)
    nets = placement["pads"].get(pin["number"]) if placement else None
    pin["pcbNets"] = nets
    if ref in pcb["duplicateDesignators"] or nets is None:
        return "unknown"
    net = pin["net"]
    if nets == ([net] if net else []):
        return "pass"
    if len(nets) == 1 and net and (net.startswith("$") or nets[0].startswith("$")):
        return "unknown"
    return "fail"


def _level(net, ground, power_nets):
    label = net.upper()
    if net == ground or GROUND_PIN.fullmatch(label):
        return 0
    prefix = re.split(r"[_/-]", label.lstrip("+"), maxsplit=1)[0]
    if (POWER_PIN.fullmatch(label) or POWER_PIN.fullmatch(prefix)
            or _VOLTAGE_PREFIX.match(label) or net in power_nets):
        return 1
    return None


def _power_nets(components, effective, pcb):
    rails = set()
    for ref in effective:
        component = components[ref]
        props = component["props"]
        regulator = any(_REGULATOR.search(str(props.get(key, "")))
                        for key in ("Category", "Type", "Description", "LCSC Part Name"))
        for pin in pins(component):
            name = pin["name"].upper()
            if POWER_PIN.fullmatch(name) or (regulator and _REGULATOR_OUTPUTS.intersection(name.split("/"))):
                supply = _pin(component, pin["number"])
                if supply and supply["net"] and _pad(pcb, ref, supply) == "pass":
                    rails.add(supply["net"])
    return rails


def _finding(identifier, title, status, message, *, ref=None, data=None, severity="critical"):
    return {
        "id": f"FW-EEDA-{identifier}", "ruleId": RULE_ID, "category": "firmware-hardware",
        "title": title, "status": status, "severity": "info" if status == "pass" else severity,
        "target": {"designator": ref} if ref else {}, "message": message, "evidence": data or {},
        "standardRef": "嘉立创 EDA Pro .enet 2.0.0 / .epcb2", "fixable": False, "fixHint": "",
    }


def _fit(ref, topology, declared=None, *, external=False):
    data = {"manifestPart": declared}
    if ref in topology.omissions:
        status, message = "fail", f"固件依赖 {ref}，目标装配中该器件为 DNP。"
    elif ref not in topology.components:
        status, message = "unknown", f"网表中没有可识别的器件 {ref}。"
    elif ref not in topology.effective:
        status, message = "fail", f"{ref} 不在目标装配 BOM 中。"
    elif topology.pcb is not None and (ref not in topology.pcb["components"]
                                       or ref in topology.pcb["duplicateDesignators"]):
        status, message = "unknown", f"PCB 上无法唯一定位目标装配器件 {ref}。"
    else:
        props = topology.components[ref]["props"]
        design = bom_fields(props)
        basis = topology.basis[ref]
        actual = topology.effective[ref]
        data.update(netlist=design, basisBom=basis, effectiveBom=actual)
        conflicts = [key for key in actual if actual[key] != basis[key]
                     or (design[key] and design[key] != actual[key])]
        # A manifest may describe the module plugged into a header. Its driver
        # cannot be compared with the manufacturer part number of the socket.
        module_on_header = bool(external and re.match(r"^(?:HDR|CONN?|HEADER|SOCKET)(?:[-_ ]|$)",
                                                      actual["Footprint"], re.I))
        parts = [row.get("Manufacturer Part") for row in (design, basis, actual)]
        if declared and not module_on_header and any(part and part != declared for part in parts):
            conflicts.append("part")
        if topology.pcb is not None:
            pcb = topology.pcb["components"][ref]
            for name, key in (("Device", "deviceUuid"), ("Footprint", "footprintUuid")):
                if props.get(name) and pcb.get(key) and props[name] != pcb[key]:
                    conflicts.append(key)
        if any(props.get(field, "yes") != "yes" for field in ("Add into BOM", "Convert to PCB")):
            conflicts.append("assemblyFlags")
        if conflicts:
            data["conflicts"] = conflicts
            status, message = "fail", f"{ref} 的器件身份或装配声明不一致，需核对 {'、'.join(conflicts)}。"
        elif module_on_header:
            data["externalModule"] = True
            status, message = "unknown", f"已核对 {ref} 连接器，板上 BOM 无法确认外接模块 {declared} 的实际型号和装配。"
        elif declared and not all(parts):
            status, message = "unknown", f"{ref} 缺少核实固件型号 {declared} 所需的制造商型号。"
        else:
            detail = f"型号与清单 {declared} 相符。" if declared else "清单未指定型号，仅核对已提供的属性。"
            status, message = "pass", f"{ref} 已列入目标装配 BOM，{detail}"
    return _finding(f"FIT-{ref}", "装配存在性与器件身份", status, message, ref=ref, data=data)


def _status(*states):
    return "fail" if "fail" in states else "unknown" if "unknown" in states else "pass"


class _Topology:
    def __init__(self, components, basis, effective, omissions, pcb, ground, matrix_models):
        self.components = components
        self.basis = basis
        self.effective = effective
        self.omissions = omissions
        self.pcb = pcb
        self.ground = ground
        self.matrix_models = matrix_models
        self.power_nets = _power_nets(components, effective, pcb)
        self.resistors = between(components, "R")

    def pin(self, ref, selector):
        return _pin(self.components.get(ref), selector)

    def level(self, net):
        return _level(net, self.ground, self.power_nets)

    def continuity(self, mcu, mcu_selector, ref, device_selector, signal):
        host, device = self.pin(mcu, mcu_selector), self.pin(ref, device_selector)
        data = {"mcu": mcu, "mcuPin": mcu_selector, "devicePin": device_selector,
                "mcuConnection": host, "deviceConnection": device}
        pad_status = _status(_pad(self.pcb, mcu, host), _pad(self.pcb, ref, device))
        if not host or not device or not host["net"] or not device["net"]:
            status, message = "unknown", "两端引脚必须可唯一定位且具有网络。"
        elif host["net"] != device["net"]:
            status, message = "fail", "MCU 与外设引脚在原理图中位于不同网络。"
        elif self.level(host["net"]) is not None:
            status, message = "fail", "总线信号直接连接了供电轨或地。"
        else:
            status, message = "pass", f"两端引脚连接在网络 {host['net']}。"
        if pad_status != "pass":
            status = _status(status, pad_status)
            message += " PCB 焊盘网络不一致或无法确认。"
        return _finding(f"BUS-{ref}-{signal}", f"{signal.upper()} 引脚连通性",
                        status, message, ref=ref, data=data)

    def pullup(self, mcu, bus_name, bus, signal):
        host = self.pin(mcu, bus["mcuPins"][signal])
        data = {"mcuConnection": host, "resistors": []}
        low, high = _limits(bus)
        net = host["net"] if host else ""
        if net:
            candidates = []
            for terminals, refs in self.resistors.items():
                if net not in terminals or len(terminals) != 2:
                    continue
                other = next(iter(terminals - {net}))
                candidates.extend((ref, other) for ref in refs if ref in self.effective)
            for ref, other in sorted(candidates):
                part = self.effective[ref]
                component = self.components[ref]
                resistance, source = resolve_resistor_ohms(part, component["props"])
                terminals = [self.pin(ref, pin["number"]) for pin in pins(component)]
                pad_status = _status(*(_pad(self.pcb, ref, pin) if pin else "unknown" for pin in terminals))
                rail_level = self.level(other)
                if rail_level == 0 and resistance != 0:
                    continue
                data["resistors"].append({"designator": ref, "rail": other, "value": part["Value"],
                                          "railLevel": rail_level, "ohms": resistance,
                                          "pcbStatus": pad_status,
                                          **resistor_source_evidence(component["props"], source)})
        entries = data["resistors"]
        pad_status = _status(_pad(self.pcb, mcu, host), *(row["pcbStatus"] for row in entries))
        valid = [row for row in entries if row["railLevel"] == 1 and row["ohms"] is not None]
        severity = "critical"
        if not net:
            status, message = "unknown", "无法定位 MCU 总线引脚或网络。"
        elif self.level(net) is not None or any(
                row["ohms"] == 0 and row["railLevel"] is not None for row in entries):
            status, message = "fail", "总线信号直接短接或通过 0 Ω 短接到供电轨或地。"
        elif pad_status != "pass":
            status, message = pad_status, "用于核验上拉的 PCB 焊盘网络不一致或无法确认。"
        elif len(valid) != len(entries) or len({row["rail"] for row in valid}) > 1:
            status, message = "unknown", "阻值或供电轨无法确认，不能计算并联等效阻值。"
        elif not valid:
            status, message = "fail", "未找到已装配且连接到供电轨的上拉电阻。"
        else:
            equivalent = 1 / sum(1 / Fraction(row["ohms"]) for row in valid)
            if equivalent.denominator == 1:
                data["equivalentOhms"] = equivalent.numerator
            else:
                try:
                    data["equivalentOhms"] = float(equivalent)
                except OverflowError:
                    data["equivalentOhms"] = str(equivalent)
            if low <= equivalent <= high:
                status, message = "pass", "并联等效阻值在要求范围内。"
            else:
                status, message, severity = "fail", "并联等效阻值超出要求范围。", "warning"
        for row in entries:
            if row["ohms"] is not None:
                row["ohms"] = format(row["ohms"], "f")
        return _finding(f"PULLUP-{bus_name}-{signal}", f"{bus_name} {signal.upper()} 上拉",
                        status, message, data=data, severity=severity)

    def mode(self, mcu, device):
        ref = device["designator"]
        mode = device["modeStrap"]
        expect = mode["expect"]
        pin = self.pin(ref, mode["pin"])
        host = self.pin(mcu, device.get("mcuCsPin")) if expect == "mcu-gpio" else None
        data = {"expect": expect, "strapPin": pin, "mcuConnection": host}
        if not pin or not pin["net"]:
            status, message = "unknown", "模式绑带引脚无法定位或浮空。"
        else:
            net = pin["net"]
            level = self.level(net)
            if expect == "mcu-gpio":
                if level is not None:
                    status, message = "fail", "模式绑带直接接到供电轨或地。"
                elif not host or not host["net"]:
                    status, message = "unknown", "缺少可确认的 MCU 片选引脚或网络。"
                elif net != host["net"]:
                    status, message = "fail", "模式绑带与指定 MCU 片选引脚不同网。"
                else:
                    status, message = "pass", "模式绑带接到指定的 MCU 片选引脚。"
            elif level == int(expect == "rail"):
                status, message = "pass", f"模式绑带连接到预期网络 {net}。"
            elif level is not None or any(
                    p["net"] == net for p in pins(self.components.get(mcu, {"pinInfoMap": {}}))):
                status, message = "fail", f"模式绑带网络 {net} 与固件要求不符。"
            else:
                status, message = "unknown", "模式绑带网络的电气类型无法确认。"
        pad_status = _status(_pad(self.pcb, ref, pin), _pad(self.pcb, mcu, host))
        if pad_status != "pass":
            status = _status(status, pad_status)
            message += " PCB 焊盘网络不一致或无法确认。"
        return _finding(f"MODE-{ref}", "协议模式绑带", status, message, ref=ref, data=data)

    def matrix_default(self, ref):
        """Verify a datasheet-declared open strap on a diode-only LED matrix."""
        model = self.matrix_models.get(ref)
        if not isinstance(model, dict) or ref not in self.effective:
            return set(), ""
        source, part = model.get("source"), model.get("loadPart")
        if not isinstance(source, str) or not source.strip() or not isinstance(part, str) or not part:
            return set(), ""
        sides = []
        for field in ("anodePins", "cathodePins"):
            numbers = model.get(field)
            if not isinstance(numbers, list) or not numbers or any(not isinstance(n, str) for n in numbers):
                return set(), ""
            resolved = [self.pin(ref, number) for number in numbers]
            if any(not pin or not pin["net"] or self.level(pin["net"]) is not None for pin in resolved):
                return set(), ""
            side = {pin["net"]: pin for pin in resolved}
            if len(side) != len(numbers):
                return set(), ""
            sides.append(side)
        anodes, cathodes = sides
        if anodes.keys() & cathodes.keys():
            return set(), ""
        expected = {net: {(ref, pin["number"])} for net, pin in {**anodes, **cathodes}.items()}
        for other, component in self.components.items():
            if other == ref:
                continue
            terminals = pins(component)
            if not any(pin["net"] in expected for pin in terminals):
                continue
            if other in self.omissions:
                continue
            if (len(terminals) != 2 or self.effective.get(other, {}).get("Manufacturer Part") != part
                    or {pin["name"].upper() for pin in terminals} != {"A", "K"}):
                return set(), ""
            for pin in terminals:
                side = anodes if pin["name"].upper() == "A" else cathodes
                if pin["net"] not in side:
                    return set(), ""
                expected[pin["net"]].add((other, pin["number"]))
        if any(len(nodes) < 2 for nodes in expected.values()):
            return set(), ""
        driver_pins = {(pin["net"], pin["number"]) for pin in pins(self.components[ref])
                       if pin["net"] in expected}
        if driver_pins != {(net, pin["number"]) for net, pin in {**anodes, **cathodes}.items()}:
            return set(), ""
        if self.pcb is not None:
            actual = {net: set() for net in expected}
            for other, component in self.pcb["components"].items():
                if other in self.omissions:
                    continue
                for number, pad_nets in component["pads"].items():
                    for net in actual.keys() & set(pad_nets):
                        if len(pad_nets) != 1 or other in self.pcb["duplicateDesignators"]:
                            return set(), ""
                        actual[net].add((other, number))
            if actual != expected:
                return set(), ""
        strap_pins = model.get("defaultLowPins")
        if not isinstance(strap_pins, list) or any(not isinstance(n, str) for n in strap_pins):
            return set(), ""
        return set(strap_pins) & {pin["number"] for pin in anodes.values()}, source

    def address(self, device):
        ref = device["designator"]
        strap = device.get("addressStrap")
        firmware = _address(device["address"]) if "address" in device else None
        hardware = _address(strap["baseAddress"]) if strap is not None else None
        data = {"firmwareAddress": f"0x{firmware:02x}" if firmware is not None else None,
                "hardwareAddress": None, "strapPins": []}
        state = "pass" if strap is not None else "unknown"
        seen = set()
        default_low, source = self.matrix_default(ref)
        for entry in strap["bits"] if strap is not None else []:
            bit = entry["bit"]
            pin = self.pin(ref, entry["pin"])
            level = self.level(pin["net"]) if pin and pin["net"] else None
            info = {"pin": entry["pin"], "bit": bit, "connection": pin, "level": level}
            if level is None and pin and pin["number"] in default_low:
                level = 0
                info.update(level=0, source=source)
            pad_status = _pad(self.pcb, ref, pin)
            if level is None or pin["number"] in seen:
                state = _status(state, "unknown")
            else:
                hardware |= level << bit
                seen.add(pin["number"])
            state = _status(state, pad_status)
            data["strapPins"].append(info)
        if state == "pass":
            data["hardwareAddress"] = f"0x{hardware:02x}"
        else:
            hardware = None
        if state == "fail":
            status, message = "fail", "地址绑带的 PCB 焊盘网络与原理图不一致。"
        elif hardware is None or firmware is None:
            status, message = "unknown", "固件地址或硬件地址绑带无法确认。"
        elif hardware != firmware:
            status, message = "fail", "固件 I²C 地址与硬件地址不一致。"
        else:
            status, message = "pass", "固件 I²C 地址与硬件地址一致。"
        return hardware, _finding(f"ADDR-{ref}", "I²C 硬件地址", status, message, ref=ref, data=data)


def _check_topology(topology, mcu, buses, devices, mcu_part=None):
    yield _fit(mcu, topology, mcu_part)
    for device in devices:
        part = device.get("part")
        external = bool(part and re.search(r"\(external\)$", part, re.I))
        yield _fit(device["designator"], topology, part, external=external)

    # Use the physical SDA/SCL pair so aliases for the same bus cannot hide a collision.
    addresses = defaultdict(list)
    chip_selects = defaultdict(list)
    bus_nets = {}
    for name, bus in buses.items():
        signals = _SIGNALS[bus["type"]]
        connections = [topology.pin(mcu, bus["mcuPins"][signal]) for signal in signals]
        nets = tuple(pin["net"] if pin else "" for pin in connections)
        if all(nets) and len(set(nets)) == len(nets):
            bus_nets[name] = nets
        else:
            yield _finding(f"BUS-{name}-MCU", "MCU 总线网络",
                           "fail" if all(nets) else "unknown",
                           "MCU 总线信号需要独立且可定位的网络。",
                           ref=mcu, data=dict(zip(signals, connections)))
        if bus["type"] == "i2c":
            for signal in signals:
                yield topology.pullup(mcu, name, bus, signal)

    for device in devices:
        ref, name, protocol = (device[key] for key in ("designator", "bus", "protocol"))
        bus = buses[name]
        if protocol != bus["type"]:
            yield _finding(f"BUS-{ref}-protocol", "外设总线协议", "fail",
                           f"外设声明使用 {protocol}，而总线 {name} 声明为 {bus['type']}。", ref=ref)
        continuity = []
        for signal in _SIGNALS[protocol]:
            check = topology.continuity(mcu, bus["mcuPins"].get(signal), ref, device["pins"][signal], signal)
            continuity.append(check["status"])
            yield check
        if protocol == "spi" and ("cs" in device["pins"] or "mcuCsPin" in device):
            mode_pin = device.get("modeStrap", {}).get("pin")
            if "mcuCsPin" in device or device.get("modeStrap", {}).get("expect") not in ("ground", "rail"):
                cs = topology.continuity(mcu, device.get("mcuCsPin"), ref,
                                         device["pins"].get("cs", mode_pin), "cs")
                if (cs["status"] == "pass"
                        and cs["evidence"]["mcuConnection"]["net"] in bus_nets.get(name, ())):
                    cs.update(status="fail", severity="critical", message="SPI 片选与总线信号共用网络。")
                elif (cs["status"] == "pass"
                      and any(cs["evidence"]["mcuConnection"]["net"] in other_nets
                              for other_bus, other_nets in bus_nets.items() if other_bus != name)):
                    cs.update(status="fail", severity="critical", message="SPI 片选与其他总线信号共用网络。")
                # The same MCU output selects both devices even on separate SPI buses.
                # Resolve pin aliases first, and include shorted outputs on the same net.
                host = cs["evidence"]["mcuConnection"]
                if host and host["net"] and ref in topology.effective:
                    chip_selects[host["net"]].append((ref, name, host["number"]))
                yield cs
            else:
                cs, strap = topology.pin(ref, device["pins"]["cs"]), topology.pin(ref, mode_pin)
                if not cs or not strap or cs["number"] != strap["number"]:
                    yield _finding(f"BUS-{ref}-cs", "CS 引脚连通性", "unknown" if not cs or not strap else "fail",
                                   "片选引脚与固定模式绑带引脚需要匹配。", ref=ref)
        if "modeStrap" in device:
            yield topology.mode(mcu, device)
        if protocol == "i2c":
            hardware, check = topology.address(device)
            yield check
            if (protocol == bus["type"] and name in bus_nets and ref in topology.effective
                    and all(state == "pass" for state in continuity)):
                addresses[bus_nets[name]].append((name, ref, hardware))

    for cs_net, connections in chip_selects.items():
        if len(connections) > 1:
            refs = sorted(ref for ref, _, _ in connections)
            buses_used = sorted({name for _, name, _ in connections})
            numbers = sorted({pin for _, _, pin in connections})
            yield _finding(f"CS-SHARED-{refs[0]}", "SPI 片选复用", "unknown",
                           f"{'、'.join(refs)} 共用 MCU 片选网络 {cs_net}，请确认是否设计为广播或级联。",
                           ref=refs[0], data={"devices": refs, "chipSelect": cs_net, "mcuPins": numbers,
                                              "buses": buses_used, "busNets": list(bus_nets.get(buses_used[0], ()))})

    for devices_on_bus in addresses.values():
        if len(devices_on_bus) < 2:
            continue
        bus_names = sorted({name for name, _, _ in devices_on_bus})
        by_address = defaultdict(list)
        for _, ref, hardware in devices_on_bus:
            if hardware is not None:
                by_address[hardware].append(ref)
        conflicts = {f"0x{address:02x}": sorted(refs)
                     for address, refs in sorted(by_address.items()) if len(refs) > 1}
        if conflicts:
            status, message = "fail", "同一条 I²C 总线存在重复的硬件地址。"
        elif any(hardware is None for _, _, hardware in devices_on_bus):
            status, message = "unknown", "部分硬件地址无法确认。"
        else:
            status, message = "pass", "同一条 I²C 总线的硬件地址互不冲突。"
        yield _finding(f"ADDR-CONFLICT-{bus_names[0]}", "I²C 硬件地址冲突", status, message,
                       data={"buses": bus_names, "conflicts": conflicts})


def check_easyeda_firmware(evidence: dict, manifest: dict, *, project_path=None, pcb_name=None,
                          ground="GND") -> dict:
    """Return a report/v2 verdict for a firmware manifest and EasyEDA assembly snapshot."""
    evidence = evidence if isinstance(evidence, dict) else {}
    report = {"schema": REPORT_SCHEMA}
    for key in ("project", "schematic", "edaVersion", "bomSource"):
        value = evidence.get(key)
        report[key] = value if isinstance(value, str) else ""
    variant = evidence.get("variant")
    variant = variant.get("text") if isinstance(variant, dict) else variant
    report["variant"] = variant if isinstance(variant, str) else ""

    checks = []
    try:
        _name(ground, "地网名称")
        components, basis, effective, omissions = _assembly(evidence)
        mcu, buses, devices = _manifest(manifest)
        matrix_models = _mapping(evidence.get("i2cLedMatrix", {}), "i2cLedMatrix")
    except (EvidenceError, ValueError, KeyError, TypeError, AttributeError, DecimalException) as error:
        checks.append(_finding("INPUT", "输入证据", "unknown", str(error)))
    else:
        pcb = None
        if project_path is not None or pcb_name is not None:
            try:
                pcb = inspect_project_pcb(project_path, pcb_name)
            except (EvidenceError, OSError, ValueError, TypeError) as error:
                checks.append(_finding("PCB", "PCB 工程证据", "unknown", str(error)))
        topology = _Topology(components, basis, effective, omissions, pcb, ground, matrix_models)
        checks.extend(_check_topology(topology, mcu, buses, devices, manifest["mcu"].get("part")))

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
        checks=checks, repairPlan={"applicable": False, "actions": []},
    )
    return report
