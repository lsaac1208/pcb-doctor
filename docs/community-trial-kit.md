# PCB Doctor 外部试用招募与大众评审预演

> 本文保留早期试跑的命令输出、版本号和计数。使用 v0.7.1 时，请按[当前核验说明](verification-0.7.1.md)重跑并记录本机结果。

给 G5.1 用：邀请不看源码的硬件工程师，按 10 分钟任务卡跑完无 EDA 的任务 1 和任务 2，并把退出码留在 GitHub Issue 里。话题用 `#嘉立创EDA AI生态热身赛`。

本文命令在 macOS、`Python 3.9.6`、仓库根目录实测。默认套件是零依赖核心测试：`python3 -B -W always -m unittest discover -s tests -v`。本机没有安装可选的 `.[firmware]`（`devicetree`、`pyelftools`）时，依赖它们的固件用例会跳过。装上 `python3 -m pip install -e '.[firmware]'` 后再跑同一条 discover，才会执行它们。请把你终端里的 `Ran N tests` 和 `OK` 那一行原样贴上，不要背固定次数。

本机没有安装 PowerShell（`pwsh` 不存在）。下面的 PowerShell 写法是任务卡里的替换规则，退出码来自对应的 macOS 命令，不是 pwsh 实测。

## 1. GitHub 置顶 Issue 全文版

标题建议：`[置顶] 招募 10 分钟外部试用：留下退出码就行`

正文：

```text
PCB Doctor 正在为嘉立创 EDA 工具生态热身赛征集外部试用。它检查原理图网表、装配变体和 BOM 是否一致；证据不够时返回 unknown（退出码 2），不会把缺证当成通过。

你不需要读源码，也不需要 API Key。只需要 Python 3.9 或更高版本。任务 1 和任务 2 大约 6 分钟，不必安装嘉立创 EDA。任务 3 才需要桌面客户端；没装就跳过，并在 Issue 里写「未安装」。

请先看任务卡，再按表单留言。请勿上传密钥，或未公开的公司工程、网表、BOM 和截图。

仓库：https://github.com/lsaac1208/pcb-doctor
任务卡：https://github.com/lsaac1208/pcb-doctor/blob/main/docs/public-review-task-card.md
验收表：https://github.com/lsaac1208/pcb-doctor/blob/main/docs/proposal-and-acceptance.md
试用反馈：https://github.com/lsaac1208/pcb-doctor/issues/new?template=trial-feedback.yml
案例投稿：https://github.com/lsaac1208/pcb-doctor/issues/new?template=case-submission.yml
Skill：https://github.com/lsaac1208/pcb-doctor/blob/main/SKILL.md

请粘贴你自己的 `Ran N tests` 与 `OK` 那一行。没装 `.[firmware]` 时跳过的是可选固件测试，不是失败。不要改成某一版写死的次数。

USB-C 故障变体 audit 的预期是退出码 1、healthScore 75、定位 J1.B5 / R2。用基础 BOM 冒充故障 BOM 的预期是退出码 2、status unknown。这些数字来自维护者本机，若你的输出不同，请原样贴上，不要改成跟我们一样。

#嘉立创EDA AI生态热身赛
```

## 2. 立创开源广场 / 嘉立创社区长帖版

标题建议：`10 分钟复核一块板的装配变体：PCB Doctor 外部试用`

正文：

