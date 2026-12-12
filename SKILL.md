---
name: pcb-doctor
description: >-
  Use when gating a JLCPCB EasyEDA Pro .eprj3 board before fabrication: first-power-on
  acceptance, USB-C CC pull-downs, power-rail decoupling, assembly-variant .evar diffs,
  BOM/CPL production-pack checks, offline HTML reports, the PCB Doctor MCP server, or
  XIAO BLE Sense v1.1 Zephyr IMU firmware/assembly checks.
  在 easyeda-cli-skill 或 easyeda-eprj3-skill 生成或改版嘉立创 EDA 工程之后、投板之前调用：
  首板上电验收、USB-C CC、电源去耦、装配变体 .evar、BOM/CPL 生产包核验、离线 HTML 报告与 MCP Server。
---

# PCB Doctor

确定性验收门禁。规则在本地对「原理图网表 × 装配变体 `.evar` × BOM/CPL」做交叉验算。证据不足时拒绝放行，不把缺证当成通过。

## 何时调用

在 AI Agent 用 `easyeda-cli-skill` 或 `easyeda-eprj3-skill` 生成、改版或导出嘉立创 EDA 工程之后，下单贴片之前调用本 Skill。典型时机：

- 改了 USB-C 受电、CC 下拉、电源去耦或装配变体，需要投板前结论
- 拿到 `.eprj3` 证据 JSON，要输出 `pass` / `fail` / `unknown` 和 0–100 健康度
- 变体把器件标成不装配，要先看修复计划与 `.evar` 补丁预览
- 要核对 BOM/CPL 生产包，或留下一份离线 HTML 报告给人工复核

先用 `audit` 检查装配快照。发单前用 `pre-order --require-full`，或调用 `pcb_doctor_pre_order` 并传入 `"require_full": true`。仅当 `orderVerified=true` 才能确认本工具覆盖的发单检查已全部通过。部分检查可单独通过，查看 `missingStages` 与 `verificationScope` 可知未核范围。XIAO BLE Sense v1.1 的固件任务需要 `.[firmware]` 和 `pcb_doctor_firmware_check`。

## CLI

在仓库根目录执行。嘉立创核心命令使用 Python 3.9+ 标准库。

```sh
python3 scripts/pcb_doctor.py audit <evidence.json> --connector J1
python3 scripts/pcb_doctor.py plan <evidence.json> --connector J1
python3 scripts/pcb_doctor.py diff <before.json> <after.json> --connector J1
python3 scripts/pcb_doctor.py fix <project.eprj3> --plan <plan.json> --out <empty-dir> --schematic Schematic1 --dry-run
python3 scripts/pcb_doctor.py fix <project.eprj3> --plan <plan.json> --out <empty-dir> --schematic Schematic1 --approve
python3 scripts/pcb_doctor.py pcb-sync <evidence.json> <project.eprj3>
python3 scripts/pcb_doctor.py pack-check <evidence.json> <cpl.csv> [--project <project.eprj3>]
python3 scripts/pcb_doctor.py pre-order <evidence.json> --require-full --project <project.eprj3> --bom <order.csv> --cpl <cpl.csv> --gerber <gerber.zip>
python3 scripts/pcb_doctor.py report <evidence-or-report.json> --out report.html
python3 scripts/pcb_doctor.py mcp
```

`fix --out` 要求新目录或空目录，并与源工程目录互不包含。默认只预览。只有经用户授权后才加 `--approve`。本版计划绑定器件和变体 ID，旧计划缺少绑定字段时应重新取证、生成计划。`--verify` 会重新核对源证据，并在副本重采和审查通过后才发布。仅离线写入时 `edaRechecked=false`，不能宣称通过了重采。`pack-fix` 只发布复核通过的新文件，目标已存在时拒绝覆盖。

| 退出码 | 含义 |
| --- | --- |
| `0` | 审查命令所选范围内通过。预览、计划、差分或报告命令成功只表示操作成功。 |
| `1` | 检出明确冲突，包括混包。 |
| `2` | 证据不足、参数错误、写入条件不符或重采复验被拒绝。 |

