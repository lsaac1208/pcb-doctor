"""Checks for common first-board circuit topologies."""

from collections import defaultdict, deque
from decimal import Decimal, localcontext
import re

from . import parse_ohms, resolve_resistor_ohms
from .chip_db import is_fuse_or_bead, match_known_i2c, match_multiplexed_part, match_reset_policies
from .rules import GROUND_PIN, POWER_PIN, between, bom_evidence, bom_fields, pins, resistor_source_evidence


__all__ = ["EXT_RULES", "extended_checks"]

EXT_RULES = {
    "R-BUS-MODE": ("bus-mode", "chip_db.MULTIPLEXED_PARTS 中 LSM6DS3TR-C、LSM6DSL、LSM6DSO、BME280、BMP280 的复用引脚定义，结合 SPI 四线连接判定检查范围"),
    "R-I2C-PULLUP": ("i2c-bus", "I2C-bus specification (UM10204)：开漏总线 SDA/SCL 需装配有效上拉电阻至供电轨"),
    "R-XTAL-LOAD": ("clock-integrity", "无源晶振应用规范：谐振器两端应装配对地负载电容以保证可靠起振"),
    "R-MCU-RESET": ("mcu-boot", "MCU 硬件设计指南：复位引脚（NRST/RESET/RUN/EN）不得对地短接或悬空失控；外部 RC 系列见 chip_db.RESET_POLICIES"),
    "R-LED-LIMIT": ("led-protection", "LED 驱动保护规范：跨接电源轨与地的指示 LED 需串联限流电阻防止上电烧毁"),
}

I2C_LABEL = re.compile(r"(?:I2C\d*[_-]?)?(?:SDA|SCL)\d*")
RESET_PIN = re.compile(r"(?:N?[_-]?RST|N?[_-]?RESET|RESET[_-]?N|RST[_-]?N|RESET#|RST#|MCLR|CHIP_PU)")
RESISTANCE_HINT = "补齐原理图 Value 或核对 LCSC Part Name。"
XTAL_REF = re.compile(r"[YX]\d+[A-Z0-9]*")
XTAL_CASE = re.compile(r"(?:CASE|SHIELD|NC|N/C)\d*")
XTAL_SIGNAL = re.compile(r"(?:X|XTAL)[12]|(?:X|XTAL|OSC)[_-]?(?:IN|OUT)")
LED_REF = re.compile(r"(?:LED|D)\d+[A-Z0-9]*")
LED_NAME = re.compile(r"(?<![A-Z0-9])LED(?:\d+)?(?![A-Z0-9])|LIGHT[ -]EMITTING[ -]DIODE|发光(?:二极管|颜色)")
OTHER_DIODE = re.compile(
    r"(?<![A-Z0-9])(?:ESD|TVS|1N\d{4}|SS\d{2,}|BAT\d+|SCHOTTKY|RECTIFIER)"
    r"(?![A-Z0-9])|肖特基|整流二极管"
)
SCAN_LINE = re.compile(r"(?:ROW|COL)\d*")
RAIL_LABEL = re.compile(
    r"(?:[ADPI]?V_?(?:DD|CC|OUT|IN|BUS|BAT)[A-Z0-9]*(?:[_-][A-Z0-9]+)*"
    r"|(?:LDO|REG|BUCK|BOOST|PMIC)[_-]?OUT(?:[_-][A-Z0-9]+)*)"
)


def _finding(rule, ref, pin, title, status, message, *, severity="critical",
             evidence=None, hint="", restore=None, net=None, identifier=None):
    category, reference = EXT_RULES[rule]
    target = {
        "designator": restore or ref,
        "pin": f"{ref}.{pin['number']}",
        "net": pin["net"] if net is None else net,
    }
    default_id = f"{rule[2:]}-{target['net']}" if rule == "R-I2C-PULLUP" else f"{rule[2:]}-{target['pin']}"
    return {
        "id": identifier or default_id,
        "ruleId": rule, "category": category, "title": title,
        "severity": severity, "status": status, "target": target,
        "message": message, "evidence": evidence or {}, "standardRef": reference,
        "fixable": restore is not None,
        "fixHint": f"清除当前变体中 {restore} 的不装配覆盖。" if restore else hint,
    }


def _tokens(label):
    return re.findall(r"[A-Z0-9]+", label.upper())


def _power_label(net):
    label = net.upper()
    # A rail may have a suffix, but a voltage token inside a signal name is not a rail.
    prefix = re.split(r"[_/-]", label, maxsplit=1)[0]
    return bool(
        POWER_PIN.fullmatch(label)
        or POWER_PIN.fullmatch(prefix)
        or RAIL_LABEL.fullmatch(label)
    )


def _resistance(value):
    return parse_ohms(value)


