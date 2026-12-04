"""Verify the configured Zephyr IMU against the XIAO BLE Sense v1.1 assembly."""

import csv
import hashlib
import io
import os
import re
import stat
from pathlib import Path

from . import EvidenceError, read_ohms
from .order_bom import read_order_bom


MAX_INPUT_BYTES = 32 * 1024 * 1024
SCOPE = "XIAO nRF52840 Sense v1.1 · 板载 LSM6DS3TR-C 的 I²C 连接、地址、上拉和装配"
# Nordic nRF52840 Product Specification, aQFN73 ball assignments.
# Additional pins require an independently checked GPIO-to-ball mapping.
BALLS = {"P0.07": "M2", "P0.27": "H2", "P0.04": "J1", "P0.05": "K2"}
DRIVERS = ("CONFIG_I2C", "CONFIG_I2C_NRFX_TWIM", "CONFIG_SENSOR", "CONFIG_LSM6DSL")
ST = "https://www.st.com/resource/en/datasheet/lsm6ds3tr-c.pdf"
NORDIC = "https://docs.nordicsemi.com/bundle/ps_nrf52840/page/pin.html"


def _check_input_size(path):
    info = path.stat()
    if not stat.S_ISREG(info.st_mode):
        raise EvidenceError(f"{path.name} 必须是普通文件。")
    if info.st_size > MAX_INPUT_BYTES:
        raise EvidenceError(f"{path.name} 超过单文件大小上限 {MAX_INPUT_BYTES} 字节。")


def _read_input(path):
    _check_input_size(path)
    with path.open("rb") as stream:
        data = stream.read(MAX_INPUT_BYTES + 1)
    if len(data) > MAX_INPUT_BYTES:
        raise EvidenceError(f"{path.name} 超过单文件大小上限 {MAX_INPUT_BYTES} 字节。")
    return data


def _check(rule, status, message, **evidence):
    return {"id": "FW-" + rule, "status": status, "message": message, "evidence": evidence}


def _config(data):
    lines = {}
    for number, line in enumerate(data.decode("utf-8").splitlines(), 1):
        assignment = re.fullmatch(r"(CONFIG_[A-Z0-9_]+)=(.*)", line)
        disabled = re.fullmatch(r"# (CONFIG_[A-Z0-9_]+) is not set", line)
        if assignment:
            name, value = assignment.groups()
        elif disabled:
            name, value = disabled[1], "n"
        else:
            continue
        if name in lines:
            raise EvidenceError(f".config 第 {number} 行重复定义 {name}。")
        lines[name] = (value, number)
    if lines.get("CONFIG_BOARD_TARGET", (None,))[0] != '"xiao_ble/nrf52840/sense"':
        raise EvidenceError(".config 中没有相符的 xiao_ble/nrf52840/sense 构建目标。")
    checks = []
    for name in DRIVERS:
        value, line = lines.get(name, (None, None))
        status = {"y": "pass", "n": "fail"}.get(value, "unknown")
        checks.append(_check(name, status, f"{name} = {value or '缺少记录'}", file="config", line=line))
    return checks


def _order_parts(payload):
    # KiCad's four explicitly labelled columns, ungrouped for unambiguous line references.
    encoding = "utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    raw = payload.decode(encoding)
    if "\x00" in raw:
        raise EvidenceError("BOM 含空字符，需使用支持的编码。")
    rows = csv.reader(io.StringIO(raw, newline=""), strict=True)
    header = next(rows, [])
    if header != ["Reference", "Qty", "Value", "Footprint"]:
        return read_order_bom(payload)
    parts, lines = {}, {}
    previous_end = rows.line_num
    for row in rows:
        line = previous_end + 1
        previous_end = rows.line_num
        if not row:
            continue
        if len(row) != 4:
            raise EvidenceError(f"BOM 第 {line} 行列数不符。")
        ref, qty, value, package = (cell.strip() for cell in row)
        if not re.fullmatch(r"[A-Z]+[0-9]+", ref) or qty != "1" or ref in parts:
            raise EvidenceError(f"BOM 第 {line} 行需要唯一的大写位号及数量 1。")
        if not value or not package:
            raise EvidenceError(f"BOM 第 {line} 行缺少器件值或封装。")
        parts[ref] = {"Value": value, "Footprint": package}
        lines[ref] = line
    if not parts:
        raise EvidenceError("BOM 没有可核验的装配项。")
    return parts, lines


