# 多工程跨板卡实测基准（Multi-Board Benchmark）

> 这是早期版本的历史记录，保留当时的输入和结论。本版的发单检查、SPI 识别和工艺标记判定见 [v0.7.1 核验说明](verification-0.7.1.md)，28 板外部基准见 [external-boards-benchmark.md](evidence/external-boards-benchmark.md)。

本基准汇总 **PCB Doctor v0.6.x** 在 4 个真实嘉立创 `.eprj3` 工程（2 个原创双变体工程 + 2 个外部官方开源 `.eprj3` 工程）及 1 组人工建模电源树夹具上的实测表现，所有数据均来自本机实跑（2026-12-04，macOS，Python 3.9.6，嘉立创 EDA 专业版 `4.1.105`），清晰标注数据来源与适用边界，不做任何美化或夸大。`v0.6.1` 在此基础上进一步补齐 `.epcb2` 嵌入 `DEVICE META` 封装回退、`Voltage Rated` 耐压键名、立创基础库 `Value=""` 阻值溯源与 `CH340B` 悬空 `RST#` 兼容。

---

## 1. 跨板卡总览矩阵

| 工程 | 来源与性质 | 器件数 / 焊盘网络 | 离线 `.epcb2` 解析耗时（10 次） | 关键实测结论 | 噪声口径 |
| --- | --- | --- | --- | --- | --- |
| **`examples/usb-c-cc/`** | 原创最小双变体工程（实机 `4.1.105` 导出） | 3 器件 / 空 PCB 骨架 | `0.0 ms`（最大 `0.2 ms`） | `audit` 正常 `100` / `R2-DNP` 拦截 `J1.B5→R2`（`75`）；空 PCB 骨架在 `pcb-sync` 安全拒放（`unknown`/2）；实机 `fix --approve --verify` 闭环 `75 → 100` | 实测关键规则命中且无多余噪声 |
| **`examples/demo-board/`** | 原创 2 层 `40.64×25.4 mm` 可免费打样演示板（实机 `4.1.105` 绘制+导出） | 13 器件 / 46 焊盘 / 7 网络 | `1.5 ms`（最大 `1.7 ms`） | `SCH DRC / PCB DRC` 均 `0` 违规；`audit` 健康版 `37/37`；**`pre-order` 四件套（原理图+PCB+UTF-16LE CPL+Gerber）50/50 项全过（`100`）**；`R2-DNP` 四件套 `fail/25` 拦截 `R-USBC-CC` + `R-CPL-DNP` + `R-CPL-SYNC`；`pack-fix --approve` 清洗移除第 8 行 `R2` 保留 UTF-16LE BOM+TAB 并复验回升 `100`；实机 `fix --approve --verify` 闭环 `75 → 100` | 实测关键规则命中且无多余噪声 |
| **`prompt-badge-4layer.eprj3`** | 外部官方 4 层开源工程（`easyeda/using-easyeda-cli-to-design-pcb-with-ai @ 84560a0`） | 294 原理图 / 295 PCB / 719 焊盘 / 74 网络 | **`28.9 ms`**（最大 `30.2 ms`） | 官方 4 层板门禁校准：实机 `collect`（`9 s`）→ `audit`（637/639 通过，抓出 `U2/U3` 缺 Datasheet）→ `pcb-sync`（294 封装与 719 焊盘与原理图一致，唯一 `warning` 指出底层二维码 `U6`）→ 实机 UTF-16LE CPL（`127,988` B）+ `pack-check --project`（295/295 旋转角与图层一致，唯一拦截第 296 行幽灵 `U6`） | 门禁校准结论见左栏，不把缺 Datasheet 和二维码位号说成通过 |
| **`eprj3-example.eprj3`** | 外部官方多图页格式样例（`easyeda/easyeda-eprj3-format`） | 12 PCB 器件 / 24 焊盘 / 2 网络（3 图页 + 替代件 `.evar`） | **`0.8 ms`**（最大 `0.9 ms`） | `.epcb2` 增量日志解析完整还原 12 器件（`C1–C3, L1–L3, R1–R6`）与 60 层记录；多图页与替代器件类 `.evar` 按设计边界在 `collect`/`fix` 中安全拒绝返回 `unknown/rejected`（退出码 `2`），不强行猜测写回 | 实测关键规则命中且无多余噪声 |
| **`examples/power-mcu/`** | 人工建模夹具（`bomSource=fixture-modeled`，无 `.eprj3`） | 8 器件（MCU + LDO 电源树） | N/A（离线建模快照） | 健康版 `100`；故障版 `55` 拦截 `U2` 去耦 `C3` DNP、`C1` 6.3V < 7.5V 耐压门槛、`U2` BOM 封装/料号漂移 | 实测关键规则命中且无多余噪声 |

