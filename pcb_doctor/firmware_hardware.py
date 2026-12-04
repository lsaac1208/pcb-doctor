"""KiCad evidence for the Seeed XIAO nRF52840 Sense v1.1 parts U1, U3, R14, and R15.

The four parts are bound to the symbol UUIDs in the published v1.1 schematic.
Pad functions are checked against that package profile, so a source file cannot
silently swap which physical pad carries which function. Population is True
when the part is fitted, False when DNP is recorded, and None when the only
evidence is exclude-from-BOM.
"""

from pathlib import Path

from . import EvidenceError
from .firmware_check import _read_input


_LIB = "Seeed Studio XIAO nRF52840 v1.1-eagle-import"
_FP = "Seeed Studio XIAO nRF52840 v1.1"
_ORDER = ("U1", "U3", "R14", "R15")
_NON_ELECTRICAL = {"np_thru_hole", "mechanical"}
_TRUE = {"yes", "true", "1", "dnp"}
_FALSE = {"no", "false", "0", ""}

# Pin maps are the aQFN73 / LGA-14 / 0201 packages in the v1.1 eagle-import
# library. Names are unique per part, so a swapped pair cannot match.
_U1_PADS = {
    "A8": "P0.31/AIN7@A8",
    "B1": "VDD@B1",
    "B3": "DCC@B3",
    "B5": "DEC4@B5",
    "B7": "VSS@B7",
    "B9": "P0.30/AIN6@B9",
    "C1": "DEC1@C1",
    "D2": "P0.00/XL1@D2",
    "F2": "P0.01/XL2@F2",
    "G1": "P0.26@G1",
    "H2": "P0.27@H2",
    "J1": "P0.04/AIN2@J1",
    "K2": "P0.05/AIN3@K2",
    "L1": "P0.06@L1",
    "M2": "P0.07@M2",
    "N1": "P0.08@N1",
    "P2": "P1.08@P2",
    "R1": "P1.09@R1",
    "T2": "P0.11@T2",
    "U1": "P0.12@U1",
    "W1": "VDD@W1",
    "Y2": "VDDH@Y2",
    "A10": "P0.29/AIN5@A10",
    "A12": "P0.02/AIN0@A12",
    "A14": "P1.15@A14",
    "A16": "P1.13@A16",
    "A18": "DEC2@A18",
    "A20": "P1.10@A20",
    "A22": "VDD@A22",
    "A23": "XC2@A23",
    "AB2": "DCCH@AB2",
    "AC5": "DECUSB@AC5",
    "AC9": "P0.14@AC9",
    "AD2": "VBUS@AD2",
    "AD4": "D-@AD4",
    "AD6": "D+@AD6",
    "AD8": "P0.13@AD8",
    "B11": "P0.28/AIN4@B11",
    "B13": "P0.03/AIN1@B13",
    "B15": "P1.14@B15",
    "B17": "P1.12@B17",
    "B19": "P1.11@B19",
    "B24": "XC1@B24",
    "D23": "DEC3@D23",
    "E24": "DEC6@E24",
    "F23": "VSS_PA@F23",
    "G74": "VSS_PAD",
    "H23": "ANT@H23",
    "J24": "P0.10/NFC2@J24",
    "L24": "P0.09/NFC1@L24",
    "N24": "DEC5@N24",
    "P23": "P1.07@P23",
    "R24": "P1.06@R24",
    "T23": "P1.05@T23",
    "U24": "P1.04@U24",
    "V23": "P1.03@V23",
    "W24": "P1.02@W24",
    "Y23": "P1.01@Y23",
    "AA24": "SWDCLK@AA24",
    "AC11": "P0.16@AC11",
    "AC13": "P0.18/RESET@AC13",
    "AC15": "P0.19@AC15",
    "AC17": "P0.21@AC17",
    "AC19": "P0.23@AC19",
    "AC21": "P0.25@AC21",
    "AC24": "SWDIO@AC24",
    "AD10": "P0.15@AD10",
    "AD12": "P0.17@AD12",
    "AD14": "VDD@AD14",
    "AD16": "P0.20@AD16",
    "AD18": "P0.22@AD18",
    "AD20": "P0.24@AD20",
    "AD22": "P1.00@AD22",
    "AD23": "VDD@AD23",
}
_U3_PADS = {
    "1": "SDO/DA0",
    "2": "SDX",
    "3": "SCX",
    "4": "INT1",
    "5": "VDDIO",
    "6": "GND@1",
    "7": "GND@2",
    "8": "VDD",
    "9": "INT2",
    "10": "NC@1",
    "11": "NC@2",
    "12": "CS",
    "13": "SCL",
    "14": "SDA",
}
_R_PADS = {"1": "1", "2": "2"}