def _order_checks(hardware, order):
    parts, lines = order
    checks = []
    for ref, part in hardware.items():
        row = parts.get(ref)
        expected = {"Value": part["value"], "Footprint": part["footprint"]}
        if row is None:
            status, message = "fail", f"发单 BOM 缺少 {ref} {part['value']}。"
        elif ref == "U3" and row.get("Manufacturer Part") and row["Manufacturer Part"].upper() != "LSM6DS3TR-C":
            expected["Manufacturer Part"] = "LSM6DS3TR-C"
            status, message = "fail", f"发单 BOM 第 {lines[ref]} 行 U3 的制造商型号与已核对的 IMU 不符。"
        elif not all(row[k] == v for k, v in expected.items()):
            status, message = "fail", f"发单 BOM 第 {lines[ref]} 行 {ref} 的器件值或封装与板级设计不同。"
        else:
            status, message = "pass", f"发单 BOM 第 {lines[ref]} 行与 {ref} 的器件值和封装一致。"
        checks.append(_check("BOM-" + ref, status, message, file="bom", ref=ref,
                             line=lines.get(ref), expected=expected, actual=row))
    return checks


def _image_check(reference, shipment):
    if not reference or not shipment:
        raise EvidenceError("构建镜像与待烧录的原始 BIN 文件均须非空。")
    if reference == shipment:
        return _check("IMAGE", "pass", "待烧录 BIN 与所选构建的 zephyr.bin 逐字节一致。",
                      size=len(reference))
    offsets = []
    count = abs(len(reference) - len(shipment))
    for i, (expected, actual) in enumerate(zip(reference, shipment)):
        if expected != actual:
            count += 1
            if len(offsets) < 16:
                offsets.append({"offset": i, "expected": expected, "actual": actual})
    tail = min(len(reference), len(shipment))
    end = min(max(len(reference), len(shipment)), tail + 16 - len(offsets))
    for i in range(tail, end):
        offsets.append({"offset": i, "expected": reference[i] if i < len(reference) else None,
                        "actual": shipment[i] if i < len(shipment) else None})
    return _check("IMAGE", "fail", f"待烧录 BIN 与所选构建相差 {count} 个字节位置。",
                  referenceSize=len(reference), shipmentSize=len(shipment),
                  differentBytes=count, firstDifferences=offsets)


