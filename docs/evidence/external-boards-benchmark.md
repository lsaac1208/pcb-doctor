# 公开 EasyEDA Pro 工程外部基准

浅克隆（`git clone --depth 1`）到临时目录 `/tmp/pcbdoc-ext-benchmark` 后，用仓库内的离线审计脚本实测。第三方 `.eprj3` / `.epcb2` 没有入库。时间是本机一次完整重跑的 `time.perf_counter()` 读数，单位秒。

```sh
python3 -B tools/audit_external_projects.py /tmp/pcbdoc-ext-benchmark --json audit.json --md audit.md
```

结果：28 行（多板工程按 PCB 标题拆开），成功 27，失败 1。9 个仓库全部克隆成功，其中 8 个仓库、27 块不同的板可以离线解析。

同一工程里有多块 PCB 时，`inspect_project_pcb` 会拒绝猜测。审计脚本改为按索引标题逐块调用，所以 `ch340-3v3-ttl`、`th-node-qwiic` 和 `RA6E2` 各有多行。

## 仓库与提交

| 仓库 | 克隆得到的提交 |
| --- | --- |
| https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai.git | `84560a02a06ae3804fc7fb548f816f890463e947` |
| https://github.com/gjjjjjjjjjy/easyboard.git | `a321b79576e3ec122fffb9c89bf2041280b5735b` |
| https://github.com/wolfg1969/my-esphome.git | `e0ffd83e7a6a16eb7ca95b78be636de731467c0a` |
| https://github.com/xunjra/USB-Hub-2.0.git | `44e628bb3dbfb87b1008a38992e26541d795be2b` |
| https://github.com/easyeda/easyeda-viewer.git | `6afb7258e8e46bd636240e8113a48a883f9488f8` |
| https://github.com/makoshan/OpenEMG.git | `ac3a4a088102b794021170175038ea88257a282c` |
| https://github.com/miclle/cybertrack.git | `14d9c64030d17bf0f9ac444ff97b3eb5c7103e9f` |
| https://github.com/UnCrash-ORG/esp32_s3_central_control.git | `e38364ca4f4a9cd70e5960dca6c763cbb52f418a` |
| https://github.com/BaLuoBiYa/EthBridge_Hardware.git | `54383f70f798db5c9a063fa0b302e47e18b02ad7` |

## 解析器修正

这三处都会让真实公开板在进入指标统计前整文件失败，合成回归在 `tests/test_chip_db_and_audit.py` 与 `tests/test_pcb_sync.py`：

- 图层记录可以只有复合 id `["LAYER", n]`，载荷里没有 `layerId`。H610、X86-PC 和 RA6E2 的 `PCB1` / `PCB1_1` 是这种写法。编号仍以载荷里的 `layerId` 为准，缺了才读 id。
- 三元 `PAD_NET`（`["PAD_NET", 器件, 焊盘号]`）只表示逻辑网络，没有封装焊盘元素。X86-PC 经日志重放后共有 **6,618** 条存活三元逻辑记录与 **6,527** 条存活四元物理焊盘记录（含未编号机械焊盘 `""`，原始日志共 22,591 条四元行）。当器件存在显式封装定义时，三元记录仅收入 `logicalPads`，不混入物理 `pads` 与 `padInstances`（实测 X86-PC 的 `padInstances` 与 `padCenters` 不一致及物理网络冲突均为 `0`）。
- 形如 `["PAD_NET", 器件, "e58", "e58"]` 的自指记录，元素并不在该器件封装里。经日志重放后共检出 **196** 条此类自指记录（`CyberTrack-A1` / `A2` / `A3` / `Mainboard` 各 48 条、`EthBridge` 4 条）。解析器将其从物理 `pads`、`padInstances`、`padNetCount` 与板级 `nets` 中一并剔除，不再拖垮整板。引脚号和元素 id 不一致、或四元记录缺少有效元素 id 时仍然拒绝。

## 成功的板

`duplicateDesignators` 在全部成功板上都是空的。`inner` 为空列表表示叠层已知且没有内层铜。`marks` 是工艺标记数量。