_PARTS = {
    "U1": {
        "uuid": "7f49a828-caf5-41d5-b0bf-c314b7c71530",
        "lib_id": _LIB + ":NRF52840_QF",
        "value": "NRF52840_QF",
        "footprint": _FP + ":AQFN50P700X700X85_HS-74N",
        "pads": _U1_PADS,
    },
    "U3": {
        "uuid": "fb21418c-2345-497b-b041-539513330a1a",
        "lib_id": _LIB + ":SENSOR-LSM6DS3TR-C",
        "value": "LSM6DS3TR-C",
        "footprint": _FP + ":LGA14-0.5-2.5X3X0.86MM",
        "pads": _U3_PADS,
    },
    "R14": {
        "uuid": "7c2ba010-7723-4ab0-b973-776d7484934c",
        "lib_id": _LIB + ":R-0201",
        "value": None,
        "footprint": _FP + ":R0201",
        "pads": _R_PADS,
    },
    "R15": {
        "uuid": "d088a804-645e-4f6b-bcba-afc1ac6e2d6f",
        "lib_id": _LIB + ":R-0201",
        "value": None,
        "footprint": _FP + ":R0201",
        "pads": _R_PADS,
    },
}
_BY_UUID = {part["uuid"]: ref for ref, part in _PARTS.items()}


class _Parser:
    """KiCad s-expression reader. Quoted text stays text; bare integers are ints."""

    def __init__(self, text):
        self.text = text
        self.n = len(text)
        self.i = 0
        self.line = 1

    def parse(self):
        self._skip()
        if self.i >= self.n:
            self._fail("空文件")
        node = self._node()
        self._skip()
        if self.i < self.n:
            self._fail("文件末尾有多余内容")
        return node

    def _fail(self, message):
        raise ValueError(f"第 {self.line} 行：{message}")

    def _skip(self):
        text, n = self.text, self.n
        i = self.i
        while i < n:
            char = text[i]
            if char in " \t\r":
                i += 1
                continue
            if char == "\n":
                self.line += 1
                i += 1
                continue
            if char == ";":
                newline = text.find("\n", i)
                if newline < 0:
                    i = n
                    break
                self.line += 1
                i = newline + 1
                continue
            break
        self.i = i

    def _node(self):
        self._skip()
        if self.i >= self.n:
            self._fail("意外结束")
        char = self.text[self.i]
        if char == "(":
            self.i += 1
            items = []
            while True:
                self._skip()
                if self.i >= self.n:
                    self._fail("括号未闭合")
                if self.text[self.i] == ")":
                    self.i += 1
                    return items
                items.append(self._node())
        if char == ")":
            self._fail("多余的右括号")
        if char == '"':
            return self._string()
        if char == "|":
            return self._pipe()
        return self._atom()

    def _string(self):
        self.i += 1
        chars = []
        escapes = {"n": "\n", "t": "\t", "r": "\r", '"': '"', "\\": "\\"}
        while self.i < self.n:
            char = self.text[self.i]
            if char == '"':
                self.i += 1
                return "".join(chars)
            if char == "\\":
                self.i += 1
                if self.i >= self.n:
                    self._fail("未闭合的字符串")
                chars.append(escapes.get(self.text[self.i], self.text[self.i]))
                self.i += 1
                continue
            if char == "\n":
                self.line += 1
            chars.append(char)
            self.i += 1
        self._fail("未闭合的字符串")

    def _pipe(self):
        end = self.text.find("|", self.i + 1)
        if end < 0:
            self._fail("未闭合的原始字符串")
        chunk = self.text[self.i + 1:end]
        self.line += chunk.count("\n")
        self.i = end + 1
        return chunk

    def _atom(self):
        start = self.i
        text, n = self.text, self.n
        while self.i < n and text[self.i] not in " \t\r\n();\"":
            self.i += 1
        if self.i == start:
            self._fail("无法识别的记号")
        token = text[start:self.i]
        if token.isdigit() or (len(token) > 1 and token[0] == "-" and token[1:].isdigit()):
            return int(token)
        return token


