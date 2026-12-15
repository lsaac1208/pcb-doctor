# PCB Doctor 3 分钟一镜到底录屏脚本

> 本文保留早期试跑的命令输出、版本号和计数。使用 v0.7.1 时，请按[当前核验说明](verification-0.7.1.md)重跑并记录本机结果。

面向评委，以及 B 站、立创开源广场的发布稿。总长 **180 秒**，一条长镜头，中间不剪成多条故事。发布标题、简介和口播里保留官方话题 `#嘉立创EDA AI生态热身赛`。

实测环境：macOS，`Python 3.9.6`，仓库根目录。基线提交 `45e5681`。本脚本里的命令都在这个 worktree 里跑过。耗时数字以当场终端为准；下面写的是写入本文时那一次的原文。

工作目录始终是克隆下来的仓库根目录。不要开 `set -e`：后面「重复修复」的退出码是 `2`，开了 `set -e` 会在差分和报告之前把脚本打断。

## 这段片子里什么是真的

| 画面里的东西 | 它实际是什么 |
| --- | --- |
| `examples/usb-c-cc/basis.json`、`r2-dnp.json` | README 标为原创工程经嘉立创 EDA `4.1.105` 真实导出的网表和 BOM 快照。文件里 `edaVersion` 都是 `4.1.105`。`basis.json` 的 `bomSource` 是 `easyeda-basis`，变体文本 `Basis`。`r2-dnp.json` 的 `bomSource` 是 `easyeda-scratch-project`，变体文本 `R2-DNP`。 |
| `examples/power-mcu/*.json` | 人工建模夹具。`bomSource` 是 `fixture-modeled`。目录里没有 `.eprj3`。证据里的工程名只是字符串，不能说成已经导出的真实工程。 |
| `examples/pcb-sync/drifted.json` 与 `PCB Sync Fixture.eprj3` | `bomSource` 是 `Offline sync fixture`。README 写明 `.epcb2` 摘自真实 4 层记录，JSON 快照是离线建模。不能把 `drifted.json` 说成嘉立创导出的故障板。 |
| `examples/pack-cpl/usbc-dnp-leaked.csv` | 按官方贴片坐标格式做的离线夹具，用来演示 DNP 泄漏。不是工厂回传的生产文件。 |
| `/tmp/ext-badge-verify/.../prompt-badge-4layer.eprj3` | 嘉立创公开仓库 `easyeda/using-easyeda-cli-to-design-pcb-with-ai`，本次 `git rev-parse HEAD` 为 `84560a02a06ae3804fc7fb548f816f890463e947`（短哈希 `84560a0`）。镜头只做离线 `.epcb2` 解析，没有跑 `collect`，也没有给这块板下验收结论。 |
| `/tmp/demo-g3-report.html` | 本机用下面的 `report` 命令生成的离线 HTML。文本里能查到 `default-src 'none'`、`75`、`100`、`+25`。文件大小 `58426` 字节。这不是浏览器实拍。 |
| 最后 20 秒的双板对比 | **实物回板后替换实拍镜头**。现在没有实拍，片中不得用效果图、渲染图或别人的板子顶上。 |

`fix` 这一段没有加 `--verify`。JSON 里的 `verification` 是 `offline`。差分用的是 `r2-dnp.json` 对 `basis.json`，这是 README 写明的离线期望快照代理，不是隔离副本重新导出的 BOM。

## 0:00–0:20 痛点引入

**画面内容**

桌面只留一个终端，当前目录是仓库根。先打出版本和两份 USB-C 证据的路径。不要打开嘉立创 EDA，也不要出现未拍摄的电路板照片。

**可直接复制执行的真实终端命令**

```sh
python3 --version
ls "examples/usb-c-cc/basis.json" "examples/usb-c-cc/r2-dnp.json"
```

**预期终端关键输出与退出码**

两条命令的退出码都是 `0`。本次输出：

```text
Python 3.9.6
examples/usb-c-cc/basis.json
examples/usb-c-cc/r2-dnp.json
```

**口播字幕稿**

首板最怕的往往不是线画错，而是图画对了，变体却把器件标成不焊。USB-C 的 CC 下拉一旦不装，5 伏可能认不出来。PCB Doctor 在投板前用本地规则查这件事。不用 API Key，也不必先打开嘉立创。

## 0:20–0:55 离线多规则诊断与外部 4 层板解析