```text
画原理图的时候，USB-C 的 CC 下拉和电源去耦都在。切到某个装配变体，它们可能被标成不焊接。只看原理图不容易发现，只对两张 BOM 表又不知道哪一颗会让首板上不了电。

PCB Doctor 在本机用 Python 做这件检查，不调用大模型，也不要 API Key。仓库是 MIT 协议：

https://github.com/lsaac1208/pcb-doctor

想帮忙的同学，按这份 10 分钟任务卡做任务 1 和任务 2 即可（约 6 分钟，不用装嘉立创 EDA）：

https://github.com/lsaac1208/pcb-doctor/blob/main/docs/public-review-task-card.md

做完以后用这个表单留下操作系统、Python 版本、提交哈希和退出码：

https://github.com/lsaac1208/pcb-doctor/issues/new?template=trial-feedback.yml

如果你有可以公开的故障案例，或一块能引用的开源 .eprj3，走另一个表单。私有工程请只写脱敏后的现象和位号，不要附文件：

https://github.com/lsaac1208/pcb-doctor/issues/new?template=case-submission.yml

维护者本机（macOS，Python 3.9.6）看到的结果是：USB-C 基础变体 audit 退出码 0、健康度 100；R2 不装配变体退出码 1、健康度 75，阻断 J1.B5 → R2；冒充基础 BOM 时退出码 2、status 为 unknown、修复计划不适用。电源树样例是建模夹具，不是真实导出。你的数字若不同，以你的终端原文为准。

验收表和一份公开 4 层板的解析记录在这里：

https://github.com/lsaac1208/pcb-doctor/blob/main/docs/proposal-and-acceptance.md
https://github.com/lsaac1208/pcb-doctor/blob/main/docs/external-board-trial.md

#嘉立创EDA AI生态热身赛
```

## 3. 微信 / QQ 群 80 字短招募版

第一行正文正好 80 个字符（含话题标签，已用 Python `len` 计过）。链接单独放在第二行，不计入这 80 字。

```text
PCB Doctor 招募外部试用：Python 3.9+，离线 10 分钟任务卡。请开 GitHub Issue 并附实测反馈。#嘉立创EDA AI生态热身赛
https://github.com/lsaac1208/pcb-doctor/blob/main/docs/public-review-task-card.md
```

群里如果还要反馈入口，再补一行，不要把它塞进上面那 80 字：

```text
https://github.com/lsaac1208/pcb-doctor/issues/new?template=trial-feedback.yml
```

## 4. 大众评审 10 分钟验收核对清单

在仓库根目录做。任务 1 和任务 2 不需要嘉立创 EDA。4.1 里的命令都在本 worktree 跑过，退出码是这次的实测值。4.2 的 PowerShell 没有在本机执行。

### 4.1 Linux / macOS

```sh
python3 --version
python3 -B -m unittest discover -s tests -v
```

本次 `python3 --version` 输出 `Python 3.9.6`，退出码 `0`。`unittest` 是否通过，以你终端末尾的 `Ran N tests` 和 `OK` 为准（`python3 -B -W always -m unittest discover -s tests -v` 同样看这两行）。没装 `.[firmware]` 时跳过的是可选固件测试。秒数会变，不要背固定的测试条数。

```sh
python3 -B -m pcb_doctor demo >/tmp/pcb-task1-demo.json
echo "demo exit=$?"
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json --require-full \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --bom examples/demo-board/bom-basis.csv \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip >/tmp/pcb-task1-preorder.json
echo "pre-order exit=$?"
python3 -B scripts/pcb_doctor.py audit examples/usb-c-cc/basis.json --connector J1 >/tmp/pcb-task1-basis.json
echo "basis exit=$?"
python3 -B scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1 >/tmp/pcb-task1-r2.json
echo "usbc-audit exit=$?"
python3 -B scripts/pcb_doctor.py audit examples/power-mcu/faulty.json >/tmp/pcb-task1-power.json
echo "power-audit exit=$?"
```

本次 `demo exit=0`。JSON 的 `mixedCase` 是 `fail`、健康度 `50`、`orderVerified` 为 false、`classification` 为 `mixed`，失败位号含 `R2`；`healthyCase` 是 `pass` / `100` / `orderVerified` true。本次 `pre-order exit=0`，健康 BOM 加 `--require-full` 的结果是 `pass` / `100` / `orderVerified` true。

本次退出码：`basis exit=0`，`usbc-audit exit=1`，`power-audit exit=1`。对应健康度：`100`、`75`、`55`。故障变体的失败项是 `USBC-CC-B5`，位号 `R2`，引脚 `J1.B5`，消息为「R2 未出现在目标 BOM，CC2 下拉无法装配。」电源树故障夹具同时有三条 fail：`C1` 耐压 `6.3 V` 低于 `7.5 V`，`C3` 在目标 BOM 中缺失，`U2` 的 Footprint 与 Supplier Part 和网表不一致。电源树目录没有 `.eprj3`。

冒充 BOM（任务卡里的完整 JSON 版本本次退出码也是 `2`；下面这条只打印关键行，便于核对）：

