# PCB Doctor USB-C Power Demo（可免费打样 2 层双变体实物验证小板）

本目录包含一套**100% 原创、经本机嘉立创 EDA 专业版 `4.1.105` 实机绘制、布线、DRC 零错误通过并直接导出生产文件**的 2 层迷你硬件验证小板（`40.64 mm × 25.4 mm`，可直接用于嘉立创每月免费 2 层打样），用于端到端演示 **PCB Doctor** 拦截「原理图画对了，但装配变体把 `CC2` 下拉电阻 `R2` 标成 DNP 导致 USB-C 单面插不上电」以及「贴片坐标 CPL 残留 DNP 器件」两类首板高频事故。

| 原理图（`SCH DRC: True` / 0 违规） | 2 层 PCB（`PCB DRC: True` / 0 违规） |
| --- | --- |
| ![原理图](schematic.png) | ![PCB](pcb.png) |

---

## 1. 硬件规格与真实立创 BOM（13 颗器件 / 9 种料号）

- **尺寸与层数**：`40.64 mm × 25.4 mm`（`1600 × 1000 mil`），2 层板（Top / Bottom），`J1` 卧贴 USB-C 接口齐平左侧板边，`J2` 5 针排针引出 `VBUS_5V / 3V3 / CC1 / CC2 / GND` 便于万用表/示波器探针测试。
- **双电源轨与双色指示**：
  - `VBUS_5V`：由 `J1`（USB-C）通过 `CC1`（`R1 = 5.1 kΩ`）与 `CC2`（`R2 = 5.1 kΩ`）向 PD/C-to-C 电源请求 5 V，经 `C1 (10 µF 25 V)`、`C2 (100 nF 50 V)` 去耦，点亮绿色 `LED1`（5 V 指示灯）。
  - `3V3`：由 `U1`（`ME6211C33M5G-N` 500 mA LDO）稳压输出，经 `C3 (10 µF 25 V)`、`C4 (100 nF 50 V)` 去耦，点亮蓝色 `LED2`（3.3 V 指示灯）。
- **双装配变体（原生 `project/sch/Schematic1/Schematic1.evar`）**：
  - **`basis`（健康版）**：全部 13 颗器件装配完整；C-to-C 线正插、反插均稳定输出 5 V / 3.3 V，绿灯 + 蓝灯同时常亮。
  - **`R2-DNP`（故障版）**：仅将 `CC2` 下拉电阻 `R2` 在变体中标为 `Add into BOM: no`（不焊接）；C-to-C 电源线一面可亮灯，翻转 180° 后完全不上电（`VBUS_5V = 0 V`、双灯全灭）。

| 位号 | 数量 | 参数 / 型号 | 封装 | 厂商 | 立创料号 | 作用 |
| --- | ---: | --- | --- | --- | --- | --- |
| `J1` | 1 | `TYPE-C-31-M-12` | `USB-C_SMD-TYPE-C-31-M-12_1` | 韩国韩荣 | `C165948` | USB-C 16P 卧贴受电母座 |
| `R1, R2` | 2 | `5.1kΩ ±1%` (`0603WAF5101T5E`) | `R0603` | 厚声 | `C23186` | `CC1`/`CC2` 独立下拉电阻（故障变体省略 `R2`） |
| `U1` | 1 | `ME6211C33M5G-N` | `SOT-23-5_L3.0-W1.7-P0.95-LS2.8-BL` | 南京微盟 | `C82942` | 5 V → 3.3 V LDO 稳压器 |
| `C1, C3` | 2 | `10uF 25V X5R` (`CL21A106KAYNNNE`) | `C0805` | 三星 | `C15850` | `VBUS_5V` / `3V3` 主滤波电容（25 V ≥ 1.5× 轨压） |
| `C2, C4` | 2 | `100nF 50V X7R` (`CC0603KRX7R9BB104`) | `C0603` | 国巨 | `C14663` | `VBUS_5V` / `3V3` 高频去耦电容 |
| `R3, R4` | 2 | `1kΩ ±1%` (`0603WAF1001T5E`) | `R0603` | 厚声 | `C21190` | 指示灯限流电阻 |
| `LED1` | 1 | `19-217/GHC-YR1S2/3T`（翠绿） | `LED0603-RD` | 亿光 | `C72043` | `VBUS_5V` 5 V 上电指示灯 |
| `LED2` | 1 | `19-217/BHC-ZL1M2RY/3T`（蓝） | `LED0603-FD_BLUE` | 亿光 | `C72041` | `3V3` LDO 上电指示灯 |
| `J2` | 1 | `PZ254V-11-05P`（1×5P 2.54mm） | `HDR-TH_5P-P2.54-V-M` | 兴飞 | `C492404` | 测试排针（1:`VBUS_5V` 2:`3V3` 3:`CC1` 4:`CC2` 5:`GND`） |

---

## 2. 目录文件清单（可直接嘉立创下单）

- `project/PCB Doctor USB-C Power Demo.eprj3` 及 `sch/`、`pcb/`、`panel/`：完整原生嘉立创 EDA 文件夹工程（可直接双击或在 EDA 中打开）。
- `gerber.zip`：嘉立创 EDA 一键导出的 15 个标准 Gerber + 钻孔文件（`.GTL/.GBL/.GTO/.GBO/.GTS/.GBS/.GTP/.GKO/.DRL` 等）。
- `bom-basis.csv` / `bom-r2-dnp.csv`：健康版（13 颗）与故障版（12 颗，缺 `R2`）真实导出 BOM。
- `cpl-basis-utf16.csv`：经 `collect --cpl-out` 实机导出的原始 **UTF-16LE BOM + TAB** 贴片坐标文件。
- `basis.json` / `r2-dnp.json`：经嘉立创 EDA `4.1.105` 实机 `collect` 导出的两份 `.enet` 2.0.0 + BOM 验收证据快照。
- `schematic.png` / `pcb.png`：实机导出原理图与 PCB 截图。

