# 嘉立创 EDA 专业版导出研究：CLI、.eprj3 网表、装配变体 BOM

核查日期为 2026-12-04，实测对象为 macOS 嘉立创 EDA 专业版 **4.1.105**。下方记录本机结果，后续各节是独立的公开资料调查。

## 本机实测

- 国内版可执行文件为 `/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro`。本机终端继承了 `ELECTRON_RUN_AS_NODE=1`。采集脚本只在 EDA 子进程中移除该变量，随后 CLI 能正常启动编辑器会话。
- 从本仓的原创 `.eprj3` 调用 `getNetlistFile(..., 'JLCEDA')`，得到 `.enet` 2.0.0 网表。`getAssemblyVariantsConfigs()` 返回基础配置 `basis` 和 `R2-DNP` 的实际变体 ID。网表中的 `J1.A5 → R1 → GND`、`J1.B5 → R2 → GND` 在两次采集中一致。
- 在界面上将故障变体的 `R2` 设为不装配并保存后，`.evar` 将 `{"Add into BOM":"no"}` 存进相应分组的 `GROUP_DATA`，记录 ID 对应该图页的 `R2` 图元 ID。工具通过图元 ID 取得位号，按保存的变体 ID 和分组关系取证。
- 将 `R2-DNP` 配置直接传给 4.1.105 的 `getBomFile` 会超时。图形界面的故障变体 CSV 导出也提示失败。采集脚本因此在临时工程副本应用明确的漏装属性，再由 EDA 导出默认 BOM，并核对基础版与故障版的差分。基础版包含 `J1`、`R1`、`R2`，故障版包含 `J1`、`R1`。
- 在单独的临时副本中，传入 `Add into BOM`、`includeValue: 'yes'` 的过滤条件后，客户端实际返回了已被排除的 `R2`。本次取证使用经过对照验证的默认 BOM 导出。
- 两份快照为 [基础版](../examples/usb-c-cc/basis.json) 和 [故障版](../examples/usb-c-cc/r2-dnp.json)。[样例工程](../examples/usb-c-cc/project/)保留了 EDA 写出的装配变体记录。

标记：

- **事实**：页面、仓库文件或 schema 里直接写明的内容。
- **推断**：由多份事实拼出、但原文没有这么说。
- **需实测**：4.1.105 上必须跑 CLI 或读回保存文件才能定论。
- **缺字段**：公开资料里这个字段或枚举不存在。

网站上的 API 文档没有绑定 4.1.105。命令行指南写明：帮助输出与文档不一致时，以所安装版本的 `--help` / `doc api` 为准。下面的签名是 2026-12-04 在线文档的签名，不是本机 `doc api` 的输出。

## 结论

1. 国内版命令行入口的名字是 `lceda-pro`，和图形界面是同一个可执行文件。公开文档只给出 Windows 路径，没有给出 macOS 的 `.app` 内路径。4.1.105 高于文档里的 CLI 门槛（4.1.60 或 4.1.70，两处说法不同），所以这个版本应当带 CLI。本机实际路径和帮助文本需实测。
2. `.eprj3` 原理图网表的公开导出入口是打开工程后调用 `eda.sch_ManufactureData.getNetlistFile(fileName?, netlistType?)`。原生类型是 `JLCEDA`（`.enet` JSON）。该函数没有装配变体参数。
3. 按变体导出 BOM 的公开签名已经齐：先 `getAssemblyVariantsConfigs()`，再把返回的 `{ text, value }` 传给 `getBomFile` 的最后一个参数。`text` / `value` 各自对应变体标题还是 uuid，文档没写。
4. 不能只用公开格式可靠地手写出“两种变体，且其中一种明确不装配”的小工程。官方最小骨架把 `.evar` 留空；唯一的非空官方 `.evar` 只有一个变体，载荷是替代器件 uuid，没有不装配键。
5. “BOM 缺行”和“明确不装配”在公开资料里是两条不同的输入。缺行有文档化的过滤条件（`Add into BOM` 等）。不装配只有界面语义（该变体不焊接），没有文件键，也没有说明导出后是删行、数量为 0，还是带标志的一行。4.1.105 还有一条后来才修的缺陷：变体 BOM 没用变体器件属性。