这一段 35 秒。前半看三组离线证据，后半只解析一块公开 4 层板。解析耗时会随机器浮动，口播说「当场打印的毫秒数」，不要背成另一次测量。

### 0:20–0:40 三组离线 audit

**画面内容**

终端依次跑基础变体、R2 不装配变体、电源树健康夹具和电源树故障夹具。JSON 正文重定向到 `/tmp`，画面上只留退出码和一行摘要。口播必须说清电源树是建模夹具。

**可直接复制执行的真实终端命令**

```sh
python3 -B scripts/pcb_doctor.py audit examples/usb-c-cc/basis.json --connector J1 >/tmp/demo-basis.json
echo "basis exit=$?"
python3 -B scripts/pcb_doctor.py audit examples/usb-c-cc/r2-dnp.json --connector J1 >/tmp/demo-r2.json
echo "r2 exit=$?"
python3 -B scripts/pcb_doctor.py audit examples/power-mcu/healthy.json >/tmp/demo-power-ok.json
echo "power-ok exit=$?"
python3 -B scripts/pcb_doctor.py audit examples/power-mcu/faulty.json >/tmp/demo-power.json
echo "power exit=$?"
python3 -B - <<'PY'
import json
for name in ("basis", "r2", "power-ok", "power"):
    data = json.load(open("/tmp/demo-{0}.json".format(name), encoding="utf-8"))
    fails = [item for item in data.get("checks") or [] if item.get("status") != "pass"]
    print("{0} status={1} health={2} fixable={3}".format(
        name, data.get("status"), data.get("healthScore"), (data.get("summary") or {}).get("fixableCount")))
    for item in fails:
        target = item.get("target") or {}
        print("  {0} {1} {2} pin={3} ref={4} :: {5}".format(
            item.get("id"), item.get("ruleId"), item.get("status"),
            target.get("pin"), target.get("designator"), item.get("message")))
PY
```

**预期终端关键输出与退出码**

`basis` 与 `power-ok` 退出码 `0`。`r2` 与 `power` 退出码 `1`。摘要脚本退出码 `0`。本次摘要：

```text
basis exit=0
r2 exit=1
power-ok exit=0
power exit=1
basis status=pass health=100 fixable=0
r2 status=fail health=75 fixable=1
  USBC-CC-B5 R-USBC-CC fail pin=J1.B5 ref=R2 :: R2 未出现在目标 BOM，CC2 下拉无法装配。
power-ok status=pass health=100 fixable=0
power status=fail health=55 fixable=1
  PWR-DECOUP-U1-1-VOLTAGE-C1 R-PWR-DECOUP fail pin=U1.1 ref=C1 :: 5V 上的 C1 额定电压 6.3 V 低于筛查阈值 7.5 V。
  PWR-DECOUP-U2-4 R-PWR-DECOUP fail pin=U2.4 ref=C3 :: U2 的 3V3_MCU 供电轨缺少装配去耦，电容 C3 在目标 BOM 中缺失。
  BOM-SYNC-U2 R-BOM-SYNC fail pin=None ref=U2 :: 目标 BOM 的 Footprint、Supplier Part 与网表不一致。
```

**口播字幕稿**

基础变体 100 分，退出码 0。R2 不装配的变体 75 分，退出码 1，阻断在 J1.B5，也就是 R2 没有进目标 BOM。电源树是建模夹具，不是真实导出：健康 100 分，故障 55 分，拦住 C3 漏装、C1 耐压 6.3 伏低于 7.5 伏，以及 U2 的封装和料号漂移。

### 0:40–0:55 公开 4 层板离线解析

**画面内容**

录制前先把公开仓库克隆到空目录。镜头里只跑解析，避免 `git clone` 吃掉这 15 秒。终端打出中位数、器件数和抽查位号。不要说这块板已经 `pass`。

**录制前命令（本次已执行）**

目录当时不存在。退出码 `0`。短哈希 `84560a0`。

```sh
git clone --depth 1 https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai.git /tmp/ext-badge-verify
git -C /tmp/ext-badge-verify rev-parse --short HEAD
```

目录已经在时不要再 clone，git 会拒绝。`PCB1.epcb2` 本次 `wc -c` 为 `4996154` 字节。`wc -l` 为 `28630`（按换行计数）。用 Python 逐行数是 `28631`，与 `docs/external-board-trial.md` 里的行数一致。

