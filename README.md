# PCB Doctor · 嘉立创 EDA 投板前确定性硬件验收与受控修复工作台

[![CI](https://github.com/lsaac1208/pcb-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/lsaac1208/pcb-doctor/actions/workflows/ci.yml)
[![GitHub Release](https://img.shields.io/github/v/release/lsaac1208/pcb-doctor)](https://github.com/lsaac1208/pcb-doctor/releases/latest)
[![Python 3.9+](https://img.shields.io/badge/python-3.9%2B-2563eb)](#快速上手与复现)

**设计要求 USB-C 正反两面都能上电，发单 BOM 却漏了 R2。贴片坐标、PCB 和制板文件看起来都正常，能发现吗？**

PCB Doctor 将嘉立创 EDA 专业版工程与待上传文件逐项比对，指出冲突的位号、引脚、网络和文件行号。AI Agent 可以通过 MCP 请求核验和修复预览。判定由本地规则完成，授权写入只在隔离副本上进行。

在源码根目录可以直接跑这两条。`demo` 退出码 `0` 只表示命令跑完：混包案例本身是 `fail`。

```sh
python3 -B -m pcb_doctor demo
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json --require-full \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --bom examples/demo-board/bom-basis.csv \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip
```

`examples/demo-board/` 的实物打样和通电对比还没做。`.eext` 在嘉立创 EDA 桌面里的点击导入也还没录屏。离线命令通过，不能写成已经回板或已经在桌面扩展里点过导入。

- **当前源码为 v0.7.1**。历史版本请使用对应标签的说明。详见 [核验范围与回归方法](docs/verification-0.7.1.md) 与 [更新日志](CHANGELOG.md)。
- **运行环境**为 Python 3.9+。核心 CLI、11 个 MCP 工具与本机桥接 `serve` 使用同一套 Python 规则，嘉立创原生检查与跨仓库 `.epcb2` 审计只需标准库。桌面扩展用 JavaScript 做快速检查，配合 `pcb-doctor serve` 可直连完整 Python 规则核验引擎。实机取证需要嘉立创 EDA 专业版。
- **参赛赛道**为工具生态赛道，`#嘉立创EDA AI生态热身赛` / `#嘉立创EDA CLI API AI硬件开发工具生态热身赛`。

## 复现一次装配混包

目标为基础版 `Basis`，需要 USB-C 下拉电阻 `R1` 和 `R2`。下面故意选择缺少 R2 的 `R2-DNP` 发单 BOM，贴片坐标仍来自基础版。在源码根目录运行，无需启动嘉立创 EDA。

```sh
work=$(mktemp -d)
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json --require-full \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --bom examples/demo-board/bom-r2-dnp.csv \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --compare-variant examples/demo-board/r2-dnp.json \
  --intent examples/demo-board/reversible-usbc.intent.json \
  --gerber examples/demo-board/gerber.zip \
  --html-out "$work/pcb-doctor-order.html"
```

- **混包会被拦截**。命令退出 `1`，`orderTrace.classification=mixed`，`fail / 25`。报告列出 BOM 缺少 R2、候选变体冲突和发单意图冲突，并暂停依赖目标变体的修复建议。
- **换回正确文件**。仅将 `--bom` 改为 `examples/demo-board/bom-basis.csv`，得到 `target`、`pass / 100`、`orderVerified=true`，退出 `0`。

![PCB Doctor 混合订单拦截离线 HTML 仪表盘实拍](docs/images/preorder-mixed-dashboard.png)

> 基于 `v0.6.2` 同源样式渲染的离线 HTML 无头浏览器实拍：顶部先给出「禁止投板 · orderVerified: 否」与 R2 / 订单冲突根因卡片，再展示 `25` 健康度（`60` 项检查：通过 `57`、失败 `3`）。

**用于发单核验时启用 `--require-full`，或在 MCP 传入 `"require_full": true`**。只有 `orderVerified=true` 才能得到 `pass`。默认模式可单独检查部分文件，缺少发单 BOM 时即使局部检查得到 100 分也不能确认订单。独立的已批准参考 CPL 可通过 `--reference-cpl` 添加。候选对照只说明装配内容是否匹配，无法证明文件来自哪次历史导出。

Gerber 绑定支持带 `FlyingProbeTesting.json` 的嘉立创原生导出，使用未旋转、未镜像、未缩放的毫米外层铜文件。核对器件位置、引脚网络、内铜序号、外层 D03 焊盘中心、受支持的直线与圆弧混合板框与 `"R"` 长槽、镀通孔中心、孔径和槽长。缺少对应证据时无法确认整单。该检查未验证全部铜形、走线、非金属化孔、长槽方向、阻抗或上电功能，仍需执行 EDA DRC 和实物验证。

## 怎么读 status、completeness 与 orderVerified

| 字段 | 含义 |
| --- | --- |
| `status` | 已执行的检查结论。确定冲突为 `fail`，退出 `1`。只有证据不足时为 `unknown`，退出 `2`。 |
| `completeness` | 设计、PCB、实际发单 BOM、实际 CPL 和 Gerber 五个阶段均有输入时为 `full`。有输入也可能核验失败。 |
| `orderVerified` | 五项齐全且全部检查通过，PCB 放置、层叠、板框、镀通孔、飞针表与外层铜焊盘中心的对照也通过时才为 `true`。 |
| `verificationScope` 与 `missingStages` | 分别列出检查范围和未提供的阶段。`orderFiles` 保存所读发单文件的 SHA-256。 |

## 官方四层板的固件清单核验

`firmware-easyeda` 读取固件外设清单和嘉立创 `.enet` 2.0.0 快照，可加 `--project` 对照 PCB 焊盘。它核对器件身份、装配、I²C / SPI 接线、上拉与声明的绑带。空清单、证据不足的外接模块、无法区分的共享片选都会提示复核。

官方 Prompt Badge 的 U1 为 **CH32V203C8T6**。原工程有 295 个 PCB 放置对象，其中 294 个为电气器件，U6 为工艺标记。以下命令使用仓库中的 **264 件离线重建快照**，含 8 个总线相关器件和 256 颗 LED。快照附有 `i2cLedMatrix` 证据，直接用原始导出而缺少这项证据时，两颗 HT16K33A 的地址仍为 `unknown`。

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

> [官方工程来源和矩阵地址依据](examples/badge-firmware/README.md) 解释了快照如何生成（上图为 U2 错填 `0x71` 实拍：19 项检查通过 18、失败 1，顶部直接阻断位号 `U2`）。LSM6DS3TR-C 的 SCL / SDA 是复用脚，只有四条 SPI 信号与同一对端匹配时才跳过相应 I²C 上拉检查。

---

## 快速上手与复现

```sh
git clone https://github.com/lsaac1208/pcb-doctor.git
cd pcb-doctor
```

### 1. 运行自动化测试套件

```sh
# 未安装可选工具或板文件时，相关测试会列为 skipped。
python3 -B -m unittest discover -s tests -v

# 这一步安装 Zephyr DTS / ELF 解析器。完整测试还需要 Node、ARM GCC 及 Seeed 板文件。
python3 -m pip install '.[firmware]'
```

详见 [完整测试环境、构建与源码包复验](docs/verification-0.7.1.md)。`Ran` 包括跳过的用例，完整环境要求零跳过。外部 9 仓库 28 块公开工程的实测表现见 [公开 EasyEDA Pro 28 板外部基准](docs/evidence/external-boards-benchmark.md)（27/28 成功离线解析，1 个源提交缺少 `.epcb2` 的工程安全报错）。

### 2. 嘉立创核心闭环实操（离线即跑）

```sh
work=$(mktemp -d)
# 设计、PCB、发单 BOM、CPL 和 Gerber 均已提供，预期 pass / 100。
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json --require-full \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --bom examples/demo-board/bom-basis.csv \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip \
  --html-out "$work/demo-preorder.html"

# 隔离清洗贴片坐标 CPL（移除第 8 行 R2 DNP 泄漏，保留 UTF-16LE BOM+TAB，源 CPL 哈希不变）
python3 -B -m pcb_doctor pack-fix examples/demo-board/r2-dnp.json examples/demo-board/cpl-basis-utf16.csv \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --out "$work/demo-cpl-clean.csv" --approve

# 以下是独立的原理图样例。先预览，再授权生成副本。
project='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
python3 -B -m pcb_doctor plan examples/usb-c-cc/r2-dnp.json --connector J1 > "$work/plan.json"
python3 -B -m pcb_doctor fix "$project" --plan "$work/plan.json" --out "$work/repaired" --dry-run
python3 -B -m pcb_doctor fix "$project" --plan "$work/plan.json" --out "$work/repaired" --approve

# 对照仓库内两份既有快照。此处没有重采刚写出的副本。
python3 -B -m pcb_doctor diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1 > "$work/diff.json"
python3 -B -m pcb_doctor report examples/usb-c-cc/basis.json --diff "$work/diff.json" --connector J1 --out "$work/report.html"

# 一键实演零依赖 11 工具 MCP Server（支持 NDJSON 与 Content-Length 双帧）
python3 -B scripts/demo_mcp_client.py
```

`pack-fix` 先复核候选内容，只能独占新建文件。清掉坐标里的 R2 可以满足 DNP 装配要求，USB-C 双面受电要求依然不满足。先确认生产目标，再决定是否改订单。

### 3. 嘉立创扩展与 AI Agent

在源码根目录运行 `python3 -B easyeda-extension/build_eext.py --out /tmp/pcb-doctor-ext-0.7.1.eext`，通过嘉立创 EDA 专业版扩展管理器导入。扩展支持快速体检、核对发单混包、导出快照，以及在「关于」中凭令牌连接本机 `pcb-doctor serve` 回环服务以调用完整 9 类规则与 `pre-order` 核验（默认未连桥接或仅用离线子集时始终返回 `orderVerified=false`；详情见 [扩展说明](easyeda-extension/README.md)）。

[SKILL.md](SKILL.md) 提供接入约定。MCP 共 11 个工具，其中 10 个只读，另外一个仅独占新建 HTML 报告。源码方式可使用以下配置，安装 wheel 后也可直接执行 `pcb-doctor-mcp`。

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
| `pre-order` | `--require-full` 要求设计、PCB、BOM、CPL 与 Gerber 全部通过。可用 `--compare-variant`、`--intent`（含 `railVoltages` / `externalPullups`）、`--reference-cpl` 和 `--html-out` 添加变体、意图、位置基准与报告 | `0` pass / `1` fail / `2` unknown |
| `firmware-easyeda` | **零依赖嘉立创原生跨层核验**：核验 `.enet` 2.0.0（+ 可选 `.eprj3`）与固件外设清单的 I²C/SPI 引脚、并联上拉、硬件地址绑带与协议模式 | `0` pass / `1` fail / `2` unknown |
| `audit` | 多规则审查（USB-C CC 与严格 5 V `VBUS` 推断、电源去耦与耐压、I²C 并联上拉与跨板连接器外部上拉、晶振负载、MCU 复位、LED 限流、`R_*`/`C_*`/`F_*`/`FB_*` 功能位号、BOM 一致性、变体差集） | `0` pass / `1` fail / `2` unknown |
| `plan` / `fix` / `diff` | 生成前置条件修复计划 → 默认 `--dry-run` 预览 / `--approve` 隔离副本修补 `.evar`（可选 `--verify` 调 EDA 重采）→ 确定性前后差分 | `0` 成功 / `1` fail / `2` unknown 或 rejected |
| `pcb-sync` | 离线解析 `.epcb2` 增量日志，核验器件缺失、器件与封装 UUID、图元 ID 和焊盘网络（识别 0 焊盘工艺标记） | `0` pass / `1` fail / `2` unknown |
| `pack-check` / `pack-fix` | 贴片坐标 CPL（UTF-16LE TAB / UTF-8 CSV）× 有效 BOM × PCB 中心、旋转与顶底层核验，及隔离清洗 DNP 泄漏 | `0` pass / `1` fail / `2` unknown 或 rejected |
| `collect` | 通过嘉立创 EDA CLI 在临时副本无头导出 `.enet` 2.0.0、变体 BOM 与 `--cpl-out` 原始贴片坐标 | `0` 成功 / `2` 取证失败 |
| `report` | 将证据、`report/v2` 或 `fix --verify` 闭环结果渲染为零外链 CSP 离线单页 HTML | `0` 成功 / `2` 不可读 |
| `firmware-check` | Labs：深入 Zephyr 4.2 编译产物（ELF/BIN/DWARF/DTS）× Seeed XIAO Sense v1.1 核验 | `0` pass / `1` fail / `2` unknown |
| `mcp` | 启动零依赖 stdio MCP Server（JSON-RPC 2.0，NDJSON 与 `Content-Length` 双帧，11 工具） | `0` 正常退出 |
| `serve` | 为嘉立创桌面扩展启动只读本机回环 HTTP 桥接（`127.0.0.1` / `::1`，默认随机令牌 + Origin/Host/并发保护，可选 `--project-root`） | `0` 正常退出 |

---

## 现场实机取证与写后复验（嘉立创 EDA 专业版 `4.1.105`）

```sh
work=$(mktemp -d)
project='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
python3 -B -m pcb_doctor collect "$project" --schematic Schematic1 --variant basis > "$work/basis.json"
python3 -B -m pcb_doctor collect "$project" --schematic Schematic1 --variant R2-DNP > "$work/dnp.json"
python3 -B -m pcb_doctor plan "$work/dnp.json" --connector J1 > "$work/plan.json"
python3 -B -m pcb_doctor fix "$project" --plan "$work/plan.json" --out "$work/repaired" \
  --schematic Schematic1 --approve --verify > "$work/fix.json"
python3 -B -m pcb_doctor report "$work/fix.json" --out "$work/closed-loop.html"
```

本版 `collect` 会记录原理图摘要。修复前核对目标变体 ID、器件身份和覆盖记录。`--verify` 还会在写前比对 EDA 取证摘要，并在临时副本中重采。只有复验通过、网表不变且 BOM 仅增加计划内位号，才发布副本。旧计划缺少绑定字段时请重新生成。旧快照本身缺少原理图摘要时，报告会显示 `schematicBound=false`。离线写入成功仅说明副本修改符合计划。

> 实机兼容性踩坑与原生 `.evar` 兼容采集路径详见 [嘉立创 EDA 4.1.105 导出研究](docs/easyeda-export-research.md)。

---

## Labs · 编译后固件二进制跨层深度实验（外部样例）

为验证同一「证据优先、绝不凭猜测放行」的门禁思路能否下探到**编译后的真实机器码**，我们在开源 **Seeed XIAO nRF52840 Sense v1.1 + Zephyr 4.2.0** 上实现了 `firmware-check`（需安装可选依赖 `pip install '.[firmware]'`）：直接从最终 `zephyr.dts`、`zephyr.elf`（符号表 + DWARF 结构体偏移）与 58,816 字节原始 `zephyr.bin` 定位仅差 2 个字节的 TWIM 引脚表与驱动 I²C 地址，再沿封装球位追到板级焊盘与发单 BOM。

- 该外部样例硬件文件取自 Seeed 官方 KiCad v1.1 工程（详见 [examples/xiao-sense/README.md](examples/xiao-sense/README.md) 中对本机导入测试边界的说明）。
- 为便于评委一键复现全部 5 组真实判例，已将对应编译产物与板级复现包 `xiao-sense-firmware-review-bundle.tar.gz` 随 [GitHub Release v0.7.1](https://github.com/lsaac1208/pcb-doctor/releases/tag/v0.7.1) 一起发布（SHA-256 校验与 5 组输出见 [XIAO 复现公开证据](docs/evidence/xiao-sense-replay-summary.md)），解压后执行 `python3 examples/xiao-sense/replay.py <解压目录>` 即可重放。
- 完整的公开验证结果与可复现构建物清单见 [v0.7.1 公开核验汇总](docs/evidence/v0.7.1-verification-summary.md)。

---

## 坦诚的边界与文档索引

- **数据来源区分**：`examples/demo-board/`（原创 2 层 `40.64 × 25.4 mm` 演示小板，SCH/PCB DRC 均 0 违规）与 `examples/usb-c-cc/` 为嘉立创 `4.1.105` **真机导出**；`examples/badge-firmware/` 为基于官方 4 层板真实 `.epcb2`/`.esch2` 抽取的**离线复现快照**；`examples/power-mcu/` 与 `examples/pack-cpl/` 为按官方格式构建的**建模夹具**。演示小板的实物回板通电对比与桌面 GUI 插件导入录屏将随实物回板后补充。
- **当前明确不做**：PCB 自动改线/铺铜、Gerber 物理间距/阻抗场求解、多图页或共享分组的 `.evar` 自动写回，以及依赖大模型主观判断的「黑盒打分」。

| 文档 | 内容 |
| --- | --- |
| [更新日志](CHANGELOG.md) | 从 v0.5.0 至 v0.7.1 的各版本核心变更与发布说明 |
| [v0.7.1 核验说明](docs/verification-0.7.1.md) | 完整测试环境、发单检查范围与版本回归 |
| [v0.7.1 公开核验汇总](docs/evidence/v0.7.1-verification-summary.md) | 跨 Python 版本实测、构建物 SHA-256 与演示输出 |
| [外部 28 板公开基准](docs/evidence/external-boards-benchmark.md) | 9 个开源仓库 28 块 `.eprj3`/`.epcb2` 离线审计实测 |
| [SKILL.md](SKILL.md) | AI Agent 接入与 11 工具 MCP 参数规范 |
| [easyeda-extension/README.md](easyeda-extension/README.md) | 嘉立创原生 `.eext` 扩展工程与构建说明 |
| [examples/demo-board/README.md](examples/demo-board/README.md) | 可打样 2 层双变体演示小板（Gerber / BOM / UTF-16LE CPL） |
| [examples/badge-firmware/README.md](examples/badge-firmware/README.md) | 嘉立创官方 4 层开源板原生固件×硬件跨层核验复现 |
| [examples/xiao-sense/README.md](examples/xiao-sense/README.md) | Labs：Zephyr 4.2 ELF/BIN/DWARF × XIAO Sense 五判例复现 |
| [docs/multi-board-benchmark.md](docs/multi-board-benchmark.md) | 历史多工程基准及当时的解析耗时 |
| [docs/external-board-trial.md](docs/external-board-trial.md) | 官方 4 层开源板实机试跑记录与工程边界 |
| [docs/community-trial-kit.md](docs/community-trial-kit.md) | 外部试用招募与大众评审预演包 |
| [docs/demo-video-script.md](docs/demo-video-script.md) | 3 分钟一镜到底录屏演示脚本 |
| [docs/product-frontier-research.md](docs/product-frontier-research.md) | 竞品对比、产品前沿边界与验收演进 |