def _read_text(path, read_input):
    file_path = Path(path)
    try:
        if not file_path.is_file():
            raise EvidenceError(f"找不到 KiCad 文件：{file_path.name}")
        return read_input(file_path).decode("utf-8-sig")
    except EvidenceError:
        raise
    except (OSError, UnicodeError) as exc:
        raise EvidenceError(f"无法读取 KiCad 文件：{file_path.name}") from exc


def _load(path, expect, read_input):
    try:
        tree = _Parser(_read_text(path, read_input)).parse()
    except ValueError as exc:
        raise EvidenceError(f"KiCad 文件格式无效：{Path(path).name}（{exc}）") from exc
    if not isinstance(tree, list) or not tree or tree[0] != expect:
        raise EvidenceError(f"{Path(path).name} 不是 {expect} 文件")
    return tree


def _children(node, name):
    return [child for child in node[1:] if isinstance(child, list) and child and child[0] == name]


def _text(value, label):
    if isinstance(value, str):
        return value
    if type(value) is int:
        return str(value)
    raise EvidenceError(f"{label}格式无效")


def _properties(node):
    found = {}
    for child in _children(node, "property"):
        if len(child) < 3 or not isinstance(child[1], str):
            raise EvidenceError("属性格式无效")
        key = child[1]
        if key in found and key in {"Reference", "Value", "Footprint", "Sheetfile"}:
            raise EvidenceError(f"属性 {key} 重复")
        found[key] = _text(child[2], f"属性 {key} ")
    return found


def _peek(node, name):
    for child in node[1:]:
        if isinstance(child, list) and len(child) > 2 and child[0] == "property" and child[1] == name:
            return child[2] if isinstance(child[2], str) else None
    return None


def _one_text(node, name, label):
    found = _children(node, name)
    if len(found) != 1 or len(found[0]) < 2:
        raise EvidenceError(f"{label}缺少 {name}")
    return _text(found[0][1], f"{label}的 {name} ")


def _flag(node, name):
    found = _children(node, name)
    if not found:
        return None
    if len(found) != 1 or len(found[0]) < 2 or found[0][1] not in ("yes", "no"):
        raise EvidenceError(f"装配标志 {name} 无效")
    return found[0][1] == "yes"


def _prop_bool(props, *names):
    wanted = {name.lower() for name in names}
    found = None
    for key, value in props.items():
        if key.lower() not in wanted:
            continue
        token = value.strip().lower()
        if token in _TRUE:
            bit = True
        elif token in _FALSE:
            bit = False
        else:
            raise EvidenceError(f"无法识别的装配标志 {key}")
        if found is not None and found is not bit:
            raise EvidenceError(f"装配标志 {key} 重复且不一致")
        found = bit
    return found


def _lib_pins(lib):
    pins = {}

    def walk(node):
        if not isinstance(node, list) or not node:
            return
        if node[0] == "pin":
            name = number = None
            for child in node[1:]:
                if not isinstance(child, list) or not child:
                    continue
                if child[0] == "name" and len(child) > 1:
                    name = _text(child[1], "引脚名")
                elif child[0] == "number" and len(child) > 1:
                    number = _text(child[1], "引脚号")
            if not name or not number:
                raise EvidenceError("符号引脚缺少名称或编号")
            if number in pins:
                raise EvidenceError(f"符号引脚 {number} 重复")
            pins[number] = name
            return
        for child in node[1:]:
            walk(child)

    walk(lib)
    return pins


def _libraries(tree):
    libraries = {}
    for child in _children(tree, "lib_symbols"):
        for symbol in child[1:]:
            if not (isinstance(symbol, list) and symbol and symbol[0] == "symbol" and len(symbol) > 1):
                continue
            if not isinstance(symbol[1], str):
                continue
            if symbol[1] in libraries:
                raise EvidenceError(f"原理图符号库重复：{symbol[1]}")
            libraries[symbol[1]] = symbol
    return libraries