def _capacitance_pf(value):
    text = str(value or "").strip()
    if not text:
        return None
    # Take the leading value token before voltage/tolerance/dielectric notes (e.g. "22pF/50V", "1uF 16V X7R").
    head = re.split(r"[\s/,]+", text, maxsplit=1)[0].lower()
    scales = {"p": 1, "n": 1_000, "u": 1_000_000, "µ": 1_000_000,
              "μ": 1_000_000, "m": 1_000_000_000, None: 1_000_000_000_000}
    match = re.fullmatch(r"(\d+(?:\.\d+)?)(?:([pnuµμm])f?|f)", head)
    if match:
        return Decimal(match[1]) * scales[match[2]]
    # Also handle a space between the number and unit, e.g. "2 pF / 50V" or "0.022 nF".
    spaced = re.match(r"^(\d+(?:\.\d+)?)\s+([pnuµμm])f?(?:$|[\s/,±%])", text.lower())
    if spaced:
        return Decimal(spaced[1]) * scales[spaced[2]]
    # IEC RKM notation such as "4u7", "2p2", "4n7".
    rkm = re.fullmatch(r"(\d+)([pnuµμm])(\d+)", head)
    if rkm:
        return Decimal(f"{rkm[1]}.{rkm[3]}") * scales[rkm[2]]
    # Unambiguous 3-digit EIA codes >= 1 nF (e.g. 102=1nF, 104=100nF, 105=1uF).
    eia = re.fullmatch(r"([1-9]\d)([2-6])", head)
    if eia:
        return Decimal(eia[1]) * (Decimal(10) ** int(eia[2]))
    return None


def _pullups(resistors, net, rails):
    return sorted(ref for rail in rails if rail != net
                  for ref in resistors.get(frozenset((net, rail)), ()))


def _restorable(ref, components, basis, omissions):
    return ref in basis and ref in omissions and all(
        basis[ref].get(key) == value
        for key, value in bom_fields(components[ref]["props"]).items()
    )


def _part_evidence(key, installed_key, refs, fitted, ref, components, basis, effective):
    evidence = {key: refs, installed_key: fitted}
    if ref is not None:
        evidence.update(bom_evidence(ref, components[ref]["props"], basis, effective))
    return evidence


def _resolve_resistors(refs, components, bom):
    return {ref: resolve_resistor_ohms(bom[ref], components[ref]["props"]) for ref in refs if ref in bom}


def _add_resistor_sources(evidence, selected, resolved, components):
    sources = {ref: resistor_source_evidence(components[ref]["props"], source)
               for ref, (_, source) in resolved.items() if source}
    if not sources:
        return
    if selected in sources:
        evidence.update(sources[selected])
    if sources.keys() != {selected}:
        evidence["resistorValueSources"] = sources


def _pin_is_reset(name, hits):
    aliases = [part.strip() for part in name.upper().split("/") if part.strip()]
    if any(RESET_PIN.fullmatch(alias) for alias in aliases):
        return True
    return any(alias in hit["extraPins"] for hit in hits for alias in aliases)


_SPI_ROLE_ALIASES = {
    "SCK": {"SCK", "SCLK"},
    "MOSI": {"MOSI", "SDO", "COPI"},
    "MISO": {"MISO", "SDI", "CIPO"},
    "CS": {"CS", "NSS", "SS"},
}
_ALL_SPI_TOKENS = frozenset().union(*_SPI_ROLE_ALIASES.values())


def _two_pin_parts(components, *prefixes):
    combined = {}
    for prefix in prefixes:
        for nets, refs in between(components, prefix).items():
            combined.setdefault(nets, []).extend(refs)
    return {nets: sorted(refs) for nets, refs in combined.items()}


def _valid_spi_peer(peer, nets, components, effective, terminals):
    peer_props = components[peer]["props"]
    if match_multiplexed_part(
            peer_props.get("Manufacturer Part"),
            effective.get(peer, {}).get("Manufacturer Part"),
    ) is not None:
        return False
    role_pins = {
        role: [pin for pin in terminals[peer] if pin["net"] == net and str(pin.get("number") or "").strip()]
        for role, net in nets.items()
    }
    if any(not attached for attached in role_pins.values()):
        return False
    compatible_numbers = {}
    for role, attached in role_pins.items():
        valid_nums = []
        for pin in attached:
            tokens = set(_tokens(pin["name"]))
            explicit = tokens & _ALL_SPI_TOKENS
            if explicit and not (explicit & _SPI_ROLE_ALIASES[role]):
                return False
            num = str(pin["number"]).strip()
            if num not in valid_nums:
                valid_nums.append(num)
        if not valid_nums:
            return False
        compatible_numbers[role] = valid_nums
    used = set()
    roles = sorted(compatible_numbers, key=lambda r: len(compatible_numbers[r]))

    def _assign(idx):
        if idx == len(roles):
            return True
        for num in compatible_numbers[roles[idx]]:
            if num not in used:
                used.add(num)
                if _assign(idx + 1):
                    return True
                used.remove(num)
        return False

    return _assign(0)


def _without_protection(refs, components):
    kept, protection = [], []
    for ref in refs:
        props = components[ref]["props"] if ref in components else {}
        if is_fuse_or_bead(ref, props):
            protection.append(ref)
        else:
            kept.append(ref)
    return kept, protection


def _with_reset_family(evidence, hint, hits):
    hit = next((item for item in hits if item["kind"] == "external-rc"), None)
    if not hit:
        return evidence, hint
    evidence = dict(evidence or {})
    evidence["matchedPartFamily"] = hit["family"]
    evidence["matchedPart"] = hit["matchedPart"]
    evidence["resetPolicy"] = "external-rc"
    note = hit["note"]
    if note not in (hint or ""):
        hint = f"{hint} {note}".strip()
    return evidence, hint


