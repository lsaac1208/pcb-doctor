# PCB Doctor 立项申报书与可机测验收表

- **项目名称**：PCB Doctor｜嘉立创 EDA 首板上电与装配变体闭环验收工具
- **参赛赛道**：工具生态赛道（确定性 CLI + 隔离副本受控写回 + 零依赖离线 HTML 报告，不依赖大模型裁判）
- **核验日期**：2026-12-04
- **运行环境**：macOS，Python 3.9+（零第三方依赖）；实时取证与写后重采实测于嘉立创 EDA 专业版 `4.1.105`
- **命令面**：`collect`、`check`、`audit`、`plan`、`fix`、`diff`、`report`（均已实现并通过自动化单测）

本文供两处使用：**第 1 节**可直接抄录到嘉立创官网报名表单四栏；**第 2 节**为可由 AI 评审与专家逐项机测打钩的二元目标验收表（G1–G5）。所有通过条件仅收录仓库内已经真实实现并验证通过的能力。

---

## 1. 官网报名表单直接抄录

以下四个代码块与官网报名页四栏同名，纯正文无 Markdown 表格，可直接整段粘贴。若表单有字数限制，优先保留每栏前两句与末尾“当前明确不做”一句。

### 场景与痛点

```text
在硬件首板打样与 AI 辅助画板场景中，最昂贵的事故往往不是画错连线，而是“原理图画对了，但贴片交付错了”：例如 USB-C 5 V 受电接口的 CC1/CC2 5.1 kΩ 下拉电阻、或 MCU/LDO 供电轨的去耦电容在装配变体中被标为不焊接（DNP），导致首板单面插不上电或反复复位；又或者目标 BOM 与原理图封装、立创料号漂移，甚至在 4.1.105 变体 BOM 导出超时时误拿基础版 BOM 顶替交厂。只看原理图静态审查看不到装配变体排除项，只做纯 BOM 表格对比又无法结合电路拓扑判断哪颗漏装会导致上电硬伤。PCB Doctor 面向使用嘉立创 EDA 的硬件工程师与 AI 硬件工作流，对“原理图真实网表 × 装配变体 .evar × 实际导出 BOM”做确定性交叉验收，并对满足前置条件的变体漏装提供隔离副本受控修复与写后复验闭环；凡证据缺失、版本混用或前置条件不符，一律返回 unknown/rejected（退出码 2），坚决拒绝错误放行。
```

### 核心功能

```text
本工具采用零第三方依赖的 Python 确定性引擎，核心形成「取证 collect → 多规则诊断 audit → 修复计划 plan → 授权隔离写回与复验 fix → 差分核验 diff → 离线交互报告 report」完整闭环：1）确定性四类规则引擎，覆盖 USB-C 独立 5.1 kΩ CC 下拉与短接/漏装核验（R-USBC-CC）、有源 IC 供电轨去耦电容装配及额定电压 ≥1.5× 轨压筛查（R-PWR-DECOUP）、网表与 BOM 位号/封装/取值/立创料号/Datasheet 追溯核验（R-BOM-SYNC）、以及基础与目标 BOM 差集相对 .evar 声明的一致性门禁（R-EVAR-DIFF），输出 0–100 可解释健康度；2）受控修复闭环，默认 dry-run 预览，显式传入 --approve 后校验唯一位号、基础 BOM 在册、目标变体独占分组等前置条件，仅在隔离输出目录修补 .evar 并校验源工程所有文件 SHA-256 零改动，可选 --verify 调 EDA 重新导出并验证网表拓扑零误改、BOM 仅恢复预期位号；3）零外链单页离线交互 HTML 体检报告，展示健康度环、修复前后分数跃升与状态翻转、筛选搜索、安全白名单 Datasheet 链接及 Markdown 纪要导出。相比官方 easyeda-schematic-review-skill（只读原理图静态检查，不解析 .evar 变体差集也不写回）和 eext-bom-compare（纯表格对比，不结合原理图拓扑），PCB Doctor 补齐了装配变体电气验收与受控修复复验这一工程断层。当前明确不做：PCB 走线/铺铜自动改图、Gerber/物理场仿真、多图页或共享分组自动写回、替代器件类变体写回，以及依赖大模型做主观放行判决。
```

### EDA 接入方案