def _instance_links(symbol):
    links = []

    def walk(node):
        if not isinstance(node, list) or not node:
            return
        if node[0] == "path" and len(node) > 1 and isinstance(node[1], str):
            reference = None
            for child in node[2:]:
                if isinstance(child, list) and len(child) > 1 and child[0] == "reference":
                    reference = child[1] if isinstance(child[1], str) else None
            links.append((node[1], reference))
        for child in node[1:]:
            walk(child)

    for child in _children(symbol, "instances"):
        walk(child)
    return links


def _instance_pins(symbol):
    numbers = []
    for pin in _children(symbol, "pin"):
        if len(pin) < 2:
            raise EvidenceError("原理图引脚编号无效")
        numbers.append(_text(pin[1], "原理图引脚编号"))
    if len(numbers) != len(set(numbers)):
        raise EvidenceError("原理图引脚编号重复")
    return numbers


def _placed_symbols(tree):
    found = []

    def walk(node):
        if not isinstance(node, list) or not node:
            return
        if node[0] == "lib_symbols":
            return
        if node[0] == "symbol" and len(node) > 1 and not isinstance(node[1], str):
            found.append(node)
            return
        for child in node[1:]:
            walk(child)

    walk(tree)
    return found


def _symbol_record(node, libraries):
    ref = _peek(node, "Reference")
    uuid_nodes = _children(node, "uuid")
    uuid = uuid_nodes[0][1].lower() if len(uuid_nodes) == 1 and isinstance(uuid_nodes[0][1], str) else None
    if ref not in _PARTS and uuid not in _BY_UUID:
        return None
    props = _properties(node)
    ref = props.get("Reference")
    uuid = _one_text(node, "uuid", ref or "符号").lower()
    if not ref:
        raise EvidenceError("目标符号缺少位号")
    lib_id = _one_text(node, "lib_id", ref)
    library = libraries.get(lib_id)
    if library is None:
        raise EvidenceError(f"{ref} 的符号库 {lib_id} 不在原理图中")
    links = _instance_links(node)
    if not links:
        raise EvidenceError(f"{ref} 的原理图符号缺少实例路径")
    for _path, instance_ref in links:
        if instance_ref is not None and instance_ref != ref:
            raise EvidenceError(f"{ref} 的实例位号不一致")
    exclude = _prop_bool(props, "exclude_from_bom")
    in_bom = _flag(node, "in_bom")
    if exclude is True and in_bom is True:
        raise EvidenceError(f"{ref} 的原理图 BOM 排除标志互相矛盾")
    if exclude is True and in_bom is None:
        in_bom = False
    return {
        "ref": ref,
        "uuid": uuid,
        "value": props.get("Value", ""),
        "footprint": props.get("Footprint", ""),
        "lib_id": lib_id,
        "pins": _lib_pins(library),
        "instance_pins": _instance_pins(node),
        "instance_paths": [path for path, _ref in links],
        "in_bom": in_bom,
        "on_board": _flag(node, "on_board"),
        "dnp": _flag(node, "dnp"),
        "dnp_prop": _prop_bool(props, "dnp"),
    }


def _sheet_paths(tree, directory):
    paths = []
    for sheet in tree[1:]:
        if not (isinstance(sheet, list) and sheet and sheet[0] == "sheet"):
            continue
        name = _properties(sheet).get("Sheetfile")
        if not name:
            continue
        paths.append(directory / name)
    return paths


def _load_symbols(schematic_path, read_input):
    pending = [Path(schematic_path)]
    seen = {}
    symbols = []
    while pending:
        path = pending.pop()
        try:
            key = path.resolve()
        except (OSError, RuntimeError) as exc:
            raise EvidenceError(f"无法读取 KiCad 文件：{path.name}") from exc
        if key in seen:
            continue
        if len(seen) >= 8:
            raise EvidenceError("原理图子图过多")
        seen[key] = path
        tree = _load(path, "kicad_sch", read_input)
        libraries = _libraries(tree)
        for node in _placed_symbols(tree):
            record = _symbol_record(node, libraries)
            if record is not None:
                symbols.append(record)
        for sheet in _sheet_paths(tree, path.parent):
            if not sheet.is_file():
                raise EvidenceError(f"找不到原理图子图：{sheet.name}")
            pending.append(sheet)
    return symbols, list(seen.values())