## MCP Server

stdio 服务：`python3 -m pcb_doctor.mcp_server`。日志只写 stderr，不要并进协议流。请求可以用每行一条 JSON，或 `Content-Length` 帧；响应沿用同一种帧。

把 `cwd` 指到仓库根目录（或任何已能 `import pcb_doctor` 的目录）。下面这一段可用于 Claude Code、Codex、OpenCode、Cursor 和嘉立创 Agent：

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

`tools/list` 是参数契约的来源。

| 工具 | 必填参数 | 结果 |
| --- | --- | --- |
| `pcb_doctor_audit` | `evidence_path` | `pcb-doctor/report/v2`（8 类原理图/变体/高频硬件规则） |
| `pcb_doctor_plan` | `evidence_path` | `pcb-doctor/repair-plan/v1` |
| `pcb_doctor_diff` | `before_path`、`after_path` | `pcb-doctor/diff/v1` |
| `pcb_doctor_fix_preview` | `project_path`、`plan_path`、`out_dir` | 前置条件与 `.evar` 补丁预览，不写盘 |
| `pcb_doctor_report` | `input_path`、`out_html_path` | 离线单页 HTML（独占新建，拒绝覆盖） |
| `pcb_doctor_pcb_sync` | `evidence_path`、`project_path` | 离线 `.epcb2` PCB 同步结论 |
| `pcb_doctor_pack_check` | `evidence_path`、`cpl_path` | 提供 `project_path` 时对照 PCB 中心、旋转角与图层 |
| `pcb_doctor_pre_order` | `evidence_path` | 完整核验须传 `require_full=true`、`project_path`、`bom_path`、`cpl_path`、`gerber_path`，核对 `orderVerified` |
| `pcb_doctor_firmware_check` | `build_dir`、`pcb_path`、`schematic_path` | XIAO BLE Sense v1.1 的 Zephyr IMU 与板级装配核验。收到烧录镜像时附 `image_path`，收到发单 BOM 时附 `bom_path`。[输入与复现](examples/xiao-sense/README.md) |
| `pcb_doctor_firmware_easyeda` | `evidence_path`、`manifest_path` | 纯标准库零依赖核验嘉立创原生 `.enet` 2.0.0 硬件拓扑与固件外设清单（I²C/SPI 引脚、上拉、硬件地址绑带与协议模式，可选 `.eprj3` 焊盘核验）。[官方 4 层板复现](examples/badge-firmware/README.md) |
| `pcb_doctor_pack_fix_preview` | `evidence_path`、`cpl_path`、`out_path` | 贴片坐标 CPL 清洗预览（固定 `approve=false`，绝不写盘） |

可选参数：`connector`、`ground`（默认 `GND`）、`schematic`、`diff_path`、`pcb_name`、`project_path`、`cpl_path`、`gerber_path`、`bom_path`、`reference_cpl`、`compare_variants`、`require_full`、`intent_path`、`image_path`。审查结论在 `structuredContent.status`。`isError: true` 只表示这次调用没跑成（读文件失败、参数非法以外的运行错误），不是板子 `fail`。

## 边界

- Gerber 检查覆盖归档、制造层与钻孔文件格式。提供 PCB 时还对照内铜层叠、飞针表、外层铜 D03 焊盘中心、受支持的板框和镀通孔。不能替代 DRC，未核验全部布线、非金属化孔、长槽方向、间距、阻抗或电路功能。
- 不自动改 PCB 走线、铺铜或封装坐标。CLI 写盘仅限用户显式 `--approve` 后的隔离 `.evar` 变体恢复或隔离 `pack-fix` 清洗副本，源工程与源 CPL 保持 SHA-256 零变动。
- MCP 默认不修改任何工程或已有文件。`pcb_doctor_fix_preview` 与 `pcb_doctor_pack_fix_preview` 固定只读预览不写盘；`pcb_doctor_report` 仅独占新建 `.html` / `.htm` 报告文件。
- 确认发单文件属于另一变体或多变体混包时拦截。证据缺失、候选无法区分时应补充材料，禁止用默认值补全后下结论。