---

## 2. 规则覆盖广度（v0.6.x 的原理图到制板门禁仍是 11 类确定性规则）

固件核对是可选 `.[firmware]` 检查，不计入下面这 11 类。

| 阶段 | 规则 ID | 检查内容 | 支持受控隔离修复 |
| --- | --- | --- | --- |
| **原理图 & 装配变体** | `R-USBC-CC` | USB-C 受电端 `CC1`/`CC2` 独立 `5.1 kΩ` 下拉与短接/漏装 | ✅（`.evar` 隔离恢复） |
| **原理图 & 装配变体** | `R-PWR-DECOUP` | 有源 IC 供电轨去耦装配与 `≥ 1.5×` 额定耐压筛查 | ✅（`.evar` 隔离恢复） |
| **原理图 & 装配变体** | `R-I2C-PULLUP` | I²C `SDA`/`SCL` 开漏总线有效上拉电阻与阻值范围 | ✅（`.evar` 隔离恢复） |
| **原理图 & 装配变体** | `R-XTAL-LOAD` | 无源晶振谐振脚对地负载电容装配与容值范围 | ✅（`.evar` 隔离恢复） |
| **原理图 & 装配变体** | `R-MCU-RESET` | MCU `NRST`/`RESET` 引脚接地短死、悬空与上拉漏装 | ✅（`.evar` 隔离恢复） |
| **原理图 & 装配变体** | `R-LED-LIMIT` | 电源/地指示 LED 直驱烧毁防护与串联限流电阻装配（自动排除矩阵扫描 LED） | ✅（`.evar` 隔离恢复） |
| **原理图 & 装配变体** | `R-BOM-SYNC` | 网表与基础/目标 BOM 的位号、封装、取值、立创料号与 Datasheet 一致性 | 提示复核 |
| **原理图 & 装配变体** | `R-EVAR-DIFF` | 基础与目标 BOM 差集相对 `.evar` 不装配声明的严苛防冒充门禁 | 证据不符即阻断（退出码 `2`） |
| **离线 PCB 同步** | `R-PCB-SYNC` | `.epcb2` 增量日志重放：器件缺失、重复位号、封装 UUID 漂移、逐焊盘网络与悬空误赋网 | 提示同步 |
| **贴片生产包** | `R-CPL-*` | 嘉立创 UTF-16LE BOM+TAB 与 UTF-8 CSV 坐标解析、DNP 泄漏、BOM/网表同步、±0.5° 旋转角与顶/底层翻转 | ✅（`pack-fix` 隔离清洗副本） |
| **制板归档包** | `R-GERBER-PACK` | Gerber ZIP 必需制造层（顶/底铜皮、阻焊、板框、Excellon 钻孔）与 RS-274X/Excellon 内容校验 + Zip-Slip 防护 | 提示重导 |

---

## 3. 复现本基准表

```sh
# 1. 默认零依赖核心测试（11 类规则、隔离修复、MCP、.eext 与演示板）。
#    未安装 .[firmware] 时，依赖 devicetree / pyelftools 的固件用例会跳过。
#    本次末行：Ran 213 tests / OK (skipped=19)。这 19 项是可选固件测试。
python3 -B -W always -m unittest discover -s tests -v
# 可选固件测试：python3 -m pip install -e '.[firmware]' 后再跑上面同一条 discover。

# 2. 对可打样 2 层演示板执行一键四件套投板总检并输出单页离线 HTML
python3 -B -m pcb_doctor pre-order examples/demo-board/basis.json \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip \
  --html-out /tmp/demo-preorder.html

# 3. 对故障变体错配 CPL 执行隔离清洗与自动复验（保留 UTF-16LE BOM + TAB）
python3 -B -m pcb_doctor pack-fix examples/demo-board/r2-dnp.json \
  examples/demo-board/cpl-basis-utf16.csv \
  --project 'examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3' \
  --out /tmp/demo-cpl-clean.csv --approve
```
