"""Compare native EasyEDA board contours and plated holes in the original coordinate frame."""

from collections import defaultdict, deque
import math
import re

from . import EvidenceError

MIL = 0.0254
TOLERANCE = 0.001  # mm, per coordinate or size
_FORMAT = re.compile(rb"%FSLAX(\d)(\d)Y\1\2\*%")
_LAYER = re.compile(rb"(?mi)^G04 Layer:\s*([^*\r\n]+)\*")
_MOVE = re.compile(rb"G0?([123])X([+-]?\d{1,12})Y([+-]?\d{1,12})"
                   rb"(?:I([+-]?\d{1,12})J([+-]?\d{1,12}))?D0?([12])\*")
_HIT = re.compile(rb"X([+-]?\d+\.\d+)Y([+-]?\d+\.\d+)(?:G85X([+-]?\d+\.\d+)Y([+-]?\d+\.\d+))?")


def layer_label(payload):
    match = _LAYER.search(payload[:65536])
    return match[1].decode("ascii", "replace").strip() if match else ""


def coordinate_scale(data):
    header = data[:65536]
    fmt = _FORMAT.search(header)
    if (not fmt or b"%MOMM*%" not in header or b"G04 EasyEDA Pro " not in header
            or b"Scale: 100 percent, Rotated: No, Reflected: No" not in header
            or data.count(b"%MO") != 1 or data.count(b"%FS") != 1):
        raise EvidenceError("缺少支持的嘉立创专业版原始毫米坐标格式")
    return 10 ** int(fmt[2])


_APERTURE = re.compile(rb"ADD(\d{2,6})([A-Za-z_.$][\w.$-]*)(?:,([+\-.\dX]+))?")
_OPERATION = re.compile(rb"(?:G0?([123]))?(?:X([+-]?\d{1,12}))?(?:Y([+-]?\d{1,12}))?"
                        rb"(?:I[+-]?\d{1,12}J[+-]?\d{1,12})?D0?([123])")


def _commands(data):
    """Keep extended commands (including multi-statement aperture macros) intact."""
    i = 0
    while i < len(data):
        if data[i] in b" \t\r\n":
            i += 1
            continue
        extended = data[i] == ord("%")
        end = data.find(b"%" if extended else b"*", i + 1)
        if end < 0:
            raise EvidenceError("Gerber 指令未结束")
        if extended:
            payload = data[i + 1:end].rstrip(b" \t\r\n")
            if not payload.endswith(b"*"):
                raise EvidenceError("Gerber 指令未结束")
            yield True, payload[:-1]
        else:
            yield False, data[i:end]
        i = end + 1


def _macro_value(expr, params):
    """Evaluate a pure Gerber macro arithmetic expression (+ - * / unary +/- and $n)."""
    tokens = re.findall(rb"\$\d+|(?:\d+(?:\.\d*)?|\.\d+)|[+\-*/()]|\S", expr.replace(b"x", b"*").replace(b"X", b"*"))
    if not tokens:
        raise ValueError("空宏表达式")
    pos = [0]

    def peek():
        return tokens[pos[0]] if pos[0] < len(tokens) else None

    def parse_expr():
        val = parse_term()
        while peek() in (b"+", b"-"):
            op = tokens[pos[0]]
            pos[0] += 1
            rhs = parse_term()
            val = val + rhs if op == b"+" else val - rhs
        return val

    def parse_term():
        val = parse_factor()
        while peek() in (b"*", b"/"):
            op = tokens[pos[0]]
            pos[0] += 1
            rhs = parse_factor()
            if op == b"*":
                val = val * rhs
            else:
                if rhs == 0:
                    raise ValueError("除以零")
                val = val / rhs
        return val

    def parse_factor():
        tok = peek()
        if tok == b"+":
            pos[0] += 1
            return parse_factor()
        if tok == b"-":
            pos[0] += 1
            return -parse_factor()
        if tok == b"(":
            pos[0] += 1
            val = parse_expr()
            if peek() != b")":
                raise ValueError("括号不闭合")
            pos[0] += 1
            return val
        if tok is not None and tok.startswith(b"$"):
            pos[0] += 1
            idx = int(tok[1:]) - 1
            return params[idx] if 0 <= idx < len(params) else 0.0
        if tok is not None and re.fullmatch(rb"\d+(?:\.\d*)?|\.\d+", tok):
            pos[0] += 1
            return float(tok)
        raise ValueError("不支持的宏表达式记号")

    result = parse_expr()
    if pos[0] != len(tokens) or not math.isfinite(result):
        raise ValueError("宏表达式未结束或非有限")
    return result


