"""Cross-check a Zephyr XIAO Sense TWIM pin table against its complete raw image."""

from io import BytesIO
import re
import struct


class _Unsupported(ValueError):
    """The supplied artifacts cannot establish the mapping."""


class _Mismatch(ValueError):
    """Two decoded pieces of evidence contradict each other."""


def _state_symbol(header, bus, evidence):
    # Match the literal path emitted by gen_defines.py. Recreating Zephyr's
    # identifier escaping from the DTS path alone would allow collisions.
    header = re.sub(r"/\*.*?\*/", "", header.decode("utf-8"), flags=re.S)
    defines = re.findall(r"^#define[ \t]+(DT_N\w*)[ \t]+([^\r\n]+)", header, re.M)
    nodes = [key[:-5] for key, value in defines if key.endswith("_PATH") and value.strip() == f'"{bus}"']
    if len(nodes) != 1:
        raise _Unsupported("生成头文件未唯一标识 DTS 总线路径")
    prefix = nodes[0]

    def macro(name):
        values = [value.strip() for key, value in defines if key == name]
        if len(values) != 1:
            raise _Unsupported(f"生成头文件缺少唯一的 {name}")
        return values[0]

    if (macro("DT_N_COMPAT_MATCHES_seeed_xiao_ble_sense") != "1"
            or macro(prefix + "_COMPAT_MATCHES_nordic_nrf_twim") != "1"):
        raise _Unsupported("头文件未标识 XIAO Sense 和 Nordic TWIM")
    ordinal = macro(prefix + "_ORD")
    index = macro(prefix + "_PINCTRL_NAME_default_IDX")
    if not all(re.fullmatch(r"0|[1-9][0-9]*", number) for number in (index, ordinal)):
        raise _Unsupported("设备序号或默认状态索引格式异常")
    if sum(key.endswith("_ORD") and value.strip() == ordinal for key, value in defines) != 1:
        raise _Unsupported("设备序号在头文件中不唯一")
    if macro(prefix + f"_PINCTRL_IDX_{index}_TOKEN") != "default":
        raise _Unsupported("默认状态索引与头文件中的状态名不符")
    symbol = f"__pinctrl_state_pins_{index}__device_dts_ord_{ordinal}"
    evidence.update(ordinal=int(ordinal), stateIndex=int(index), symbol=symbol)
    return symbol


def _verify_image(elf, data, binary, evidence):
    loads = sorted((s for s in elf.iter_segments() if s["p_type"] == "PT_LOAD" and s["p_filesz"]),
                   key=lambda s: s["p_paddr"])
    if not loads:
        raise _Unsupported("ELF 缺少含文件数据的加载段")
    base = end = loads[0]["p_paddr"]
    for seg in loads:
        start, size = seg["p_offset"], seg["p_filesz"]
        if seg["p_paddr"] != end or end + size > 0x100000:
            raise _Unsupported("加载段未连续覆盖 nRF52840 闪存地址区间")
        if start + size > len(data) or size > seg["p_memsz"]:
            raise _Unsupported("ELF 加载段超出文件或内存范围")
        end += size
    evidence.update(flashBase=base, imageSize=end - base, referenceSize=len(binary))
    if not binary:
        raise _Unsupported("缺少非空 zephyr.bin")
    # Zephyr emits the raw binary with objcopy --gap-fill 0xFF. Alignment
    # padding between sections can be zero inside the ELF PT_LOAD itself.
    sections = {seg["p_paddr"]: [] for seg in loads}
    for sec in elf.iter_sections():
        size = sec["sh_size"]
        if not sec["sh_flags"] & 2 or sec["sh_type"] == "SHT_NOBITS" or not size:
            continue
        offset = sec["sh_offset"]
        containers = [seg for seg in loads
                      if 0 <= offset - seg["p_offset"] <= seg["p_filesz"] - size
                      and sec["sh_addr"] - seg["p_vaddr"] == offset - seg["p_offset"]]
        if len(containers) != 1 or sec["sh_flags"] & 0x800:
            raise _Unsupported("已分配节无法唯一映射到加载段")
        sections[containers[0]["p_paddr"]].append((offset, size))

    image = bytearray(b"\xff") * (end - base)
    for seg in loads:
        start = cursor = seg["p_offset"]
        spans = sorted(sections[seg["p_paddr"]])
        if not spans or spans[0][0] != start:
            raise _Unsupported("加载段起点缺少已分配节")
        for offset, size in spans:
            if offset < cursor or any(data[cursor:offset]):
                raise _Unsupported("加载段含重叠节或非零的未映射数据")
            dest = seg["p_paddr"] - base + offset - start
            image[dest:dest + size] = data[offset:offset + size]
            cursor = offset + size
        if cursor != start + seg["p_filesz"]:
            raise _Unsupported("加载段末尾缺少已分配节")
    if len(image) != len(binary):
        raise _Mismatch("zephyr.bin 的长度与 ELF 完整加载映像不符")
    if image != binary:
        raise _Mismatch("zephyr.bin 的内容与 ELF 完整加载映像不符")
    return loads


