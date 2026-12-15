# 外部公开 `.eprj3` 工程试跑记录（G5.3 实机全链路）

> 这是早期版本的历史记录，保留当时的输入和结论。本版的发单检查、SPI 识别和工艺标记判定见 [v0.7.1 核验说明](verification-0.7.1.md)，28 板外部基准见 [external-boards-benchmark.md](evidence/external-boards-benchmark.md)。

本记录面向验收表 **G5** 的外部工程试跑要求：选取**非本仓库作者绘制**的公开嘉立创 EDA `.eprj3` 工程，如实记录离线 `.epcb2` 解析以及本机嘉立创 EDA 专业版 `4.1.105` **实机全链路（`collect → audit → pcb-sync → 实机 CPL 导出 → pack-check → report`）** 的真实结果与边界（不伪造通过）。

---

## 1. 试跑对象

- **来源仓库**：[`easyeda/using-easyeda-cli-to-design-pcb-with-ai`](https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai)（验证 commit：`84560a0`）
- **工程路径**：`board/rev3-4layer/prompt-badge-4layer.eprj3`
- **板卡简介**：嘉立创官方 AI CLI 教程展示的 4 层 32×8 LED 点阵胸牌板（含 USB-C、CH32V203C8T6 MCU、两颗 HT16K33A 驱动、LSM6DS3TR-C 六轴 IMU、ME6211 LDO 电源等；原理图含 `294` 颗器件，PCB 文件 `pcb/PCB1.epcb2` 为 `4,996,154` 字节 / `28,631` 行增量日志，含 `295` 颗器件，其中底层 `U6` 为嘉立创 `5x5` 二维码丝印位号）。
- **测试日期与环境**：2026-12-04，macOS，Python 3.9.6，嘉立创 EDA 专业版 `4.1.105.0339a6cd`。

---

## 2. 复现步骤

### 2.1 无客户端离线 `.epcb2` 解析压测

```sh
git clone --depth 1 https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai.git /tmp/ext-badge
python3 - <<'PY'
import statistics, time
from pathlib import Path
from pcb_doctor.pcb_sync import inspect_project_pcb

proj = Path("/tmp/ext-badge/board/rev3-4layer/prompt-badge-4layer.eprj3")
times = []
pcb = None
for _ in range(10):
    t0 = time.perf_counter()
    pcb = inspect_project_pcb(proj)
    times.append((time.perf_counter() - t0) * 1000)
print(f"median={statistics.median(times):.1f}ms max={max(times):.1f}ms components={pcb['componentCount']} indexed={len(pcb['components'])} padNets={pcb['padNetCount']} nets={len(pcb['nets'])} layers={len(pcb['layers'])} duplicates={pcb['duplicateDesignators']}")
for ref in ("J1", "U1", "U2", "U3", "U4", "U5", "U6"):
    c = pcb["components"][ref]
    print(f"  {ref}: layer={c['layerType']} angle={c['angle']} pads={len(c['pads'])}")
PY
```

### 2.2 本机嘉立创 EDA 客户端全链路实测

确认单实例桌面桥接就绪（`LCEDA-Pro doctor` 返回 `connected: true, resultChannel: true`）后执行：

```sh
proj='/tmp/ext-badge/board/rev3-4layer/prompt-badge-4layer.eprj3'
python3 -B scripts/pcb_doctor.py collect "$proj" --schematic Schematic1 --variant basis --cpl-out /tmp/badge-live-cpl.csv > /tmp/badge-live.json
python3 -B scripts/pcb_doctor.py audit /tmp/badge-live.json > /tmp/badge-audit.json
python3 -B scripts/pcb_doctor.py pcb-sync /tmp/badge-live.json "$proj" > /tmp/badge-sync.json
python3 -B scripts/pcb_doctor.py pack-check /tmp/badge-live.json /tmp/badge-live-cpl.csv --project "$proj" > /tmp/badge-pack.json
python3 -B scripts/pcb_doctor.py report /tmp/badge-audit.json --out /tmp/badge-audit.html
python3 -B scripts/pcb_doctor.py report /tmp/badge-sync.json --out /tmp/badge-sync.html
python3 -B scripts/pcb_doctor.py report /tmp/badge-pack.json --out /tmp/badge-pack.html
```

---

## 3. 实测结果

### 3.1 离线 `.epcb2` 解析性能与准确度

| 维度 | 实测数据 | 说明 |
| --- | --- | --- |
| **离线 `.epcb2` 解析耗时** | **中位数 `29.0 ms`（最大 `30.9 ms`）** | 10 次连续解析；零第三方依赖、无需启动嘉立创 EDA 客户端 |
| **已放置器件解析** | **295 / 295**（`duplicateDesignators: []`） | 全部匹配到 `Designator`、`Unique ID`、坐标、旋转角与图层 |
| **有效焊盘网络 (`PAD_NET`)** | **719 条**（覆盖 **74** 个网络、**62** 条层记录） | 正确处理日志覆盖与空载荷删除记录，无解析异常 |
| **典型器件抽取抽查** | `J1` (Top, 0°, 14 pads)、`U1` (Top, -90°, 48 pads)、`U2`/`U3` (Top, 0°, 28 pads)、`U4` (Top, 0°, 5 pads)、`U5` (Top, 0°, 14 pads)、`U6` (Bottom, 180°, 0 pads) | 顶/底层与角度均准确还原 |