```sh
python3 -B - <<'PY'
import json, subprocess, sys, tempfile
from pathlib import Path
evidence = json.loads(Path("examples/usb-c-cc/r2-dnp.json").read_text(encoding="utf-8"))
evidence["effectiveBom"] = evidence["basisBom"]
with tempfile.TemporaryDirectory() as folder:
    path = Path(folder) / "spoofed.json"
    path.write_text(json.dumps(evidence), encoding="utf-8")
    result = subprocess.run(
        [sys.executable, "-B", "scripts/pcb_doctor.py", "audit", str(path), "--connector", "J1"],
        capture_output=True,
    )
data = json.loads(result.stdout.decode("utf-8"))
plan = data.get("repairPlan") or {}
print("status={0} health={1} applicable={2} exit={3}".format(
    data.get("status"), data.get("healthScore"), plan.get("applicable"), result.returncode))
raise SystemExit(result.returncode)
PY
echo "spoofed-bom exit=$?"
```

本次输出 `status=unknown health=85 applicable=False exit=2`，外壳 `spoofed-bom exit=2`。`85` 分仍然是拒绝放行。

任务 2 不要开 `set -e`，否则重复修复的退出码 `2` 会挡住后面的差分：

```sh
PROJ='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
rm -rf /tmp/pcb-task2-repaired /tmp/pcb-task2-repaired-again
python3 -B scripts/pcb_doctor.py plan examples/usb-c-cc/r2-dnp.json --connector J1 >/tmp/pcb-task2-plan.json
echo "plan exit=$?"
python3 -B scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/pcb-task2-plan.json --out /tmp/pcb-task2-repaired --schematic Schematic1 --dry-run >/tmp/pcb-task2-dry.json
echo "dry-run exit=$?"
test ! -d /tmp/pcb-task2-repaired
echo "dry dir absent exit=$?"
python3 -B scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/pcb-task2-plan.json --out /tmp/pcb-task2-repaired --schematic Schematic1 --approve >/tmp/pcb-task2-fix.json
echo "approve-fix exit=$?"
shasum -a 256 "$PROJ"
python3 -B scripts/pcb_doctor.py fix "/tmp/pcb-task2-repaired/PCB Doctor USB-C CC Assembly Fixture.eprj3" --plan /tmp/pcb-task2-plan.json --out /tmp/pcb-task2-repaired-again --schematic Schematic1 --approve >/tmp/pcb-task2-replay.json
echo "replay-reject exit=$?"
python3 -B scripts/pcb_doctor.py diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1 >/tmp/pcb-task2-diff.json
echo "diff exit=$?"
python3 -B scripts/pcb_doctor.py report examples/usb-c-cc/basis.json --diff /tmp/pcb-task2-diff.json --connector J1 --out /tmp/pcb-task2-closed-loop.html
echo "report exit=$?"
```

上面这一段本次终端是：`plan exit=0`，`dry-run exit=0`，`dry dir absent exit=0`（输出目录没有创建），`approve-fix exit=0`，`replay-reject exit=2`，`diff exit=0`，`report exit=0`。`shasum` 输出 `e04254adeb1da0656afe4947d44d2200c486b063da7e6974f632f823539b0b33`。`approve` 的 JSON 里 `sourceUnchanged` 为 `true`，`changedFiles` 只有 `sch/Schematic1/Schematic1.evar`，`verification` 为 `offline`，整目录摘要前后都是 `c74362ffbe79bbb4e0afed1c6e223f0164b2c5cad2c91534079d19666cb8266a`。重复修复的 `status` 为 `rejected`。`diff` 的 `scoreDelta` 为 `25`，`netlistUnchanged` 与 `verifiedClean` 都为 `true`，`bomDiff.added` 为 `["R2"]`。`report` 打出 `status=pass`、`reportStatus=pass`、`output` 为 `/tmp/pcb-task2-closed-loop.html`（`58426` 字节，含 `default-src 'none'`）。差分的「之后」是 `basis.json`，不是 `--verify` 重采。

可选，仓库里已经有 `scripts/demo_mcp_client.py` 时再跑。没有这个文件就跳过，不要自己补：