## 1. macOS 命令行入口

**事实。** 国内版可执行文件名是 `lceda-pro`，国际版是 `easyeda-pro`。同一个文件既启动图形界面，也提供 CLI 和本地桥接。浏览器版没有会话和桥接。来源：[命令行客户端](https://prodocs.easyeda.com/cn/api/guide/cli.html)、[easyeda-client-cli README](https://github.com/easyeda/easyeda-client-cli/blob/main/README.md)。

**事实。** 版本门槛前后不一致：

| 来源 | 写出的最低版本 |
| --- | --- |
| [prodocs 命令行客户端](https://prodocs.easyeda.com/cn/api/guide/cli.html)（页面标注 2026-11-18） | V4.1.60 |
| [cli-for-ai.md](https://prodocs.easyeda.com/storage/texts/api/guide/cli-for-ai.md) | v4.1.60 |
| [easyeda-client-cli README](https://github.com/easyeda/easyeda-client-cli/blob/main/README.md) | V4.1.70 |

4.1.105 高于这两处数字。**需实测**本机 `lceda-pro --help` 首行是不是 `JLCEDA Pro 4.1.105...`。文档里的帮助样例只写 `JLCEDA Pro 4.1.x.abcdef01`，不是 4.1.105 的实机输出。

**事实。** 文档给出的安装位置只有 Windows：`C:\Program Files\lceda-pro\lceda-pro.exe`。安装程序会把该目录加入 `PATH`。macOS 只写“按下载后的压缩包提示安装”。下载页的包名是 `lceda-pro-mac-x64-*.zip` 和 `lceda-pro-mac-arm64-*.zip`，系统要求 Mac 11 及以上。2026-12-04 下载页列出的是 4.1.117，不是 4.1.105。来源：[命令行客户端](https://prodocs.easyeda.com/cn/api/guide/cli.html)、[客户端常见问题](https://prodocs.easyeda.com/cn/faq/client)、[lceda.cn 下载页](https://lceda.cn/page/download)。

**缺字段。** 公开文档没有 macOS 上 `lceda-pro` 在 `.app/Contents/MacOS/` 里的相对路径，也没有写 `~/Documents/LCEDA-Pro` 这串 POSIX 路径。数据目录只写成 Windows 形式 `Documents\LCEDA-Pro`，其中 `config.json` 的 `APP_PROJECT_DIR` 是工程目录列表。来源同上 CLI 页与 [客户端常见问题](https://prodocs.easyeda.com/cn/faq/client)。

**事实。** 文档中的命令面（仍以本机 `--help` 为准）：

- `lceda-pro doctor`：探测端点。
- `lceda-pro open [--path <工程>] [--headless <bool>]`：打开工程并返回 `sessionId`。`.eprj3` 文件夹工程与编辑器双向同步；省略 `--path` 则打开空编辑器。
- `lceda-pro invoke --session <id> --ext-uuid eda --code "..."`：在该会话里执行 JavaScript。扩展 API 挂在 `eda` 上，例如 `eda.sch_ManufactureData`。
- `lceda-pro doc api --class-name SCH_ManufactureData --method-name getBomFile`：读本机签名。
- `lceda-pro session list` / `session close --session <id> --destroy` / `stop`。

读取顶层 `ok` 和 `error` 获取调用状态，并检查 `value` 与实际导出产物是否满足操作要求。来源：[命令行客户端](https://prodocs.easyeda.com/cn/api/guide/cli.html)。

**推断。** 在 macOS 上应先在 `PATH` 里找 `lceda-pro`，找不到再用安装包里的可执行文件全路径。这是 Windows 说明的直接类推，不是 macOS 专页。

## 2. .eprj3 与原理图网表

**事实。** `.eprj3` 是文件夹工程。创建时唯一先有的文件是 `<工程名>.eprj3`（索引，pretty-printed JSON，`"format": "folder"`）。原理图在 `sch/<原理图名>/`：`<图页>.esch2`、`<原理图名>.ecfg`、`<原理图名>.evar`。图页、PCB、面板的名字以文件名为准。器件、符号、封装嵌在引用它们的容器文件里，没有独立工程库；导入时未挂到已放置元件的游离库数据会被忽略。来源：[eprj3 说明](https://github.com/easyeda/easyeda-pro-eprj3-format/blob/main/example/eprj3-example/eprj3-intro.md)、[官方示例索引](https://github.com/easyeda/easyeda-pro-eprj3-format/blob/main/example/eprj3-example/eprj3-example.eprj3)。

**事实。** 容器记录是行格式：`{外层}||{内层}|`。`DOCHEAD` 没有 `id`。官方示例里的 `DOCHEAD` 外层是 `{"type":"DOCHEAD"}`，不带 `ticket`；格式说明同时承认带 `ticket` 的 V4 写法也合法。最后一条记录在官方 `.evar` 里没有结尾 `|`，也没有换行（见第 4 节）。来源：上述 intro，以及 [eprj3-skill 格式说明](https://github.com/easyeda/easyeda-eprj3-skill/blob/main/docs/format-reference.md)（该说明写于对照客户端 4.1.84 的测量，不是 4.1.105）。

**事实。** 原理图网表导出：

```ts
function getNetlistFile(
  fileName?: string,
  netlistType?: ESYS_NetlistType,
): Promise<File | undefined>;
```

`ESYS_NetlistType` 成员：

| 成员 | 值 | 文档中的名称 |
| --- | --- | --- |
| `ALLEGRO` | `Allegro` | Allegro |
| `ALTIUM_DESIGNER` | `Protel2` | Altium Designer |
| `DISA` | `DISA` | 数字化工业软件联盟 |
| `DISA_SIMULATION` | `DSNET` | 联盟仿真 |
| `EASYEDA_PRO` | `EasyEDA` | EasyEDA Pro Edition |
| `JLCEDA_PRO` | `JLCEDA` | 嘉立创 EDA 专业版 |
| `PADS` | `PADS` | PADS |
| `PROTEL2` | `Protel2` | Protel 2 |

`ALTIUM_DESIGNER` 和 `PROTEL2` 的值都是 `Protel2`。来源：[getNetlistFile](https://prodocs.easyeda.com/en/api/reference/pro-api.sch_manufacturedata.getnetlistfile.html)、[ESYS_NetlistType](https://prodocs.easyeda.com/en/api/reference/pro-api.esys_netlisttype.html)。

**事实。** CLI 教程用的是 `getNetlistFile('MyBoard_NET', 'Protel2')`，读回的是括号网表文本，文件名样例为 `MyBoard_NET.net`。教程写“导出结果与设计意图完全一致”。原生 `.enet` 是 JSON，版本字段样例为 `"2.0.0"`，`components.*.props` 含字符串属性 `Add into BOM`（`"yes"` / `"no"`）和 `Convert to PCB`。来源：[命令行客户端](https://prodocs.easyeda.com/cn/api/guide/cli.html)、[`.enet` 规范](https://github.com/easyeda/easyeda-netlist-format/blob/main/easyeda-pro-netlist-format.md)。

**事实。** 旧接口 `SCH_Netlist.getNetlist(type?)` 已标明弃用，替代品是 `getNetlistFile`。来源：[SCH_Netlist.getNetlist](https://prodocs.easyeda.com/cn/api/reference/pro-api.sch_netlist.getnetlist.html)。

**缺字段。** `getNetlistFile` 没有装配变体参数。`.enet` 规范列出的元件字段里没有变体名、装配状态或不装配标志。省略 `netlistType` 时的默认类型，文档没写。

**需实测。** 在 4.1.105 上对带变体的 `.eprj3` 分别导出 `JLCEDA` 和 `Protel2`，看“不装配”的位号是否仍在网表里。公开资料不能回答这件事。

`PCB_ManufactureData.getNetlistFile` 是另一条 PCB 网表入口，同样只有 `fileName` 和 `netlistType`。用户要的是原理图网表，应走 `sch_ManufactureData`。来源：[PCB getNetlistFile](https://prodocs.lceda.cn/cn/api/reference/pro-api.pcb_manufacturedata.getnetlistfile.html)。

## 3. getAssemblyVariantsConfigs 与 getBomFile

两个方法都属于 `eda.sch_ManufactureData`，文档状态都是 BETA。来源：[SCH_ManufactureData 类](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.html)。

**事实。**

```ts
function getAssemblyVariantsConfigs(): Promise<Array<{ text: string; value: string }>>;
```

无参数。返回“装配体变量配置列表”。没有字段说明，没有示例，没有空列表时的返回值说明。来源：[getAssemblyVariantsConfigs](https://prodocs.easyeda.com/cn/api/reference/pro-api.sch_manufacturedata.getassemblyvariantsconfigs.html)。

**事实。**

```ts
function getBomFile(
  fileName?: string,
  fileType?: 'xlsx' | 'csv',
  template?: string,
  filterOptions?: Array<{ property: string; includeValue: boolean | string }>,
  statistics?: Array<string>,
  property?: Array<string>,
  columns?: Array<IPCB_BomPropertiesTableColumns>,
  assemblyVariantsConfig?: { text: string; value: string },
): Promise<File | undefined>;
```

参数说明里写明的只有这些：

- `filterOptions`：只放要启用的规则。`property` 是规则名，`includeValue` 是匹配值。
- `statistics` / `property`：要启用的统计项名称、属性名称。名称表本身没有列出。
- `columns`：`title`、`sort`、`group`、`orderWeight` 不传则默认。`null` 表示无或空。
- `assemblyVariantsConfig`：可选，装配体变量配置。

`IPCB_BomPropertiesTableColumns` 的字段是 `property: string`，以及可选的 `title?: string`、`sort?: null | 'asc' | 'desc'`、`group?: null | 'Yes' | 'No'`、`orderWeight?: number`（权重大的列靠左）。来源：[getBomFile](https://prodocs.easyeda.com/cn/api/reference/pro-api.sch_manufacturedata.getbomfile.html)、[列接口](https://prodocs.easyeda.com/en/api/reference/pro-api.ipcb_bompropertiestablecolumns.html)。

**事实。** 文档中唯一的过滤示例是：

```js
await eda.sch_ManufactureData.getBomFile(
  '嘉立创示例_BOM',
  'xlsx',
  undefined,
  [{ property: 'Add into BOM', includeValue: 'yes' }]
);
```

旁边的注释是“只包含标记了加入 BOM 的元件”。`includeValue` 的类型含 `boolean`，但没有任何 `true` / `false` 示例。来源：[getBomFile（含示例）](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.getbomfile.html)。

**事实。** CLI 教程的无过滤调用 `getBomFile('BOM', 'csv')` 给出的 CSV 是制表符分隔。表头原文是：

`No.\tQuantity\tComment\tDesignator\t\tValue\tManufacturer Part\tManufacturer\tSupplier Part\tSupplier`

第 5 列表头在该字符串里是空的。对应数据单元格是 `C0603`、`R0603`。同一教程的 XLSX 只报告了字节大小，没有列定义。来源：[命令行客户端](https://prodocs.easyeda.com/cn/api/guide/cli.html)。

**推断。** 第 5 列空表头对上封装名，因为数据是 `C0603` / `R0603`。这不是文档里的列名。

**缺字段。** 没有示例把 `getAssemblyVariantsConfigs()` 的某一项传进 `getBomFile`。文档没有写 `text` 是显示名、`value` 是变体 uuid，也没有写反过来。官方 `.evar` 里变体标题是 `Variant1`，文档 uuid 是 `1842c2217a907ee6`，但没有任何 API 返回样例把这两个字符串放进 `text` / `value`。

**事实。** 类索引里的 `PCB_ManufactureData.getBomFile` 参数停在 `columns`，没有 `assemblyVariantsConfig`。原理图这条才有第 8 个参数。BOM 预览的界面说明却写原理图和 PCB 都在搜索框前显示装配变量。来源：[PCB_ManufactureData](https://prodocs.easyeda.com/en/api/reference/pro-api.pcb_manufacturedata.html)、[BOM 预览](https://prodocs.easyeda.com/cn/schematic/bom-preview-and-price/)。

**需实测。** 4.1.105 的 `doc api --class-name SCH_ManufactureData --method-name getBomFile` 是否仍有第 8 参；`PCB_ManufactureData.getBomFile` 多传一个对象是被忽略、报错，还是文档漏写。

**事实，且与 4.1.105 直接相关。** 更新记录 V4.1.123（2026-12-04）有一条原理图修复：“exporting a BOM with an assembly variant did not use the attributes of the variant components”。4.1.105 早于这条修复。来源：[Update Record](https://prodocs.easyeda.com/en/faq/update-record/)。英文 V4.1.x 说明写明该页基于英文版 4.1.105，装配变体 BOM 的这条修复不在 4.1.105 的功能列表里。来源：[V4.1.x Update Notes](https://prodocs.easyeda.com/en/release-note/v4.1.x/)。

**推断。** 在 4.1.105 上，即使 `assemblyVariantsConfig` 被接受，导出的 BOM 仍可能使用基础器件属性，而不是 `.evar` 里 `GROUP_DATA` 覆盖的 `Device`。这是更新说明对缺陷的描述，不是对“不装配会不会删行”的描述。

## 4. 真实 .evar：只有一份，且不是两种变体

找过的位置：

| 位置 | 结果 |
| --- | --- |
| [easyeda-pro-eprj3-format `example/eprj3-example`](https://github.com/easyeda/easyeda-pro-eprj3-format/tree/main/example/eprj3-example) | 有 `sch/Schematic1/Schematic1.evar`，1703 字节，14 行 |
| [easyeda-eprj3-skill `templates/schematic.evar`](https://github.com/easyeda/easyeda-eprj3-skill/blob/main/templates/schematic.evar) | 0 字节。说明写“原理图变量文件（保持为空）” |
| [easyeda-format-skill](https://github.com/easyeda/easyeda-format-skill) 的 `examples/` | 无 `.evar` 文件。变体只有 schema |
| [easyeda-file-format](https://github.com/easyeda/easyeda-file-format/blob/main/cn/project/variant.md) 的 `cn/project/variant.md`、`group.md` | 只有类型模板，没有整文件 |

**事实。** 所查官方示例是 14 行记录，最后一行省略末尾的 `|` 和换行。示例覆盖元件替换属性。 [Schematic1.evar](https://github.com/easyeda/easyeda-pro-eprj3-format/blob/main/example/eprj3-example/sch/Schematic1/Schematic1.evar)

这份文件能核实的结构：

- **事实。** 只有一个 `VARIANT` 文档，标题 `Variant1`，`schematicId` 等于索引里 `Schematic1` 的 uuid `e29c1d7709c34a2e`。
- **事实。** `zIndex` 不在变体 META 里，而在单独的 `META_Z_INDEX`。`notGrouped` 不在变体 META 里，而在 `VARIANT_GROUPED`。这和 [t-variant.json](https://github.com/easyeda/easyeda-format-skill/blob/main/schemas/t-variant.json) 把 `zIndex`、`notGrouped` 放进同一对象并标为 required 不一致。
- **事实。** `COMPONENT_GROUP_DATA` 的文档 uuid 是 `<图页 uuid>@<分组 uuid>`：`ea6d0c40a1576515` 是索引里的图页 P1，`e52c45c5c33d3525` 是 `belong` 指向该变体的那个分组。
- **事实。** 真实 `GROUP_DATA.id` 是图元 id（`6797984a16179876`、`fde235b382218cb5`），不是旧说明里的 `图元id@实例页id`。载荷只有 `{"Device":"<uuid>"}`。旧说明见 [元件分组](https://github.com/easyeda/easyeda-file-format/blob/main/cn/project/group.md)。
- **事实。** 这两个图元在 `P1.esch2` 里是 R1、R2，基础 `Device` 属性都是 `d40a1c0aef689150`。变体把它们改成 `fcc75364d5340643` 和 `f246369c995815cd`。这两个替代 uuid 在该示例的 P1、P2、P3、PCB1 里出现次数都是 0。
- **事实。** 名为 `Group1` 的分组没有 `GROUP_DATA`。它只用 `GROUP_INDEX.id = 变体 uuid` 挂到 `Variant1`。直接属于变体的分组标题为空，`belong` 为变体 uuid。
- **事实。** 样例 `editVersion` 是 `"2.3.0"`，`user` 是 `{}`。这不是产品版本 4.1.105。
- **缺字段。** 整份文件没有“装配 / 不装配 / 不焊接 / Fitted / DNP / Populate”一类的键。

**推断。** `GROUP_DATA.Device` 对上界面里的“设置替代器件”。空标题且 `belong` 为变体 uuid 的分组，对上格式说明里的“属于直接变体的元件分组，不参与元件分组树”。`GROUP_INDEX` 对上“把分组加入已选变体”。界面说明见 [装配变量](https://prodocs.lceda.cn/cn/schematic/tool-assembly-variants/)。这些对应关系原文没有写死。

散文规范与样例还有一处不能混用。[变体](https://github.com/easyeda/easyeda-file-format/blob/main/cn/project/variant.md) 把 `title`、`description`、`schematicId`、`zIndex`、`notGrouped` 写在同一条 META 里。真实文件把后两项拆成 `META_Z_INDEX` 和 `VARIANT_GROUPED`。[e-atom-type](https://github.com/easyeda/easyeda-format-skill/blob/main/schemas/e-atom-type.json) 给 `VARIANT_GROUPED` 的说明是“变体是否有未归组”，给 `GROUP_DATA` 的说明是“元件分组的属性数据”。[t-component-group-data.json](https://github.com/easyeda/easyeda-format-skill/blob/main/schemas/t-component-group-data.json) 是空对象：`"properties": {}`，描述只有“元件分组的数据”。

## 5. 能否手写一个带两种变体的最小工程

**事实。** 官方生成器的最小合法骨架包含 `.evar` 文件，但内容为空。`validate.js` 检查的是 `.evar` 是否存在，不检查变体记录。来源：[templates/README.md](https://github.com/easyeda/easyeda-eprj3-skill/blob/main/templates/README.md)、[format-reference.md](https://github.com/easyeda/easyeda-eprj3-skill/blob/main/docs/format-reference.md)。

**事实。** 扩展 API 里能查到的变体操作只有读取配置和按配置导出 BOM。`SCH_PrimitiveComponent.create` 能放器件，并带 `addIntoBom?: boolean`、`addIntoPcb?: boolean`，不能创建变体。在已检索的 `SCH_ManufactureData` 方法表里没有 create/update variant。来源：[SCH_PrimitiveComponent.create](https://prodocs.easyeda.com/en/api/reference/pro-api.sch_primitivecomponent.create.html)、[SCH_ManufactureData 类](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.html)。

**事实。** 界面可以建多级变体、多个分组，状态有三种：装配、不装配（该变体不焊接）、设置替代器件。并写明可为每个装配变体生成 BOM，且支持装配变量配置的导入/导出。导入/导出的文件后缀和字段，该页没写。来源：[装配变量](https://prodocs.lceda.cn/cn/schematic/tool-assembly-variants/)。

**推断。** 复制官方 `.evar` 再加第二个 `VARIANT` 文档，得不到“明确不装配”，因为样例里没有这个状态的键。替代器件 uuid 还必须是工程内能解析的 `DEVICE` 文档；官方样例自己的两个替代 uuid 就不在工程文件里。

**结论（事实加缺字段）。** 公开格式足够写出空 `.evar` 的最小 `.eprj3`，也足够抄一份“单变体、两条 Device 覆盖”的记录。它不够写出可被 4.1.105 稳定打开的双变体、且其中一个元件明确不装配的工程。缺的是不装配键、第二种变体的整文件样例，以及 `text`/`value` 与 uuid 的对应。这一步要由 4.1.105 在界面里做两个变体后，再读它保存的 `.evar`。

## 6. BOM 缺行，和明确不装配

这是两类输入，公开资料没有把它们定义成同一种结果。

### 会让 BOM 少一行的已写明条件

**事实。** 器件文档属性使用字符串键 `Add into BOM` 和 `Convert to PCB`。官方示例器件 META 里的值是 `"yes"`。过滤规则名与此相同：`property: 'Add into BOM'`，`includeValue: 'yes'`。来源：示例 `P1.esch2` 的 DEVICE META（仓库路径 `example/eprj3-example/sch/Schematic1/P1.esch2`），以及上面的 getBomFile 示例。

**事实。** 放置器件时 `addIntoBom: false` 的文档含义是不加入 BOM。标准版属性说明写：把“加入BOM”或“转为PCB”设为否后，该元件不进 BOM，或不进封装管理器。专业版放置接口用的是同一对布尔参数。来源：[create()](https://prodocs.easyeda.com/en/api/reference/pro-api.sch_primitivecomponent.create.html)。标准版页只作旁证：[元件属性](https://docs.lceda.cn/cn/Schematic/Component-Attributes/)。

**事实。** 导出 BOM 对话框另有“过滤规则”，配置保存在个人偏好并云端同步。规则名除 `Add into BOM` 以外都没有枚举。来源：[导出 BOM](https://prodocs.easyeda.com/cn/schematic/export-bill-of-materials-bom/)。

**推断。** 未放上图页的位号、`Add into BOM` 不为 `yes`、以及启用了别的过滤规则，都会表现为 BOM 里没有这一行。这三种缺行都不是装配变体里的“不装配”。无过滤的 CLI 样例只含 C1、R1、R3、R2，没有展示被去掉的行，因此不能用它反推缺行原因。

### 明确不装配

**事实。** 界面定义是“在该变体中不焊接该元件”。同页还说可以按变体出 BOM。它没有说不焊接的元件是从 BOM 消失、数量写成 0，还是留在表里并带状态列。

**缺字段。** `.evar` 样例、`GROUP_DATA` 散文、`t-component-group-data` schema、`.enet` 规范，都没有不装配键。因此现在不能从输入文件判断某一行缺失是“不装配”还是“没加入 BOM”。

**事实。** 4.1.123 修的是“变体 BOM 没有使用变体器件属性”。那条修复不等价于“不装配的行会被删除”。4.1.105 即使导出成功，替代料号仍可能显示成基础器件。

**需实测（建议由负责本机 CLI 的一侧做，本文没有做）。** 用 4.1.105 做一个只有 R1、R2 的工程，两个变体：

1. 变体 A：R2 设为不装配，R1 保持原器件。
2. 变体 B：R2 保持装配，或只改替代器件，不要同时改装配状态。
3. 另放一个 R3，`addIntoBom: false`，且不放进任何变体分组。

然后对每个变体调用 `getBomFile(..., 'csv', undefined, undefined, undefined, undefined, undefined, config)`，再调用一次带 `[{ property: 'Add into BOM', includeValue: 'yes' }]` 的导出。保存客户端写出的 `.evar`。要记录的是：R2 在不装配时是缺行、数量 0，还是多了一列；R3 是否在两种变体里都缺行；变体 B 的替代器件在 4.1.105 上是否仍显示基础属性。在这组对照出来之前，把“缺行”当成“不装配”会把过滤条件和变体状态混在一起。

## 7. 给实现侧的边界

可以按公开资料写进调用的部分：

- 用 `lceda-pro open --path <某工程>/<某工程>.eprj3` 取 `sessionId`，再 `invoke`。
- 网表用 `eda.sch_ManufactureData.getNetlistFile(name, 'JLCEDA')` 或 `'Protel2'`。不要传变体参数，函数没有这个形参。
- BOM 用 `getAssemblyVariantsConfigs()` 的返回项原样作为 `getBomFile` 的最后一个参数。不要自己拼 `text`/`value`。
- 区分缺行时，把 `Add into BOM` 过滤和无过滤各导出一次。不要把过滤后的缺行记成不装配。

不要按公开资料做的部分：

- 不要手写第二种变体的“不装配”记录。键不存在。
- 不要假定 4.1.105 的变体 BOM 已经带上替代器件属性。V4.1.123 才修。
- 不要把 `PCB_ManufactureData.getBomFile` 当成已有变体参数。类页面没有这个参数。

## 来源

- 命令行：[https://prodocs.easyeda.com/cn/api/guide/cli.html](https://prodocs.easyeda.com/cn/api/guide/cli.html)
- CLI 仓库：[https://github.com/easyeda/easyeda-client-cli](https://github.com/easyeda/easyeda-client-cli)
- 网表 API：[https://prodocs.easyeda.com/en/api/reference/pro-api.sch_manufacturedata.getnetlistfile.html](https://prodocs.easyeda.com/en/api/reference/pro-api.sch_manufacturedata.getnetlistfile.html)
- 网表枚举：[https://prodocs.easyeda.com/en/api/reference/pro-api.esys_netlisttype.html](https://prodocs.easyeda.com/en/api/reference/pro-api.esys_netlisttype.html)
- `.enet`：[https://github.com/easyeda/easyeda-netlist-format/blob/main/easyeda-pro-netlist-format.md](https://github.com/easyeda/easyeda-netlist-format/blob/main/easyeda-pro-netlist-format.md)
- 变体列表 API：[https://prodocs.easyeda.com/cn/api/reference/pro-api.sch_manufacturedata.getassemblyvariantsconfigs.html](https://prodocs.easyeda.com/cn/api/reference/pro-api.sch_manufacturedata.getassemblyvariantsconfigs.html)
- BOM API：[https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.getbomfile.html](https://prodocs.lceda.cn/cn/api/reference/pro-api.sch_manufacturedata.getbomfile.html)
- 装配变量界面：[https://prodocs.lceda.cn/cn/schematic/tool-assembly-variants/](https://prodocs.lceda.cn/cn/schematic/tool-assembly-variants/)
- 真实 `.evar`：[https://github.com/easyeda/easyeda-pro-eprj3-format/blob/main/example/eprj3-example/sch/Schematic1/Schematic1.evar](https://github.com/easyeda/easyeda-pro-eprj3-format/blob/main/example/eprj3-example/sch/Schematic1/Schematic1.evar)
- 空 `.evar` 骨架：[https://github.com/easyeda/easyeda-eprj3-skill/blob/main/templates/schematic.evar](https://github.com/easyeda/easyeda-eprj3-skill/blob/main/templates/schematic.evar)
- 变体 / 分组散文：[https://github.com/easyeda/easyeda-file-format/blob/main/cn/project/variant.md](https://github.com/easyeda/easyeda-file-format/blob/main/cn/project/variant.md)、[group.md](https://github.com/easyeda/easyeda-file-format/blob/main/cn/project/group.md)
- 4.1.123 修复与 4.1.105 日期：[https://prodocs.easyeda.com/en/faq/update-record/](https://prodocs.easyeda.com/en/faq/update-record/)、[https://pro.lceda.cn/page/update-record](https://pro.lceda.cn/page/update-record)
