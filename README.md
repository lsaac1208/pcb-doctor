# PCB Doctor · 嘉立创 EDA 首板上电与装配变体闭环验收工具

[![CI](https://github.com/lsaac1208/pcb-doctor/actions/workflows/ci.yml/badge.svg)](https://github.com/lsaac1208/pcb-doctor/actions/workflows/ci.yml)

**PCB Doctor 帮助工程师在发单前回答两个问题：手里这份 BOM 和贴片坐标符合哪个装配版本？按这个版本生产，设计中承诺的功能条件还成立吗？** 它读取嘉立创专业版工程与变体导出，逐项给出位号、引脚和文件差异。CLI 与 MCP 可在本地复跑同一份验收。EDA 扩展提供原理图快速体检。

- **参赛赛道**：工具生态赛道（确定性规则内核 + 隔离副本受控修复 + 一键投板总检 HTML + 零依赖 MCP/Skill + 嘉立创 `.eext` 插件生态）
- **运行依赖**：仅需 **Python 3.9+**（嘉立创核心命令零第三方依赖、Linux / macOS / Windows 离线即跑，支持 `pip install .` / `python3 -m pcb_doctor`）；实时取证与写后重采需本机安装嘉立创 EDA 专业版桌面客户端（已实测 macOS `4.1.105`）
- **统一参赛话题**：`#嘉立创EDA AI生态热身赛`（同步保留灵感库完整短语：`#嘉立创EDA CLI API AI硬件开发工具生态热身赛`）

---

## 复现一次混用装配文件的订单

这块 USB-C 板有两个装配版本。基础版需要 R2，故障演示变体 R2-DNP 将 R2 标为不装。以下命令选择基础版作为生产目标，却交给工具一份 R2-DNP 的 BOM 和一份基础版贴片坐标。可从仓库根目录运行，无需 EDA 客户端。

```sh
cd examples/demo-board
python3 -B ../../scripts/pcb_doctor.py pre-order basis.json \
  --bom bom-r2-dnp.csv --cpl cpl-basis-utf16.csv \
  --compare-variant r2-dnp.json --intent reversible-usbc.intent.json \
  --html-out /tmp/pcb-doctor-order.html
```

预期退出码为 1，报告的 `orderTrace.classification` 为 `mixed`。发单 BOM 的物料与 R2-DNP 相符，坐标表的装配位号与 Basis 相符。Basis 满足双路 CC 下拉要求，R2-DNP 的 J1.B5 检查失败。把上面命令的 BOM 换成 `bom-basis.csv`，同一组候选和场景下返回 `target`，退出码为 0。HTML 中可展开每个候选的判定依据。

- `--bom` 接收嘉立创英文列的发单 CSV/TSV，支持 UTF-8 与带 BOM 的 UTF-16。比对位号、数量、Value、Footprint、Manufacturer Part 和 Supplier Part。厂商显示名和备注未参与比对。
- `--compare-variant` 可重复。候选须来自同一版网表、原理图与基础 BOM。归属结论限于给定候选的装配内容。多个候选均相符时保留歧义。混包、错版或归属不明时，总检暂停修复计划和依赖所选目标的文件编辑提示。
- `--intent` 声明场景名称、必须装配的位号 `mustFit`、必须留空的位号 `mustOmit` 和必须通过的检查 `requiredChecks`。报告在 `intent` 中判定所选设计快照，在 `orderIntent` 中判定实际订单文件。装配要求直接核对发单 BOM 和坐标表，功能要求还需找到两份文件共同匹配的设计快照。已证实的发单缺料会阻断订单，即使候选归属仍待确认。
- `--reference-cpl` 接收独立保存、同版同坐标系的已批准贴片表。参考位号在出货表中缺失、面别不符或角度偏差超过 0.5° 时阻断。共有位号的中心 X/Y 统一换算为 mm。整组位置符合常见平移、镜像、交换轴或单位比例时要求复核坐标系。未提供基准时，JSON 在 `verificationScope.referencePlacement` 标记 `not-requested`。
- Agent 可在原有 `pcb_doctor_pre_order` 工具上传入 `bom_path`、`cpl_path`、`compare_variants`、`intent_path` 和 `reference_cpl`。文件 SHA-256 记录在 `orderFiles`。

研究依据、产品边界与下一阶段的验收问题见[产品研究](docs/product-frontier-research.md)。

## 固件编译成功，这一版板子能接到它吗？

在 Seeed XIAO nRF52840 Sense v1.1 上，把 Zephyr 板载 IMU 示例的 SDA、SCL 挪到排针 D4、D5，固件仍能编译。在这次构建的 58,816 字节 BIN 中，只有两个引脚选择字节改变。

`firmware-check` 从构建配置和最终设备树得到总线、GPIO 与七位地址，再沿 MCU 封装焊盘追到 U3，核对装配、地址绑带和两颗上拉。传入 `--image` 可核对待烧录 BIN、链接 ELF 与引脚表，传入 `--bom` 可检查发单文件中的四个相关位号。`--html-out` 可生成可展开证据的离线报告。首次使用固件检查需安装可选依赖 `python -m pip install '.[firmware]'`。首个硬件适配范围是 Seeed 公开的 KiCad v1.1 工程。[构建、运行和重放反例](examples/xiao-sense/README.md)

## 与现有官方工具的清晰边界

| 工具 | 定位 | PCB Doctor 的独有工程闭环 |
| --- | --- | --- |
| 官方 `easyeda-schematic-review-skill` | 只读原理图静态审查 | 交叉核验 **原理图 `.enet` × 装配变体 `.evar` × 实际导出 BOM** 三端一致性，证据缺失或变体混用时强制返回 `unknown`（退出码 `2`）拒绝放行 |
| 官方 `eext-bom-compare` | 纯 BOM 表格位号对比 | 结合原理图电气拓扑定位失效引脚/网络（如 `J1.B5 → R2`、`U2.4 → 3V3_MCU → C3`），并支持 **前置条件校验 → 隔离副本 `.evar` 授权写回 → 前后差分与复验** |

---

## 快速上手（3 分钟无 EDA 客户端复现）

```sh
git clone https://github.com/lsaac1208/pcb-doctor.git
cd pcb-doctor
```

仓库包含真实导出、真实日志摘录与人工建模三类离线测试数据：**双变体实物验证小板**（[`examples/demo-board/`](examples/demo-board/README.md)，原创 2 层 `40.64 × 25.4 mm` USB-C + 3.3V LDO 双指示灯工程，`SCH DRC / PCB DRC` 均 0 违规，含嘉立创 EDA `4.1.105` **真实导出**的 `.enet` 2.0.0、双变体 BOM、UTF-16LE 贴片坐标与 15 件套 Gerber）及 **USB-C 最小夹具**（`examples/usb-c-cc/`，同样为真机真实导出）；**PCB 焊盘同步案例**（`examples/pcb-sync/`）中的 `.epcb2` 为自真实 4 层工程摘录的合法 PCB 记录，配套 `synced.json` / `drifted.json` 为离线建模快照；**MCU + LDO 电源树**（`examples/power-mcu/`）与**贴片坐标 CPL**（`examples/pack-cpl/`，含嘉立创真实格式 UTF-16LE BOM + TAB）为按官方格式规范构建的离线夹具。无嘉立创 EDA 客户端即可直接运行全套诊断、PCB 同步、生产包门禁、一键 `pre-order` 总检、MCP 服务、`.eext` 扩展打包与自动化测试：

```sh
# 1. 运行全部自动化验收测试（11 类确定性规则 + 隔离 .evar/.cpl 修复 + 离线 PCB/CPL/Gerber 门禁 + 模拟 EDA `--cpl-out` + MCP 工具与演示客户端 + `.eext` 扩展打包 + 双变体演示板 + HTML 安全）
python3 -B -m unittest discover -s tests -v

# 2. 案例 1（原创真工程 USB-C CC 装配变体）：正常通过 vs 故障拦截
python3 scripts/pcb_doctor.py check examples/usb-c-cc/basis.json --connector J1
python3 scripts/pcb_doctor.py check examples/usb-c-cc/r2-dnp.json --connector J1
python3 scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1

# 3. 案例 2（MCU + LDO 电源树人工建模夹具）：健康 100 分 vs 故障 55 分
python3 scripts/pcb_doctor.py audit examples/power-mcu/healthy.json
python3 scripts/pcb_doctor.py audit examples/power-mcu/faulty.json

# 4. 案例 3（可打样 2 层演示小板一键四件套 pre-order 总检 + 安全 CPL 清洗 pack-fix + 一键 MCP 演示）
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip \
  --html-out /tmp/demo-preorder.html
python3 -B -m pcb_doctor pack-fix examples/demo-board/r2-dnp.json examples/demo-board/cpl-basis-utf16.csv \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --out /tmp/demo-cpl-clean.csv --approve
python3 -B scripts/demo_mcp_client.py

# 5. 案例 4（修复计划 → dry-run 预览 → 授权修复隔离副本 → 差分与离线 HTML 体检报告）
rm -rf /tmp/pcb-repaired
python3 scripts/pcb_doctor.py plan examples/usb-c-cc/r2-dnp.json --connector J1 > /tmp/pcb-plan.json
python3 scripts/pcb_doctor.py fix 'examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3' \
  --plan /tmp/pcb-plan.json --out /tmp/pcb-repaired --schematic Schematic1 --dry-run
python3 scripts/pcb_doctor.py fix 'examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3' \
  --plan /tmp/pcb-plan.json --out /tmp/pcb-repaired --schematic Schematic1 --approve
# 离线环境以 basis.json 作为修复后期望快照代理；对修复副本执行真 EDA 重新取证请使用下方 fix --verify
python3 scripts/pcb_doctor.py diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1 > /tmp/pcb-diff.json
python3 scripts/pcb_doctor.py report examples/usb-c-cc/basis.json --diff /tmp/pcb-diff.json --connector J1 --out /tmp/pcb-report.html
```

打开 `/tmp/pcb-report.html` 即可查看**零外部资源依赖**（内联 CSS/JS 且启用 CSP `default-src 'none'`）的单页交互体检仪表盘，包含健康度环、修复前后分数跃升、网表零误改标识、状态筛选/搜索、器件 Datasheet 链接（含立创/原厂手册）、亮暗色切换与 Markdown 纪要导出。

---

## 核心命令一览

| 子命令 | 作用 | 退出码约定 |
| --- | --- | --- |
| `collect` | 通过嘉立创 EDA CLI 在临时副本中无头打开 `.eprj3`，导出真实 `.enet` 网表与变体 BOM（加 `--cpl-out <path>` 可在同一会话原样导出 UTF-16LE 贴片坐标 CPL） | `0` 成功 / `2` 取证失败 |
| `check` | 首版兼容命令：检查指定 USB-C 受电连接器分立 CC1/CC2 5.1 kΩ 下拉与装配 | `0` pass / `1` fail / `2` unknown |
| `audit` | 多规则审查（`R-USBC-CC`、`R-PWR-DECOUP`、`R-I2C-PULLUP`、`R-XTAL-LOAD`、`R-MCU-RESET`、`R-LED-LIMIT`、`R-BOM-SYNC`、`R-EVAR-DIFF`），输出 `report/v2` 与 0–100 健康度 | `0` pass / `1` fail / `2` unknown |
| `plan` | 从审查证据生成带显式前置条件的修复计划 `repair-plan/v1` | `0` |
| `fix` | 默认 `--dry-run` 预览；加 `--approve` 校验前置条件后仅在隔离 `--out` 副本修补 `.evar` 并核验源工程目录 SHA-256 零变动；加 `--verify` 调 EDA 重新取证并复验 | `0` 通过或有效 dry-run / `1` 复验仍 fail / `2` 前置条件不符或 rejected |
| `diff` | 确定性比对两份证据/报告的网表等价性、BOM 增删、健康度变化与检查项翻转 | `0` |
| `pcb-sync` | 直接解析 `.epcb2` 增量日志，核验器件缺失、封装 UUID 漂移与原理图↔PCB 焊盘网络同步（`R-PCB-SYNC`） | `0` pass / `1` fail / `2` unknown |
| `pack-check` | 核验贴片坐标 CPL（支持嘉立创 UTF-16LE TAB 与 UTF-8 CSV）× 有效 BOM × 可选 PCB 旋转角/顶底层 | `0` pass / `1` fail / `2` unknown |
| `pack-fix` | 默认 `--dry-run` 预览；加 `--approve` 在隔离 `--out` 路径移除 DNP 泄漏/非 BOM 幽灵位号（原样保留 UTF-16LE BOM+TAB）并自动复验 | `0` 通过或有效 dry-run / `1` 复验仍 fail / `2` rejected |
| `pre-order` | 一键投板总检：合并 `audit` + 可选 `pcb-sync` + `pack-check` + Gerber ZIP 归档完整度（`R-GERBER-PACK`），可加 `--html-out` 输出单页总检 HTML | `0` pass / `1` fail / `2` unknown |
| `report` | 将 `evidence`、`report/v2`（含 `audit`/`pcb-sync`/`pack-check`/`pre-order`）或 `fix --verify` 闭环结果渲染为离线 HTML（输出含 `reportStatus`） | `0` 渲染成功 / `2` 输入不可读或缺少可渲染报告 |
| `firmware-check` | 核对 XIAO Sense v1.1 的 Zephyr 构建与 U3，支持待烧录 BIN、发单 BOM 及离线 HTML | `0` 通过，`1` 不一致，`2` 证据不足 |
| `mcp` | 启动零依赖 stdio MCP Server（JSON-RPC 2.0，兼容 NDJSON 与 `Content-Length` 双帧，暴露 10 个门禁工具：9 个纯只读 + 1 个独占新建 HTML 报告，绝不修改工程文件） | `0` 正常退出 |

---

## AI Agent 与 MCP 生态集成（供其他参赛 Agent 直接调用）

仓库根目录自带标准 [SKILL.md](SKILL.md) 与零依赖 MCP Server（`python3 -m pcb_doctor.mcp_server` 或 `python3 scripts/pcb_doctor.py mcp`），可直接接入 Claude Code、Codex、OpenCode、Cursor 及嘉立创专用 Agent：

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

MCP 暴露 `pcb_doctor_audit`、`pcb_doctor_plan`、`pcb_doctor_diff`、`pcb_doctor_fix_preview`、`pcb_doctor_pcb_sync`、`pcb_doctor_pack_check`、`pcb_doctor_pre_order`、`pcb_doctor_pack_fix_preview`（固定只读预览不写盘）、`pcb_doctor_firmware_check` 与 `pcb_doctor_report` 共 **10 个确定性工具**。

也可直接打包并安装嘉立创 EDA 专业版原生扩展包（`.eext`），在编辑器顶部菜单栏一键执行快速体检与快照导出（详见 [easyeda-extension/README.md](easyeda-extension/README.md)）：

```sh
python3 -B easyeda-extension/build_eext.py --out /tmp/pcb-doctor-ext.eext
```

---

## 从嘉立创 EDA 桌面客户端现场取证与写后复验

本机已实测 macOS 嘉立创 EDA 专业版 `4.1.105`。程序自动在 `PATH`（`lceda-pro`）与 macOS 应用目录查找 CLI，也可通过 `--eda-cli` 指定路径，并在 EDA 子进程中剥离 `ELECTRON_RUN_AS_NODE`：

```sh
project='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'

# 现场重新取证（源工程只读零改动）
python3 scripts/pcb_doctor.py collect "$project" --schematic Schematic1 --variant basis > /tmp/live-basis.json
python3 scripts/pcb_doctor.py collect "$project" --schematic Schematic1 --variant R2-DNP > /tmp/live-dnp.json

# 生成计划并执行「授权隔离修复 + EDA 重新采集 + 差分复验」完整闭环
rm -rf /tmp/live-repaired
python3 scripts/pcb_doctor.py plan /tmp/live-dnp.json --connector J1 > /tmp/live-plan.json
python3 scripts/pcb_doctor.py fix "$project" --plan /tmp/live-plan.json --out /tmp/live-repaired \
  --schematic Schematic1 --approve --verify > /tmp/live-fix.json
python3 scripts/pcb_doctor.py report /tmp/live-fix.json --out /tmp/live-closed-loop.html
```

> 注：嘉立创 EDA `4.1.105` 直接向 `getBomFile` 传入故障变体配置会超时。`collect` 已采用实测可靠的兼容路径：解析原理图目录下的原生 `.evar`，在临时工程副本上应用明确的 `{"Add into BOM":"no"}` 漏装记录，再调用客户端重新导出默认 BOM 并核对差集完全一致（详见 [嘉立创 EDA 导出研究](docs/easyeda-export-research.md)）。

---

## 可运行的测试案例（≥ 3 组）

| 案例 | 输入文件 | 运行命令 | 预期结果与退出码 |
| --- | --- | --- | --- |
| **案例 1 · USB-C 正常/故障变体（真实导出）** | `examples/usb-c-cc/basis.json`、`r2-dnp.json` 及原创 `.eprj3` 工程 | `python3 scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1` | 正常版 `pass`（`100` 分，退出码 `0`）；故障版 `fail`（`75` 分，退出码 `1`），定位 `J1.B5 → R2` 并产出 `FIX-001` |
| **案例 2 · MCU + LDO 电源树多规则（建模夹具）** | `examples/power-mcu/healthy.json`、`faulty.json`（`bomSource=fixture-modeled`，无对应 `.eprj3`） | `python3 scripts/pcb_doctor.py audit examples/power-mcu/faulty.json` | 健康版 `pass`（`100` 分，退出码 `0`）；故障版 `fail`（`55` 分，退出码 `1`），拦截 `U2` 去耦电容 `C3` DNP、`C1` 耐压 6.3V < 7.5V 阈值、BOM 封装/料号漂移 |
| **案例 3 · 异常防误放行 & 隔离修复闭环** | 缺失 BOM / 冒充基础 BOM / 共享分组 / 错位号前置条件 | `python3 -B -m unittest discover -s tests -v` | 异常证据强制返回 `unknown`（退出码 `2`）；前置条件不符拒绝写入（`rejected`，退出码 `2`）；合规审批仅改副本 `.evar`，源工程 SHA-256 零变动 |

---

## 目标验收表（可机测）

| ID | 类别 | 权重 | 目标与二元验收条件 | 证据 / 命令 |
| --- | --- | ---: | --- | --- |
| **G1** | 核心 | 25% | **多规则精准诊断**：USB-C 正常版 `100` 分通过、故障版 `75` 分精准定位 `J1.B5→R2`；电源树健康版 `100` 分、故障版 `55` 分拦截去耦 DNP + 耐压不足 + BOM 漂移 | `audit` 与 `test_engine_and_repair.py` / `test_acceptance.py` |
| **G2** | 核心 | 25% | **证据不足与冒充零误放行**：缺少目标 BOM、用基础 BOM 冒充故障 BOM、重复/多余位号等均返回 `unknown`（退出码 `2`）并阻断修复计划 | `check` / `audit` 单测与临时对抗脚本 |
| **G3** | 核心 | 25% | **前置条件门禁与隔离修复闭环**：`--dry-run` 零写入；`--approve` 仅清除目标变体独占 `.evar` 漏装记录，源工程所有文件 SHA-256 零变动；不符前置条件返回 `rejected`（退出码 `2`）；`diff` 验证网表零误改且健康度跃升至 `100` | `plan` + `fix` + `diff` 及 `RepairTests` |
| **G4** | 核心 | 15% | **离线交付与安全报告**：零外链单页交互 HTML 报告支持健康度环、筛选搜索、修复前后闭环面板、严格 XSS 转义与 `http(s)` 链接白名单 | `report` 与 `test_report_html.py` |
| **G5** | 延伸 | 10% | **社区实测与现场演示**：至少 1 名外部试用者按任务卡完成复现留 Issue；演示视频覆盖正常、故障、异常拦截及条件反转闭环；尝试至少 1 个外部 `.eprj3` 工程并如实记录边界 | [大众评审任务卡](docs/public-review-task-card.md) + Issue + 视频 |

---

## 当前明确边界（不做与后续规划）

- **当前明确不做**：PCB 走线/铺铜自动修改、Gerber/钻孔物理场求解、多图页或嵌套/共享分组的 `.evar` 自动写回、替代器件类变体写回、以及依赖外部大模型 API 的主观裁判。此外，`fix` 对源工程所在目录做整目录哈希与隔离复制，**要求每个 `.eprj3` 工程独占独立目录**（遵循嘉立创文件夹工程默认规范）。
- **后续演进**：完成 `examples/demo-board/` 实物回板与 C-to-C 正反插实拍对比、升级复测新版嘉立创 EDA 客户端（`4.1.117+` / `4.1.123+` 原生变体 BOM 接口）、扩充更多真实开源 `.eprj3` 外部夹具。

---

## 仓库文档索引

- [Agent Skill 接入规范（SKILL.md）](SKILL.md)
- [嘉立创 EDA 专业版原生 `.eext` 扩展包工程](easyeda-extension/README.md)
- [可免费打样 2 层双变体实物验证小板（含 Gerber / BOM / UTF-16LE CPL）](examples/demo-board/README.md)
- [多工程跨板卡实测基准（Multi-Board Benchmark）](docs/multi-board-benchmark.md)
- [官网立项申报书与可机测验收表](docs/proposal-and-acceptance.md)
- [大众评审 10 分钟统一任务卡与反馈模板](docs/public-review-task-card.md)
- [外部试用招募文案与大众评审预演包（G5.1）](docs/community-trial-kit.md)
- [3 分钟一镜到底录屏演示脚本（G5.2）](docs/demo-video-script.md)
- [外部 4 层开源 `.eprj3` 工程实机全链路试跑记录（G5.3）](docs/external-board-trial.md)
- [嘉立创 EDA 4.1.105 导出研究与实测记录](docs/easyeda-export-research.md)