def _bus_checks(fw, hw):
    checks = []
    imu = hw["U3"]["pads"]
    rails = {imu["5"]["net"], imu["6"]["net"]}
    valid_rails = (len(rails) == 2 and imu["6"]["net"] == imu["7"]["net"]
                   and imu["6"]["name"] == "GND" and imu["5"]["net"] == imu["8"]["net"])
    if not valid_rails:
        checks.append(_check("RAILS", "fail", "U3 的电源与地焊盘不满足此版原理图的连接要求。",
                             pads={pin: imu[pin] for pin in ("5", "6", "7", "8")}))
    for signal, pin, pull in (("sda", "14", "R15"), ("scl", "13", "R14")):
        gpio = fw[signal]
        ball = BALLS.get(gpio)
        device_pad = imu[pin]
        host_pad = hw["U1"]["pads"].get(ball)
        if not host_pad or host_pad["function"].split("@")[0].split("/")[0] != gpio:
            checks.append(_check(signal.upper(), "unknown", f"{gpio} 缺少经过核对的 nRF52840 封装映射。",
                                 gpio=gpio, packagePad=ball, sensorPad="U3." + pin, source=NORDIC))
        else:
            matched = host_pad["net"] == device_pad["net"]
            route = (f"{signal.upper()} {'同网' if matched else '分属不同网络'}。{gpio} → U1.{ball} "
                     f"→ {host_pad['name']}，U3.{pin} → {device_pad['name']}。")
            checks.append(_check(signal.upper(), "pass" if matched else "fail", route,
                                 gpio=gpio, hostPad="U1." + ball, hostNet=host_pad, sensorPad="U3." + pin,
                                 sensorNet=device_pad, file="pcb", source=NORDIC))
        resistor = hw[pull]
        pull_nets = {resistor["pads"][n]["net"] for n in ("1", "2")}
        valid = (read_ohms(resistor["value"]) == 10000 and len(pull_nets) == 2
                 and pull_nets == {device_pad["net"], imu["5"]["net"]})
        checks.append(_check("PULL-" + signal.upper(), "pass" if valid else "fail",
                             f"按 v1.1 原设计核对 {pull} 的 10 kΩ 上拉及其两端网络。",
                             ref=pull, value=resistor["value"], pads=resistor["pads"], rail=imu["5"]))
    signals = {imu["13"]["net"], imu["14"]["net"]}
    distinct = len(signals) == 2 and not signals.intersection(rails)
    checks.append(_check("LINES", "pass" if distinct else "fail", "检查 SDA 与 SCL 是否独立于彼此及供电网络。",
                         sda=imu["14"], scl=imu["13"]))
    i2c_mode = imu["12"]["net"] == imu["5"]["net"]
    checks.append(_check("CS", "pass" if i2c_mode else "fail", "按 v1.1 I²C 设计核对 U3.12 (CS) 与 VDDIO 的直接连接。",
                         cs=imu["12"], vddio=imu["5"], source=ST))
    addr = {imu["6"]["net"]: 0x6a, imu["5"]["net"]: 0x6b}.get(imu["1"]["net"]) if valid_rails else None
    status = "unknown" if addr is None else "pass" if addr == fw["address"] else "fail"
    hw_address = "绑定位证据不足" if addr is None else f"硬件七位地址 0x{addr:02X}"
    checks.append(_check("ADDRESS", status, f"固件请求 0x{fw['address']:02X}，U3.1 (SA0) 对应{hw_address}。",
                         firmwareAddress=fw["address"], hardwareAddress=addr, strap=imu["1"], source=ST))
    return checks