def _reset_finding(ref, pin, title, status, message, hits, **kwargs):
    if status != "pass":
        evidence, hint = _with_reset_family(kwargs.get("evidence"), kwargs.get("hint", ""), hits)
        kwargs["evidence"] = evidence
        kwargs["hint"] = hint
    return _finding("R-MCU-RESET", ref, pin, title, status, message, **kwargs)


def _spi_muxes(components, effective, terminals, connections, rails, ground):
    """A pin labelled SCL/SDA alone does not establish the selected bus mode."""
    # Pin numbers and aliases live in chip_db.MULTIPLEXED_PARTS.
    # Require all four distinct nets and one fitted peer, not just the net name.
    for ref, part in components.items():
        spec = match_multiplexed_part(
            part["props"].get("Manufacturer Part"),
            effective.get(ref, {}).get("Manufacturer Part"),
        )
        if spec is None:
            continue
        signals = {}
        for pin_spec in spec["pins"]:
            role = pin_spec["role"]
            aliases = set(pin_spec["aliases"])
            matches = [pin for pin in terminals[ref]
                       if pin["number"] == pin_spec["number"] and aliases.intersection(_tokens(pin["name"]))]
            if len(matches) != 1:
                break
            net = matches[0]["net"]
            if net in rails or net == ground or not re.search(rf"(?:^|[_-]){role}$", net, re.I):
                break
            signals[role] = matches[0]
        else:
            nets = {role: pin["net"] for role, pin in signals.items()}
            if len({net[:-len(role)].upper() for role, net in nets.items()}) != 1:
                continue
            peers = set.intersection(*(
                {other for other, _ in connections[net] if other != ref and other in effective
                 and other.startswith("U") and len(terminals[other]) >= 4} for net in nets.values()))
            if len(peers) == 1:
                peer = next(iter(peers))
                if _valid_spi_peer(peer, nets, components, effective, terminals):
                    yield ref, signals, nets, peer


def _is_connector_component(ref, component):
    props = component.get("props", {})
    footprint = str(props.get("FootprintName") or "")
    if re.search(
        r"(?<![A-Z0-9])(?:SOIC|SOP|SSOP|TSSOP|MSOP|QFN|QFP|LQFP|BGA|WLCSP|DFN|LGA|SOT|TO[-_]?\d|SC[-_]?\d)",
        footprint, re.I,
    ):
        return False
    if re.match(r"^(?:U(?!SB(?:[^A-Z]|$))|IC|R|C(?!N|ON)|L|D|LED|Q|K|F|Y|X)", ref, re.I):
        return False
    if re.match(r"^(?:J|CN|CON|CONN|HDR|B2B|USB)(?:$|[\d_A-Z])|^P(?:\d|_)", ref, re.I):
        return True
    if str(props.get("Connector Type") or "").strip():
        return True
    return bool(re.search(
        r"CONN|HDR|HEADER|RECEPTACLE|SOCKET",
        f"{footprint} {props.get('LCSC Part Name') or ''}",
        re.I,
    ))


def _zero_ohm_cluster(start, components, effective, resistors):
    adjacency = defaultdict(list)
    for nets, refs in resistors.items():
        if len(nets) != 2 or "" in nets:
            continue
        a, b = sorted(nets)
        for part in refs:
            if part not in effective:
                continue
            props = components[part]["props"]
            if is_fuse_or_bead(part, props):
                continue
            if resolve_resistor_ohms(effective[part], props)[0] == 0:
                adjacency[a].append((b, part))
                adjacency[b].append((a, part))
    pending = deque([start])
    via = {start: None}
    while pending:
        node = pending.popleft()
        for neighbor, part in adjacency.get(node, ()):
            if neighbor not in via:
                via[neighbor] = (node, part)
                pending.append(neighbor)
    return via


def _bus_short(start, ground, rails, via):
    for node in via:
        if node != start and (node == ground or GROUND_PIN.fullmatch(node.upper()) or node in rails):
            path = []
            cursor = node
            while via[cursor]:
                prev, part = via[cursor]
                path.append(part)
                cursor = prev
            return node, list(reversed(path))
    return None, []


def _external_pullup(net, spec, components, effective, terminals, connections, rails):
    connector, rail = spec["connector"], spec["rail"]
    fitted = connector in components and connector in effective
    is_connector = fitted and _is_connector_component(connector, components[connector])
    pin_numbers = [str(pin["number"]).strip() for pin in terminals.get(connector, ())] if fitted else []
    duplicate_pins = any(not num for num in pin_numbers) or len(pin_numbers) != len(set(pin_numbers))
    net_pins = {str(pin["number"]).strip() for pin in terminals.get(connector, ())
                if pin["net"] == net} if fitted else set()
    rail_pins = {str(pin["number"]).strip() for pin in terminals.get(connector, ())
                 if pin["net"] == rail} if fitted else set()
    carries_net = bool(net_pins) and not duplicate_pins
    carries_rail = rail in rails and bool(rail_pins) and not duplicate_pins
    distinct_contacts = bool(net_pins and rail_pins) and net_pins.isdisjoint(rail_pins) and not duplicate_pins
    evidence = {"connector": connector, "rail": rail, "connectorFitted": fitted,
                "isConnector": is_connector, "carriesNet": carries_net,
                "carriesRail": carries_rail, "distinctContacts": distinct_contacts}
    problems = []
    if not fitted:
        problems.append("网表或目标 BOM 无法确认连接器装配")
    elif not is_connector:
        problems.append(f"{connector} 不是有效的连接器器件")
    if duplicate_pins:
        problems.append(f"{connector} 存在空引脚编号或重复引脚编号")
    if not carries_net:
        problems.append(f"没有连接总线 {net}")
    if not carries_rail:
        problems.append(f"没有连接已识别的供电轨 {rail}")
    elif carries_net and not distinct_contacts:
        problems.append(f"总线 {net} 与供电轨 {rail} 不能复用同一连接器引脚")
    if problems:
        return "fail", f"{net} 的跨板连接器 {connector} 未通过核验：{'；'.join(problems)}。", evidence
    return ("pass", f"{net} 经已装配板间连接器 {connector} 外接上拉至 {rail}"
            "（已核验连接器装配及总线/供电轨贯通，跨板阻值需联合主板复核）。", evidence)


