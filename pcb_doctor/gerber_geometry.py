"""Compare native EasyEDA board contours and plated holes in the original coordinate frame."""

from collections import defaultdict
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
    match = _LAYER.search(payload[:2048])
    return match[1].decode("ascii", "replace").strip() if match else ""


def coordinate_scale(data):
    header = data[:2048]
    fmt = _FORMAT.search(header)
    if (not fmt or b"%MOMM*%" not in header or b"G04 EasyEDA Pro " not in header
            or b"Scale: 100 percent, Rotated: No, Reflected: No" not in header
            or data.count(b"%MO") != 1 or data.count(b"%FS") != 1):
        raise EvidenceError("缺少支持的嘉立创专业版原始毫米坐标格式")
    return 10 ** int(fmt[2])


def _finite(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise EvidenceError("板框或钻孔数据含无效数值")
    return value


def _edges(path):
    """Emit directed lines and quarter arcs, in mm. R has its origin at top left."""
    if not isinstance(path, list) or not path:
        raise EvidenceError("无法还原当前 PCB 的板框图元")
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
    elif len(path) >= 9 and path[2] == "L" and len(path) % 2 == 1:
        values = [_finite(v) * MIL for v in path[:2] + path[3:]]
        points = list(zip(values[::2], values[1::2]))
        if points[0] != points[-1]:
            raise EvidenceError("PCB 多边形板框未闭合")
        for a, b in zip(points, points[1:]):
            yield a + b
    else:
        raise EvidenceError("仅支持嘉立创未旋转矩形、圆角矩形和直线闭合多边形板框")


def _drawn_edges(data):
    scale = coordinate_scale(data)
    first = current = None
    for raw in data.splitlines():
        line = raw.strip()
        if not line or line.startswith((b"G04 ", b"%FS", b"%MO", b"%ADD", b"G54D", b"G75*", b"M02*")):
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
            yield current + end
        elif mode in (b"2", b"3") and i is not None:
            yield current + end + (current[0] + int(i) / scale, current[1] + int(j) / scale,
                                   -1 if mode == b"2" else 1)
        else:
            raise EvidenceError("Gerber 板框圆弧参数无效")
        current = end
    if first is None or current != first:
        raise EvidenceError("Gerber 板框未闭合")


def _cell(row):
    return (math.floor(row[0] / TOLERANCE), math.floor(row[1] / TOLERANCE))


def _compare(expected, actual, *, reversible=False):
    """Consume each exported primitive exactly once, independently of file order."""
    grid = defaultdict(list)
    for record in actual:
        grid[_cell(record)].append(record)

    def take(row):
        x, y = _cell(row)
        for ix in range(x - 1, x + 2):
            for iy in range(y - 1, y + 2):
                bucket = grid.get((ix, iy), ())
                for n, record in enumerate(bucket):
                    if len(record) == len(row) and all(abs(a - b) <= TOLERANCE + 1e-10 for a, b in zip(record, row)):
                        bucket.pop(n)
                        return True
        return False

    missing = []
    for row in expected:
        if take(row):
            continue
        if reversible:
            reverse = row[2:4] + row[:2]
            if len(row) == 7:
                reverse += (*row[4:6], -row[6])
            if take(reverse):
                continue
        missing.append(row)
    extra = [record for bucket in grid.values() for record in bucket]
    return {"expected": len(expected), "actual": len(actual), "missing": len(missing), "extra": len(extra),
            "missingExamplesMm": missing[:5], "extraExamplesMm": extra[:5]}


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