def _macro_has_area(primitives, params):
    for part in primitives:
        fields = [item.strip() for item in part.split(b",")]
        try:
            nums = [_macro_value(item, params) for item in fields]
        except ValueError:
            continue
        if not nums:
            continue
        code = int(nums[0])
        if code == 1 and len(nums) >= 5 and nums[1] != 0 and nums[2] > 0:
            return True
        if code in (2, 20) and len(nums) >= 7 and nums[1] != 0 and nums[2] > 0:
            return True
        if code in (21, 22) and len(nums) >= 6 and nums[1] != 0 and nums[2] > 0 and nums[3] > 0:
            return True
        if code == 5 and len(nums) >= 6 and nums[1] != 0 and nums[2] >= 3 and nums[5] > 0:
            return True
        if code == 4 and len(nums) >= 9 and nums[1] != 0:
            n_pts = int(nums[2])
            coords = nums[3:3 + 2 * (n_pts + 1)]
            if n_pts >= 3 and len(coords) >= 6:
                xs, ys = coords[0::2], coords[1::2]
                if max(xs) > min(xs) and max(ys) > min(ys):
                    return True
        if code in (6, 7) and len(nums) >= 4 and nums[3] > 0:
            return True
    return False


def _aperture_id(match, macros):
    identifier, shape, arguments = match.groups()
    values = arguments.split(b"X") if arguments else []
    if int(identifier) < 10 or any(not re.fullmatch(rb"[+-]?(?:\d+(?:\.\d*)?|\.\d+)", v) for v in values):
        raise EvidenceError("Gerber 光圈编号或参数无效")
    if shape not in macros:
        dimensions = {b"C": 1, b"R": 2, b"O": 2, b"P": 2}.get(shape)
        if (not dimensions or len(values) < dimensions
                or any(not 0 < float(v) < math.inf for v in values[:dimensions])):
            raise EvidenceError("Gerber 光圈类型或尺寸无效")
        nums = [float(v) for v in values]
        if shape == b"C" and len(nums) >= 2 and not 0 <= nums[1] < nums[0]:
            raise EvidenceError("Gerber 圆形光圈孔径无效")
        if shape in (b"R", b"O") and len(nums) >= 3 and not 0 <= nums[2] < min(nums[0], nums[1]):
            raise EvidenceError("Gerber 光圈孔径无效")
        if shape == b"P":
            if nums[1] < 3 or (len(nums) >= 4 and not 0 <= nums[3] < nums[0]):
                raise EvidenceError("Gerber 多边形光圈参数无效")
    elif not _macro_has_area(macros[shape], [float(v) for v in values]):
        raise EvidenceError("Gerber 光圈宏缺少有效正面积图元")
    return int(identifier)


