# 外部公开 `.eprj3` 工程试跑记录（G5.3 实测）

本记录面向验收表 **G5** 的外部工程试跑要求：选取**非本仓库作者绘制**的公开嘉立创 EDA `.eprj3` 工程，如实记录命中范围、实测性能与版本/运行前提边界（不伪造通过）。

---

## 1. 试跑对象

- **来源仓库**：[`easyeda/using-easyeda-cli-to-design-pcb-with-ai`](https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai)（验证 commit：`84560a0`）
- **工程路径**：`board/rev3-4layer/prompt-badge-4layer.eprj3`
- **板卡简介**：嘉立创官方 AI CLI 教程展示的 4 层 32×8 LED 点阵胸牌板（含 USB-C、CH32V203C8T6 MCU、两颗 HT16K33A 驱动、LSM6DS3TR-C 六轴 IMU、LDO 电源等，PCB 文件 `pcb/PCB1.epcb2` 为 `4,996,154` 字节 / `28,631` 行增量日志）。
- **测试日期与环境**：2026-12-04，macOS，Python 3.9.6。

---

## 2. 复现步骤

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

---

## 3. 实测结果

| 维度 | 实测数据 | 说明 |
| --- | --- | --- |
| **离线 `.epcb2` 解析耗时** | **中位数 `29.0 ms`（最大 `30.9 ms`）** | 10 次连续解析；零第三方依赖、无需启动嘉立创 EDA 客户端 |
| **已放置器件解析** | **295 / 295**（`duplicateDesignators: []`） | 全部匹配到 `Designator`、`Unique ID`、坐标、旋转角与图层 |
| **有效焊盘网络 (`PAD_NET`)** | **719 条**（覆盖 **74** 个网络、**62** 条层记录） | 正确处理日志覆盖与空载荷删除记录，无解析异常 |
| **典型器件抽取抽查** | `J1` (Top, 0°, 14 pads)、`U1` (Top, -90°, 48 pads)、`U2`/`U3` (Top, 0°, 28 pads)、`U4` (Top, 0°, 5 pads)、`U5` (Top, 0°, 14 pads)、`U6` (Bottom, 180°, 0 pads) | 顶/底层与角度均准确还原 |
| **未打开客户端时执行 `collect` / `pcb-sync`** | `collect` 返回退出码 **`2`**（`status: "unknown"`）；将无效证据送入 `pcb-sync` 时同样返回退出码 **`2`**（`status: "unknown"`） | `LCEDA-Pro doctor` 显示 `connected: false`（未启动桌面客户端）时安全阻断，不误放行 |

上述复现脚本的原始输出如下：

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

---

## 4. 发现的真实工程边界（已沉淀进代码）

1. **增量日志空载荷行边界**：真实 4 层 `.epcb2` 中存在空载荷删除记录（形如 `{outer}||`）。若先对整行做 `rstrip("|")` 会误删 `||` 分隔符导致解析失败；现已在 `pcb_doctor/pcb_sync.py`、`pcb_doctor/repair.py` 与 `scripts/pcb_doctor.py` 中统一改为先 `split("||", 1)` 再 `removesuffix("|")`。
2. **CLI 实时采集前提**：`collect` 依赖本机嘉立创 EDA 专业版桌面客户端处于正常运行状态（`doctor` 返回 `connected: true`）；当客户端未启动或存在后台残留双 `--owner` 进程时，`open --headless true` 会超时并返回 `unknown`（退出码 `2`）。离线 `.epcb2` 解析则完全不受此限制。
3. **自动网络名边界**：对于原理图未显式命名、由 EDA 自动生成的 `$...` 网络名，若两侧别名不同，`pcb_sync` 诚实标为 `unknown` 而非误判 `fail`。

---

## 5. 后续计划

- 启动桌面客户端（并升级复测 macOS `4.1.117+`）后，补齐对 `prompt-badge-4layer.eprj3` 完整 `collect → audit → pcb-sync → report` 实机全链路快照及差异分析。
