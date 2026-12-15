# PCB Doctor v0.7.1 核验范围与复现

## 发单准入条件

`pre-order --require-full` 和 `pcb_doctor_pre_order` 的 `require_full=true` 使用相同的判定。需要同时提供装配快照、原生 PCB、实际发单 BOM、实际 CPL、Gerber ZIP。传入候选变体、意图文件、独立参考 CPL 后，这些附加项也必须通过。只有 `orderVerified=true` 表示这些检查已全部完成并通过。默认的局部核验允许缺项，局部 `pass` 不能据此放行整单。

| 对照 | 本版核验内容 | 证据边界 |
| --- | --- | --- |
| 原理图与 PCB | 对应装配器件的 Device、Unique ID、封装 UUID，以及双向联网引脚集合 | 空机械焊盘与有网焊盘分开处理。自动生成的网名不同时可能需要人工确认。 |
| 目标变体与发单 BOM | 位号、数量、Value、Footprint、Manufacturer Part、Supplier Part | 不比对厂商显示名和备注。依据 PCB 单独识别零焊盘工艺标记，仍须人工确认工厂能否接受该行。 |
| CPL 与 PCB | 位号、中心、角度、顶底层 | 已验证的嘉立创原生坐标按 mil 换算，`BOTTOM` 底层器件执行局部 Y 轴镜像（`y = -y`）后按 `+angle` 旋转，逐轴容差 0.001 mm，角度容差 0.5°。不能确认坐标系时不自动对齐。 |
| Gerber 与 PCB | 文件结构、启用内铜序列、飞针器件位置、引脚与网络、外层铜 D03 闪光中心 | 仅适用于受支持的原生输出。缺少唯一飞针表时整单不能通过。通孔重复记录按引脚、中心与板面去重。 |
| 板框与钻孔 | 支持原生闭合多边形（直线 `L` 与圆弧 `ARC` 混合段，含弧段中点采样与零长/零半径过滤）、未旋转矩形、圆角矩形、栅格感知的全圆角 `"R"` 长槽及相同图元开槽。按孔位对照普通贯通过孔及飞针表中的器件通孔与 G85 长槽 | 只读原生公制绝对坐标。检查中心、刀径和总槽长，尺寸容差 0.001 mm。未覆盖非金属化孔、长槽方向、盲埋孔、任意曲线及所有 Excellon 方言。 |
| 固件与设计 | 另行执行 `firmware-easyeda`。检查清单中声明的器件、装配、接线、总线和地址等 | `pre-order` 未核验固件。未知外接模块、缺地址证据或混用片选时不能推定驱动正确。 |

`orderTrace.classification` 只表示给定候选中与 BOM 和 CPL 装配内容相符的情况。即使 `target`，Gerber 或位置错版仍会拦截。`mixed` 为确认冲突，`ambiguous` 为无法区分。健康分按失败项与缺证项扣减，不能解释成制板成功概率。`order-intent/v1` 支持 `mustFit`、`mustOmit`、`requiredChecks` 以及 `railVoltages`（轨压声明）、`externalPullups`（跨板连接器外部上拉声明，拒绝 IC 封装与重复引脚冒充）；电源去耦检查另支持 `R_*`/`C_*`/`F_*`/`FB_*` 功能型位号，以及仅限安全单口被动受电的 USB-C 5 V `VBUS` 保守推断（声明轨压后缺少耐压属性仍判 `unknown`）。

## 可复验的结果