def _i2c_checks(components, basis, effective, omissions, terminals, connections, rails, resistors, ground,
                external_pullups=None):
    multiplexed = set()
    for ref, signals, nets, peer in _spi_muxes(components, effective, terminals, connections, rails, ground):
        multiplexed.update((ref, signals[role]["number"]) for role in ("SCK", "MOSI"))
        yield _finding("R-BUS-MODE", ref, signals["CS"], f"{ref} 复用引脚", "pass",
                       f"{ref} 与 {peer} 形成四线 SPI 连接。SCL/SDA 按 SCK/MOSI 解释，"
                       "跳过该器件的 I²C 上拉检查。实际运行模式仍需固件确认。",
                       severity="info", identifier=f"BUS-MODE-{ref}",
                       evidence={"protocol": "spi", "nets": nets, "peer": peer})
    for net, attached in connections.items():
        chip_pins = [(ref, pin) for ref, pin in attached if ref.startswith("U") and len(terminals[ref]) >= 3]
        if net == ground or net in rails or GROUND_PIN.fullmatch(net.upper()):
            # Dedicated SDA/SCL pins directly tied to a power rail or ground are hard bus shorts.
            for ref, pin in chip_pins:
                if ref not in omissions and I2C_LABEL.fullmatch(pin["name"].upper()):
                    kind = "供电轨" if net in rails else "地网络"
                    yield _finding(
                        "R-I2C-PULLUP", ref, pin, f"{ref}.{pin['number']} I²C 总线短接",
                        "fail", f"{ref}.{pin['number']}（{pin['name']}）直接短接到{kind} {net}。",
                        severity="critical",
                        evidence={"pullups": [], "installedPullups": []},
                        hint="将开漏总线引脚从电源轨或地网络分离，并通过 1–22 kΩ 电阻上拉至供电轨。",
                        identifier=f"I2C-PULLUP-{ref}.{pin['number']}",
                    )
            continue
        bus_pins = [(ref, pin) for ref, pin in chip_pins if ref not in omissions
                    and (ref, pin["number"]) not in multiplexed
                    and (I2C_LABEL.fullmatch(pin["name"].upper())
                         or {"SDA", "SCL"}.intersection(_tokens(pin["name"])))]
        if not bus_pins and ({"SDA", "SCL"}.intersection(_tokens(net)) or I2C_LABEL.fullmatch(net.upper())):
            bus_pins = [(ref, pin) for ref, pin in (chip_pins or attached) if ref not in omissions]
        if not bus_pins:
            continue
        ref, pin = bus_pins[0]
        external = (external_pullups or {}).get(net)
        zero_via = _zero_ohm_cluster(net, components, effective, resistors)
        short_dest, short_path = _bus_short(net, ground, rails, zero_via)
        if short_dest is not None and (
                external is not None or short_dest == ground or GROUND_PIN.fullmatch(short_dest.upper())
                or len(short_path) >= 2):
            yield _finding("R-I2C-PULLUP", ref, pin, f"{net} I²C 总线短接", "fail",
                           f"{'、'.join(short_path)} 将 {net} 直接短接到{'供电轨' if short_dest in rails else '地网络'} {short_dest}。",
                           evidence={"bridgeResistor": short_path[-1], "bridgePath": short_path,
                                     "conflictingNet": short_dest},
                           hint="移除总线短接路径，再核对上拉阻值与连接关系。")
            continue
        pullup_rails = {part: rail for rail in rails if rail != net
                        for part in resistors.get(frozenset((net, rail)), ())}
        bridged_rails = {part: rail for bridged in zero_via if bridged != net
                         for rail in rails if rail != bridged
                         for part in resistors.get(frozenset((bridged, rail)), ())
                         if part in effective and not is_fuse_or_bead(part, components[part]["props"])}
        candidates = sorted(pullup_rails)
        candidates, protection = _without_protection(candidates, components)
        fitted_protection = [part for part in protection if part in effective]
        bridged_conflict = external is not None and any(rail != external["rail"] for rail in bridged_rails.values())
        if protection and not candidates and not bridged_conflict:
            yield _finding(
                "R-I2C-PULLUP", ref, pin, f"{net} I²C 上拉", "fail",
                f"{net} 上的 {'、'.join(protection)} 是 PTC 或磁珠，不能充当上拉，也不把它当成 0 Ω 跳线。",
                severity="warning",
                evidence={"pullups": [], "installedPullups": [], "seriesProtection": protection},
                hint="改用 1–22 kΩ 上拉电阻；磁珠或 PTC 不能替代总线偏置。",
            )
            continue
        fitted = [part for part in candidates if part in effective]
        selected = None
        restore = None
        severity, status = "critical", "fail"
        hint = "核对总线供电，并为该网络装配 1–22 kΩ 上拉电阻。"
        resolved = _resolve_resistors(fitted or candidates, components, effective if fitted else basis)
        if fitted:
            values = {part: ohms for part, (ohms, _) in resolved.items()}
            zero = next((part for part, ohms in values.items() if ohms == 0), None)
            valid_ohms = [ohms for ohms in values.values() if ohms is not None and ohms > 0]
            unknown = next((part for part, ohms in values.items() if ohms is None), None)
            selected = zero or fitted[0]
            if zero:
                message = f"{zero} 将 {net} 直接短接到供电轨。"
            elif not valid_ohms:
                selected = unknown
                status, message = "unknown", f"无法核验 {unknown} 的上拉阻值。"
            elif fitted_protection:
                status, severity = "unknown", "warning"
                message = (
                    f"{net} 上拉路径还并接已装配的 {'、'.join(fitted_protection)}（PTC 或磁珠），"
                    "直流等效阻抗被旁路，无法确认合法上拉。"
                )
            else:
                multiple = len(valid_ohms) > 1
                if multiple:
                    # Guard digits keep exact 1 kΩ and 22 kΩ combinations inside the limits.
                    with localcontext() as context:
                        context.prec += 8
                        eq = Decimal(1) / sum(Decimal(1) / ohms for ohms in valid_ohms)
                    eq = +eq
                else:
                    eq = valid_ohms[0]
                if eq < 1_000 or (eq > 22_000 and not unknown):
                    kind = "并联等效阻值" if multiple else "阻值"
                    severity, message = "warning", f"{net} 上已装配的上拉电阻{kind}超出 1–22 kΩ（{eq:.4g} Ω）。"
                elif unknown:
                    selected = unknown
                    status, message = "unknown", f"无法核验 {unknown} 的上拉阻值。"
                else:
                    status, message, hint = "pass", f"{net} 已装配有效上拉电阻 {'、'.join(fitted)}。", ""
        elif candidates:
            for part in candidates:
                if _restorable(part, components, basis, omissions):
                    ohms, _ = resolved[part]
                    if ohms is not None and 1_000 <= ohms <= 22_000 and (
                            external is None or pullup_rails.get(part) == external["rail"]):
                        restore = part
                        break
            selected = restore or candidates[0]
            message = f"{net} 的上拉电阻 {selected} 未装配。"
        else:
            message = f"{net} 缺少连接到供电轨的上拉电阻。"
        evidence = _part_evidence("pullups", "installedPullups", candidates, fitted, selected, components, basis, effective)
        if fitted_protection:
            evidence["seriesProtection"] = fitted_protection
        _add_resistor_sources(evidence, selected, resolved, components)
        all_rails = {**bridged_rails, **{part: pullup_rails[part] for part in fitted}} if external is not None else {}
        conflicting = [part for part, r in all_rails.items() if r != external["rail"]] if external is not None else []
        if conflicting and (status != "fail" or not candidates or any(part in bridged_rails for part in conflicting)):
            restore = None
            status, severity = "fail", "critical"
            other_rail = all_rails[conflicting[0]]
            _, _, external_evidence = _external_pullup(
                net, external, components, effective, terminals, connections, rails)
            evidence["externalPullup"] = external_evidence
            message = (f"{net} 本地已装配上拉 {'、'.join(conflicting)} 接到 {other_rail}，"
                       f"与跨板声明供电轨 {external['rail']} 冲突。")
            hint = "核对跨板与本板共用供电轨，消除冲突上拉路径。"
        elif external is not None and (status != "fail" or not candidates):
            external_status, external_message, external_evidence = _external_pullup(
                net, external, components, effective, terminals, connections, rails)
            evidence["externalPullup"] = external_evidence
            if external_status == "fail" and status != "fail":
                status, message = external_status, external_message
                severity = "critical"
                hint = "核对跨板连接器的目标装配、总线与供电轨连接。"
            elif not candidates:
                status, message = external_status, external_message
                severity = "info" if status == "pass" else "critical"
                hint = "" if status == "pass" else "核对跨板连接器的目标装配、总线与供电轨连接。"
        if status == "unknown":
            hint += RESISTANCE_HINT
        known = match_known_i2c(components[ref]["props"].get("Manufacturer Part"))
        if known:
            evidence["knownI2cPart"] = known["family"]
            evidence["knownI2cAddresses"] = list(known["addresses"])
        yield _finding("R-I2C-PULLUP", ref, pin, f"{net} I²C 上拉", status, message,
                       severity=severity, evidence=evidence, hint=hint, restore=restore)


