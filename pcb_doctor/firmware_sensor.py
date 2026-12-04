"""Read the linked XIAO Sense LSM6DSL configuration (Zephyr 4.2, ARM Thumb).

Requires flash-resident symbols and embedded DWARF with fixed member offsets.
Only the top-level DIEs of the driver CU are decoded after locating its CU header.
The companion FW-LINKED-PINS rule checks the complete ELF against zephyr.bin.
"""

from collections import defaultdict
from io import BytesIO
import re

from .firmware_image import _Mismatch, _Unsupported


def _one(items, label):
    if len(items) != 1:
        raise _Unsupported(f"未能唯一定位 {label}")
    return items[0]


def _bindings(header, fw, evidence):
    defines = defaultdict(list)
    header = re.sub(r"/\*.*?\*/", "", header.decode(), flags=re.S)
    for key, value in re.findall(r"^#define[ \t]+(DT_N\w*)[ \t]+([^\r\n]*)", header, re.M):
        defines[key].append(value.strip())

    def macro(key):
        return _one(defines[key], key)

    def reverse(suffix, value):
        return _one([key for key, vals in defines.items() if key.endswith(suffix)
                     for val in vals if val == value], value)

    def node(path):
        key = reverse("_PATH", f'"{path}"')
        macro(key)
        prefix = key[:-5]
        ordinal = macro(prefix + "_ORD")
        if not re.fullmatch(r"0|[1-9][0-9]*", ordinal):
            raise _Unsupported("设备序号格式异常")
        reverse("_ORD", ordinal)
        return prefix, "__device_dts_ord_" + ordinal

    sensor, device = node(fw["node"])
    bus, controller = node(fw["bus"])
    if (fw["node"].rsplit("/", 1)[0] != fw["bus"]
            or macro("DT_N_COMPAT_MATCHES_seeed_xiao_ble_sense") != "1"
            or macro("DT_N_S_soc_COMPAT_MATCHES_nordic_nrf52840") != "1"
            or macro(sensor + "_COMPAT_MATCHES_st_lsm6dsl") != "1"
            or macro(bus + "_COMPAT_MATCHES_nordic_nrf_twim") != "1"
            or macro(sensor + "_BUS_i2c") != "1"
            or macro(sensor + "_REG_NUM") != "1"):
        raise _Unsupported("需要 XIAO Sense nRF52840 TWIM 上的单地址 LSM6DSL")
    if macro(sensor + "_BUS") != bus:
        raise _Mismatch("生成头文件与 DTS 的传感器总线不一致")
    if type(fw["address"]) is not int or not 0 <= fw["address"] < 128:
        raise _Unsupported("DTS 缺少有效的 7 位 I2C 地址")
    addr = int(macro(sensor + "_REG_IDX_0_VAL_ADDRESS"), 0)
    instance = _one([key for key, vals in defines.items()
                     if re.fullmatch(r"DT_N_INST_(0|[1-9][0-9]*)_st_lsm6dsl", key)
                     for value in vals if value == sensor], "LSM6DSL instance")
    macro(instance)
    config = "lsm6dsl_config_" + instance.split("_")[3]
    evidence.update(node=fw["node"], bus=fw["bus"], expectedAddress=fw["address"],
                    headerAddress=addr, sensorSymbol=device, busSymbol=controller, configSymbol=config)
    if addr != fw["address"]:
        raise _Mismatch("生成头文件与 DTS 的传感器地址不一致")
    return device, controller, config


def _flash_symbol(elf, tab, name, size, function=False):
    symbol = _one(tab.get_symbol_by_name(name) or [], name)
    address, length = symbol["st_value"], symbol["st_size"]
    kind = "STT_FUNC" if function else "STT_OBJECT"
    if symbol["st_info"]["type"] != kind or not length or not isinstance(symbol["st_shndx"], int):
        raise _Unsupported(f"{name} 符号类型或大小无效")
    # ELF ARM encodes Thumb function pointers with bit zero set.
    start = address & ~1 if function else address
    section = elf.get_section(symbol["st_shndx"])
    delta = start - section["sh_addr"]
    offset = section["sh_offset"] + delta
    if (section["sh_type"] != "SHT_PROGBITS" or not section["sh_flags"] & 2
            or section["sh_flags"] & (1 | 0x800) or delta < 0 or delta + length > section["sh_size"]
            or offset + length > size or start + length > 0x100000
            or (function and (not address & 1 or not section["sh_flags"] & 4))):
        raise _Unsupported(f"{name} 不在有效的闪存节中")
    _one([seg for seg in elf.iter_segments() if seg["p_type"] == "PT_LOAD"
          and seg["p_vaddr"] == seg["p_paddr"] and seg["p_flags"] & 4
          and (not function or seg["p_flags"] & 1)
          and 0 <= start - seg["p_vaddr"] <= seg["p_filesz"] - length
          and offset == seg["p_offset"] + start - seg["p_vaddr"]], name + " PT_LOAD")
    return address, offset, length


def _attr(die, key):
    attr = die.attributes.get("DW_AT_" + key)
    return attr.value if attr is not None else None


def _type(die):
    typ = die.get_DIE_from_attribute("DW_AT_type")
    seen = set()
    while typ.tag in ("DW_TAG_const_type", "DW_TAG_typedef", "DW_TAG_volatile_type"):
        if typ.offset in seen:
            raise _Unsupported("DWARF 类型循环引用")
        seen.add(typ.offset)
        typ = typ.get_DIE_from_attribute("DW_AT_type")
    return typ


