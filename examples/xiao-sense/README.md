# XIAO Sense v1.1 的固件与装配复验

板上惯性传感器 U3 是 LSM6DS3TR-C。Zephyr 官方示例启用 `st,lsm6dsl` 驱动，访问七位地址 `0x6A`。这块板有两组 I²C 引脚。板载 U3 用 P0.07、P0.27，排针 D4、D5 用 P0.04、P0.05。两组对编译器都是合法的 GPIO。[Seeed 原厂设计文件](https://wiki.seeedstudio.com/XIAO_BLE/) · [固件板级定义](https://github.com/zephyrproject-rtos/zephyr/blob/413b789deb391d3a37d06b463288a5fe765ee57e/boards/seeed/xiao_ble/xiao_ble_nrf52840_sense.dts) · [排针定义](https://github.com/zephyrproject-rtos/zephyr/blob/413b789deb391d3a37d06b463288a5fe765ee57e/boards/seeed/xiao_ble/seeed_xiao_connector.dtsi)

| 信号 | 原厂构建 | PCB 焊盘路径 | 同次实验的有效反例 |
| --- | --- | --- | --- |
| SDA | P0.07 | U1.M2 与 U3.14 同网，R15 上拉到 U3 的 VDDIO 网络 | 改为 P0.04 后，U1.J1 接到 D4，与 U3.14 分属两个网络 |
| SCL | P0.27 | U1.H2 与 U3.13 同网，R14 上拉到同一电源网络 | 改为 P0.05 后，U1.K2 接到 D5，与 U3.13 分属两个网络 |
| 地址 | 0x6A | U3.1 的 SA0 接地，U3.12 的 CS 接 VDDIO | 装配表删去 U3 后，固件仍请求 0x6A |

GPIO 到球位按 Nordic aQFN73 引脚表核对，IMU 焊盘和七位地址取自 ST 手册。两颗 10 kΩ 是这个板版次的设计值。结论覆盖设计文件中的焊盘网络与装配条件，电源时序、总线波形、焊点通断及运行时通信须另行测量。[Nordic 引脚表](https://docs.nordicsemi.com/bundle/ps_nrf52840/page/pin.html) · [ST LSM6DS3TR-C 手册，表 2 与表 13](https://www.st.com/resource/en/datasheet/lsm6ds3tr-c.pdf)

## 准备输入

1. 在 PCB Doctor 仓库的 Python 环境运行 `python -m pip install '.[firmware]'`。固件检查使用 Zephyr 的 devicetree 解析器、标准库 KiCad 文本解析器和 pyelftools。
2. 解压 Seeed 的 Sense **v1.1** 工程。原厂 ZIP 的 SHA-256 为 `6315dde8901c11f69d1ab03ea4072fbed2a2ce1232b5634d57097701883853d5`。下文的 `board` 指包含 `.kicad_pcb` 的目录。[原厂 v1.1 ZIP](https://files.seeedstudio.com/wiki/XIAO-BLE/Seeed-Studio-XIAO-nRF52840V1.1-KiCad-Project-260105.zip)
3. 在配好 Zephyr SDK 0.17.2、west 和 Python 构建依赖的环境里，用同一个示例做两次构建。将 `overlay` 设置为本目录的 [external-header.overlay](external-header.overlay) 的绝对路径。

```sh
west init -m https://github.com/zephyrproject-rtos/zephyr --mr 413b789deb391d3a37d06b463288a5fe765ee57e workspace
cd workspace
west update cmsis cmsis_6 hal_nordic hal_st
west build -b xiao_ble/nrf52840/sense -d stock zephyr/samples/sensor/lsm6dsl
west build -b xiao_ble/nrf52840/sense -d header zephyr/samples/sensor/lsm6dsl -- "-DDTC_OVERLAY_FILE=$overlay"
```

此处使用 Zephyr v4.2.0。设备树来自构建目录的最终 `zephyr.dts`，其中已经合入 overlay。本次参考构建使用 GNU Arm GCC 12.2.0。不同工具链、链接选项和源码路径可能改变校验值及偏移量。[官方示例](https://github.com/zephyrproject-rtos/zephyr/tree/413b789deb391d3a37d06b463288a5fe765ee57e/samples/sensor/lsm6dsl) · [Zephyr 构建产物说明](https://docs.zephyrproject.org/latest/build/dts/howtos.html)

## 核验与反例

从上述 workspace 运行以下命令。`board` 是解压后的工程目录，`pcb-doctor` 由第一步的 Python 环境提供。KiCad 9.0.2 的 `kicad-cli` 可直接导出这里使用的 70 位号原始 BOM。[KiCad 导出参数](https://docs.kicad.org/9.0/en/cli/cli.html#schematic_bill_of_materials_export)

```sh
pcb="$board/Seeed Studio XIAO nRF52840 v1.1.kicad_pcb"
sheet="$board/02 XIAO Header & nRF52840.kicad_sch"
kicad-cli sch export bom --fields 'Reference,${QUANTITY},Value,Footprint' \
  --labels Reference,Qty,Value,Footprint --exclude-dnp --string-delimiter '"' \
  -o stock-order.csv "$board/Seeed Studio XIAO nRF52840 v1.1.kicad_sch"

pcb-doctor firmware-check stock/zephyr --pcb "$pcb" --schematic "$sheet" \
  --bom stock-order.csv --image stock/zephyr/zephyr.bin --html-out stock.html
pcb-doctor firmware-check header/zephyr --pcb "$pcb" --schematic "$sheet" \
  --bom stock-order.csv --image header/zephyr/zephyr.bin --html-out wrong-pins.html
pcb-doctor firmware-check stock/zephyr --pcb "$pcb" --schematic "$sheet" \
  --bom stock-order.csv --image header/zephyr/zephyr.bin --html-out wrong-image.html
```

| 操作 | 预期 | 工程师可以查看的证据 |
| --- | --- | --- |
| 原厂设计、基准构建和对应 BIN | `pass`，退出 0 | 最终设备树、驱动配置、ELF 中的默认引脚表、两条焊盘路径、地址、上拉及发单 BOM 中的四个位号 |
| 将已编译的排针版本和自己的 BIN 一起交付 | `fail`，退出 1 | 链接镜像内部自洽。检查 `FW-SDA`、`FW-SCL` 指出两组错接的具体焊盘 |
| 基准构建目录正确，实际给产线的 BIN 选错 | `fail`，退出 1 | `FW-IMAGE` 列出前 16 个不同字节的位置及前后值。这里两个 BIN 均为 58,816 字节，只在从零起算的 `0xDD88`、`0xDD8C` 有差异。基准 ELF 的引脚表正覆盖这两个位置 |
| 使用 [address.overlay](address.overlay) 按排针反例的相同命令另行构建，将传感器节点改为 0x6B | `fail`，退出 1 | SDA/SCL 仍与 PCB 同网，`FW-ADDRESS` 指出固件地址 0x6B 与 U3.1 接地所选的 0x6A 冲突 |
| 复制原厂工程，仅把 U3 设为 DNP，仍用上面的 KiCad 命令导出，再把这份新 BOM 配给原厂设计 | `fail`，退出 1 | 原厂 BOM 第 63 行是 U3。设为 DNP 后由 70 个位号变为 69 个。`FW-BOM-U3` 指出发单文件缺少固件所需的 IMU |
| 将基准构建的 DTS 和生成头文件，与 0x6B 构建的成套 ELF、BIN 配在一起 | `fail`，退出 1 | 两份构建的 GPIO 相同；`FW-LINKED-SENSOR` 从链接驱动读取到 0x6B，并列出工程声明的 0x6A |
| 缺失封装映射、必要构建文件或支持的板级身份 | `unknown`，退出 2（若另有已证实的失败则为 1） | 对应检查列出证据缺口 |

`--image` 要求同一构建目录内有 `zephyr.elf`、`zephyr.bin` 和 `include/generated/zephyr/devicetree_generated.h`。工具从 ELF 复原原始 BIN，利用生成头文件找到链接的默认引脚表，并用 DWARF 类型信息读取驱动实例的 I²C 控制器和地址，再逐字节核对待烧录 BIN。此模式需要保留调试信息与符号表的同次构建 ELF。此适配覆盖已验证的连续加载映像及 Nordic TWIM 引脚表。独立提供的未知镜像仅报告与参考构建的字节差异。

`--bom` 支持上述 KiCad 单位号列，也接受 PCB Doctor 现有的嘉立创英文 BOM。固件检查只对 U1、U3、R14、R15 核对位号、Value 和 Footprint。嘉立创订单若另外指定 U3 的制造商型号，也须与 LSM6DS3TR-C 一致。若省略 `--bom` 或 `--image`，报告分别在 `orderBom`、`releaseImage` 记录 `not-supplied`。已有嘉立创工程的原理图、CPL、Gerber 和整单 BOM 仍由 `pre-order` 检查。


## 一条命令重放五个判例

仓库不包含编译生成的二进制大文件，请先从 [GitHub Release v0.6.2](https://github.com/lsaac1208/pcb-doctor/releases/tag/v0.6.2)（仓库 `lsaac1208/pcb-doctor`）下载附件 `xiao-sense-firmware-review-bundle.tar.gz` 并解压到 `/tmp/xiao-bundle`（详细校验和与 5 组输出见 [公开复现汇总](../../docs/evidence/xiao-sense-replay-summary.md)），再在仓库根目录运行：

```sh
python3 examples/xiao-sense/replay.py /tmp/xiao-bundle/firmware-review
```

从新检出构造同样的资料包时，将原厂 PCB 和含 U3 的原理图子页放入 `board/`，将三次构建的 `build/zephyr/` 内容分别放入 `stock/`、`header/`、`address/`，将两次导出的 BOM 命名为 `stock-order.csv`、`dnp-order.csv`。原厂档案及编译产物由前述来源取得。

## 嘉立创原生工程验证进度

在本机嘉立创 EDA 专业版 `4.1.105.0339a6cd` 的独立无头会话中，已尝试将相同的官方 ZIP 以 `Offline Client Local Path` 导入空目录。客户端处于半离线模式，读取 ZIP 成功，导入方法返回 `undefined`，目标目录为空。此次验证的板级证据取自原厂 KiCad 文件。嘉立创原生网表、变体 BOM 和固件的三方复验仍需取得同版工程。[嘉立创导入接口](https://prodocs.lceda.cn/cn/api/reference/pro-api.sys_filemanager.importprojectbyprojectfile.html)