def _pad_record(node):
    if len(node) < 2:
        raise EvidenceError("PCB 焊盘编号无效")
    number = _text(node[1], "PCB 焊盘编号")
    if not number:
        raise EvidenceError("PCB 焊盘编号无效")
    pad_type = node[2] if len(node) > 2 and isinstance(node[2], str) else ""
    layers = []
    for layers_node in _children(node, "layers"):
        layers.extend(_text(item, "焊盘层") for item in layers_node[1:])
    nets = _children(node, "net")
    if len(nets) > 1:
        raise EvidenceError(f"焊盘 {number} 对应多个网络")
    if nets:
        if len(nets[0]) < 3 or type(nets[0][1]) is not int:
            raise EvidenceError(f"焊盘 {number} 的网络编号无效")
        net = (nets[0][1], _text(nets[0][2], f"焊盘 {number} 的网络名"))
    else:
        net = None
    functions = _children(node, "pinfunction")
    if len(functions) > 1:
        raise EvidenceError(f"焊盘 {number} 的功能重复")
    function = _text(functions[0][1], f"焊盘 {number} 的功能") if functions else None
    return {"number": number, "type": pad_type, "layers": layers, "net": net, "function": function}


def _electrical(pad):
    if pad["type"].lower() in _NON_ELECTRICAL:
        return False
    if not pad["layers"]:
        return True
    return any(layer == "*.Cu" or layer.endswith(".Cu") for layer in pad["layers"])


def _path_terminal(path, label):
    if not isinstance(path, str) or not path.strip():
        raise EvidenceError(f"{label}缺少原理图路径")
    parts = [part for part in path.split("/") if part]
    if not parts:
        raise EvidenceError(f"{label}的原理图路径无效")
    prefix = "/" + "/".join(parts[:-1]) if len(parts) > 1 else ""
    return parts[-1].lower(), prefix


def _footprint_record(node):
    if len(node) < 2 or not isinstance(node[1], str):
        raise EvidenceError("PCB 封装名称无效")
    ref = _peek(node, "Reference")
    path_nodes = _children(node, "path")
    terminal = prefix = None
    if len(path_nodes) == 1 and len(path_nodes[0]) > 1 and isinstance(path_nodes[0][1], str):
        terminal, prefix = _path_terminal(path_nodes[0][1], ref or "封装")
    elif len(path_nodes) > 1:
        raise EvidenceError(f"{ref or '封装'} 的原理图路径重复")
    if ref not in _PARTS and terminal not in _BY_UUID:
        return None
    props = _properties(node)
    ref = props.get("Reference")
    if not ref:
        raise EvidenceError("目标封装缺少位号")
    if len(path_nodes) != 1:
        raise EvidenceError(f"{ref} 的 PCB 路径没有落到原理图符号")
    terminal, prefix = _path_terminal(path_nodes[0][1], ref)
    attr_nodes = _children(node, "attr")
    if len(attr_nodes) > 1:
        raise EvidenceError(f"{ref} 的 PCB 装配属性重复")
    attr = None
    if attr_nodes:
        attr = [_text(token, f"{ref} 的装配属性").lower() for token in attr_nodes[0][1:]]
    pads = [_pad_record(pad) for pad in _children(node, "pad")]
    numbers = [pad["number"] for pad in pads]
    if len(numbers) != len(set(numbers)):
        duplicated = sorted({number for number in numbers if numbers.count(number) > 1})
        raise EvidenceError(f"{ref} 的焊盘 {','.join(duplicated)} 重复")
    return {
        "ref": ref,
        "uuid": terminal,
        "prefix": prefix,
        "value": props.get("Value", ""),
        "footprint": node[1],
        "attr": attr,
        "pads": {pad["number"]: pad for pad in pads},
        "dnp_prop": _prop_bool(props, "dnp"),
        "exclude_prop": _prop_bool(props, "exclude_from_bom", "board_only"),
    }