**镜头内命令**

```sh
python3 - <<'PY'
import statistics, time
from pathlib import Path
from pcb_doctor.pcb_sync import inspect_project_pcb

proj = Path("/tmp/ext-badge-verify/board/rev3-4layer/prompt-badge-4layer.eprj3")
times = []
pcb = None
for _ in range(10):
    t0 = time.perf_counter()
    pcb = inspect_project_pcb(proj)
    times.append((time.perf_counter() - t0) * 1000)
print("median={0:.1f}ms max={1:.1f}ms components={2} indexed={3} padNets={4} nets={5} layers={6} duplicates={7}".format(
    statistics.median(times), max(times), pcb["componentCount"], len(pcb["components"]),
    pcb["padNetCount"], len(pcb["nets"]), len(pcb["layers"]), pcb["duplicateDesignators"]))
for ref in ("J1", "U1", "U2", "U3", "U4", "U5", "U6"):
    item = pcb["components"][ref]
    print("  {0}: layer={1} angle={2} pads={3}".format(ref, item["layerType"], item["angle"], len(item["pads"])))
PY
```

**预期终端关键输出与退出码**

退出码 `0`。器件、焊盘网络、网络、层和抽查位号应与下面一致。毫秒数允许浮动。本文这个代码块本次输出是中位数 `30.4 ms`、最大 `32.3 ms`。同一次会话里更早两次是中位数 `30.3 ms` / 最大 `31.4 ms`，以及中位数 `29.3 ms` / 最大 `30.3 ms`。`docs/external-board-trial.md` 记录的是中位数 `29.0 ms`、最大 `30.9 ms`。这几次的器件和网络计数相同。口播报当场那一行，不要改成别的毫秒数。

```text
median=30.4ms max=32.3ms components=295 indexed=295 padNets=719 nets=74 layers=62 duplicates=[]
  J1: layer=TOP angle=0.0 pads=14
  U1: layer=TOP angle=-90.0 pads=48
  U2: layer=TOP angle=0.0 pads=28
  U3: layer=TOP angle=0.0 pads=28
  U4: layer=TOP angle=0.0 pads=5
  U5: layer=TOP angle=0.0 pads=14
  U6: layer=BOTTOM angle=180.0 pads=0
```

**口播字幕稿**

这是嘉立创公开教程里的 4 层板，提交 `84560a0`，不是作者自己画的。离线解析大约 30 毫秒，295 个器件、719 条焊盘网络都在。这里只证明大板能被读出来。客户端没开，所以没有给它下通过结论。

## 0:55–1:25 异常证据零误放行

**画面内容**

把 `r2-dnp.json` 的目标 BOM 故意换成基础 BOM，再送进 `audit`。画面停留在 `status=unknown` 和退出码 `2`。不要把这一步说成「修过了」或「通过了」。

**可直接复制执行的真实终端命令**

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
for item in data.get("checks") or []:
    if item.get("status") != "pass":
        print("  {0} {1} :: {2}".format(item.get("id"), item.get("status"), item.get("message")))
raise SystemExit(result.returncode)
PY
echo "spoof exit=$?"
```

**预期终端关键输出与退出码**

内层 `audit` 退出码 `2`。因为脚本最后 `raise SystemExit`，外壳的 `spoof exit` 也是 `2`。本次输出：

```text
status=unknown health=85 applicable=False exit=2
  EVAR-DIFF unknown :: 目标 BOM 的位号变化与不装配声明不一致，或声明包含重复位号。
