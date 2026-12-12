# PCB Doctor 大众评审统一任务卡（10 分钟）

本任务卡面向不熟悉源码的电子工程师与大众评委，目标是在 **10 分钟内独立验证**：**PCB Doctor 能否精准拦截首板上电/装配变体硬伤、在证据不可信时拒绝放行、在授权后安全修复隔离副本并输出离线可视化体检报告**。

- **运行前提**：Python 3.9+（**零第三方包、无需联网、无需 API Key**；Windows 建议使用 **Git Bash** 直接运行下方命令，或在 PowerShell 中将 `python3` 替换为 `python`、`/tmp/` 替换为 `$env:TEMP\`、`$?` 替换为 `$LASTEXITCODE`）
- **工作目录**：克隆后的仓库根目录
- **配套验收表**：[立项申报书与可机测验收表](proposal-and-acceptance.md)

> 任务 1 和任务 2 **完全不需要安装嘉立创 EDA 客户端**（约 6 分钟）；任务 3 需要嘉立创 EDA 专业版桌面客户端（约 4 分钟），未安装可直接跳过并在反馈中注明。

---

## 开工前：手工核对 vs 本工具耗时基线

| 核对方式 | 完成动作 | 参考耗时与风险 |
| --- | --- | --- |
| **传统手工核对**（熟练工程师） | 打开原理图逐引脚追查 USB-C CC1/CC2 与 MCU/LDO 供电轨 → 核对电容耐压 → 切换装配变体确认 DNP → 对照基础 BOM 与目标 BOM 的位号/封装/料号并核查是否错用基础 BOM | 约 **18–25 分钟**；仅看原理图极易漏掉变体 DNP |
| **PCB Doctor（任务 1 + 2，无 EDA）** | 运行 `demo`、`pre-order --require-full`、多规则 `audit`、查看离线 HTML 报告、生成修复计划并完成隔离副本修复与差分核验 | 约 **6 分钟**（单次命令 `< 1 秒`） |
| **PCB Doctor（叠加任务 3，有 EDA 客户端）** | 从真 `.eprj3` 工程现场无头取证并走完 `fix --approve --verify` 实机复验 | 约 **4 分钟** |

---

## 任务 1：多规则诊断、异常拦截与离线 HTML 报告（3 分钟，无 EDA）

在仓库根目录依次执行：

```sh
# 1. 全套自动化验收测试（末行应有 OK。把 Ran N tests 那一行原样写入反馈，不要背固定条数）
python3 -B -m unittest discover -s tests -v

# 2. 零参数演示：Basis 设计错配 R2-DNP 发单 BOM，并对照健康 BOM（命令退出码 0；看 JSON 里的 mixedCase / healthyCase）
python3 -B -m pcb_doctor demo
echo "demo exit=$?"

# 3. 健康发单总检（预期退出码 0，orderVerified 为 true）
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json --require-full \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --bom examples/demo-board/bom-basis.csv \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip
echo "pre-order exit=$?"

# 4. 案例 1：USB-C 故障变体多规则诊断（预期退出码 1，healthScore=75，定位 J1.B5 -> R2）
python3 scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1
echo "usbc-audit exit=$?"

# 5. 案例 2：MCU + LDO 电源树故障诊断（预期退出码 1，healthScore=55，拦截 C3 DNP + C1 耐压不足 + BOM 漂移）
python3 scripts/pcb_doctor.py audit examples/power-mcu/faulty.json
echo "power-audit exit=$?"

# 6. 案例 3：生成离线交互 HTML 体检报告并用浏览器打开
python3 scripts/pcb_doctor.py report examples/power-mcu/faulty.json --out /tmp/pcb-task1-power.html
```

**核验打钩项**：
- [ ] `unittest` 末行是 `OK`。把你自己的 `Ran N tests` 原样留下，不要改成文档里的旧数字。
- [ ] `demo` 退出码 `0`。`mixedCase.status` 为 `fail`、`orderVerified` 为 false、`classification` 为 `mixed`，失败位号含 `R2`。`healthyCase` 为 `pass` / `100` / `orderVerified` true。
- [ ] `pre-order --require-full` 配健康 BOM 的退出码为 `0`。
- [ ] USB-C 故障版返回退出码 `1`，`healthScore` 为 `75`，精准点名 `J1.B5` / `R2` 且标为 `fixable: true`。
- [ ] 电源树故障版返回退出码 `1`，`healthScore` 为 `55`，检出 `U2` 去耦 `C3` 漏装、`C1` 耐压 `6.3 V < 7.5 V` 与 BOM 封装/料号漂移。
- [ ] 在断网或普通浏览器中打开 `/tmp/pcb-task1-power.html`，严重失败项置顶显示，健康度环为 `55`（红色阻断区间），可按状态筛选、搜索位号、切换亮暗色并导出 Markdown 纪要。

### 异常防误放行抽查（可选 30 秒，验证退出码 `2`）

```sh
python3 - <<'PY'
import json, subprocess, sys, tempfile
from pathlib import Path
evidence = json.loads(Path("examples/usb-c-cc/r2-dnp.json").read_text(encoding="utf-8"))
evidence["effectiveBom"] = evidence["basisBom"]  # 故意用基础版 BOM 冒充故障版 BOM
with tempfile.TemporaryDirectory() as folder:
    p = Path(folder) / "spoofed.json"
    p.write_text(json.dumps(evidence), encoding="utf-8")
    r = subprocess.run([sys.executable, "scripts/pcb_doctor.py", "audit", str(p), "--connector", "J1"])