```text
通过嘉立创 EDA 专业版桌面客户端内置 CLI 深度接入（已实测 macOS 4.1.105）。脚本自动探测 PATH 中的 lceda-pro 与 macOS 应用内可执行文件，并支持 --eda-cli 显式指定；调用 EDA 子进程时自动剥离 ELECTRON_RUN_AS_NODE 环境变量以避免会话启动失败。collect 将 .eprj3 索引及 sch/pcb/panel 目录复制到临时沙箱后执行 open --path <副本> --headless true，确认打开副本后调用 invoke 执行仓内 scripts/easyeda_capture.js，经 eda.sch_ManufactureData.getNetlistFile(..., 'JLCEDA')、getBomFile 和 getAssemblyVariantsConfigs() 获取真实 .enet 2.0.0 网表、基础 BOM 与变体列表。针对 4.1.105 将故障变体直接传入 getBomFile 超时的实测缺陷，工具解析原理图目录下的原生 .evar 文件，校验单图页、无嵌套分组及 {"Add into BOM":"no"} 明确漏装记录，在临时副本应用漏装后重新由 EDA 导出 BOM 并核对差集，保证源工程只读无损。fix 的写回路径同样解析 .eprj3 索引、.esch2 图元属性与 .evar 日志行，仅在隔离目录精准删除目标变体独占的不装配覆盖，并支持写后立即重跑 collect + audit + diff 完成闭环复验。接入实测细节与版本边界记录在 docs/easyeda-export-research.md。
```

### 预期交付与验证

```text
仓库交付内容均已在 Python 3.9+ 离线通过 30 项自动化单测（含原有 4 项首版验收用例，全部向后兼容）：1）原创带双原生装配变体的嘉立创工程 examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3 及经 4.1.105 真实导出的快照 basis.json、r2-dnp.json；2）按 .enet 2.0.0 结构人工建模的 MCU+LDO 电源树离线夹具 examples/power-mcu/healthy.json 与 faulty.json（bomSource=fixture-modeled，无对应 .eprj3）；3）缺失目标 BOM、基础版 BOM 冒充故障版、共享变体分组与前置条件不符等异常对抗用例；4）零外部资源依赖单页离线交互 HTML 体检报告生成器与 CSP/XSS/危险协议拦截单测；5）中文 README、可机测目标验收表及 10 分钟大众评审任务卡。无嘉立创客户端的评委可直接运行 audit/plan/fix/diff/report 与 unittest 验证全部核心目标；安装 4.1.105 客户端后可直接对真 .eprj3 跑通 collect 与 fix --approve --verify 实机闭环。当前明确不计入本次通过条件：实板打样正反插示波器实测、PCB 版图同步/Gerber 反建网表、外部开源工程批量兼容。后续扩展均遵循“先补失败测试、再写实现、再更新验收表”的透明原则。
```

---

## 2. 可机测目标验收表

计分规则：**G1–G4 为核心目标（合计 90%）**，**G5 为延伸目标（10%）**。每一项均为二元判定：全部子条件成立得满该项权重，任一子条件不成立得 0 分。无嘉立创 EDA 桌面客户端环境即可完成 G1–G4 全部机测（90%）。

业务退出码约定：`pass` = `0`，`fail` = `1`，`unknown` / `rejected` = `2`（同时校验 stdout JSON 的 `status` 字段以区分参数错误）。

### 核心目标（90%）

#### G1 · 多规则精准诊断与向后兼容（权重 25%）
通过条件同时成立：
1. 原首版 `check` 兼容：`basis.json` 返回退出码 `0`（`pass`，`J1.A5→R1`、`J1.B5→R2`）；`r2-dnp.json` 返回退出码 `1`（`fail`，定位 `J1.B5→R2`）。
2. USB-C 多规则 `audit`：`examples/usb-c-cc/r2-dnp.json` 返回退出码 `1`、`healthScore == 75`、`fixableCount == 1`，`repairPlan.actions[0]` 为 `FIX-001` / `restore-variant-assembly` / `R2`。
3. 电源树多规则 `audit`：`examples/power-mcu/healthy.json` 返回退出码 `0`、`healthScore == 100`；`examples/power-mcu/faulty.json` 返回退出码 `1`、`healthScore == 55`，同时检出 `U2` 去耦 `C3` DNP、`C1` 耐压 `6.3 V < 7.5 V` 阈值及 BOM 封装/料号漂移。

验收命令：
```sh
python3 scripts/pcb_doctor.py check examples/usb-c-cc/basis.json --connector J1
python3 scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1
python3 scripts/pcb_doctor.py audit examples/power-mcu/healthy.json
python3 scripts/pcb_doctor.py audit examples/power-mcu/faulty.json
```