def parse_gerber(data, *, collect_flashes=False, require_flash=False):
    """Validate absolute, dark RS-274X in order. Return distinct D03 locations in file units."""
    fmt = units = selected = region = drawn = flashed = ended = False
    apertures, macros, flashes = set(), {}, set()
    x = y = None
    for extended, cmd in _commands(data):
        if not extended and cmd.startswith(b"G04"):
            continue
        if ended:
            raise EvidenceError("Gerber 结束标记后仍有活动指令")
        if extended:
            if cmd.startswith(b"AM"):
                name, sep, body = cmd[2:].partition(b"*")
                # KiCad emits primitive-0 text comments and multi-line newlines inside macro definitions.
                primitives = [part.strip() for part in body.split(b"*") if part.strip() and not part.strip().startswith(b"0 ")]
                if (not sep or not primitives or not re.fullmatch(rb"[A-Za-z_.$][\w.$-]*", name)
                        or name in macros or name in (b"C", b"R", b"O", b"P")
                        or any(not re.fullmatch(rb"[\d$.,xX=+\-/()\s]+", part) for part in primitives)):
                    raise EvidenceError("Gerber 光圈宏无效或不受支持")
                macros[name] = primitives
                continue
            if b"*" in cmd:
                raise EvidenceError("Gerber 扩展指令含未支持的组合")
            if not fmt and re.fullmatch(rb"FS[LT]?AX\d\dY\d\d", cmd):
                fmt = True
            elif not units and cmd in (b"MOMM", b"MOIN"):
                units = True
            elif cmd.startswith(b"ADD"):
                match = _APERTURE.fullmatch(cmd)
                if not match:
                    raise EvidenceError("Gerber 光圈定义无效")
                aperture = _aperture_id(match, macros)
                if aperture in apertures:
                    raise EvidenceError("Gerber 光圈重复定义")
                apertures.add(aperture)
            elif (cmd in (b"LPD", b"IPPOS", b"ASAXBY")
                  or re.fullmatch(rb"OFA0(?:\.0+)?B0(?:\.0+)?|SFA1(?:\.0+)?B1(?:\.0+)?", cmd)
                  or cmd.startswith((b"TF.", b"TA.", b"TO.", b"TD", b"LN", b"IN"))):
                continue
            else:
                raise EvidenceError("Gerber 含未支持的极性、变换或扩展指令")
        elif cmd in (b"M02", b"M00"):
            ended = True
        elif cmd in (b"G01", b"G02", b"G03", b"G1", b"G2", b"G3", b"G74", b"G75", b"G90"):
            continue
        elif cmd in (b"G36", b"G37"):
            if region == (cmd == b"G36"):
                raise EvidenceError("Gerber 区域边界无效")
            region = not region
        elif re.fullmatch(rb"(?:G54)?D\d{2,6}", cmd):
            if int(cmd.split(b"D")[1]) not in apertures:
                raise EvidenceError("Gerber 使用未定义的光圈")
            selected = True
        else:
            move = _OPERATION.fullmatch(cmd)
            if not move or not (fmt and units) or not (move[2] or move[3]):
                raise EvidenceError("Gerber 指令或坐标格式不受支持")
            if move[2]:
                x = int(move[2])
            if move[3]:
                y = int(move[3])
            if x is None or y is None:
                raise EvidenceError("Gerber 起始坐标不完整")
            if move[4] == b"2":
                continue
            if not region and not selected:
                raise EvidenceError("Gerber 绘图前缺少光圈选择")
            drawn = True
            if move[4] == b"3":
                if region:
                    raise EvidenceError("Gerber 区域内不允许闪光")
                flashed = True
                if collect_flashes:
                    flashes.add((x, y))
    if require_flash and not flashed:
        raise EvidenceError("外层铜没有有效 D03 闪光")
    if not ended or region or not drawn:
        raise EvidenceError("Gerber 缺少图形、区域未闭合或缺少结束标记")
    return flashes


def _finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise EvidenceError("板框或钻孔数据含无效数值")
    return value


def _arc_edge(a, sweep, b):
    if not 0 < abs(sweep) < 360 or a == b:
        raise EvidenceError("PCB 板框圆弧参数无效")
    # The signed offset from the chord midpoint is half the chord times cot(theta/2).
    if math.isclose(abs(sweep), 180.0, rel_tol=0.0, abs_tol=1e-9):
        cot = 0.0
    else:
        tangent = math.tan(math.radians(sweep) / 2.0)
        if not tangent:
            raise EvidenceError("PCB 板框圆弧参数无效")
        cot = 1.0 / tangent
    ax, ay = a
    bx, by = b
    cx = (ax + bx) / 2.0 - (by - ay) * 0.5 * cot
    cy = (ay + by) / 2.0 + (bx - ax) * 0.5 * cot
    return a + b + (_finite(cx), _finite(cy), 1 if sweep > 0 else -1)