def _crystal_pins(terminals, ground):
    named_pins = [(pin, pin["name"].upper()) for pin in terminals]
    if any(POWER_PIN.fullmatch(alias) or alias in {"EN", "OE"}
           for _, name in named_pins for alias in name.split("/")):
        return []
    candidates = [pin for pin, name in named_pins
                  if not (GROUND_PIN.fullmatch(name) or XTAL_CASE.fullmatch(name))]
    named = [pin for pin, name in named_pins if XTAL_SIGNAL.fullmatch(name)]
    if len(named) == 2:
        return named
    if len(candidates) != 2:
        candidates = [pin for pin in candidates if pin["net"] and pin["net"] != ground]
    return candidates if len(candidates) == 2 else []


def _crystal_checks(components, basis, effective, omissions, terminals, capacitors, ground):
    for ref, part_pins in terminals.items():
        if not XTAL_REF.fullmatch(ref) or ref in omissions:
            continue
        for pin in _crystal_pins(part_pins, ground):
            net = pin["net"]
            candidates = capacitors.get(frozenset((net, ground)), []) if net and net != ground else []
            fitted = [cap for cap in candidates if cap in effective]
            severity, status = "critical", "fail"
            hint = "按晶振和芯片手册选择并装配 2–68 pF 对地负载电容。"
            selected = None
            restore = None
            if net == ground:
                message = f"{ref} 的谐振引脚 {pin['number']} 直接接地。"
            elif fitted:
                values = {cap: _capacitance_pf(effective[cap]["Value"]) for cap in fitted}
                out_of_range = next((cap for cap, pf in values.items() if pf is not None and (pf < 2 or pf > 68)), None)
                suitable = next((cap for cap, pf in values.items() if pf is not None and 2 <= pf <= 68), None)
                unknown = next((cap for cap, pf in values.items() if pf is None), None)
                selected = out_of_range or suitable or unknown or fitted[0]
                if out_of_range:
                    severity, message = "warning", f"{net} 的负载电容 {out_of_range} 超出 2–68 pF 筛查范围。"
                elif suitable:
                    status, message, hint = "pass", f"{net} 已装配对地负载电容 {suitable}。", ""
                else:
                    status = "unknown"
                    message = f"无法解析 {net} 负载电容 {selected} 的容值，不能自动放行。"
            else:
                missing = [cap for cap in candidates if cap in basis]
                for cap in missing:
                    if _restorable(cap, components, basis, omissions):
                        pf = _capacitance_pf(basis[cap]["Value"])
                        if pf is not None and 2 <= pf <= 68:
                            restore = cap
                            break
                selected = restore or (missing[0] if missing else None)
                if selected:
                    message = f"{net} 的负载电容 {selected} 未装配。"
                else:
                    message = f"{ref} 的谐振引脚 {pin['number']} 缺少对地负载电容。"
            evidence = _part_evidence(
                "loadCapacitors", "installedLoadCapacitors", candidates, fitted, selected, components, basis, effective,
            )
            yield _finding("R-XTAL-LOAD", ref, pin, f"{ref}.{pin['number']} 晶振负载", status, message,
                           severity=severity, evidence=evidence, hint=hint, restore=restore)