| 板 | 器件 | 已索引 | 焊盘网 | 网络 | 层 | 过孔 | 外形 | 标记 | 内层 | pcbUuid | inspect | parse |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | --- | --- | ---: | ---: |
| cybertrack `CyberTrack-A1` | 119 | 119 | 411 | 79 | 60 | 153 | yes | 0 | 15、16 | `224d43ae7df801ff` | 0.029061 | 0.028932 |
| cybertrack `CyberTrack-A2` | 150 | 150 | 576 | 116 | 60 | 404 | yes | 0 | 15、16 | `224d43ae7df801ff` | 0.049375 | 0.048128 |
| cybertrack `CyberTrack-A3` | 169 | 169 | 682 | 129 | 60 | 483 | yes | 0 | 15、16 | `224d43ae7df801ff` | 0.057955 | 0.057994 |
| cybertrack `CyberTrack-A4` | 218 | 218 | 839 | 158 | 60 | 920 | yes | 0 | 15、16 | `224d43ae7df801ff` | 0.101345 | 0.100023 |
| cybertrack `CyberTrack-Mainboard` | 114 | 114 | 385 | 74 | 60 | 124 | yes | 0 | 15、16 | `224d43ae7df801ff` | 0.026180 | 0.025970 |
| easyboard `aht20-node` | 25 | 25 | 120 | 15 | 60 | 91 | yes | 0 | [] | `82c5a3d0d745ea36` | 0.015024 | 0.014969 |
| easyboard `ch340-3v3-mini` | 10 | 10 | 54 | 11 | 60 | 32 | yes | 0 | [] | `b04b47e60b5e76d4` | 0.010277 | 0.010156 |
| easyboard `ch340-3v3-ttl` Board1_2_PCB | 12 | 12 | 62 | 12 | 60 | 32 | yes | 0 | [] | `7d43a229656afbe0` | 0.007747 | 0.007503 |
| easyboard `ch340-3v3-ttl` Board1_3_PCB | 12 | 12 | 62 | 12 | 60 | 36 | yes | 0 | [] | `06af86c6489dbc87` | 0.007667 | 0.007515 |
| easyboard `ch340-3v3-ttl` Board1_4_PCB | 12 | 12 | 62 | 12 | 60 | 36 | yes | 0 | [] | `30f0109eb445eb48` | 0.008594 | 0.008415 |
| easyboard `ch340-3v3-ttl` PCB1 | 12 | 12 | 62 | 12 | 60 | 32 | yes | 0 | [] | `9b45fe7ef5dfa393` | 0.007720 | 0.007535 |
| easyboard `rs485-3v3` | 14 | 14 | 53 | 11 | 60 | 58 | yes | 0 | [] | `17a30f08fbe9bbd7` | 0.010128 | 0.009909 |
| easyboard `th-node-qwiic` Board1_2_PCB | 31 | 31 | 142 | 17 | 60 | 74 | yes | 0 | [] | `57245d3ef2340ccd` | 0.013394 | 0.013247 |
| easyboard `th-node-qwiic` Board1_3_PCB | 30 | 30 | 140 | 16 | 60 | 101 | yes | 0 | [] | `fb174a37f23e03a6` | 0.013568 | 0.013352 |
| easyboard `th-node-qwiic` Board1_4_PCB | 30 | 30 | 140 | 16 | 60 | 101 | yes | 0 | [] | `2877445a801f80eb` | 0.015335 | 0.015281 |
| easyboard `th-node-qwiic` PCB1 | 31 | 31 | 142 | 17 | 60 | 60 | yes | 0 | [] | `f74aa9c415f27d56` | 0.013070 | 0.012876 |
| easyeda-cli `prompt-badge-4layer` | 295 | 295 | 719 | 74 | 62 | 380 | yes | 1 | 15、16 | `66ca923537ac7ac5` | 0.083271 | 0.082929 |
| easyeda-viewer H610 `电脑主板-H610-PCB-完整版` | 1060 | 1060 | 6529 | 1046 | 119 | 6646 | yes | 0 | 15、16、17、18 | `21339f5bdd88441886f7ddfd0ae97f1c` | 0.578734 | 0.577624 |
| easyeda-viewer `RA6E2` PCB1 | 35 | 35 | 175 | 46 | 119 | 113 | yes | 0 | [] | `dd88ba56c6a8406e84b9fe4562b25cde` | 0.028503 | 0.028128 |
| easyeda-viewer `RA6E2` PCB1_1 | 35 | 35 | 175 | 46 | 119 | 113 | yes | 0 | [] | `69a86c8ee108645c` | 0.027079 | 0.026982 |
| easyeda-viewer `RA6E2` PCB2 | 35 | 35 | 175 | 46 | 60 | 0 | yes | 0 | [] | `ea7c232c881335e0` | 0.014606 | 0.013606 |
| easyeda-viewer `RA6E2` PCB3 | 35 | 35 | 175 | 46 | 60 | 0 | yes | 0 | [] | `0826ab7fe62d4b7d` | 0.013921 | 0.013699 |
| easyeda-viewer `X86-PC-eprj3` | 1066 | 1066 | 8313 | 1392 | 117 | 4542 | yes | 0 | 15、16 | `c79c9d432c293f85` | 0.641778 | 0.647121 |
| esp32_s3_central_control `lceda/Robot` | 80 | 80 | 292 | 63 | 60 | 41 | yes | 0 | [] | `44ce854356e4982a` | 0.081289 | 0.081091 |
| EthBridge | 215 | 215 | 800 | 147 | 62 | 339 | yes | 0 | 15、16 | `804409a39f8c3aee` | 0.076611 | 0.076086 |
| OpenEMG `OpenEMG-MAIN-V1.0B` | 139 | 139 | 478 | 110 | 62 | 267 | yes | 0 | 15、16 | `c8ef48747a911357` | 0.049380 | 0.049145 |
| USB Hub | 20 | 20 | 87 | 20 | 60 | 7 | yes | 0 | [] | `baf03f1670c76b12` | 0.013815 | 0.013613 |