在仓库根目录运行 [README 的两个发单示例](../README.md#复现一次装配混包)。下列结果来自 macOS 上的本地数据与副本测试。外部工程的原始文件未放进 Python 包。

| 输入与变化 | 观察结果 |
| --- | --- |
| `python3 -B -m pcb_doctor demo`（Basis 设计、`bom-r2-dnp.csv`、Basis CPL、Gerber、演示工程，并以 `r2-dnp.json` 为另一候选；再跑 `bom-basis.csv`） | 命令退出码 `0`。混包为 `fail`、健康度 `50`、`orderVerified=false`、`classification=mixed`，失败位号含 `R2`。健康单为 `pass` / `100` / `orderVerified=true`。 |
| 演示板 Basis 订单附 R2-DNP 候选和双向受电意图 | 正确 BOM 为 `target / 100`。只换成 DNP BOM 为 `mixed / 25`。 |
| 演示板逐一删除 39 条联网引脚记录 | 每次 `pcb-sync` 和整单核验均失败。 |
| 演示板逐一把 13 颗器件的 X 移动 20 mm | 未传独立参考 CPL 时也能逐颗发现。 |
| 演示板使用另一块板的原生 Gerber | 即使装配内容仍与 Basis 一致，也会因工程归属冲突而失败。 |
| [官方四层板](../examples/badge-firmware/README.md) 同一版工程的网表、PCB BOM、CPL 与 Gerber | 294 个电气器件、693 个联网引脚、727 个外层焊盘面、8 段板框、380 个过孔和 8 个器件镀通孔，669 项检查通过。另有 U6 工艺标记。去掉两份内铜文件后层叠检查失败。 |
| 官方板固件清单 | 264 件重建快照含矩阵证据，正常、错地址、错总线分别为 100、75、10。294 件原始导出缺少额外的矩阵说明时，地址核验为 `unknown`。 |
| 嘉立创专业版 4.1.105 实机修复 | R2-DNP 从 75 恢复至 100，仅变更隔离副本的 `Schematic1.evar`，网表不变，BOM 只增加 R2。换料后重用旧计划会在写前被拒绝。 |
| 本机桥接与公开 28 板基准 | `pcb-doctor serve` 强制回环 Host/Origin/有限浮点/并发上限，且 `--project-root` 不允许配 `--allow-no-token`；外部 9 仓库 28 块 `.eprj3`/`.epcb2` 中 27 块成功离线解析（含 H610 1060 器件、X86-PC 1066 器件，`padInstances` 与 `padCenters` 不一致及物理网络冲突均 `0`），详见 [external-boards-benchmark.md](evidence/external-boards-benchmark.md)。 |

[发单回归测试](../tests/test_release_gate.py)、[板框与孔位测试](../tests/test_gerber_geometry.py) 和 [多入口对照](../tests/test_entrypoint_parity.py) 仅使用仓库样例和合成数据。扩展采用 Node 模拟宿主，未覆盖 GUI 导入。软件核验不代替实际投板、上电或固件烧录。

## 运行完整测试

以下是适用于 macOS 和 Linux 的示例。请使用独立 Python 环境，准备 Node.js 及能生成 Cortex-M4 ELF 的 ARM GCC。`ARM_GCC` 可设为交叉编译器的绝对路径。未指定时，测试会在 PATH 查找 `arm-none-eabi-gcc` 或 `arm-zephyr-eabi-gcc`。

```sh
python3 -m pip install build '.[firmware]'
work=$(mktemp -d)
curl -fL --retry 3 -o "$work/sense.zip" \
  'https://files.seeedstudio.com/wiki/XIAO-BLE/Seeed-Studio-XIAO-nRF52840V1.1-KiCad-Project-260105.zip'
python3 - "$work" <<'PY'
from hashlib import sha256
from pathlib import Path
import sys, zipfile
work = Path(sys.argv[1])
archive = work / "sense.zip"
expected = "6315dde8901c11f69d1ab03ea4072fbed2a2ce1232b5634d57097701883853d5"
if sha256(archive.read_bytes()).hexdigest() != expected:
    raise SystemExit("Seeed archive hash mismatch")
with zipfile.ZipFile(archive) as z:
    z.extractall(work)
PY
export PCB_DOCTOR_SENSE_DIR="$work/Seeed-Studio-XIAO-nRF52840_V1.1_SCH & PCB_251222_01"
python3 -B -m unittest discover -s tests -v
```

无网络的场景可直接设置 `PCB_DOCTOR_SENSE_DIR` 指向已核对的解压目录。`.[firmware]` 只提供 ELF 和设备树解析依赖。缺少 ARM GCC 时，整个链接夹具测试类可能被跳过。请看末行的失败、错误和跳过数量，并把你自己的 `Ran N tests` 与 `OK` 原文留下。不要改成某一版文档里的旧条数。

## 构建和复验

```sh
work=$(mktemp -d)
python3 -m build --outdir "$work"
python3 -B easyeda-extension/build_eext.py --out "$work/pcb-doctor-ext-0.7.1.eext"
tar -xzf "$work/pcb_doctor-0.7.1.tar.gz" -C "$work"
(cd "$work/pcb_doctor-0.7.1" && python3 -B -m unittest discover -s tests -v)
python3 -m venv "$work/installed"
"$work/installed/bin/python" -m pip install --no-index --no-deps "$work"/*.whl
(cd "$work" && installed/bin/pcb-doctor audit pcb_doctor-0.7.1/examples/demo-board/basis.json)
```

[CI 配置](../.github/workflows/ci.yml) 要求 Linux Python 3.12 将源码包解压后运行的测试与仓库发现数量比对，并检查零跳过。wheel 仅包含运行时代码和取证脚本。源码包另含测试、示例、扩展工程、Skill 与文档。

重新打包已有的 [XIAO 复验证据](../examples/xiao-sense/README.md) 时，可运行 `python3 tools/package_firmware_review.py /path/to/firmware-review "$work/xiao-sense-firmware-review-bundle.tar.gz"`。脚本只读取列出的 23 份载荷，拒绝复用输出文件。解压后用 `python3 examples/xiao-sense/replay.py /path/to/unpacked/firmware-review` 回放五种情形。打包不会重编译或烧录固件。