def _footprints(tree):
    records = []
    for child in tree[1:]:
        if isinstance(child, list) and child and child[0] == "footprint":
            record = _footprint_record(child)
            if record is not None:
                records.append(record)
    return records


def _net_table(tree):
    table = {}
    for child in tree[1:]:
        if not (isinstance(child, list) and child and child[0] == "net"):
            continue
        if len(child) < 3 or type(child[1]) is not int:
            raise EvidenceError("PCB 网络表项无效")
        name = _text(child[2], "网络名")
        if child[1] in table:
            raise EvidenceError(f"PCB 网络编号 {child[1]} 重复")
        table[child[1]] = name
    if not table:
        raise EvidenceError("PCB 缺少网络表")
    return table


def _unique(records, ref, uuid, kind):
    by_uuid = [item for item in records if item["uuid"] == uuid]
    by_ref = [item for item in records if item["ref"] == ref]
    if not by_uuid:
        raise EvidenceError(f"找不到 {ref} 的 v1.1 {kind}")
    if len(by_uuid) > 1:
        raise EvidenceError(f"{ref} 的 {kind} UUID 重复")
    if by_ref != by_uuid:
        raise EvidenceError(f"{ref} 的位号与 v1.1 符号 UUID 不一致")
    return by_uuid[0]


def _check_path(ref, symbol, board):
    if board["uuid"] != symbol["uuid"]:
        raise EvidenceError(f"{ref} 的 PCB 路径没有落到原理图符号")
    prefix = board["prefix"]
    if prefix and not any(path.endswith(prefix) for path in symbol["instance_paths"]):
        raise EvidenceError(f"{ref} 的 PCB 路径没有落到原理图符号")


def _diff_pads(ref, actual, expected):
    bad = [number for number, function in expected.items() if actual.get(number) != function]
    extra = sorted(set(actual) - set(expected))
    shown = ",".join(bad or extra or ["?"])
    raise EvidenceError(f"{ref} 的焊盘 {shown} 功能与 v1.1 封装不符")


def _check_identity(ref, spec, symbol, board):
    if symbol["value"] != board["value"]:
        raise EvidenceError(f"{ref} 的原理图与 PCB 值不一致")
    if symbol["footprint"] != board["footprint"]:
        raise EvidenceError(f"{ref} 的原理图与 PCB 封装不一致")
    if symbol["lib_id"] != spec["lib_id"] or symbol["footprint"] != spec["footprint"]:
        raise EvidenceError(f"{ref} 的封装或符号与 Seeed XIAO nRF52840 Sense v1.1 不一致")
    if spec["value"] is not None and symbol["value"] != spec["value"]:
        raise EvidenceError(f"{ref} 不是 Seeed XIAO nRF52840 Sense v1.1 的已知器件")
    if not symbol["value"]:
        raise EvidenceError(f"{ref} 缺少值")
    if symbol["pins"] != spec["pads"]:
        _diff_pads(ref, symbol["pins"], spec["pads"])
    if set(symbol["instance_pins"]) != set(spec["pads"]):
        raise EvidenceError(f"{ref} 的原理图引脚缺失或重复")


def _pad_map(ref, spec, board, nets):
    pads = {}
    for number, pad in board["pads"].items():
        electrical = _electrical(pad)
        if number not in spec["pads"]:
            if electrical:
                raise EvidenceError(f"{ref} 的多余电气焊盘 {number}")
            continue
        if not electrical:
            raise EvidenceError(f"{ref} 的焊盘 {number} 不是电气焊盘")
        if pad["function"] != spec["pads"][number]:
            raise EvidenceError(f"{ref} 的焊盘 {number} 功能与 v1.1 封装不符")
        if pad["net"] is None:
            net_id, net_name = 0, ""
        else:
            net_id, net_name = pad["net"]
        if net_id not in nets or nets[net_id] != net_name:
            raise EvidenceError(f"{ref} 的焊盘 {number} 网络 {net_id} 与 PCB 网络表不一致")
        pads[number] = {"function": spec["pads"][number], "net": net_id, "name": nets[net_id]}
    missing = [number for number in spec["pads"] if number not in pads]
    if missing:
        raise EvidenceError(f"{ref} 的焊盘 {','.join(missing)} 缺失")
    return pads