def _is_reset_input_only_peer(peer, net, terminals, components):
    if not peer.startswith("U") or len(terminals.get(peer, ())) < 12:
        return False
    on_net = [pin for pin in terminals[peer] if pin["net"] == net]
    if not on_net:
        return False
    hits = match_reset_policies(components[peer]["props"])
    return all(_pin_is_reset(pin["name"], hits) for pin in on_net)


def _reset_checks(components, basis, effective, omissions, terminals, connections, rails, resistors, capacitors,
                  ground):
    for ref, part_pins in terminals.items():
        if not ref.startswith("U") or ref in omissions:
            continue
        hits = match_reset_policies(components[ref]["props"])
        if len(part_pins) < (3 if hits else 12):
            continue
        for pin in part_pins:
            if not _pin_is_reset(pin["name"], hits):
                continue
            net = pin["net"]
            title = f"{ref} {pin['name']} 复位"
            hint = "核对芯片复位要求，检查上拉、对地电容或外部复位驱动。"
            if net == ground:
                yield _reset_finding(ref, pin, title, "fail", f"{ref} 的复位引脚直接接地。", hits, hint=hint)
                continue
            if not net:
                has_external_rc = any(hit["kind"] == "external-rc" for hit in hits)
                float_ok = None if has_external_rc else next((hit for hit in hits if hit["allowFloating"]), None)
                if float_ok:
                    matched = float_ok["matchedPart"]
                    yield _reset_finding(
                        ref, pin, title, "pass",
                        f"{ref}（{matched}）的 {pin['name']} 引脚内置上拉，数据手册允许悬空。",
                        hits, severity="info",
                        evidence={"internalResetPullup": True, "matchedPart": matched},
                    )
                    continue
                yield _reset_finding(ref, pin, title, "fail", f"{ref} 的复位引脚未连接。", hits,
                                     severity="warning", hint=hint)
                continue
            pulldowns, protection_pulldowns = _without_protection(
                resistors.get(frozenset((net, ground)), []), components)
            resolved_pulldowns = _resolve_resistors(pulldowns, components, effective)
            zero_pulldown = next((part for part, (ohms, _) in resolved_pulldowns.items() if ohms == 0), None)
            unknown_pulldown = next((part for part, (ohms, _) in resolved_pulldowns.items() if ohms is None), None)
            pullups, protection_pullups = _without_protection(_pullups(resistors, net, rails), components)
            fitted = [part for part in pullups if part in effective]
            caps = [cap for cap in capacitors.get(frozenset((net, ground)), []) if cap in effective]
            peers = sorted({
                peer for peer, _ in connections[net]
                if peer != ref and peer in effective
                and peer.startswith(("U", "J", "CN", "P"))
                and not _is_reset_input_only_peer(peer, net, terminals, components)
            })
            missing_pullups = [part for part in pullups if part in basis] if pullups and not fitted else []
            selected = (zero_pulldown or (missing_pullups[0] if missing_pullups else (fitted[0] if fitted else None))
                        or unknown_pulldown)
            evidence = _part_evidence(
                "pullups", "installedPullups", pullups, fitted, selected, components, basis, effective,
            )
            evidence.update(resetCapacitors=caps, connectedDevices=peers)
            if zero_pulldown:
                _, source = resolved_pulldowns[zero_pulldown]
                evidence.update(resistor_source_evidence(components[zero_pulldown]["props"], source))
                yield _reset_finding(
                    ref, pin, title, "fail",
                    f"{zero_pulldown}（0 Ω）将 {ref} 的复位引脚短接到 {ground}。",
                    hits, severity="critical", evidence=evidence, hint=hint,
                )
                continue
            resolved = _resolve_resistors(fitted or missing_pullups, components, effective if fitted else basis)
            _add_resistor_sources(evidence, selected, resolved, components)
            if missing_pullups:
                restore = None
                if len(missing_pullups) == 1:
                    candidate = missing_pullups[0]
                    ohms, _ = resolved[candidate]
                    if _restorable(candidate, components, basis, omissions) and ohms is not None and ohms >= 1_000:
                        restore = candidate
                shown = "、".join(missing_pullups)
                msg = (f"复位上拉电阻 {shown} 未装配。" if len(missing_pullups) == 1
                       else f"复位上拉电阻 {shown} 均未装配。")
                yield _reset_finding(ref, pin, title, "fail", msg, hits,
                                     evidence=evidence, hint=hint, restore=restore)
                continue
            values = {part: ohms for part, (ohms, _) in resolved.items()}
            zero_pullup = next((part for part, ohms in values.items() if ohms == 0), None)
            if zero_pullup:
                yield _reset_finding(
                    ref, pin, title, "fail",
                    f"复位上拉电阻 {zero_pullup} 为 0 Ω，将 {net} 直接硬接到供电轨。",
                    hits, severity="warning", evidence=evidence,
                    hint="替换为 4.7–100 kΩ 复位上拉电阻，保留外部复位能力。",
                )
                continue
            if unknown_pulldown:
                yield _reset_finding(
                    ref, pin, title, "unknown",
                    f"无法核验复位对地电阻 {unknown_pulldown} 的阻值，不能排除对地短接。",
                    hits, severity="warning", evidence=evidence, hint=hint + RESISTANCE_HINT,
                )
                continue
            valid_pullup = bool(values) and all(ohms is not None and ohms > 0 for ohms in values.values())
            cap_values = [_capacitance_pf(effective[cap]["Value"]) for cap in caps]
            valid_cap = any(pf is not None and pf > 0 for pf in cap_values)
            fitted_prot_down = [part for part in protection_pulldowns if part in effective]
            fitted_prot_up = [part for part in protection_pullups if part in effective]
            if fitted_prot_down or fitted_prot_up:
                shown = "、".join([*fitted_prot_down, *fitted_prot_up])
                evidence = dict(evidence)
                evidence["seriesProtection"] = [*fitted_prot_down, *fitted_prot_up]
                yield _reset_finding(
                    ref, pin, title, "unknown",
                    f"{shown} 被识别为已装配 PTC 或磁珠，不把它当成可确定阻值的复位元件或 0 Ω 跳线。",
                    hits, severity="warning", evidence=evidence, hint=hint,
                )
            elif valid_pullup or valid_cap or peers:
                yield _reset_finding(ref, pin, title, "pass", f"{net} 已连接外部复位电路。", hits,
                                     severity="warning", evidence=evidence)
            elif fitted:
                yield _reset_finding(ref, pin, title, "unknown", f"无法核验 {net} 的复位上拉阻值。", hits,
                                     severity="warning", evidence=evidence, hint=hint + RESISTANCE_HINT)
            elif any(hit["kind"] == "external-rc" for hit in hits):
                yield _reset_finding(
                    ref, pin, title, "unknown",
                    f"{ref} 的复位引脚仅连接网络 {net}，未检出外部上拉/电容或驱动器件，无法确认复位电路。",
                    hits, severity="warning", evidence=evidence, hint=hint,
                )