def check_firmware(build_dir, pcb_path, schematic_path, bom_path=None, image_path=None):
    """Read one Zephyr build/zephyr directory and a supported board revision."""
    from .firmware_dts import read_sense_i2c
    from .firmware_hardware import read_sense_hardware_with_files

    build_dir = Path(build_dir)
    paths = {"dts": build_dir / "zephyr.dts", "config": build_dir / ".config",
             "pcb": Path(pcb_path), "schematic": Path(schematic_path)}
    if bom_path is not None:
        paths["bom"] = Path(bom_path)
    if image_path is not None:
        paths.update(referenceBin=build_dir / "zephyr.bin", image=Path(image_path), elf=build_dir / "zephyr.elf",
                     header=build_dir / "include/generated/zephyr/devicetree_generated.h")
    files, checks = {}, []
    report = {"schema": "pcb-doctor/firmware-check/v1", "scope": SCOPE, "files": files, "checks": checks,
              "completeness": "full" if bom_path is not None and image_path is not None else "partial",
              "orderBom": "supplied" if bom_path is not None else "not-supplied",
              "releaseImage": "supplied" if image_path is not None else "not-supplied",
              "limits": ["装配检查覆盖 U1、U3、R14、R15，发单 BOM 核对位号、器件值与封装，以及 U3 已填的制造商型号。",
                         "焊盘网络反映设计连接。供电时序、总线电气性能与板上响应需独立验证。"]}

    def evaluate(label, operation, *args, **kwargs):
        try:
            return operation(*args, **kwargs)
        except (EvidenceError, OSError, UnicodeError, csv.Error, KeyError) as exc:
            checks.append(_check("EVIDENCE-" + label, "unknown", f"无法完成核验：{exc}", stage=label))
            return None

    inputs = {}
    for name, path in paths.items():
        data = evaluate(name, _read_input, path)
        if data is not None:
            inputs[name] = data
            files[name] = {"path": str(path), "sha256": hashlib.sha256(data).hexdigest()}
    if "config" in inputs:
        checks.extend(evaluate("KCONFIG", _config, inputs["config"]) or [])
    fw = evaluate("DTS", read_sense_i2c, paths["dts"], data=inputs["dts"]) if "dts" in inputs else None
    if fw is not None:
        report["firmware"] = fw
    if "image" in inputs and "referenceBin" in inputs:
        result = evaluate("BIN", _image_check, inputs["referenceBin"], inputs["image"])
        if result is not None:
            checks.append(result)
    if fw and {"elf", "header", "referenceBin"} <= inputs.keys():
        from .firmware_image import check_linked_pins
        from .firmware_sensor import check_linked_sensor

        checks.append(check_linked_pins(inputs["elf"], inputs["header"], inputs["referenceBin"], fw))
        checks.append(check_linked_sensor(inputs["elf"], inputs["header"], fw))
    if {"pcb", "schematic"} <= inputs.keys():
        hardware_inputs = {paths[name]: inputs[name] for name in ("pcb", "schematic")}
        sheet_digests = {}

        def read_hardware_input(path):
            if path in hardware_inputs:
                return hardware_inputs[path]
            payload = _read_input(path)
            sheet_digests[path] = hashlib.sha256(payload).hexdigest()
            return payload

        result = evaluate("HARDWARE", read_sense_hardware_with_files, paths["pcb"], paths["schematic"],
                          read_input=read_hardware_input)
        sheets = result[1] if result is not None else sheet_digests
        for sheet in sheets:
            if sheet in sheet_digests:
                relative = os.path.relpath(sheet, paths["schematic"].parent)
                files[f"schematic:{relative}"] = {"path": str(sheet), "sha256": sheet_digests[sheet]}
        if result is not None:
            hw, _ = result
            for ref, part in hw.items():
                fitted = part["fitted"]
                if fitted is True:
                    fit_status, fit_msg = "pass", f"{ref} {part['value']} 在设计中装配。"
                elif fitted is False:
                    fit_status, fit_msg = "fail", f"{ref} {part['value']} 在设计中不装配。"
                else:
                    fit_status, fit_msg = "unknown", f"{ref} {part['value']} 仅标记为排除出 BOM，缺少明确装配状态。"
                checks.append(_check("FIT-" + ref, fit_status, fit_msg,
                                     file="schematic", ref=ref, footprint=part["footprint"]))
            if fw:
                checks.extend(evaluate("PADS", _bus_checks, fw, hw) or [])
            if "bom" in inputs:
                order = evaluate("BOM", _order_parts, inputs["bom"])
                if order is not None:
                    checks.extend(_order_checks(hw, order))
    # The parsers use the hashed bytes. Reject a report if any of its inputs changed during the check.
    for name, entry in files.items():
        try:
            if hashlib.sha256(_read_input(Path(entry["path"]))).hexdigest() == entry["sha256"]:
                continue
        except (EvidenceError, OSError):
            pass
        checks[:] = [_check("INPUT-CHANGED", "unknown", f"核验期间输入文件发生变化：{name}。")]
        report.pop("firmware", None)
        break
    statuses = {c["status"] for c in checks}
    report["status"] = "fail" if "fail" in statuses else "unknown" if "unknown" in statuses else "pass"
    failed = {c["id"] for c in checks if c["status"] == "fail"}
    actions = []
    if "FW-IMAGE" in failed:
        actions.append("按交付版本核对待烧录文件和构建目录，对照两份 BIN 的 SHA-256 后重新选取镜像。")
    if failed.intersection({"FW-LINKED-PINS", "FW-LINKED-SENSOR"}):
        actions.append("从同一次干净构建重新取得 zephyr.dts、生成头文件、ELF 和 BIN，再核对链接结果。")
    if failed.intersection({"FW-SDA", "FW-SCL"}):
        actions.append("复核固件 overlay 的默认 pinctrl。此版板载 U3 使用 SDA P0.07 和 SCL P0.27。")
    if "FW-ADDRESS" in failed:
        actions.append("对照 U3.1 的 SA0 连接复核设备树的 reg，并重新构建。")
    if any(rule.startswith("FW-BOM-") for rule in failed):
        actions.append("核对发单时选用的装配版本，按失败位号复查 BOM，再与同一固件复验。")
    report["actions"] = actions
    return report