def _fitted(ref, symbol, board):
    """DNP is not fitted. exclude-from-BOM alone stays unknown (None)."""
    sch_dnp = symbol["dnp"]
    if symbol["dnp_prop"] is not None and sch_dnp is not None and symbol["dnp_prop"] is not sch_dnp:
        raise EvidenceError(f"{ref} 的原理图 DNP 标志互相矛盾")
    if sch_dnp is None:
        sch_dnp = symbol["dnp_prop"]
    sch_in_bom = symbol["in_bom"]
    tokens = board["attr"]
    attr_present = tokens is not None
    token_set = set(tokens or [])
    if board["dnp_prop"] is True and attr_present and "dnp" not in token_set:
        raise EvidenceError(f"{ref} 的 PCB DNP 标志互相矛盾")
    if board["dnp_prop"] is False and "dnp" in token_set:
        raise EvidenceError(f"{ref} 的 PCB DNP 标志互相矛盾")
    pcb_dnp = ("dnp" in token_set) or board["dnp_prop"] is True
    pcb_explicit_not_dnp = attr_present and not pcb_dnp
    pcb_exclude = (
        "exclude_from_bom" in token_set or "board_only" in token_set or board["exclude_prop"] is True
    )
    if board["exclude_prop"] is False and ("exclude_from_bom" in token_set or "board_only" in token_set):
        raise EvidenceError(f"{ref} 的 PCB BOM 排除标志互相矛盾")
    if symbol["on_board"] is False:
        raise EvidenceError(f"{ref} 已在 PCB 上，但原理图 on_board 为否")
    if sch_dnp is True and pcb_explicit_not_dnp:
        raise EvidenceError(f"{ref} 的 DNP 标志在原理图与 PCB 上不一致")
    if sch_dnp is False and pcb_dnp:
        raise EvidenceError(f"{ref} 的 DNP 标志在原理图与 PCB 上不一致")
    if sch_in_bom is True and pcb_exclude:
        raise EvidenceError(f"{ref} 的 BOM 排除标志在原理图与 PCB 上不一致")
    if sch_in_bom is False and attr_present and not pcb_exclude and not pcb_dnp:
        raise EvidenceError(f"{ref} 的 BOM 排除标志在原理图与 PCB 上不一致")
    if sch_dnp is True or pcb_dnp:
        return False
    if sch_in_bom is False or pcb_exclude:
        return None
    if sch_in_bom is True and symbol["on_board"] is not False:
        return True
    return None


def _assemble(ref, symbols, footprints, nets):
    spec = _PARTS[ref]
    symbol = _unique(symbols, ref, spec["uuid"], "原理图")
    board = _unique(footprints, ref, spec["uuid"], "PCB")
    _check_path(ref, symbol, board)
    _check_identity(ref, spec, symbol, board)
    return {
        "value": symbol["value"],
        "footprint": symbol["footprint"],
        "fitted": _fitted(ref, symbol, board),
        "pads": _pad_map(ref, spec, board, nets),
    }


def read_sense_hardware(pcb_path, schematic_path):
    """Return U1, U3, R14, and R15 from a Sense v1.1 KiCad board and schematic.

    `schematic_path` may be the root sheet or the sheet that contains the parts.
    Each pad maps its number to ``function``, integer ``net``, and net ``name``.
    ``fitted`` is True, False for DNP, or None when exclude-from-BOM is the only
    population evidence. Resistor values are the strings stored on the board.
    """
    hardware, _ = read_sense_hardware_with_files(pcb_path, schematic_path)
    return hardware


def read_sense_hardware_with_files(pcb_path, schematic_path, *, read_input=_read_input) -> tuple[dict, list[Path]]:
    """Return the hardware and the paths of the root schematic and all its sheets."""
    board = _load(pcb_path, "kicad_pcb", read_input)
    symbols, sheets = _load_symbols(schematic_path, read_input)
    footprints = _footprints(board)
    nets = _net_table(board)
    return {ref: _assemble(ref, symbols, footprints, nets) for ref in _ORDER}, sheets