def _led_checks(components, basis, effective, omissions, terminals, rails, resistors, ground):
    for ref, part_pins in terminals.items():
        if len(part_pins) != 2 or not LED_REF.fullmatch(ref) or ref in omissions:
            continue
        props = components[ref]["props"]
        description = " ".join(str(props.get(key) or "") for key in
                               ("Name", "FootprintName", "Value", "Description", "Comment", "Manufacturer Part")).upper()
        if OTHER_DIODE.search(description) or not (ref.startswith("LED") or LED_NAME.search(description)):
            continue
        first, second = part_pins
        nets = {first["net"], second["net"]}
        if len(nets) != 2 or "" in nets or any(SCAN_LINE.fullmatch(token) for net in nets for token in _tokens(net)):
            continue
        title = f"{ref} LED 限流"
        hint = "按供电电压和 LED 额定电流选用并装配串联限流电阻。"
        if ground in nets and rails.intersection(nets):
            rail_pin = first if first["net"] in rails else second
            yield _finding("R-LED-LIMIT", ref, rail_pin, title, "fail",
                           f"{ref} 直接跨接供电轨与 {ground}，缺少串联限流电阻。", hint=hint)
            continue
        if ground in nets:
            pin = second if first["net"] == ground else first
            candidates = _pullups(resistors, pin["net"], rails)
        elif len(rails.intersection(nets)) == 1:
            pin = second if first["net"] in rails else first
            candidates = resistors.get(frozenset((pin["net"], ground)), [])
        else:
            continue
        candidates, protection = _without_protection(candidates, components)
        fitted_protection = [part for part in protection if part in effective]
        if protection and not candidates:
            yield _finding(
                "R-LED-LIMIT", ref, pin, title, "fail",
                f"{ref} 的串联件 {'、'.join(protection)} 是 PTC 或磁珠，不能作为限流电阻，也不把它当成 0 Ω 跳线。",
                severity="warning",
                evidence={"seriesResistors": [], "installedSeriesResistors": [], "seriesProtection": protection},
                hint="按供电电压和 LED 额定电流选用串联限流电阻；磁珠或 PTC 不能替代限流电阻。",
            )
            continue
        fitted = [part for part in candidates if part in effective]
        missing = [part for part in candidates if part in basis and part not in effective]
        severity, status = "warning", "fail"
        restore = None
        resolved = _resolve_resistors(fitted or missing, components, effective if fitted else basis)
        if fitted:
            values = {part: ohms for part, (ohms, _) in resolved.items()}
            zero = next((part for part, ohms in values.items() if ohms == 0), None)
            low = next((part for part, ohms in values.items() if ohms is not None and 0 < ohms < 22), None)
            selected = zero or low or fitted[0]
            if zero:
                severity, message = "critical", f"{zero} 为 0 Ω，无法限制 {ref} 的电流。"
            elif low:
                message = f"{low} 的串联限流阻值过低（{values[low]:f} Ω，低于 22 Ω），无法可靠限制 {ref} 的电流。"
            elif fitted_protection:
                status = "unknown"
                message = (
                    f"{ref} 串联限流电阻旁并联装配了 {'、'.join(fitted_protection)}（PTC 或磁珠），"
                    "直流下会旁路限流电阻，无法确认安全限流。"
                )
            elif all(ohms is not None and ohms >= 22 for ohms in values.values()):
                status, message, hint = "pass", f"{ref} 已装配串联限流电阻 {selected}。", ""
            else:
                status, message = "unknown", f"无法核验 {ref} 的串联限流阻值。"
                hint += RESISTANCE_HINT
        elif missing:
            for part in missing:
                if _restorable(part, components, basis, omissions):
                    ohms, _ = resolved[part]
                    if ohms is not None and ohms >= 22:
                        restore = part
                        break
            selected = restore or missing[0]
            message = f"{ref} 的串联限流电阻 {selected} 未装配。"
        else:
            continue
        evidence = _part_evidence(
            "seriesResistors", "installedSeriesResistors", candidates, fitted, selected, components, basis, effective,
        )
        if fitted_protection:
            evidence["seriesProtection"] = fitted_protection
        _add_resistor_sources(evidence, selected, resolved, components)
        yield _finding("R-LED-LIMIT", ref, pin, title, status, message,
                       severity=severity, evidence=evidence, hint=hint, restore=restore)