spoof exit=2
```

健康度 `85` 不是放行。`repairPlan.applicable` 为 `False`，修复计划不会生成动作。任务卡里那个把完整 JSON 打到终端的版本，本次也同样是退出码 `2`。

**口播字幕稿**

有人拿基础 BOM 冒充故障变体时，工具不猜。结果是 unknown，健康度 85，退出码 2，修复计划直接不适用。缺证和冒充都不会被放行。

## 1:25–2:05 授权隔离修复、SHA-256、差分和离线 HTML

**画面内容**

同一条终端跑完计划、dry-run、授权修复、源工程哈希、重复修复被拒绝、差分和 HTML。然后切到浏览器打开 `/tmp/demo-g3-report.html`，停在健康度环和「修复前 / 修复后」面板。浏览器这一下是在看刚生成的文件，不要配实板镜头。

口播要说清两件事：源工程哈希没变；差分的「修好之后」是 `basis.json` 这份离线快照，不是 EDA 刚刚重采的。

**可直接复制执行的真实终端命令**

```sh
PROJ='examples/usb-c-cc/project/PCB Doctor USB-C CC Assembly Fixture.eprj3'
rm -rf /tmp/demo-g3 /tmp/demo-g3-again
python3 -B scripts/pcb_doctor.py plan examples/usb-c-cc/r2-dnp.json --connector J1 >/tmp/demo-g3-plan.json
echo "plan exit=$?"
python3 -B scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/demo-g3-plan.json --out /tmp/demo-g3 --schematic Schematic1 --dry-run >/tmp/demo-g3-dry.json
echo "dry exit=$?"
test ! -d /tmp/demo-g3
echo "dry dir absent exit=$?"
python3 -B scripts/pcb_doctor.py fix "$PROJ" --plan /tmp/demo-g3-plan.json --out /tmp/demo-g3 --schematic Schematic1 --approve >/tmp/demo-g3-fix.json
echo "approve exit=$?"
shasum -a 256 "$PROJ"
python3 -B scripts/pcb_doctor.py fix "/tmp/demo-g3/PCB Doctor USB-C CC Assembly Fixture.eprj3" --plan /tmp/demo-g3-plan.json --out /tmp/demo-g3-again --schematic Schematic1 --approve >/tmp/demo-g3-replay.json
echo "replay exit=$?"
test ! -d /tmp/demo-g3-again
echo "replay dir absent exit=$?"
python3 -B scripts/pcb_doctor.py diff examples/usb-c-cc/r2-dnp.json examples/usb-c-cc/basis.json --connector J1 >/tmp/demo-g3-diff.json
echo "diff exit=$?"
python3 -B scripts/pcb_doctor.py report examples/usb-c-cc/basis.json --diff /tmp/demo-g3-diff.json --connector J1 --out /tmp/demo-g3-report.html
echo "report exit=$?"
python3 -B - <<'PY'
import json
from pathlib import Path
plan = json.load(open("/tmp/demo-g3-plan.json", encoding="utf-8"))
action = plan["actions"][0]
print("plan schema={0} applicable={1} action={2} kind={3} ref={4}".format(
    plan["schema"], plan["applicable"], action["actionId"], action["kind"], action["designator"]))
dry = json.load(open("/tmp/demo-g3-dry.json", encoding="utf-8"))
print("dry status={0} preconditionsPassed={1}".format(dry["status"], dry["preconditionsPassed"]))
fix = json.load(open("/tmp/demo-g3-fix.json", encoding="utf-8"))
print("approve status={0} sourceUnchanged={1} before={2} after={3} changed={4} verification={5}".format(
    fix["status"], fix["sourceUnchanged"], fix["sourceSha256Before"], fix["sourceSha256After"],
    fix["changedFiles"], fix["verification"]))
replay = json.load(open("/tmp/demo-g3-replay.json", encoding="utf-8"))
print("replay status={0} preconditionsPassed={1} message={2}".format(
    replay["status"], replay.get("preconditionsPassed"), replay.get("message")))
diff = json.load(open("/tmp/demo-g3-diff.json", encoding="utf-8"))
print("diff scoreDelta={0} netlistUnchanged={1} verifiedClean={2} bomAdded={3} transition={4}".format(
    diff["scoreDelta"], diff["netlistUnchanged"], diff["verifiedClean"], diff["bomDiff"]["added"], diff["checkTransitions"]))
print("diff before={0}/{1} after={2}/{3}".format(
    diff["before"]["healthScore"], diff["before"]["status"], diff["after"]["healthScore"], diff["after"]["status"]))