def _pin_table(elf, symbol, loads, evidence, file_size):
    tab = elf.get_section_by_name(".symtab")
    if (not tab or tab["sh_type"] != "SHT_SYMTAB" or tab["sh_entsize"] != 16
            or tab["sh_size"] % 16 or tab["sh_offset"] + tab["sh_size"] > file_size):
        raise _Unsupported("ELF 缺少完整的符号表")
    matches = tab.get_symbol_by_name(symbol)
    if not matches or len(matches) != 1:
        raise _Unsupported("ELF 缺少唯一的默认状态引脚表符号")
    sym = matches[0]
    addr, size, index = sym["st_value"], sym["st_size"], sym["st_shndx"]
    if (sym["st_info"]["type"] != "STT_OBJECT" or not isinstance(index, int)
            or index >= elf.num_sections() or not size or size % 4 or addr % 4):
        raise _Unsupported("引脚表符号的类型、节或字长无效")
    sec = elf.get_section(index)
    delta = addr - sec["sh_addr"]
    if (sec["sh_type"] != "SHT_PROGBITS" or not sec["sh_flags"] & 2
            or sec["sh_flags"] & (1 | 0x800) or delta < 0 or delta + size > sec["sh_size"]):
        raise _Unsupported("引脚表未完整位于只读的已分配数据节")
    file_offset = sec["sh_offset"] + delta
    candidates = [s for s in loads if s["p_flags"] & 4 and s["p_vaddr"] == s["p_paddr"]
                  and 0 <= addr - s["p_vaddr"] <= s["p_filesz"] - size
                  and file_offset == s["p_offset"] + addr - s["p_vaddr"]]
    if len(candidates) != 1:
        raise _Unsupported("引脚表的节地址和文件位置未映射到同一个闪存加载段")
    evidence.update(section=sec.name, symbolAddress=addr, binaryOffset=addr - evidence["flashBase"])
    return file_offset, size


def check_linked_pins(elf_bytes: bytes, header_bytes: bytes, reference_bin: bytes, fw: dict) -> dict:
    """Check build artifacts and the bus/SDA/SCL facts from read_sense_i2c."""
    evidence = {}
    status = "unknown"
    try:
        from elftools.elf.elffile import ELFFile
    except ImportError:
        message = "读取 ELF 需要可选依赖 pyelftools"
    else:
        try:
            bus = fw["bus"]
            expected = {key: fw[key] for key in ("sda", "scl")}
            if not all(re.fullmatch(r"P(?:0\.(?:[0-2][0-9]|3[01])|1\.(?:0[0-9]|1[0-5]))", pin)
                       for pin in expected.values()):
                raise _Unsupported("DTS 缺少有效的 nRF52840 SDA/SCL 引脚")
            evidence.update(bus=bus, expectedPins=expected)
            elf = ELFFile(BytesIO(elf_bytes))
            if (elf.elfclass != 32 or not elf.little_endian or elf["e_machine"] != "EM_ARM"
                    or elf["e_type"] != "ET_EXEC"):
                raise _Unsupported("需要 32 位小端 ARM 可执行 ELF")
            symbol = _state_symbol(header_bytes, bus, evidence)
            loads = _verify_image(elf, elf_bytes, reference_bin, evidence)
            start, size = _pin_table(elf, symbol, loads, evidence, len(elf_bytes))
            words = [word for (word,) in struct.iter_unpack("<I", elf_bytes[start:start + size])]
            evidence["words"] = [f"0x{word:08x}" for word in words]
            pins = {}
            for word in words:
                role = {11: "scl", 12: "sda"}.get(word >> 24)
                pin = word & 0x1ff
                # Bits 19..23 are unknown/reserved; bits 9..18 carry Nordic pull,
                # drive, low-power, and invert modifiers that must stay zero for
                # the plain default TWIM psels validated from DTS.
                if word & 0x00f80000:
                    raise _Unsupported("引脚表包含未知的 Nordic 编码位")
                if word & 0x0007fe00:
                    raise _Mismatch("链接引脚表包含非默认的 Nordic 电气配置位（pull/drive/low-power/invert），与 DTS 默认引脚字不符")
                if role is None or role in pins or pin >= 48:
                    raise _Mismatch("完整引脚表包含额外功能、重复功能或无效 GPIO")
                pins[role] = f"P{pin // 32}.{pin % 32:02d}"
            evidence["actualPins"] = pins
            if pins != expected or len(set(pins.values())) != 2:
                raise _Mismatch("链接引脚表的 SDA/SCL 与 DTS 声明不一致")
            status, message = "pass", "完整二进制与 ELF 加载映像一致，默认 TWIM 引脚与 DTS 一致"
        except _Mismatch as exc:
            status, message = "fail", str(exc)
        except _Unsupported as exc:
            message = str(exc)
        except Exception as exc:
            # pyelftools parses lazily. Corrupt string, symbol and section tables
            # can also raise struct/stream errors during later lookups.
            message = f"无法解析构建证据（{type(exc).__name__}）"
    return {"id": "FW-LINKED-PINS", "status": status, "message": message, "evidence": evidence}
