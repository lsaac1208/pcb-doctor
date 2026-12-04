"""Replay the XIAO evidence bundle through the public firmware-check command."""

import argparse
import json
from pathlib import Path
import subprocess
import sys


CASES = (
    ("原厂设计", "stock", "stock", "stock", set()),
    ("固件选到排针", "header", "header", "stock", {"FW-SDA", "FW-SCL"}),
    ("待烧录文件错版", "stock", "header", "stock", {"FW-IMAGE"}),
    ("订单少了 IMU", "stock", "stock", "dnp", {"FW-BOM-U3"}),
    ("驱动地址错误", "address", "address", "stock", {"FW-ADDRESS"}),
)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("bundle", type=Path, help="包含 board、stock、header、address 及两份发单 BOM 的目录")
    bundle = parser.parse_args().bundle.resolve()
    pcb = bundle / "board/Seeed Studio XIAO nRF52840 v1.1.kicad_pcb"
    sch = bundle / "board/02 XIAO Header & nRF52840.kicad_sch"
    matched = True
    for title, build, image, order, failures in CASES:
        args = [sys.executable, "-m", "pcb_doctor", "firmware-check", str(bundle / build),
                "--pcb", str(pcb), "--schematic", str(sch), "--bom", str(bundle / (order + "-order.csv")),
                "--image", str(bundle / image / "zephyr.bin")]
        run = subprocess.run(args, cwd=Path(__file__).resolve().parents[2], capture_output=True)
        if not run.stdout:
            sys.stderr.write(run.stderr.decode("utf-8", errors="replace"))
            return 2
        report = json.loads(run.stdout)
        problems = [c for c in report.get("checks", []) if c["status"] != "pass"]
        print(title, report.get("status"), *(c["id"] for c in problems), sep="  ")
        correct = (run.returncode == (1 if failures else 0)
                   and report.get("status") == ("fail" if failures else "pass")
                   and {c["id"] for c in problems} == failures
                   and all(c["status"] == "fail" for c in problems))
        if not correct:
            matched = False
            for item in problems:
                print("  " + item["message"])
    return 0 if matched else 1


if __name__ == "__main__":
    sys.exit(main())