原始压测输出：

```text
median=29.0ms max=30.9ms components=295 indexed=295 padNets=719 nets=74 layers=62 duplicates=[]
  J1: layer=TOP angle=0.0 pads=14
  U1: layer=TOP angle=-90.0 pads=48
  U2: layer=TOP angle=0.0 pads=28
  U3: layer=TOP angle=0.0 pads=28
  U4: layer=TOP angle=0.0 pads=5
  U5: layer=TOP angle=0.0 pads=14
  U6: layer=BOTTOM angle=180.0 pads=0
```

### 3.2 实机全链路（嘉立创 EDA 专业版 `4.1.105`）

| 环节 | 退出码 / 状态 / 健康度 | 实测关键指标与命中项 |
| --- | --- | --- |
| **`collect` 现场取证** | 退出码 **`0`**（约 `9 s`） | 导出真实 `.enet` 2.0.0（`294` 颗原理图器件）与 `19` 行分组基础 BOM |
| **`audit` 多规则审查** | 退出码 **`1`** / `fail` / **`80` 分** | 共 **`639`** 项检查：**`637` 通过、0 严重阻断、0 unknown、2 warning** —— `R-USBC-CC`（`J1.A5→R1`、`J1.B5→R2`）与 `R-PWR-DECOUP`（`U1`–`U5` 全部去耦与 `≥1.5×` 耐压）全过；精准捕获 `U2`/`U3`（HT16K33A）缺少 `Datasheet` |
| **`pcb-sync` 原理图↔PCB 同步** | 退出码 **`1`** / `fail` / **`90` 分** | 全板 **294 颗器件封装与 719 条焊盘网络 100% 同步零误报**；唯一 `warning` 精准指出 `U6`（`PCB 器件 U6 未出现在原理图网表中`，实为底层嘉立创 `5x5` 二维码丝印） |
| **实机 CPL 导出 + `pack-check --project`** | 退出码 **`1`** / `fail` / **`75` 分** | `getPickAndPlaceFile('cpl', 'csv')` 实测导出 `127,988` 字节（文件头 `fffe4400`，确认 **UTF-16LE BOM + TAB**，`296` 行）；**295 / 295** 器件坐标完整性、旋转角（含 `-90°` 与 `270°` 归一化）与顶/底层全匹配；唯一 `critical fail` 拦截第 `296` 行幽灵贴片位号 `U6`（`嘉立创二维码5x5`，标为 `SMD="Yes"` 却不在 BOM 中） |
| **`report` 离线 HTML 报告** | 退出码 **`0`**（3 份全成） | `badge-audit.html`（`1.9 MB` / 639 项）、`badge-sync.html`（`30 KB`）、`badge-pack.html`（`48 KB`）均离线可开 |
| **未热启客户端 / 双 `--owner` 冲突兜底** | 退出码 **`2`** / `unknown` | 桌面桥接未就绪（`connected: false`）或残留双 `--owner` 进程引发 `command-space-missing` / 75s 超时时，强制阻断不误放行 |

---

## 4. 发现的真实工程边界（已沉淀进代码）

1. **增量日志空载荷行边界**：真实 4 层 `.epcb2` 中存在空载荷删除记录（形如 `{outer}||`）。若先对整行做 `rstrip("|")` 会误删 `||` 分隔符导致解析失败；现已在 `pcb_doctor/pcb_sync.py`、`pcb_doctor/repair.py` 与 `scripts/pcb_doctor.py` 中统一改为先 `split("||", 1)` 再 `removesuffix("|")`。
2. **嘉立创真实 CPL 编码与 PCB-only 工艺位号**：实机 `4.1.105` 导出的 `getPickAndPlaceFile('cpl', 'csv')` 为无扩展名 `UTF-16LE BOM (fffe) + TAB` 文件，且会把底层嘉立创二维码 `U6`（`Pins=0`、`SMD="Yes"`）写入坐标表。`pack_check.py` 原生兼容 UTF-16LE BOM + TAB 与负角/正角归一化，并明确拦截该非 BOM 幽灵位号提醒工程人员在贴片下单前确认。
3. **CLI 桥接热启与单实例前提**：冷启动首次拉起 headless Electron 渲染进程或存在残留双 `--owner` 进程时，可能触发超时或 `command-space-missing`；执行 `LCEDA-Pro stop` 清理残留并待 `LCEDA-Pro doctor` 显示 `connected: true, resultChannel: true` 后，单次 294 器件全工程取证稳定在 **9 秒左右**。
4. **自动网络名边界**：对于原理图未显式命名、由 EDA 自动生成的 `$...` 网络名，若两侧别名不同，`pcb_sync` 诚实标为 `unknown` 而非误判 `fail`。

---

## 5. 后续计划

- 待升级本机嘉立创 EDA 至新版客户端（`4.1.117+` / `4.1.123+`）后，补测新版原生变体 BOM 导出接口在 `examples/usb-c-cc/` 与 `examples/demo-board/` 上的兼容性对比。