---

## 3. PCB Doctor 全链路实机验证结果（嘉立创 EDA `4.1.105`）

无需客户端即可复跑离线部分；安装客户端后可复跑全部实机闭环：

```sh
PROJ='examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3'

# 1. 多规则审查：健康版 100 分（35/35 通过） vs 故障版 75 分（拦截 J1.B5 → R2）
python3 -B scripts/pcb_doctor.py audit examples/demo-board/basis.json
python3 -B scripts/pcb_doctor.py audit examples/demo-board/r2-dnp.json

# 2. 离线 .epcb2 原理图↔PCB 电气同步（100 分通过）
python3 -B scripts/pcb_doctor.py pcb-sync examples/demo-board/basis.json "$PROJ"

# 3. 生产包交叉门禁（健康版 CPL 100 分通过；将健康 CPL 错配给 R2-DNP 变体时 50 分拦截第 8 行 R2 泄漏）
python3 -B scripts/pcb_doctor.py pack-check examples/demo-board/basis.json examples/demo-board/cpl-basis-utf16.csv --project "$PROJ"
python3 -B scripts/pcb_doctor.py pack-check examples/demo-board/r2-dnp.json examples/demo-board/cpl-basis-utf16.csv --project "$PROJ"

# 4. 实机闭环（需本机嘉立创 EDA 客户端运行中）：一键取证+导坐标、隔离修复+写后重采复验
python3 -B scripts/pcb_doctor.py collect "$PROJ" --schematic Schematic1 --variant basis --cpl-out /tmp/demo-cpl.csv > /tmp/demo-basis.json
python3 -B scripts/pcb_doctor.py plan examples/demo-board/r2-dnp.json > /tmp/demo-plan.json
rm -rf /tmp/demo-repaired
python3 -B scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/demo-plan.json --out /tmp/demo-repaired --schematic Schematic1 --approve --verify > /tmp/demo-fix-live.json
python3 -B scripts/pcb_doctor.py report /tmp/demo-fix-live.json --out /tmp/demo-closed-loop.html
```

| 实机验收环节 | 退出码 | 状态 / 分数 | 实测结论 |
| --- | ---: | --- | --- |
| `SCH DRC` / `PCB DRC` | `0` | `True` / `0` 违规 | 原理图与 2 层布线均为 0 错误、0 警告 |
| `collect --variant basis --cpl-out` | `0` | `13` 器件 + UTF-16LE CPL | 实机单会话同时导出 `.enet` 2.0.0、BOM 与真实贴片坐标 |
| `audit basis.json` | `0` | `pass` / `100` | `35 / 35` 项全过（含 `R-USBC-CC`、`R-PWR-DECOUP`、`R-BOM-SYNC`、`R-EVAR-DIFF`） |
| `audit r2-dnp.json` | `1` | `fail` / `75` | 精准拦截 `J1.B5 → R2` 不装配并产出 `FIX-001` |
| `pcb-sync basis.json` | `0` | `pass` / `100` | 全板 13 颗封装与全部焊盘网络 100% 同步 |
| `pack-check basis.json` + `--project` | `0` | `pass` / `100` | 全板 13 颗贴片坐标格式完整、BOM/网表同步、无 DNP 泄漏，且与 `.epcb2` 旋转角和顶/底层全部一致 |
| `pack-check r2-dnp.json` + `--project` | `1` | `fail` / `50` | 精准拦截第 8 行（`13.716mm, -16.764mm, TOP`）残留的 DNP 器件 `R2` |
| `fix --approve --verify`（实机 EDA 复验） | `0` | `pass` / `75 → 100` | `verification="eda"`、`sourceUnchanged=true`、`netlistUnchanged=true`、`bomDiff.added=["R2"]`、`verifiedClean=true` |

---

## 4. 嘉立创实物打样与视频对比指引

1. 在嘉立创下单助手上传本目录的 `gerber.zip`（2 层板、`40.64 × 25.4 mm`、默认 1.6 mm / 1 oz 喷锡，符合免费打样尺寸）。
2. 如需贴片演示两片实物对比（以下通电现象为按电路与 USB-C 规范的**预期表现，待嘉立创回板后实拍验证**）：
   - **对照板 A（故障版 `R2-DNP`）**：SMT 阶段上传 `bom-r2-dnp.csv`，并在坐标确认页移除 `R2`（或手焊时不焊 `R2`）；使用 **USB-C to USB-C 线 + PD 充电头**插入 `J1`，预期**仅单面可点亮绿/蓝灯，翻转 180° 后完全无电**。
   - **对照板 B（PCB Doctor 修复版）**：按 `fix --approve --verify` 隔离副本重新导出的完整 BOM（`bom-basis.csv`）与 `cpl-basis-utf16.csv` 贴片；同一条 USB-C to USB-C 线预期**正反双面插入均稳定点亮绿灯（5 V）+ 蓝灯（3.3 V）**，并用万用表测 `J2` 排针核验 `VBUS_5V ≈ 5.0 V`、`3V3 ≈ 3.3 V`。