器件数和已索引位号数在这 27 块板上相同：每个有位号的放置都进了索引，没有因为空位号被丢掉。

观察到的角例：

- CyberTrack 五块板的 `pcbUuid` 都是 `224d43ae7df801ff`。每块板的文件 uuid 和它自己的工程索引一致，所以单工程检查通过；这是五份日志共用同一个文档 uuid，不是解析失败。
- `prompt-badge-4layer` 有 1 个工艺标记：`U6`，封装名 `JLC-QRCODE-5x5`，`padCount` 为 0，没有焊盘，`uniqueId` 为空。`is_process_mark("U6", …)` 为真。
- H610 与 X86-PC 的内层分别是 4 层和 2 层铜。RA6E2 的 PCB2 / PCB3 过孔数为 0，PCB1 与 PCB1_1 各有 113 个过孔。层数 119 来自编辑器图层目录，不等于铜层数。

## 失败的工程

`wolfg1969/my-esphome` 的 `hardware/室内天气站/室内天气站.eprj3` 在索引里声明了标题 `PCB1`，但该提交的目录里没有 `pcb/PCB1.epcb2`。`git ls-files` 只有这两项：

- `hardware/室内天气站/室内天气站.eprj3`
- `hardware/室内天气站/室内天气站_2026-12-02-09-44.epro2`

索引自身还写着 `"pcb_count": 0`。审计没有崩溃，错误原文是：

```text
PCB 文件不存在：/private/tmp/pcbdoc-ext-benchmark/my-esphome/hardware/室内天气站/pcb/PCB1.epcb2。
```

`inspectSeconds` 为 `7.5e-05`。`.epro2` 不是本工具读取的 `.epcb2` 日志，没有把它算进成功板。

## 仓库自带示例

```sh
python3 -B tools/audit_external_projects.py examples --md
```

3 个工程全部成功。`PCB Doctor USB-C Power Demo` 为 13 个器件 / 46 条焊盘网 / 3 个过孔，外形在，`pcbUuid` `590573b029f813c0`。`PCB Sync Fixture` 为 3 个器件 / 20 条焊盘网 / 6 个网络，内层 `[15, 16]`，`pcbUuid` `66ca923537ac7ac5`。`PCB Doctor USB-C CC Assembly Fixture` 能打开，但是空的：器件、焊盘网、网络、层、过孔都是 0，没有外形，`pcbUuid` `94a0247a8f3da299`。