#### G2 · 证据不足与变体冒充零误放行（权重 25%）
通过条件同时成立：
1. 缺失目标 BOM（`effectiveBom = null`）时，`check` 与 `audit` 均返回退出码 `2`、`status == "unknown"`，且 `repairPlan.applicable == false`。
2. 用基础版 BOM 冒充故障版 BOM、或存在未声明 DNP 缺件/重复位号/多余位号时，`audit` 返回退出码 `2`、`status == "unknown"` 并阻断自动修复计划。
3. `tests/test_acceptance.py` 与 `tests/test_engine_and_repair.py` 全部异常对抗用例通过。

验收命令：
```sh
python3 -B -m unittest tests/test_acceptance.py tests/test_engine_and_repair.py -v
```

#### G3 · 前置条件门禁、隔离修复写回与差分闭环（权重 25%）
通过条件同时成立：
1. `fix ... --dry-run` 返回 `status == "dry-run"`（退出码 `0`），不创建输出目录，不修改源工程。
2. `fix ... --approve` 仅在 `--out` 隔离目录移除目标变体独占的 `R2` 不装配记录，返回 `sourceUnchanged == true` 且 `sourceSha256Before == sourceSha256After`（整目录清单摘要一致）；同时对源工程 `.eprj3` 索引单文件执行 `shasum -a 256`，摘要保持 `e04254adeb1da0656afe4947d44d2200c486b063da7e6974f632f823539b0b33` 不变。
3. 重复对已修复目录执行同一计划、传入错误位号/原理图、或目标分组被其他变体共享时，`--approve` 返回 `status == "rejected"`、`--dry-run` 返回 `preconditionsPassed == false`，均以退出码 `2` 退出且不写出输出目录。
4. `diff` 对比修复前后（离线以 `r2-dnp.json` → `basis.json` 作为期望快照代理，或实机 `--verify` 重采结果）输出 `netlistUnchanged == true`、`bomDiff.added == ["R2"]`、`scoreDelta == 25`、`verifiedClean == true`。

验收命令：
```sh
rm -rf /tmp/g3-repaired
python3 scripts/pcb_doctor.py plan examples/usb-c-cc/r2-dnp.json --connector J1 > /tmp/g3-plan.json
python3 scripts/pcb_doctor.py fix 'examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3' \
  --plan /tmp/g3-plan.json --out /tmp/g3-repaired --schematic Schematic1 --dry-run
python3 scripts/pcb_doctor.py fix 'examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3' \
  --plan /tmp/g3-plan.json --out /tmp/g3-repaired --schematic Schematic1 --approve
python3 scripts/pcb_doctor.py diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1
```

#### G4 · 零外部资源依赖离线交互 HTML 体检报告与安全防线（权重 15%）
通过条件同时成立：
1. `report` 子命令能从原始 `evidence`、`report/v2` 或 `fix --verify` 闭环产物生成合法单页 HTML5，**零外部资源依赖**并内嵌浏览器级 CSP（`default-src 'none'`）；若误传入未开启 `--verify` 的 `fix` 结果则拒绝渲染并返回退出码 `2`。
2. 渲染包含健康度 SVG 仪表盘、严重失败置顶排序、筛选/搜索控件、修复前后闭环面板与 `fix --plan --out ... --approve --verify` 命令模板复制按钮。
3. 注入 `<script>alert(1)</script>` 器件名与 `javascript:alert(1)` 手册链接时，严格转义或拦截丢弃，通过 `tests/test_report_html.py` 全部用例。

验收命令：
```sh
python3 -B -m unittest tests/test_report_html.py -v
python3 scripts/pcb_doctor.py report examples/power-mcu/faulty.json --out /tmp/g4-power.html
```

### 延伸目标（10%）

#### G5 · 外部复现、大众任务卡与演示视频异常分支（权重 10%）
三项全部完成得 10%，否则得 0 分（不影响 G1–G4 的 90% 核心达标判定）：
1. 至少 1 名外部试用者按 [大众评审任务卡](public-review-task-card.md) 独立走完无 EDA 任务并在 GitHub Issue 留下可核验退出码与反馈。
2. 项目演示视频完整展示：真实输入诊断 → 条件变化/异常阻断（退出码 `2`）→ 授权隔离修复 → 前后差分与离线 HTML 报告。
3. 选取至少 1 个非本作者绘制的公开 `.eprj3` 工程试跑，如实记录命中结果与版本/结构边界（不伪造通过）。

### 权重汇总