html = Path("/tmp/demo-g3-report.html").read_text(encoding="utf-8")
print("html", Path("/tmp/demo-g3-report.html").stat().st_size, "csp", "default-src 'none'" in html, "75", "75" in html, "100", "100" in html, "+25", "+25" in html)
PY
```

**预期终端关键输出与退出码**

| 步骤 | 退出码 | 本次关键字段 |
| --- | --- | --- |
| `plan` | `0` | `schema=pcb-doctor/repair-plan/v1`，`applicable=True`，动作 `FIX-001` / `restore-variant-assembly` / `R2` |
| `fix --dry-run` | `0` | `status=dry-run`，`preconditionsPassed=True`。`test ! -d /tmp/demo-g3` 的退出码也是 `0`，表示目录还没创建 |
| `fix --approve` | `0` | `status=pass`，`sourceUnchanged=True`，`verification=offline`，`changedFiles=['sch/Schematic1/Schematic1.evar']` |
| 源工程单文件 `shasum -a 256` | `0` | `e04254adeb1da0656afe4947d44d2200c486b063da7e6974f632f823539b0b33` |
| 整目录摘要 | 写在 fix JSON 里 | `sourceSha256Before` 与 `sourceSha256After` 都是 `c74362ffbe79bbb4e0afed1c6e223f0164b2c5cad2c91534079d19666cb8266a` |
| 对已修复副本再执行 | `2` | `status=rejected`，`preconditionsPassed=False`，消息「一项或多项修复前置条件未满足。」`/tmp/demo-g3-again` 不存在 |
| `diff` | `0` | 没有顶层 `status`。`scoreDelta=25`，`netlistUnchanged=True`，`verifiedClean=True`，`bomDiff.added=["R2"]`，`USBC-CC-B5` 从 `fail` 到 `pass`。前 `75/fail`，后 `100/pass` |
| `report` | `0` | `{"status": "pass", "reportStatus": "pass", "output": "/tmp/demo-g3-report.html"}` |

`diff` 的退出码 `0` 只表示命令跑完。板子结论看 `verifiedClean` 和前后分数。

**口播字幕稿**

先出计划 FIX-001，只恢复 R2。dry-run 退出码 0，目录不会出现。加上 approve 之后，只改隔离副本里的 Schematic1.evar，源工程 SHA-256 前后相同。再修一次会被拒绝，退出码 2。差分里网表没变，BOM 加回 R2，75 分到 100 分。这份差分子用 basis.json 当离线对照，没有调用 EDA 重采。HTML 是单文件，CSP 是 default-src 'none'。

## 2:05–2:40 MCP / Skill 生态接入

**画面内容**

先用一秒钟露出仓库根目录的 `SKILL.md` 文件名，然后回到终端，跑演示客户端。画面停留在六行中文摘要上。门禁状态是 `fail`，进程退出码仍是 `0`：`fail` 是拦住了，调用本身成功。

**可直接复制执行的真实终端命令**

```sh
python3 -B scripts/demo_mcp_client.py
echo "demo exit=$?"
```

这条命令会拉起 `[python可执行文件, "-B", "-m", "pcb_doctor.mcp_server"]`，按 NDJSON 依次做 `initialize`、`notifications/initialized`、`tools/list`、`pcb_doctor_audit`、`pcb_doctor_pcb_sync`、`pcb_doctor_pack_check`。stdin 会开到这些请求都收到响应之后再关。

同一客户端另测过，退出码也是 `0`，录屏时间不够就不要在这 35 秒里展开：

```sh
python3 -B scripts/demo_mcp_client.py --framing content-length --json
```

**预期终端关键输出与退出码**

默认文本模式退出码 `0`。本次原文：

```text
PCB Doctor MCP 演示
帧协议 ndjson
[1/6] initialize
      状态 就绪 · 服务 pcb-doctor 0.7.1 · 协议 2024-11-05
[2/6] notifications/initialized
      状态 已发送 · 该通知无响应
[3/6] tools/list
      状态 就绪 · 共 11 个工具
      pcb_doctor_audit、pcb_doctor_plan、pcb_doctor_diff、pcb_doctor_fix_preview、pcb_doctor_report、pcb_doctor_pcb_sync、pcb_doctor_pack_check、pcb_doctor_pre_order、pcb_doctor_pack_fix_preview、pcb_doctor_firmware_check、pcb_doctor_firmware_easyeda
[4/6] pcb_doctor_audit
      调用成功 · 门禁 fail · 健康度 75
      阻断 J1.B5 → R2：R2 未出现在目标 BOM，CC2 下拉无法装配。
[5/6] pcb_doctor_pcb_sync
      调用成功 · 门禁 fail · 健康度 75
      漂移 J1.B5：原理图 GND，PCB CC2