def _edges(path):
    """Emit directed lines and arcs, in mm. R has its origin at top left."""
    unsupported = "仅支持嘉立创未旋转矩形、圆角矩形和直线/圆弧闭合多边形板框"
    if not isinstance(path, list) or len(path) < 3:
        raise EvidenceError(unsupported)
    if path[0] == "R" and len(path) == 7:
        x, y, width, height, rotation, radius = (_finite(v) * MIL for v in path[1:])
        if rotation or min(width, height) <= 0 or not 0 <= 2 * radius <= min(width, height):
            raise EvidenceError("仅支持未旋转的矩形和圆角矩形板框")
        right, bottom = x + width, y - height
        points = [(x, bottom + radius), (x, y - radius), (x + radius, y), (right - radius, y),
                  (right, y - radius), (right, bottom + radius), (right - radius, bottom), (x + radius, bottom)]
        centers = [(x + radius, y - radius), (right - radius, y - radius),
                   (right - radius, bottom + radius), (x + radius, bottom + radius)]
        for i, a in enumerate(points):
            b = points[(i + 1) % len(points)]
            if a != b:
                yield a + b + ((*centers[i // 2], -1) if i % 2 else ())
        return

    if isinstance(path[0], str):
        raise EvidenceError(unsupported)
    first = current = (_finite(path[0]) * MIL, _finite(path[1]) * MIL)
    pos = 2
    drawn = False
    while pos < len(path):
        op = path[pos]
        pos += 1
        if op not in ("L", "ARC") or pos == len(path) or isinstance(path[pos], str):
            raise EvidenceError(unsupported)
        size = 2 if op == "L" else 3
        while pos < len(path) and not isinstance(path[pos], str):
            args = path[pos:pos + size]
            if len(args) != size or any(isinstance(value, str) for value in args):
                raise EvidenceError(unsupported)
            pos += size
            end = (_finite(args[-2]) * MIL, _finite(args[-1]) * MIL)
            if op == "ARC":
                yield _arc_edge(current, _finite(args[0]), end)
            elif current != end:
                yield current + end
            else:
                continue
            current = end
            drawn = True
    if not drawn:
        raise EvidenceError(unsupported)
    if current != first:
        raise EvidenceError("PCB 多边形板框未闭合")


def _drawn_edges(data):
    parse_gerber(data)
    scale = coordinate_scale(data)
    first = current = None
    for raw in data.splitlines():
        line = raw.strip()
        if not line or line.startswith((b"G04 ", b"%FS", b"%MO", b"%ADD", b"G54D", b"G75*", b"M02*", b"M00*")):
            continue
        match = _MOVE.fullmatch(line)
        if not match:
            raise EvidenceError("Gerber 板框含未支持的绘图指令")
        mode, x, y, i, j, op = match.groups()
        end = (int(x) / scale, int(y) / scale)
        if op == b"2":
            if current != first or mode != b"1" or i is not None:
                raise EvidenceError("Gerber 板框起点或闭合状态无法确认")
            first = end
        elif not current:
            raise EvidenceError("Gerber 板框缺少起点")
        elif mode == b"1" and i is None:
            if current != end:
                yield current + end
        elif mode in (b"2", b"3") and i is not None:
            if int(i) == 0 and int(j) == 0:
                raise EvidenceError("Gerber 板框圆弧参数无效")
            yield current + end + (current[0] + int(i) / scale, current[1] + int(j) / scale,
                                   -1 if mode == b"2" else 1)
        else:
            raise EvidenceError("Gerber 板框圆弧参数无效")
        current = end
    if first is None or current != first:
        raise EvidenceError("Gerber 板框未闭合")


def match_indices(expected, actual, *, reversible=False):
    """Maximum cardinality matching. Prefer closer candidates and stable tie breaks."""
    limit = TOLERANCE + 1e-10

    def cell(row):
        return math.floor(row[0] / limit), math.floor(row[1] / limit)

    grid = defaultdict(list)
    for index, record in enumerate(actual):
        grid[cell(record)].append(index)

    def candidates(row):
        orientations = [row]
        if reversible:
            reverse = row[2:4] + row[:2]
            if len(row) == 7:
                reverse += (*row[4:6], -row[6])
            orientations.append(reverse)
        distances = {}
        for oriented in orientations:
            x, y = cell(oriented)
            for ix in range(x - 1, x + 2):
                for iy in range(y - 1, y + 2):
                    for index in grid.get((ix, iy), ()):
                        record = actual[index]
                        if len(record) != len(oriented):
                            continue
                        distance = max(abs(a - b) for a, b in zip(record, oriented))
                        if distance <= limit:
                            distances[index] = min(distance, distances.get(index, limit))
        return sorted(distances, key=lambda j: (distances[j], actual[j], j))

    # An augmenting path can reassign earlier matches when a later primitive
    # has fewer choices. Walk iteratively even for long chains of nearby pads.
    owner, matched = {}, {}
    for start in sorted(range(len(expected)), key=expected.__getitem__):
        queue = deque([start])
        parents = {}
        while queue:
            left = queue.popleft()
            for right in candidates(expected[left]):
                if right in parents:
                    continue
                parents[right] = left
                if right in owner:
                    queue.append(owner[right])
                    continue
                while right is not None:
                    left = parents[right]
                    owner[right] = left
                    right, matched[left] = matched.get(left), right
                break
            else:
                continue
            break
    return matched


def _compare(expected, actual, *, reversible=False):
    """Consume each exported primitive exactly once, independently of file order."""
    matched = match_indices(expected, actual, reversible=reversible)
    missing = sorted(set(range(len(expected))) - matched.keys(), key=expected.__getitem__)
    extra = sorted(set(range(len(actual))) - set(matched.values()), key=actual.__getitem__)
    return {"expected": len(expected), "actual": len(actual), "missing": len(missing), "extra": len(extra),
            "missingExamplesMm": [expected[i] for i in missing[:5]], "extraExamplesMm": [actual[i] for i in extra[:5]]}


def compare_outline(members, pcb):
    files = [m["data"] for m in members if "outline" in m["roles"]]
    if len(files) != 1 or layer_label(files[0]) != "BoardOutlineLayer" or not pcb["outlinePaths"]:
        raise EvidenceError("缺少可唯一识别的原生板框")
    edges = [edge for path in pcb["outlinePaths"] for edge in _edges(path)]
    result = _compare(edges, list(_drawn_edges(files[0])), reversible=True)
    if result["missing"] or result["extra"]:
        return "fail", f"板框与 PCB 不符，缺少 {result['missing']} 段，另有 {result['extra']} 段。", result
    return "pass", f"已与 PCB 对照 {len(edges)} 段板框及开槽轮廓，端点、直线与圆弧一致。", result


def _drills(data):
    """Read explicit decimal millimetres and G85 slots from native Excellon output."""
    lines = [raw.strip() for raw in data.splitlines() if raw.strip() and not raw.startswith(b";")]
    if (not lines or lines[0] != b"M48" or lines[-1] != b"M30" or b"METRIC,LZ,0000.00000" not in lines
            or b"G90" not in lines or b";TYPE=PLATED" not in data[:256]):
        raise EvidenceError("缺少原生公制绝对坐标镀通孔文件")
    tools, diameter = {}, None
    for line in lines[1:-1]:
        if line in (b"METRIC,LZ,0000.00000", b"%", b"G05", b"G90"):
            continue
        tool = re.fullmatch(rb"T(\d+)C(\d+(?:\.\d+)?)", line)
        if tool:
            width = _finite(float(tool[2]))
            if width <= 0 or tool[1] in tools:
                raise EvidenceError("钻刀编号重复或直径无效")
            tools[tool[1]] = width
            continue
        if re.fullmatch(rb"T\d+", line):
            diameter = tools.get(line[1:])
            if not diameter:
                raise EvidenceError("钻孔使用了未定义的刀具")
            continue
        hit = _HIT.fullmatch(line)
        if not hit or not diameter:
            raise EvidenceError("存在无法解释的钻孔坐标或指令")
        x, y = map(float, hit.group(1, 2))
        a, b = map(float, hit.group(3, 4)) if hit[3] else (x, y)
        yield (_finite((x + a) / 2), _finite((y + b) / 2), diameter,
               _finite(diameter + math.hypot(x - a, y - b)))


def compare_plated(members, pcb, pin_holes):
    """Compare the main PTH file and any separately exported via-only file."""
    vias = []
    for via in pcb["vias"]:
        if via["viaType"] != "NORMAL":
            raise EvidenceError("非贯通过孔暂不支持自动对照")
        x, y, diameter = (_finite(via[k]) * MIL for k in ("centerX", "centerY", "holeDiameter"))
        if diameter <= 0:
            raise EvidenceError("PCB 过孔直径无效")
        vias.append((x, y, diameter, diameter))

    files = {}
    for member in members:
        if "drill" not in member["roles"]:
            continue
        payload = member["data"]
        layer = re.search(rb"(?m)^;Layer: ([^\r\n]+)", payload[:256])
        if not layer:
            raise EvidenceError("无法识别钻孔图层")
        name = layer[1].strip()
        if name == b"NPTH_Through" and b";TYPE=NON_PLATED" in payload[:256]:
            continue
        if name not in (b"PTH_Through", b"PTH_Through_Via") or name in files:
            raise EvidenceError("镀通孔文件重复或存在未支持的钻孔图层")
        files[name] = list(_drills(payload))

    expected = vias + pin_holes
    data = {"viaCount": len(vias), "pinHoleCount": len(pin_holes),
            "plated": _compare(expected, files.get(b"PTH_Through", []))}
    if b"PTH_Through_Via" in files:
        data["viaOnly"] = _compare(vias, files[b"PTH_Through_Via"])
    if any(data[key]["missing"] or data[key]["extra"] for key in ("plated", "viaOnly") if key in data):
        return "fail", "镀通孔或独立过孔文件与 PCB、飞针表的孔位、直径或槽长不符。", data
    return "pass", (f"已核对 {len(vias)} 个过孔和 {len(pin_holes)} 个器件镀通孔的中心、孔径与槽长。"
                    "未核验非金属化孔和长槽方向。"), data