def _driver_types(elf, objects):
    if not elf.has_dwarf_info(strict=True):
        raise _Unsupported("ELF 缺少内嵌 DWARF")
    dwarf = elf.get_dwarf_info(follow_links=False)
    roots = (unit.get_top_DIE() for unit in dwarf.iter_CUs())
    cu = _one([top for top in roots
               if (_attr(top, "name") or b"").split(b"/")[-1] == b"lsm6dsl.c"], "lsm6dsl.c")
    matches = defaultdict(list)
    for var in cu.iter_children():
        if var.tag != "DW_TAG_variable" or _attr(var, "location") is None:
            continue
        decl = var
        if "DW_AT_specification" in var.attributes:
            decl = var.get_DIE_from_attribute("DW_AT_specification")
        name = (_attr(decl, "name") or b"").decode()
        if name in objects:
            addr, _, size = objects[name]
            # Fixed address expression: DW_OP_addr followed by the 32-bit VMA.
            location = var.attributes["DW_AT_location"]
            if (location.form != "DW_FORM_exprloc"
                    or bytes(location.value) != b"\x03" + addr.to_bytes(4, "little")):
                raise _Unsupported(f"{name} DWARF 地址与符号不一致")
            typ = _type(decl)
            if typ.tag != "DW_TAG_structure_type" or _attr(typ, "byte_size") != size:
                raise _Unsupported(f"{name} DWARF 类型与符号大小不一致")
            matches[name].append(typ)
    return [_one(matches[name], name + " DWARF") for name in objects]


def _field(data, typ, path, pointer=True):
    offset = 0
    for name in path.split("."):
        member = _one([m for m in typ.iter_children() if m.tag == "DW_TAG_member"
                       and _attr(m, "name") == name.encode()], path)
        pos = _attr(member, "data_member_location")
        if typ.tag == "DW_TAG_union_type" and pos is None:
            pos = 0
        child = _type(member)
        length = _attr(child, "byte_size")
        if (not isinstance(pos, int) or pos < 0 or not isinstance(length, int)
                or pos + length > _attr(typ, "byte_size") or _attr(member, "bit_size") is not None):
            raise _Unsupported(f"{path} 的 DWARF 成员布局无效")
        offset += pos
        typ = child
    required = ("DW_TAG_pointer_type", 4) if pointer else ("DW_TAG_base_type", 2)
    if (typ.tag, length) != required:
        raise _Unsupported(f"{path} 的 DWARF 成员类型无效")
    return int.from_bytes(data[offset:offset + length], "little")


def check_linked_sensor(elf_bytes: bytes, header_bytes: bytes, fw: dict) -> dict:
    """Check device.config, bus_init and bus_cfg.i2c using linked variable types."""
    evidence = {}
    status = "unknown"
    try:
        from elftools.elf.elffile import ELFFile
    except ImportError:
        message = "读取 ELF 需要可选依赖 pyelftools"
    else:
        try:
            device, bus, config = _bindings(header_bytes, fw, evidence)
            elf = ELFFile(BytesIO(elf_bytes))
            if (elf.elfclass != 32 or not elf.little_endian or elf["e_machine"] != "EM_ARM"
                    or elf["e_type"] != "ET_EXEC"):
                raise _Unsupported("需要 32 位小端 ARM 可执行 ELF")
            tab = elf.get_section_by_name(".symtab")
            if not tab or tab["sh_type"] != "SHT_SYMTAB":
                raise _Unsupported("ELF 缺少符号表")
            objects = {name: _flash_symbol(elf, tab, name, len(elf_bytes)) for name in (device, config)}
            dev_type, cfg_type = _driver_types(elf, objects)
            _, start, size = objects[device]
            config_addr = _field(elf_bytes[start:start + size], dev_type, "config")
            evidence.update(configPointer=config_addr, expectedConfigPointer=objects[config][0])
            if config_addr != objects[config][0]:
                raise _Mismatch("链接设备的 config 指针与传感器实例不一致")
            _, start, size = objects[config]
            data = elf_bytes[start:start + size]
            backend = _field(data, cfg_type, "bus_init")
            expected_backend = _flash_symbol(elf, tab, "lsm6dsl_i2c_init", len(elf_bytes), True)[0]
            evidence.update(backendPointer=backend, expectedBackendPointer=expected_backend)
            if backend != expected_backend:
                raise _Mismatch("传感器配置未选择 lsm6dsl_i2c_init")
            expected_bus = _flash_symbol(elf, tab, bus, len(elf_bytes))[0]
            bus_addr = _field(data, cfg_type, "bus_cfg.i2c.bus")
            address = _field(data, cfg_type, "bus_cfg.i2c.addr", pointer=False)
            evidence.update(busPointer=bus_addr, expectedBusPointer=expected_bus, actualAddress=address)
            if bus_addr != expected_bus or address != fw["address"]:
                raise _Mismatch("链接传感器配置的 I2C 总线或地址与 DTS 不一致")
            status, message = "pass", "链接传感器实例的 I2C 后端、总线和地址与构建声明一致"
        except _Mismatch as exc:
            status, message = "fail", str(exc)
        except _Unsupported as exc:
            message = str(exc)
        except Exception as exc:
            message = f"无法解析传感器构建证据（{type(exc).__name__}）"
    return {"id": "FW-LINKED-SENSOR", "status": status, "message": message, "evidence": evidence}