```sh
python3 -B scripts/demo_mcp_client.py
echo "demo exit=$?"
python3 -B scripts/demo_mcp_client.py --framing content-length --json >/tmp/pcb-demo-mcp.json
echo "demo-json exit=$?"
```

本次两条退出码都是 `0`。文本模式会打印 11 个工具（含 `pcb_doctor_firmware_easyeda` 与 `pcb_doctor_firmware_check`）、`J1.B5 → R2`、PCB 网络漂移（原理图 `GND`，PCB `CC2`）和贴片坐标 `DNP 泄漏 R2`。三道门禁的状态都是 `fail`，健康度是 `75`、`75`、`50`。这是门禁结论，不是客户端崩溃。`initialize` 行在当前版为 `服务 pcb-doctor 0.7.1`（早期试跑快照为 `0.7.0`）。

任务 3（`collect` 与 `fix --approve --verify`）本次没有跑。本机有没有开着嘉立创 EDA、退出码是不是 `0`，都不要根据任务 1 和 2 来推测。未安装客户端的试用者按任务卡跳过即可。

### 4.2 Windows PowerShell 对照改写

本机没有 pwsh，下面三行没有在 PowerShell 里执行。它们只按任务卡替换：`python3` 改成 `python`，`/tmp/` 改成 `$env:TEMP\`，`$?` 改成 `$LASTEXITCODE`。退出码请用上一节 macOS 实测，不要写成「已在 Windows 复现」。

```powershell
python -B -m unittest discover -s tests -v
python -B scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1
Write-Output "usbc-audit exit=$LASTEXITCODE"
```

Git Bash 可以直接跑上一节的 `python3` 命令。PowerShell 里 `/tmp/pcb-task2-repaired` 要换成 `$env:TEMP\pcb-task2-repaired`，路径里的空格仍然要加引号。

### 4.3 打钩时看这些，不看感觉

- unittest 末行是 `OK`。把 `Ran N tests` 原样写进 Issue。
- `python3 -B -m pcb_doctor demo` 退出 `0`，输出中 `mixedCase.status=fail`、`healthyCase.status=pass`。`pre-order --require-full` 健康样例退出 `0`、`orderVerified=true`。
- `usbc-audit` 为 `1`，`power-audit` 为 `1`，`spoofed-bom` 为 `2`。
- `dry-run` 为 `0` 且没有创建输出目录；`approve-fix` 为 `0` 且 `sourceUnchanged` 为 `true`；`replay-reject` 为 `2`。
- 离线 HTML 能在断网浏览器里打开。本次只核对了生成命令退出码 `0`，以及文件里有 `default-src 'none'`（HTML 体积约 58–65 KB，以本机实生成为准）。筛选和亮暗色请试用者自己点一次，不要替他打钩。
- 任务 3 要么写出 `live-verify` 的退出码，要么写「未安装客户端，任务 3 跳过」。

## 5. 收到外部反馈之后怎么归档

只归档已经公开的 Issue，不在仓库里新建目录。本次交付也不附带试用记录文件。

留这些字段：

- Issue 链接与日期
- 操作系统、Python 版本、`git rev-parse --short HEAD`
- 对方粘贴的 `Ran N tests` 原文
- 任务 1、2、3 的退出码和健康度原文
- 对方写的耗时。任务卡里的手工基线是大约 18–25 分钟，那是任务卡给出的参考，不是这次重新计时的结果

不要留这些：

- 密钥、令牌、Cookie
- 未公开的 `.eprj3`、网表、BOM、坐标文件和未脱敏截图
- 把对方的退出码改写成和本文相同。数字不一致时，先复跑对方的命令，再在 Issue 里回复复跑结果

反馈走 [试用反馈表单](https://github.com/lsaac1208/pcb-doctor/issues/new?template=trial-feedback.yml)，标题保持模板的 `[试用反馈]`。可公开的外部工程或脱敏故障走 [案例投稿表单](https://github.com/lsaac1208/pcb-doctor/issues/new?template=case-submission.yml)。两份表单都写了不要上传私有工程。

回复时引用对方的退出码原文。不要把建模夹具说成他的真实板卡，也不要把还没替换的实拍占位说成已经打过样。