[6/6] pcb_doctor_pack_check
      调用成功 · 门禁 fail · 健康度 50
      DNP 泄漏 R2：R2 已声明不装配，但仍残留在贴片坐标第 4 行（中心 10.16mm, 15.24mm，图层 TOP）。请从贴片坐标移除 R2，以免工厂误贴。
      阻断 R2：贴片坐标含有效 BOM 中不存在的幽灵位号 R2（第 4 行（中心 10.16mm, 15.24mm，图层 TOP））。
演示完成 · 三道门禁调用成功
demo exit=0
```

`--json` 与 `--framing content-length` 一起跑时，stdout 是 JSON，`ok` 为 `true`，`framing` 为 `content-length`，`toolCount` 为 `11`。三条 headline 与上面三道门禁相同：R2 阻断、`J1.B5` 从原理图 `GND` 漂到 PCB `CC2`、贴片坐标 DNP 泄漏 R2。健康度依次是 `75`、`75`、`50`。文本模式的 `initialize` 行是 `服务 pcb-doctor 0.7.1`。`.eext` 扩展在嘉立创 EDA 桌面里的实机导入画面还没录，发布成片前不要用这段 MCP 终端代替点击导入。

pcb-sync 用的是建模快照 `drifted.json`，pack-check 用的是夹具 `usbc-dnp-leaked.csv`。口播不要把它们说成工厂文件。

**口播字幕稿**

Agent 不用读源码。SKILL.md 规定先 audit，只有 pass 才放行。这个零依赖客户端连上 MCP，列出 11 个工具，然后三道门禁都拦住了：R2 不在目标 BOM，J1.B5 的 PCB 网络漂成 CC2，贴片坐标仍留着不该贴的 R2。调用成功，所以演示进程是退出码 0。

## 2:40–3:00 实物双变体预留镜位与收尾

**画面内容**

屏幕中央放一张静帧卡片，字只用这一句：「实物回板后替换实拍镜头」。卡片下方可以展示已就绪的 2 层可打样工程目录 [`examples/demo-board/`](../examples/demo-board/README.md)（`40.64 × 25.4 mm`，`SCH DRC / PCB DRC` 均为 `True` / `0` 违规，含 `gerber.zip`、双变体 BOM 与 UTF-16LE `cpl-basis-utf16.csv`），并用终端打印真实证据字段。不要用 3D 渲染图或他人板卡冒充通电实拍；待嘉立创回板后，用两片实物 C-to-C 正反插通电对比直接替换这 20 秒。

**可直接复制执行的真实终端命令**

```sh
python3 -B - <<'PY'
import json
from pathlib import Path
for name in ("basis.json", "r2-dnp.json"):
    data = json.loads((Path("examples/demo-board") / name).read_text(encoding="utf-8"))
    variant = data.get("variant") or {}
    print("{0} variant={1} bomSource={2} edaVersion={3}".format(
        name, variant.get("text"), data.get("bomSource"), data.get("edaVersion")))
print("gerber.zip exists:", Path("examples/demo-board/gerber.zip").is_file(),
      "cpl-basis-utf16.csv exists:", Path("examples/demo-board/cpl-basis-utf16.csv").is_file())
print("实物镜头：尚未拍摄。此命令只打印工程与证据字段，不是实拍。")
PY
```

**预期终端关键输出与退出码**

退出码 `0`。输出显示 `basis.json`（`Basis` / `easyeda-basis` / `4.1.105`）、`r2-dnp.json`（`R2-DNP` / `easyeda-scratch-project` / `4.1.105`）以及 `gerber.zip`、`cpl-basis-utf16.csv` 均已就绪。

**口播字幕稿**

我们已经在仓库里准备好了 2 层可免费打样的双变体演示小板工程、Gerber、BOM 和 UTF-16LE 贴片坐标，并且通过了 SCH 与 PCB 零违规 DRC。实板打样回板后，会把这 20 秒换成两片实板的 USB-C 正反插上电对比。PCB Doctor 是本地确定性门禁，证据不够就拒绝放行。#嘉立创EDA AI生态热身赛

## 发布说明里建议保留的三行

```text
仓库：https://github.com/lsaac1208/pcb-doctor
协议：MIT
话题：#嘉立创EDA AI生态热身赛
```

简介里写明：电源树、PCB 同步快照和贴片坐标 DNP 文件是离线夹具；4 层板镜头是公开工程的解析计时，不是整板验收；结尾 20 秒在实拍替换前只是占位。