def extended_checks(components, basis, effective, omissions, ground="GND", *, external_pullups=None):
    """Return findings for the extension topologies present in assembly evidence."""
    terminals = {ref: pins(component) for ref, component in components.items()}
    connections = {}
    rails = set()
    for ref, part_pins in terminals.items():
        pin_names = {alias for pin in part_pins for alias in pin["name"].upper().split("/")}
        is_regulator = (
            len(part_pins) <= 8
            and any(GROUND_PIN.fullmatch(name) for name in pin_names)
            and any(POWER_PIN.fullmatch(name) or name in {"IN", "VIN"} for name in pin_names)
        )
        for pin in part_pins:
            net = pin["net"]
            if not net:
                continue
            connections.setdefault(net, []).append((ref, pin))
            aliases = pin["name"].upper().split("/")
            if net != ground and not GROUND_PIN.fullmatch(net.upper()) and (
                _power_label(net)
                or any(POWER_PIN.fullmatch(name) for name in aliases)
                or (is_regulator and any(name in {"OUT", "VOUT"} for name in aliases))
            ):
                rails.add(net)
    resistors = _two_pin_parts(components, "R", "F", "FB")
    capacitors = between(components, "C")
    return [
        *_i2c_checks(components, basis, effective, omissions, terminals, connections, rails, resistors, ground,
                     external_pullups=external_pullups),
        *_crystal_checks(components, basis, effective, omissions, terminals, capacitors, ground),
        *_reset_checks(components, basis, effective, omissions, terminals, connections, rails, resistors, capacitors,
                       ground),
        *_led_checks(components, basis, effective, omissions, terminals, rails, resistors, ground),
    ]
