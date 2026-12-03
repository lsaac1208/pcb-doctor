# PCB Doctor · USB-C 首板上电验收

检查嘉立创 EDA 工程中，指定装配版本是否装上 USB-C 5 V 受电接口的两条 CC 下拉电阻。工具从原理图网表定位引脚和电阻，再与由 EDA 导出的装配 BOM 比对。当前样例是原创的单页 CC 验证电路，验证范围为装配前的工程数据。

参赛赛道为工具生态。#嘉立创EDA AI生态热身赛

## 复现验收

需要 Python 3.9 或更新版本。使用仓库中的真实导出快照时，可以直接运行检查。

```sh
python3 scripts/pcb_doctor.py check examples/usb-c-cc/basis.json --connector J1
python3 scripts/pcb_doctor.py check examples/usb-c-cc/r2-dnp.json --connector J1
python3 -B -m unittest discover -s tests -v
```

| 验收案例 | 预期结果 | 退出码 |
| --- | --- | --- |
| 基础版 `basis` | `J1.A5` 的 `R1` 和 `J1.B5` 的 `R2` 均通过 | `0` |
| 故障版 `R2-DNP` | `J1.B5` 的下拉电阻 `R2` 由装配变体排除 | `1` |
| 缺少目标 BOM | 报告证据不足 | `2` |
| 将基础 BOM 误用为故障版 BOM | 报告两份 BOM 的差分与装配配置不符 | `2` |

## 从嘉立创 EDA 工程重新取证

使用嘉立创 EDA 专业版桌面客户端。本机验证版本为 macOS 4.1.105。脚本在 `PATH` 和 macOS 应用安装位置查找 CLI，也可通过 `--eda-cli` 显式传入执行文件。

```sh
project='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
python3 scripts/pcb_doctor.py collect "$project" --schematic Schematic1 --variant basis > /tmp/pcb-doctor-basis.json
python3 scripts/pcb_doctor.py collect "$project" --schematic Schematic1 --variant R2-DNP > /tmp/pcb-doctor-dnp.json
python3 scripts/pcb_doctor.py check /tmp/pcb-doctor-dnp.json --connector J1
```

`collect` 在临时副本中打开工程，调用客户端导出 JLCEDA 网表和基础 BOM。测试版本的直接变体 BOM 接口超时。当前实现读取 EDA 保存的 `.evar`，将明确的漏装属性应用到临时副本，再调用客户端重新导出 BOM，核对导出差分是否完全符合 `.evar`。快照 `bomSource` 记录取证路径。

检查适用于已知为 5 V 受电端、采用独立分立下拉的 USB-C 母座。`--connector` 指定位号，`--ground` 默认为 `GND`。变体取证当前覆盖单图页、无嵌套分组的明确不装配记录。通过结果只覆盖 CC 下拉拓扑、标称值和装配记录。实板阶段将用 C-to-C 线对照两种装配、两个插入方向的 VBUS 和启动结果。

接口依据和实测记录见 [嘉立创 EDA 导出研究](docs/easyeda-export-research.md)。
