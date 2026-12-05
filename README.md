# PCB Doctor · 嘉立创 EDA 投板前确定性硬件验收与受控修复工作台

[![CI](https://github.com/lsaac1208/pcb-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/lsaac1208/pcb-doctor/actions/workflows/ci.yml)
[![Release v0.6.1](https://img.shields.io/badge/release-v0.6.1-16a34a)](https://github.com/lsaac1208/pcb-doctor/releases/tag/v0.6.1)
[![Python 3.9+ Zero-Dep](https://img.shields.io/badge/python-3.9%2B%20stdlib--only-2563eb)](#快速上手与复现)
[![Tests 251](https://img.shields.io/badge/tests-251%20(232%20core%20%2B%2019%20firmware)-0f766e)](#1-运行自动化测试套件)

> **发单前最后一道确定性门禁**：手里这份待上传的 BOM 和贴片坐标究竟属于哪个装配变体？按它生产，设计中承诺的电路功能与固件外设映射还成立吗？

PCB Doctor 直接读取嘉立创 EDA 专业版的原生工程与变体导出（`.enet` 2.0.0、`.evar`、`.epcb2`、UTF-16LE 贴片坐标、Gerber ZIP），在**零外部大模型猜测、源工程 SHA-256 零改动**的前提下完成确定性拦截、隔离副本受控修复与离线单页 HTML 归档。同一内核同时暴露 **CLI**、**11 工具零依赖 MCP Server** 与 **嘉立创原生 `.eext` 扩展包**。

- **参赛赛道**：工具生态赛道（`#嘉立创EDA AI生态热身赛` / `#嘉立创EDA CLI API AI硬件开发工具生态热身赛`）
- **运行环境**：嘉立创全部核心命令仅需 **Python 3.9+ 标准库（零第三方依赖）**，Linux / macOS / Windows 离线即跑；实机取证与写后重采已实测 macOS 嘉立创 EDA 专业版 `4.1.105`

---

## 10 秒看懂核心能力：拦截一次「混用装配变体」的发单事故

下例模拟真实投板中最隐蔽的翻车——生产目标是基础版（`Basis`，需装配双路 USB-C CC 下拉 `R1`/`R2`），但上传的发单 BOM 误拿了 `R2-DNP` 变体，而贴片坐标仍是基础版。无需安装嘉立创 EDA，在仓库根目录直接复现：

```sh
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --bom examples/demo-board/bom-r2-dnp.csv \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --compare-variant examples/demo-board/r2-dnp.json \
  --intent examples/demo-board/reversible-usbc.intent.json \
  --gerber examples/demo-board/gerber.zip \
  --html-out /tmp/pcb-doctor-order.html
```

- **结果**：退出码 `1`、`orderTrace.classification = mixed`、健康度 `25`；离线 HTML 仪表盘逐项展开「候选变体归属矩阵」与「设计意图逐条判定」，并暂停依赖单一目标的自动修复计划。
- **反转验证**：将 `--bom` 换回 `examples/demo-board/bom-basis.csv`，同一命令立即返回 `target`、`pass / 100`、退出码 `0`。

![PCB Doctor 混合订单拦截离线 HTML 仪表盘实拍](docs/images/preorder-mixed-dashboard.png)

> 完整设计边界、参考坐标 `--reference-cpl` 与候选对照规则详见 [产品研究与边界说明](docs/product-frontier-research.md)。

---

## 与现有官方工具的清晰边界

| 工具 | 定位 | PCB Doctor 的独有工程闭环 |
| --- | --- | --- |
| 官方 `easyeda-schematic-review-skill` | 只读原理图静态审查 | 交叉核验 **原理图 `.enet` × 装配变体 `.evar` × 发单 BOM/CPL × `.epcb2` PCB × Gerber** 五端一致性；证据缺失或混包一律返回 `unknown`（退出码 `2`），拒绝放行 |
| 官方 `eext-bom-compare` | 纯 BOM 表格位号对比 | 结合电气拓扑直指失效引脚/网络（如 `J1.B5 → R2`、`U2` I²C 地址绑带），支持 **前置条件校验 → 隔离副本 `.evar`/CPL 授权写回 → 源目录 SHA-256 零变动核验 → 前后差分** |

---

## 嘉立创原生跨层闭环：`firmware-easyeda`（官方 4 层 295 器件板实测）

很多首板无法通信不是画错了线，而是**固件驱动配置与硬件真实接线错位**（例如 I²C 7 位地址绑带写错，或固件配成 I²C 但硬件按 SPI 接线）。

`firmware-easyeda` 是**纯 Python 标准库零依赖**的通用跨层核验器，适用于任意嘉立创 `.enet` 2.0.0 / `.eprj3` 工程，自动核验外设装配状态、MCU↔外设总线连通（可选叠加 `.epcb2` 焊盘交叉验证）、I²C 并联等效上拉阻值、硬件地址绑带解码与协议模式绑带。已在**嘉立创官方 4 层开源板**（`prompt-badge-4layer.eprj3`，STM32 + 2×HT16K33A + LSM6DS3TR-C，264 器件真实焊盘拓扑）上离线与 `.eprj3` 实测打通：

```sh
# 1. 正常固件外设清单 -> pass / 100（退出码 0）
python3 -B -m pcb_doctor firmware-easyeda examples/badge-firmware/badge-snapshot.json \
  examples/badge-firmware/manifest-healthy.json

# 2. 固件误将 U2 (HT16K33A) 地址写成 0x71（硬件 A0–A2 为 0x70）-> fail / 75（退出码 1）
python3 -B -m pcb_doctor firmware-easyeda examples/badge-firmware/badge-snapshot.json \
  examples/badge-firmware/manifest-wrong-addr.json --html-out /tmp/badge-fw-wrong-addr.html

# 3. 固件误将 SPI 接线的 U5 (LSM6DS3TR-C) 配成 I²C -> fail / 10（退出码 1）
python3 -B -m pcb_doctor firmware-easyeda examples/badge-firmware/badge-snapshot.json \
  examples/badge-firmware/manifest-wrong-bus.json
```

![嘉立创官方 4 层板原生固件×硬件跨层核验 HTML 报告](docs/images/badge-firmware-dashboard.png)

> 数据提取边界与 Holtek HT16K33A 数据手册依据见 [examples/badge-firmware/README.md](examples/badge-firmware/README.md)。同时，v0.6.x 已针对真实嘉立创工程完成深度门禁校准：
> - **官方 4 层板校准**：有效立创料号仅缺 `Datasheet` 降为 `info` 追溯提示；PCB 底层 0 焊盘二维码丝印 `U6` 识别为 `process-mark` 工艺标记，不误拦官方好板。
> - **`v0.6.1` 真实工程兼容升级**：`.epcb2` 封装 UUID 支持从嵌入 `DEVICE META` 按嘉立创 V3 最终一致性（`ticket`/`client`/`DELETE_DOC`）回退解析；`R-PWR-DECOUP` 兼容真实 `.enet` 的 `Voltage Rated` 耐压键名；立创基础库 `Value=""` 电阻在料号严格一致且阻值唯一时可审计溯源 `LCSC Part Name`/`Description`（附 `阻值来源` / `立创器件名` 中文证据）；`CH340B` 内置上拉悬空 `RST#` 记为 `pass / info`（接地/`0 Ω` 下拉/DNP 仍严格拦截）。

---

## 快速上手与复现

```sh
git clone https://github.com/lsaac1208/pcb-doctor.git
cd pcb-doctor
```

### 1. 运行自动化测试套件

```sh
# 纯 Python 3.9+ 标准库即可运行全部 232 项核心与嘉立创原生测试（19 项可选编译固件测试自动跳过）
python3 -B -m unittest discover -s tests -v

# 如需同时运行 Labs 区的 Zephyr ELF/DTS 编译固件测试（共 251 项），先安装可选依赖：
python3 -m pip install '.[firmware]'
python3 -B -m unittest discover -s tests -v
```

### 2. 嘉立创核心闭环实操（离线即跑）

```sh
# 演示小板四件套全量 pre-order 总检（completeness=full，pass / 100）
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip \
  --html-out /tmp/demo-preorder.html

# 隔离清洗贴片坐标 CPL（移除第 8 行 R2 DNP 泄漏，保留 UTF-16LE BOM+TAB，源 CPL 哈希不变）
python3 -B -m pcb_doctor pack-fix examples/demo-board/r2-dnp.json examples/demo-board/cpl-basis-utf16.csv \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --out /tmp/demo-cpl-clean.csv --approve

# 修复计划 -> dry-run 预览 -> 隔离副本 .evar 授权修复 -> 前后差分与离线闭环 HTML
rm -rf /tmp/pcb-repaired
python3 -B -m pcb_doctor plan examples/usb-c-cc/r2-dnp.json --connector J1 > /tmp/pcb-plan.json
python3 -B -m pcb_doctor fix 'examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3' \
  --plan /tmp/pcb-plan.json --out /tmp/pcb-repaired --schematic Schematic1 --dry-run
python3 -B -m pcb_doctor fix 'examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3' \
  --plan /tmp/pcb-plan.json --out /tmp/pcb-repaired --schematic Schematic1 --approve
python3 -B -m pcb_doctor diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1 > /tmp/pcb-diff.json
python3 -B -m pcb_doctor report examples/usb-c-cc/basis.json --diff /tmp/pcb-diff.json --connector J1 --out /tmp/pcb-report.html

# 一键实演零依赖 11 工具 MCP Server（支持 NDJSON 与 Content-Length 双帧）
python3 -B scripts/demo_mcp_client.py
```

### 3. 嘉立创 EDA 专业版原生扩展包（`.eext` v0.6.1）与 AI Agent MCP

- **一键下载安装**：前往 [GitHub Release v0.6.1](https://github.com/lsaac1208/pcb-doctor/releases/tag/v0.6.1) 下载 `pcb-doctor-ext-0.6.1.eext`（或在本地运行 `python3 -B easyeda-extension/build_eext.py --out /tmp/pcb-doctor-ext-0.6.1.eext`），在嘉立创 EDA 专业版扩展管理器中导入本地扩展。兼容 `engines.eda >= 2.2.0`（含 `4.1.105+`），原理图与 PCB 顶部均提供「快速体检」「核对发单混包」「导出取证快照」菜单（详见 [easyeda-extension/README.md](easyeda-extension/README.md)）。
- **AI Agent / MCP 接入**：根目录内置 [SKILL.md](SKILL.md) 与零依赖 MCP Server（`python3 -m pcb_doctor.mcp_server` 或 `pip install .` 后直接运行 `pcb-doctor-mcp`），暴露 **11 个确定性工具**（10 个纯只读 + 1 个独占新建 HTML 报告，绝不修改源工程）：

```json
{
  "mcpServers": {
    "pcb-doctor": {
      "command": "python3",
      "args": ["-m", "pcb_doctor.mcp_server"],
      "cwd": "/absolute/path/to/pcb-doctor"
    }
  }
}
```

---

## 核心命令一览

| 子命令 | 作用 | 退出码约定 |
| --- | --- | --- |
| `pre-order` | 一键投板总检：原理图/变体 + 订单混包归属（`--bom`/`--compare-variant`/`--intent`）+ 参考 CPL + `.epcb2` 同步 + Gerber ZIP，标注 `completeness`（`full`/`partial`）并支持 `--html-out` | `0` pass / `1` fail / `2` unknown |
| `firmware-easyeda` | **零依赖嘉立创原生跨层核验**：核验任意 `.enet` 2.0.0（+ 可选 `.eprj3`）与固件外设清单的 I²C/SPI 引脚、并联上拉、硬件地址绑带与协议模式 | `0` pass / `1` fail / `2` unknown |
| `audit` | 多规则审查（USB-C CC、电源去耦与耐压、I²C 并联上拉、晶振负载、MCU 复位、LED 限流、BOM 一致性、变体差集） | `0` pass / `1` fail / `2` unknown |
| `plan` / `fix` / `diff` | 生成前置条件修复计划 → 默认 `--dry-run` 预览 / `--approve` 隔离副本修补 `.evar`（可选 `--verify` 调 EDA 重采）→ 确定性前后差分 | `0` 成功 / `1` fail / `2` unknown 或 rejected |
| `pcb-sync` | 离线解析 `.epcb2` 增量日志，核验器件缺失、封装 UUID 漂移与焊盘网络（识别 0 焊盘工艺标记） | `0` pass / `1` fail / `2` unknown |
| `pack-check` / `pack-fix` | 贴片坐标 CPL（UTF-16LE TAB / UTF-8 CSV）× 有效 BOM × PCB 旋转/顶底层门禁，及隔离清洗 DNP 泄漏 | `0` pass / `1` fail / `2` unknown 或 rejected |
| `collect` | 通过嘉立创 EDA CLI 在临时副本无头导出 `.enet` 2.0.0、变体 BOM 与 `--cpl-out` 原始贴片坐标 | `0` 成功 / `2` 取证失败 |
| `report` | 将证据、`report/v2` 或 `fix --verify` 闭环结果渲染为零外链 CSP 离线单页 HTML | `0` 成功 / `2` 不可读 |
| `firmware-check` | Labs：深入 Zephyr 4.2 编译产物（ELF/BIN/DWARF/DTS）× Seeed XIAO Sense v1.1 核验 | `0` pass / `1` fail / `2` unknown |
| `mcp` | 启动零依赖 stdio MCP Server（JSON-RPC 2.0，NDJSON 与 `Content-Length` 双帧，11 工具） | `0` 正常退出 |

---

## 现场实机取证与写后复验（嘉立创 EDA 专业版 `4.1.105`）

```sh
project='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
python3 -B -m pcb_doctor collect "$project" --schematic Schematic1 --variant basis > /tmp/live-basis.json
python3 -B -m pcb_doctor collect "$project" --schematic Schematic1 --variant R2-DNP > /tmp/live-dnp.json

rm -rf /tmp/live-repaired
python3 -B -m pcb_doctor plan /tmp/live-dnp.json --connector J1 > /tmp/live-plan.json
python3 -B -m pcb_doctor fix "$project" --plan /tmp/live-plan.json --out /tmp/live-repaired \
  --schematic Schematic1 --approve --verify > /tmp/live-fix.json
python3 -B -m pcb_doctor report /tmp/live-fix.json --out /tmp/live-closed-loop.html
```

> 实机兼容性踩坑与原生 `.evar` 兼容采集路径详见 [嘉立创 EDA 4.1.105 导出研究](docs/easyeda-export-research.md)。

---

## Labs · 编译后固件二进制跨层深度实验（外部样例）

为验证同一「证据优先、绝不凭猜测放行」的门禁思路能否下探到**编译后的真实机器码**，我们在开源 **Seeed XIAO nRF52840 Sense v1.1 + Zephyr 4.2.0** 上实现了 `firmware-check`（需安装可选依赖 `pip install '.[firmware]'`）：直接从最终 `zephyr.dts`、`zephyr.elf`（符号表 + DWARF 结构体偏移）与 58,816 字节原始 `zephyr.bin` 定位仅差 2 个字节的 TWIM 引脚表与驱动 I²C 地址，再沿封装球位追到板级焊盘与发单 BOM。

- 该外部样例硬件文件取自 Seeed 官方 KiCad v1.1 工程（详见 [examples/xiao-sense/README.md](examples/xiao-sense/README.md) 中对本机导入测试边界的说明）。
- 为便于评委一键复现全部 5 组真实判例，已将对应编译产物与板级复现包 `xiao-sense-firmware-review-bundle.tar.gz` 随 [GitHub Release v0.6.1](https://github.com/lsaac1208/pcb-doctor/releases/tag/v0.6.1) 一起发布，解压后执行 `python3 examples/xiao-sense/replay.py <解压目录>` 即可重放。

---

## 坦诚的边界与文档索引

- **数据来源区分**：`examples/demo-board/`（原创 2 层 `40.64 × 25.4 mm` 演示小板，SCH/PCB DRC 均 0 违规）与 `examples/usb-c-cc/` 为嘉立创 `4.1.105` **真机导出**；`examples/badge-firmware/` 为基于官方 4 层板真实 `.epcb2`/`.esch2` 抽取的**离线复现快照**；`examples/power-mcu/` 与 `examples/pack-cpl/` 为按官方格式构建的**建模夹具**。演示小板的实物回板通电对比与桌面 GUI 插件导入录屏将随实物回板后补充。
- **当前明确不做**：PCB 自动改线/铺铜、Gerber 物理间距/阻抗场求解、多图页或共享分组的 `.evar` 自动写回，以及依赖大模型主观判断的「黑盒打分」。

| 文档 | 内容 |
| --- | --- |
| [SKILL.md](SKILL.md) | AI Agent 接入与 11 工具 MCP 参数规范 |
| [easyeda-extension/README.md](easyeda-extension/README.md) | 嘉立创原生 `.eext` v0.6.1 扩展包工程与构建说明 |
| [examples/demo-board/README.md](examples/demo-board/README.md) | 可打样 2 层双变体演示小板（Gerber / BOM / UTF-16LE CPL） |
| [examples/badge-firmware/README.md](examples/badge-firmware/README.md) | 嘉立创官方 4 层开源板原生固件×硬件跨层核验复现 |
| [examples/xiao-sense/README.md](examples/xiao-sense/README.md) | Labs：Zephyr 4.2 ELF/BIN/DWARF × XIAO Sense 五判例复现 |
| [docs/multi-board-benchmark.md](docs/multi-board-benchmark.md) | 多工程跨板卡实测基准（含 4 层 295 器件开源板 29 ms 解析） |
| [docs/external-board-trial.md](docs/external-board-trial.md) | 官方 4 层开源板实机试跑记录与工程边界 |
| [docs/community-trial-kit.md](docs/community-trial-kit.md) | 外部试用招募与大众评审预演包 |
| [docs/demo-video-script.md](docs/demo-video-script.md) | 3 分钟一镜到底录屏演示脚本 |
| [docs/product-frontier-research.md](docs/product-frontier-research.md) | 竞品对比、产品前沿边界与验收演进 |
