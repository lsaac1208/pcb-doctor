# 更新日志 (Changelog)

本文件记录 PCB Doctor 各公开版本的已验证工程变更与发布清单。所有条目均对应 Git 历史提交与实际测试回归。

## [0.7.1] - 2026-12-15

### 硬件几何与跨层同步加固
- **底层元件坐标局部 Y 轴镜像修正（`pcb_doctor/pcb_sync.py`）**：贴片元件位于 `BOTTOM` 层时按嘉立创专业版原生导出惯例执行局部 `y = -y` 镜像后再按 `+angle` 旋转，消除多板底层焊盘中心与旋转角误判。
- **Gerber 混合轮廓与槽孔解析升级（`pcb_doctor/gerber_geometry.py`）**：
  - 支持原生板框与开槽多边形中直线 `L` 与圆弧 `ARC` 混合图元解析，采用弧段中点采样区分优弧/劣弧。
  - 过滤零长度 `G01` 移动、拒绝零半径 `G02`/`G03` 圆弧，并支持栅格感知的全圆角半径 `"R"` 形长槽无缝闭合与零面积轮廓防护。

### 电气规则与发单意图（`order-intent/v1`）拓展
- **功能型被动器件位号与严格 USB-C VBUS 推断（`pcb_doctor/chip_db.py`、`pcb_doctor/rules.py`）**：
  - 支持 `R_*`、`C_*`、`F_*`、`FB_*` 等常见功能前缀器件的阻值、耐压与直流旁路识别。
  - 新增纯被动 USB-C 5 V 受电 `VBUS` 供电轨保守推断；对多端口、双向/OTG 或未知供电家族（如 `VBUS-PORT1-12V`、`VBUS-1V`）拒绝猜值。
  - 声明显式轨压后若去耦电容仍缺少耐压参数，显式返回 `unknown` 而不静默跳过。
- **意图声明扩展与跨板外部上拉加固（`pcb_doctor/order_trace.py`、`pcb_doctor/rules_ext.py`、`pcb_doctor/preorder.py`、`pcb_doctor/report_html.py`）**：
  - `pcb-doctor/order-intent/v1` 新增 `railVoltages`（电源轨标称电压声明）与 `externalPullups`（通过指定 `connector` 与 `rail` 引入外部上拉的开漏信号声明），并补充中文 HTML 报告渲染标签。
  - 跨板连接器外部上拉识别阻止 `SOIC*`/`QFN*`/`QFP*`/`LQFP*`/`BGA*`/`TSSOP*` 等 IC 封装前缀/后缀及重复引脚伪装为连接器。
  - 修复 I²C 存在无关 DNP 保护器件时掩盖经 `0 Ω` 桥接引入电源轨冲突的问题。

### 文档、打包与发布同步
- 同步版本元数据至 `0.7.1`（`pyproject.toml`、`pcb_doctor/mcp_server.py`、`pcb_doctor/local_bridge.py`、`easyeda-extension/`、`SKILL.md` 索引与包装/MCP 测试）。
- 新增本 `CHANGELOG.md`，并更新 [README.md](README.md)、[v0.7.1 核验说明](docs/verification-0.7.1.md) 与 [v0.7.1 公开核验汇总](docs/evidence/v0.7.1-verification-summary.md)。

## [0.7.0] - 2026-12-12

- **桌面扩展本机桥接（`pcb-doctor serve` + `.eext v0.7.0`）**：新增强制回环绑定、随机令牌（`--project-root` 下禁用 `--allow-no-token`）、`Host`/`Origin` 白名单、并发信号量与有限浮点校验的只读 HTTP 桥接；桥接失败自动降级为 `unknown`。
- **外部 9 仓库 28 板离线基准（`tools/audit_external_projects.py`）**：28 块公开 `.eprj3`/`.epcb2` 中 27 块完成离线解析并核对零冲突，1 例缺失 `.epcb2` 按预期拦截。
- **跨层同步与规则加固**：`.epcb2` 严格隔离三元 `logicalPads`、拒绝空白四元 ID 与无 `PAD` 器件误放行；捕捉并联 PTC/磁珠直流旁路、过滤 DNP 保护件，并升级四线 SPI 一对一焊盘匹配。

## [0.6.2] - 2026-12-12

- `.epcb2` CRDT `ticket`/`DELETE_DOC` 增量日志重放、`FOOTPRINT PAD` + `PAD_NET` 物理核验与 `pcbUuid` 绑定。
- RS-274X 顺序状态机、`FlyingProbeTesting.json` 与外层铜 `D03` 确定性二分图匹配，以及板框、内铜层序和镀通孔检查。
- 新增 `pcb-doctor demo` 零参数 10 秒对照、一因一卡离线 HTML 仪表盘，以及支持 Ubuntu/macOS/Windows × Python 3.9/3.12 的 CI 源码包门禁。

## [0.6.1] - 2026-12-05

- 新增 `.epcb2` 嵌入 `DEVICE META` 封装 UUID 回退、立创基础库 `Value=""` 阻值溯源、`Voltage Rated` 耐压键名与 `CH340B` 悬空 `RST#` 兼容。

## [0.6.0] - 2026-12-04

- `pre-order` 完整闭环与订单混包归属判定（`orderTrace`、`--compare-variant`、`--reference-cpl`、`--intent`）。
- 嘉立创原生 `.enet` / `.eprj3` 固件 × 硬件跨层核验（`firmware-easyeda`）与第 11 个零依赖 MCP 工具。

## [0.5.0] - 2026-12-04

- 新增 `R-I2C-PULLUP`、`R-XTAL-LOAD`、`R-MCU-RESET`、`R-LED-LIMIT` 扩展硬件规则、`pack-check`/`pack-fix` 生产包门禁、标准 Python 打包与 `.eext` 桌面扩展工程。