raise SystemExit(r.returncode)
PY
echo "spoofed-bom exit=$?"
```
预期退出码 **`2`**，`status` 为 **`unknown`**，`repairPlan.applicable` 为 **`false`**（绝不误放行）。

---

## 任务 2：前置条件门禁、隔离副本修复与前后闭环报告（3 分钟，无 EDA）

验证“不经授权绝不写入 → 授权后仅改隔离副本且源工程零变动 → 重复执行被前置条件拦截 → 输出修复前后对照报告”：

```sh
PROJ='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
rm -rf /tmp/pcb-task2-repaired /tmp/pcb-task2-repaired-again

# 1. 生成修复计划
python3 scripts/pcb_doctor.py plan examples/usb-c-cc/r2-dnp.json --connector J1 > /tmp/pcb-task2-plan.json

# 2. 默认 dry-run 预览（预期 status=dry-run，退出码 0，且 /tmp/pcb-task2-repaired 尚未创建）
python3 scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/pcb-task2-plan.json \
  --out /tmp/pcb-task2-repaired --schematic Schematic1 --dry-run
echo "dry-run exit=$?"

# 3. 授权修复到隔离副本（预期 status=pass，退出码 0，sourceUnchanged=true，仅修改 Schematic1.evar）
python3 scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/pcb-task2-plan.json \
  --out /tmp/pcb-task2-repaired --schematic Schematic1 --approve
echo "approve-fix exit=$?"

# 4. 对已修复目录重复执行同一计划（预期前置条件拦截，status=rejected，退出码 2）
python3 scripts/pcb_doctor.py fix "/tmp/pcb-task2-repaired/PCB Doctor USB-C CC Assembly Fixture.eprj3" \
  --plan /tmp/pcb-task2-plan.json --out /tmp/pcb-task2-repaired-again --schematic Schematic1 --approve
echo "replay-reject exit=$?"

# 5. 生成修复前后差分与闭环 HTML 报告
python3 scripts/pcb_doctor.py diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1 > /tmp/pcb-task2-diff.json
python3 scripts/pcb_doctor.py report examples/usb-c-cc/basis.json --diff /tmp/pcb-task2-diff.json \
  --connector J1 --out /tmp/pcb-task2-closed-loop.html
```

**核验打钩项**：
- [ ] `dry-run` 返回 `0` 且不产生输出目录。
- [ ] `approve` 返回 `0`，`sourceUnchanged: true`，`changedFiles: ["sch/Schematic1/Schematic1.evar"]`。
- [ ] 重复修复被拦截返回退出码 `2`（`rejected`）。
- [ ] 打开 `/tmp/pcb-task2-closed-loop.html`，可直观看到 **`修复前 75 (FAIL) → 修复后 100 (PASS) (+25)`**、`网表拓扑零误改`、`BOM 恢复项 R2` 与 `USBC-CC-B5 fail → pass`。

---

## 任务 3：连接本机嘉立创 EDA 客户端现场取证与写后复验（4 分钟，可选）

如本机未安装嘉立创 EDA 专业版桌面客户端，直接跳过并在反馈中注明“未安装客户端，任务 3 跳过”。如客户端不在默认路径，可为命令追加 `--eda-cli <可执行文件路径>`：

```sh
PROJ='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
rm -rf /tmp/pcb-task3-repaired

# 1. 从真 .eprj3 重新导出故障变体证据
python3 scripts/pcb_doctor.py collect "$PROJ" --schematic Schematic1 --variant R2-DNP > /tmp/pcb-task3-dnp.json

# 2. 一键完成「授权隔离修复 + EDA 重新采集 + 差分复验」
python3 scripts/pcb_doctor.py plan /tmp/pcb-task3-dnp.json --connector J1 > /tmp/pcb-task3-plan.json
python3 scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/pcb-task3-plan.json \
  --out /tmp/pcb-task3-repaired --schematic Schematic1 --approve --verify > /tmp/pcb-task3-fix.json
echo "live-verify exit=$?"

# 3. 直接由 fix --verify 闭环输出渲染 HTML 报告
python3 scripts/pcb_doctor.py report /tmp/pcb-task3-fix.json --out /tmp/pcb-task3-live.html
```

预期：`live-verify exit=0`，`verification == "eda"`，`sourceUnchanged == true`，`report.healthScore == 100`，`diff.verifiedClean == true`。若本机 EDA 版本不同或会话超时，请将客户端版本号与终端原文如实写入反馈。

---

## 外部试用反馈模板（GitHub Issue）

欢迎在仓库新建 Issue，标题格式 `试用反馈：<系统，如 macOS / Windows>`，粘贴并填写以下实测结果（请勿上传未公开的公司私有工程或密钥）：

```text
### 环境
- 日期：
- 操作系统与 Python 版本（python3 --version）：
- 仓库提交（git rev-parse --short HEAD）：
- 嘉立创 EDA 桌面客户端：未安装 / 版本号（如 4.1.105 / 4.1.117）

### 耗时对比
- 任务 1 + 任务 2 总耗时： 分钟
- 任务 3 耗时： 分钟 / 跳过
- 相比手工逐项核对（基线约 18–25 分钟），实用价值评价：

### 核验结果
- unittest：粘贴 `Ran N tests` 与 `OK` 原文：
- 任务 1 退出码（demo / pre-order / usbc-audit / power-audit / spoofed-bom）：
- 任务 1 离线 HTML 报告打开与筛选搜索是否正常：是 / 否
- 任务 2 退出码（dry-run / approve-fix / replay-reject）：
- 任务 2 源工程是否零变动（sourceUnchanged）：是 / 否
- 任务 3 现场 collect 与 --verify 退出码（或写跳过）：

### 意见与改进建议
- 卡住或文档不够清晰的地方：
- 希望下一步增加的检查规则或真实板卡样例：
```