| ID | 类别 | 权重 | 无 EDA 可机测 | 关键断言 |
| --- | --- | ---: | :---: | --- |
| G1 | 核心 | 25% | 是 | USB-C `100/75`、电源树 `100/55`，全规则精准定位 |
| G2 | 核心 | 25% | 是 | 缺 BOM / 冒充 BOM / 越界数据返回 `unknown`（退出码 `2`） |
| G3 | 核心 | 25% | 是 | `dry-run` 零写入、`--approve` 源工程 SHA-256 零变动、异常前置条件 `rejected`、`diff` `verifiedClean: true` |
| G4 | 核心 | 15% | 是 | 零外链 HTML5、闭环对照面板、XSS/危险协议拦截全通过 |
| G5 | 延伸 | 10% | 部分 | 外部 Issue 复现、含异常分支的演示视频、外部 `.eprj3` 实测记录 |
| **合计** | | **100%** | **90% 离线可测** | **核心全部达标即稳定跨越 AI 评审 80% 线** |

---

## 3. 赛程倒排（已扣减 2027 春节假期）

- 官网报名与提交：**2026-12-03 至 2027-02-12**（以活动正文为准，不把聚合列表页 02-28 当宽限）
- 2027 除夕：**2027-02-05（周五）**；正月初一：**2027-02-06（周六）**；截稿：**2027-02-12（初七周五）**
- 评审公示：**2027-03-01 至 2027-03-08**；星火会现场领奖：预计 **2027 年 5–6 月**

| 时间段 | 里程碑与交付 |
| --- | --- |
| **12-04 ～ 12-08** | 推送 GitHub 公开仓库、提交官网立项申请（用本文第 1 节）；升级复测 macOS 官网最新客户端 `4.1.117+` 兼容性 |
| **12-09 ～ 12-19** | 补全原创验证小板 PCB 版图（USB-C + LDO + MCU + LED），持续保持每周 2–3 次真实 Commit；完成至少 1 份外部开源 `.eprj3` 工程试跑 |
| **12-20 ～ 12-30** | 对照嘉立创官方专用 Agent 发布差异说明页；放出 v0.3 可运行预览版并抢元旦前发出首支 3 分钟演示视频 |
| **01-04 ～ 01-24** | 社区试用黄金三周：邀请 5–10 位硬件/嵌入式开发者按任务卡跑完留 Issue，可选补 MCP 封装供其他参赛 Agent 集成 |
| **01-25 ～ 01-31** | **功能冻结**；录制正式版演示视频（含正常、故障、退出码 2 异常阻断与修复翻盘闭环） |
| **02-01 ～ 02-08** | 除夕前完成最终全套测试复跑与标签冻结；**2 月 6–8 日提前提交作品**，绝不拖到初七深夜 |

---

## 4. 双话题与合规核对清单

| 核对项 | 赛事规则 | 当前状态与动作 |
| --- | --- | --- |
| **赛道唯一性** | 每人仅报 1 项、选 1 赛道 | 固定 **工具生态赛道**，不重复申报 AI Agent 赛道 |
| **官网话题** | README 与视频简介须完整保留 `#嘉立创EDA AI生态热身赛` | 已写入 `README.md` 与离线 HTML 页脚；视频发布时务必保留 |
| **灵感库话题差异** | 灵感库文末写作 `#嘉立创EDA CLI API AI硬件开发工具生态热身赛` | `README.md` 已主推官网话题并同步保留该完整短语；提交前再核对表单 |
| **连续开发记录** | 赛期新建 GitHub 公开仓库，禁止临近截止一次性上传 | 今日（开赛第 2 天）即公开仓库并按周持续提交 |
| **3 个可运行案例** | README 须写明安装步骤、运行命令与预期结果 | 已覆盖 USB-C 真实导出变体、MCU+LDO 电源树建模夹具、异常/修复闭环 3 大组共 30 项单测 |
| **演示视频异常分支** | 须展示真实输入、操作过程、可核验结果及**条件变化/异常处理** | 视频脚本必拍：故障拦截（75 分）→ 冒充 BOM 拒放（退出码 2）→ 授权修复（100 分） |
| **现场领奖条款** | 特/金/银奖须本人出席 2027 年 5–6 月星火会（包差旅，不到场视作弃权） | 已确认可到场；奖金为税前由嘉立创代扣代缴 |
| **知识产权与雇员** | 知识产权归作者，授权宣传；嘉立创员工禁止参赛或挂名 | 原创代码与夹具，不含任何未脱敏的公司私有工程 |
