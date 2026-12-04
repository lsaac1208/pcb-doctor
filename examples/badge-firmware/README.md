# Prompt Badge 4 层板固件与硬件核验

`badge-snapshot.json` 是嘉立创 EDA 官方参考工程的离线复现快照。使用 `pcb_doctor.pcb_sync.inspect_project_pcb` 从提交 `84560a02a06ae3804fc7fb548f816f890463e947` 的 `PCB1.epcb2` 提取焊盘号与网络。原板有 295 个放置器件和 719 条焊盘网络记录。快照包含 8 个与总线核验相关的器件及 256 颗矩阵 LED。引脚名称、料号、阻值和装配声明取自同一工程的 `P1.esch2`。快照采用 `.enet` 2.0.0 的结构，BOM 由原理图属性重建，三份固件清单均为离线演示输入。 [嘉立创官方参考工程](https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai/tree/84560a02a06ae3804fc7fb548f816f890463e947/board/rev3-4layer)

| 外设 | MCU 引脚与真实网络 | 外设焊盘 |
| --- | --- | --- |
| U2 · HT16K33A，I²C1 | PB7（43）接 `SDA1`，PB6（42）接 `SCL1` | SDA 27，SCL 26 |
| U3 · HT16K33A，I²C2 | PB11（22）接 `SDA2`，PB10（21）接 `SCL2` | SDA 27，SCL 26 |
| U5 · LSM6DS3TR-C，SPI2 | PB13–PB15（26–28）接 `IMU_SCK`、`IMU_MISO`、`IMU_MOSI`，PB12（25）接 `IMU_CS` | SCL 13，SDO 1，SDA 14，CS 12 |

R3/R4 分别上拉 `SDA1`/`SCL1`，R6/R5 分别上拉 `SDA2`/`SCL2`。四颗均为 4.7 kΩ，焊盘 1 接 `5V`，焊盘 2 接对应信号。这里的分数反映所声明的固件映射、装配和绑带检查，电平兼容性与真实上电表现需要独立的证据。

U2 和 U3 的 A0–A2 是复用的 ROW 输出，对应焊盘 23–25。Holtek 的 16×8 应用电路规定，未接 RA0–RA2 地址选择支路时三个地址位为 0。快照中可选的 `i2cLedMatrix` 硬件证据记录数据手册依据、矩阵阳极和阴极输出焊盘、LED 料号以及默认低电平的复用焊盘。核验器逐网检查指定输出只连到装配的同料号 LED，阳极和阴极均回接该驱动的对应输出。提供 PCB 时还比对矩阵网络的焊盘集合。两颗驱动的设计地址都是 `0x70`，各自在独立总线上。普通浮空及无法识别的绑带继续判为 `unknown`。 [Holtek HT16K33A 数据手册，第 25 页](https://www.bestmodulescorp.com/en/amfile/file/download/file/1476/product/992/#page=25)

## 一键复现

在仓库根目录直接调用 CLI（纯标准库、零第三方依赖）：

```sh
# 1. 正常固件清单 -> pass / 100（退出码 0），并生成离线 HTML 报告
python3 -B -m pcb_doctor firmware-easyeda examples/badge-firmware/badge-snapshot.json \
  examples/badge-firmware/manifest-healthy.json --html-out /tmp/badge-fw-healthy.html

# 2. U2 错填 I²C 地址 -> fail / 75（退出码 1，命中 FW-EEDA-ADDR-U2）
python3 -B -m pcb_doctor firmware-easyeda examples/badge-firmware/badge-snapshot.json \
  examples/badge-firmware/manifest-wrong-addr.json

# 3. 把 SPI 接线的 U5 误配为 I²C -> fail / 10（退出码 1，命中 FW-EEDA-MODE-U5 / BUS）
python3 -B -m pcb_doctor firmware-easyeda examples/badge-firmware/badge-snapshot.json \
  examples/badge-firmware/manifest-wrong-bus.json
```

或用 Python API 一次性批量生成 3 份离线 HTML 报告：

```sh
python3 -B - <<'PY'
import json
from pathlib import Path
from tempfile import mkdtemp

from pcb_doctor.firmware_easyeda import check_easyeda_firmware
from pcb_doctor.report_html import render_html_report

example = Path("examples/badge-firmware")
output = Path(mkdtemp(prefix="pcb-doctor-badge-"))
snapshot = json.loads((example / "badge-snapshot.json").read_text(encoding="utf-8"))

for name in ("healthy", "wrong-addr", "wrong-bus"):
    manifest = json.loads((example / f"manifest-{name}.json").read_text(encoding="utf-8"))
    report = check_easyeda_firmware(snapshot, manifest)
    exceptions = [f"{c['id']}={c['status']}" for c in report["checks"] if c["status"] != "pass"]
    print(name, report["status"], report["healthScore"], *exceptions)
    (output / f"{name}.html").write_text(render_html_report(report), encoding="utf-8")

print(output)
PY
```

| 清单 | 预期 | 命中 |
| --- | --- | --- |
| `manifest-healthy.json` | `pass / 100` | 两条 I²C 与 IMU SPI2 均符合清单 |
| `manifest-wrong-addr.json` | `fail / 75` | `FW-EEDA-ADDR-U2` |
| `manifest-wrong-bus.json` | `fail / 10` | `FW-EEDA-MODE-U5` 与 `FW-EEDA-BUS-U5-sda/scl` 失败，`FW-EEDA-ADDR-U5` 为 `unknown` |

若已有原工程或另一个嘉立创 EDA Pro 工程，调用时传入 `project_path=Path("…/项目.eprj3")` 可同时核验 PCB。多 PCB 工程用 `pcb_name` 指定目标。实际项目的证据应包含该项目导出的 `.enet` 网表、基础 BOM、目标 BOM 和 `omittedRefs`。
