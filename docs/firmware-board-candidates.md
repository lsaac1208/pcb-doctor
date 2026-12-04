# 同一块板的固件与 CAD 候选

2026-12-04。以下两项是对 Adafruit 与 UnCrash 候选的一手文件审阅，两块候选板均未在本次实验中本地构建。已完成本地双固件构建与 KiCad 对照的是另一块板 Seeed XIAO nRF52840 Sense v1.1。[可运行案例](../examples/xiao-sense/README.md)

可直接拿来做引脚对照的一对是 Adafruit Feather nRF52840 Sense 的 Eagle 原理图和 Zephyr 板级描述。片上器件选 SHT30，不选 IMU。嘉立创专业版工程里，能对上 GPIO 名的是一块外接 GY-521 座子，MPU6050 本身不在 BOM 里，而且仓库没有许可证。

## 1. Adafruit Feather nRF52840 Sense：Eagle Rev C 与 Zephyr

两份独立文本对的是同一条 I²C 总线和同一颗湿度传感器。

| 来源 | 固定修订 | 读到的内容 |
| --- | --- | --- |
| CAD | [`Adafruit-Feather-nRF52840-Sense-PCB` `afeb0acb`](https://github.com/adafruit/Adafruit-Feather-nRF52840-Sense-PCB/blob/afeb0acb67e98c807cfdfbf7b5fe5e6e49490796/Adafruit%20Feather%20nRF52840%20Sense%20Rev%20C.sch)，2024-01-24，提交说明 `adding rev C` | 文件名标出 **Rev C**。同一次提交里还留着未标 Rev 的旧原理图 |
| 固件 | [Zephyr `ca9672ca`](https://github.com/zephyrproject-rtos/zephyr/blob/ca9672ca1031709bc2c4bcee066e49f17d56c5a3/boards/adafruit/feather_nrf52840/adafruit_feather_nrf52840_nrf52840_sense.dts)，2026-12-03 | 板标识 `adafruit_feather_nrf52840/nrf52840/sense` |

原理图是 Eagle 9.6.2 XML，本轮用解析器读了 `parts`、`nets` 和器件 `connect`，没有把网络名当相似字符串去猜。

Rev C 与同提交中的旧原理图，湿度计这一路相同：

- 模块 `MDBT1`，库器件 `MDBT50`，说明文字写 Raytac MDBT50、核心为 nRF52840。`value` 为空，没有更细的订货后缀。
- 具名引脚 `P0.12` 在网络 `SDA`，库连接表焊盘 **29**。`P0.11` 在网络 `SCL`，焊盘 **27**。
- `U4` 器件集 `SHT3X`，`value` 为 **SHT30**。`SDA` 接网络 `SDA`（封装焊盘 1），`SCL` 接网络 `SCL`（封装焊盘 4），`ADDR` 接 `GND`（封装焊盘 2）。
- `R7` 是 `RESISTOR_4PACK`。Rev C 的值是 `4.7K Pack`，旧图的值是 `4.7K`。其中两路的 1 脚分别在 `SDA` 和 `SCL`，2 脚在 `3.3V`。另外两路接到 LED 网络，不是这条 I²C。

Zephyr 在同一总线上只启用了这颗湿度计：

- [`adafruit_feather_nrf52840-pinctrl.dtsi` 第 22–26 行](https://github.com/zephyrproject-rtos/zephyr/blob/ca9672ca1031709bc2c4bcee066e49f17d56c5a3/boards/adafruit/feather_nrf52840/adafruit_feather_nrf52840-pinctrl.dtsi#L22-L26)：`TWIM_SDA` 为端口 0 引脚 12，`TWIM_SCL` 为端口 0 引脚 11。
- [`adafruit_feather_nrf52840_common.dtsi` 第 91–96 行](https://github.com/zephyrproject-rtos/zephyr/blob/ca9672ca1031709bc2c4bcee066e49f17d56c5a3/boards/adafruit/feather_nrf52840/adafruit_feather_nrf52840_common.dtsi#L91-L96)：`&i2c0` 使用上述 pinctrl，`status = "okay"`。
- [`adafruit_feather_nrf52840_nrf52840_sense.dts` 第 30–35 行](https://github.com/zephyrproject-rtos/zephyr/blob/ca9672ca1031709bc2c4bcee066e49f17d56c5a3/boards/adafruit/feather_nrf52840/adafruit_feather_nrf52840_nrf52840_sense.dts#L30-L35)：`sht3xd@44`，`compatible = "sensirion,sht3xd"`，`reg = <0x44>`。UF2 分区那份板文件在[第 24–28 行](https://github.com/zephyrproject-rtos/zephyr/blob/ca9672ca1031709bc2c4bcee066e49f17d56c5a3/boards/adafruit/feather_nrf52840/adafruit_feather_nrf52840_nrf52840_sense_uf2.dts#L24-L28) 是同一个节点。

这给出固件侧的 SDA、SCL 和 7 位地址 `0x44`，以及 CAD 侧的模块具名引脚、库焊盘号、网络名和型号 SHT30。本轮没有打开 Sensirion 数据手册，所以没有在这里复述“ADDR 接 GND 为什么等于 `0x44`”。数字地址只来自上面的 devicetree。

不要把 IMU 算进这对修订。Rev C 的 `IC1` 器件集是 `LSM6DS3`，`value` 为空。仓库 README 写 2024-01-10 起用 LSM6DS3TR-C 替换停产的 LSM6DS33。同提交里的旧原理图器件集仍是 `LSM6DS33`。Zephyr 这份文档仍把 Sense 的加速度计写成 LSM6DS33，见 [`doc/index.rst` 第 51–55 行](https://github.com/zephyrproject-rtos/zephyr/blob/ca9672ca1031709bc2c4bcee066e49f17d56c5a3/boards/adafruit/feather_nrf52840/doc/index.rst#L51-L55)。所查的 Sense devicetree 没有 LSM6、LIS3MDL、APDS-9960 或 BMP280 节点。原理图里这几颗都挂在同一条 `SDA`/`SCL` 上，但当前这块 Zephyr 板没有为它们提供地址。

许可：原理图仓库 [`license.txt`](https://github.com/adafruit/Adafruit-Feather-nRF52840-Sense-PCB/blob/afeb0acb67e98c807cfdfbf7b5fe5e6e49490796/license.txt) 是 CC BY-SA 3.0，再分发设计文件需要署名并保持相同条款。Zephyr 这两份板文件头是 Apache-2.0。商店型号页是 [adafruit.com/product/4516](https://www.adafruit.com/product/4516)。本轮没有编译 `adafruit_feather_nrf52840/nrf52840/sense`。

## 2. EasyEDA 专业版：只对上座子，没有片上 MPU6050

[UnCrash-ORG/esp32_s3_central_control `186f13c9`](https://github.com/UnCrash-ORG/esp32_s3_central_control/tree/186f13c9d5f207b82246080196cf76a7d36170f8)（2026-11-30）在同一提交里同时有 `lceda/Robot.eprj3` 和 ESP-IDF 工程。本轮克隆了该提交并解析了 `Main.esch2`。仓库没有 `LICENSE`，GitHub 许可证字段为空。不能把它的工程抄进本仓库。

固件：

- [`main/include/pin_config.h` 第 13–15 行](https://github.com/UnCrash-ORG/esp32_s3_central_control/blob/186f13c9d5f207b82246080196cf76a7d36170f8/main/include/pin_config.h#L13-L15)：SCL = GPIO41，SDA = GPIO40，INT = GPIO39。
- [`main/src/main.cpp` 第 22–24 行](https://github.com/UnCrash-ORG/esp32_s3_central_control/blob/186f13c9d5f207b82246080196cf76a7d36170f8/main/src/main.cpp#L22-L24) 把上述引脚交给 GY-521 驱动。
- [`gy521.cpp` 第 35–36 行](https://github.com/UnCrash-ORG/esp32_s3_central_control/blob/186f13c9d5f207b82246080196cf76a7d36170f8/main/components/gy521/gy521.cpp#L35-L36) 使用 `MPU6050_DEFAULT_ADDR`。锁定的组件是 `tny-robotics/mpu6050-esp-idf` 1.1.0，对应提交 [`eb8ebd81` 的 `include/mpu6050.h` 第 35 行](https://github.com/tny-robotics/mpu6050-esp-idf/blob/eb8ebd8137e68aa7342597341ec812f8cb178942/include/mpu6050.h#L35)，定义为 `0x68`。该组件是 MIT。地址没有写在原理图里。

CAD：位号 `U2` 的制造商型号属性是 `ESP32-S3-WROOM-1U-N4`，供应商编号 `C2980296`，封装名 `WIRELM-SMD_ESP32-S3-WROOM-1U`。放进去的符号却是 `ESP32-S3-WROOM-1-N4.1`。引脚号来自这个 N4 符号，不是单独打开的 1U 数据手册。符号原点在 `(820, 400)`、旋转 0 时，网络短线的端点落在这些引脚锚点上：

| 网络 | 符号引脚名 | 符号引脚号 | 固件 GPIO |
| --- | --- | --- | --- |
| `GY521_SDA` | `IO40` | 33 | GPIO40 |
| `GY521_SCL` | `IO41` | 34 | GPIO41 |
| `GY521_INT` | `IO39` | 32 | GPIO39 |

外设不是焊在板上的 MPU6050。位号 `IMU1` 是 `Header-Female-2.54_1x8`，供应商编号 `C27438`，旁边只有文字“GY-521 IMU”。按符号局部坐标经 90° 逆时针变换后，座子锚点与网络端点重合：5 脚 `GY521_SDA`，6 脚 `GY521_SCL`，1 脚 `GY521_INT`，8 脚 `3V3_D`，2 脚和 7 脚 `DGND`。3 脚和 4 脚在这份线表里没有命名网络。`GY521_SDA` / `GY521_SCL` 上没有上拉电阻。`R5`/`R6` 在 USB 线附近，不是这条总线。固件打开了 ESP32 内部上拉（`gy521.cpp` 第 30 行）。

同一次 `main` 推送的 PlatformIO CI 成功，包含该工作流里的 `pio run`：[run 46395784540](https://github.com/UnCrash-ORG/esp32_s3_central_control/actions/runs/46395784540)。本轮没有本地编译。README 写 8 MB 闪存，`platformio.ini` 是 4 MB，与型号里的 N4 一致。工程目录没有丝印版本号，修订只能用这个 git 提交表示。

这块板适合当作反例：固件按 `0x68` 访问 MPU6050，这份 BOM 里没有这颗料，只有座子。

## 3. 查过、但不作为配对

- `easyeda/using-easyeda-cli-to-design-pcb-with-ai` 的默认分支树只有 `board/rev3-4layer` 的 `.eprj3` 和文档，没有固件源文件。这与已有记录一致，本轮没有重读它的传感器网络。
- `UniLarpers/Villard_CanSat` 的默认分支同时有 `PCB/PCB_V1.eprj3` 和 Arduino 草图。其 `LICENCE` 保留所有权利，并禁止团队以外的人引用该代码。读到许可证后停止，不摘录引脚，不把它列为候选。
- Adafruit QT Py ESP32-S3 的公开说明是 STEMMA QT 插座，不是本轮要的片上传感器。没有打开那份 Eagle 文件。

## 使用时的边界

Sense 这一对可以回答“SHT30 的 `0x44` 接在模块的哪两只具名引脚上”。它不能回答 Rev C 的 LSM6DS3TR-C 是否和这份 Zephyr 一致，因为固件树里没有这个节点，文档仍写 LSM6DS33。UnCrash 可以回答“软件点名的器件是不是这版 BOM 里的料”。它没有许可证，外设型号只出现在固件和原理图文字里，不在器件属性里。两对都还没有在本机编译。
