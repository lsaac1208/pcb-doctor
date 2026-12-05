# PCB Doctor 嘉立创 EDA 专业版扩展

这个目录是原生 `.eext` 扩展工程，给嘉立创 EDA 专业版顶部菜单加上 **PCB Doctor**。它只做当前画布能直接导出的快速体检和取证，变体差集与隔离修复仍走仓库里的 CLI / MCP。协议为 MIT，与主项目一致。

## 打包

在仓库根目录执行：

```sh
python3 easyeda-extension/build_eext.py --out /tmp/pcb-doctor-ext.eext
```

脚本只用 Python 3.9+ 标准库。它会先检查 `extension.json` 必填字段、`entry` 指向的 `dist/index.js`、每个 `registerFn` 是否都有同名导出，以及 `images/logo.png` 是否为 64×64 PNG，再把下面四个文件打成 ZIP（扩展名 `.eext`）：

- `extension.json`
- `dist/index.js`
- `images/logo.png`
- `README.md`

默认只写到 `--out`，不会在仓库根留下二进制包。

## 安装

1. 打开嘉立创 EDA 专业版桌面客户端。
2. 进入 **设置 → 扩展 → 扩展管理器 → 导入本地扩展**。
3. 选择上一步生成的 `pcb-doctor-ext.eext`。
4. 打开原理图或 PCB。顶部菜单会出现 **PCB Doctor**。

`extension.json` 的 `engines.eda` 是 `>=2.2.0`。这样 3.2.x 和当前真机 `4.1.105+` 都能装；不再使用 `^3.2.0`，避免 semver 把 4.x 客户端拒之门外。

`.eext` 目前已在构建脚本和 Node 模拟宿主里验证过：`node --check` 通过，并且能对 `examples/usb-c-cc/` 的网表和 BOM 跑通内嵌快速检查，也能对 `examples/demo-board/` 区分正常发单（`target`）和把 `R2` 留在订单里的混包（`mixed`）。本机 GUI 导入没有代点。请在嘉立创 EDA 桌面客户端里手动打开 **设置 → 扩展 → 扩展管理器 → 导入本地扩展**，再选择生成的 `.eext`。无界面环境完不成这一下点击。

## 四个菜单

- **一键首板快速体检**：读取当前原理图 `.enet`（`eda.sch_ManufactureData.getNetlistFile('schematic', 'JLCEDA')`）和默认装配 BOM（`getBomFile('assembly', 'csv')`），在插件内检查 USB-C CC1/CC2 的独立 5.1 kΩ 下拉、有源 IC 去耦，以及 BOM 位号 / 封装 / 取值 / 立创料号是否与网表一致。弹窗给出结论和健康度。存在阻断位号时，会尝试 `eda.sch_SelectControl.doSelectPrimitives` 选中对应图元；接口不可用或调用失败时只保留弹窗结果。
- **核对发单混包**：读取当前有效 BOM 和 `omittedRefs`（调用方或画布能提供时），再让你选择待下单 BOM 与贴片坐标。文本兼容逗号和 TAB，以及 UTF-8 和 UTF-16。离线函数 `checkOrderMixup` 把订单文件判成 `target`（与当前变体一致）、`mixed`（发单 BOM 或 CPL 残留已声明不装配的位号，或混入另一版本器件）或 `unknown`（文件没给全、格式损坏）。发现阻断位号时同样尝试高亮定位。宿主没有文件选择框，或这次没选文件时，弹窗会说明改走「导出取证快照」再使用 CLI / MCP。
- **导出取证快照 JSON（供 CLI / MCP 复验）**：把网表、当前 BOM、`getAssemblyVariantsConfigs()` 和 EDA 版本组装成 `pcb-doctor/easyeda-assembly/v1`，经 `eda.sys_FileSystem.saveFile` 存到本地。PCB 视图下会再询问是否调用 `eda.pcb_ManufactureData.getPickAndPlaceFile('cpl', 'csv')` 保存贴片坐标。
- **关于 PCB Doctor**：显示 v0.6.1、开源地址 `https://github.com/lsaac1208/pcb-doctor` 和话题 `#嘉立创EDA AI生态热身赛`。

## 和 CLI / MCP 的边界

界面里的快速体检只看**当前有效导出**。它不解析 `.evar`，也不做隔离写回。嘉立创 EDA 4.1.105 上把故障变体直接交给 `getBomFile` 并不可靠，所以插件故意不在界面里假装完成了变体交叉。

需要变体差集、健康度门禁或隔离修复时，先导出快照，再在仓库里运行：

```sh
python3 -m pcb_doctor audit pcb-doctor-snapshot.json --connector J1
python3 -m pcb_doctor.mcp_server
```

快照里的 `basisBom` 与 `effectiveBom` 都是这一次默认 BOM，`omittedRefs` 为空。这不能代替 `python3 -m pcb_doctor collect` 做出的基础 BOM / 目标 BOM 对照。
