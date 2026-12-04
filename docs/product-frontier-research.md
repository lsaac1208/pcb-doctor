# PCB Doctor 应该为哪项工程判断负责

2026-12-04，基于公开版 v0.5.0、仓内原始导出和本轮本地实现。

## 产品选择

硬件工程师已经选好要交付的版本，桌面上却有两份 BOM 和一份来源不明的贴片坐标。每份文件单独打开都合理。工程师需要知道哪几份能一起发、哪里有证据、换掉其中一份后还有哪个功能条件不满足。PCB Doctor 把这次决定变成可重放的验收。实际发送或批准订单仍由工程师完成。

嘉立创的文件准备指南要求按位号核对 BOM 和 CPL，两表不一致可能造成漏贴或错误贴装。Altium 已有成熟的装配变体、替代料和按变体生成生产输出。KiCad 同样支持变体和装配输出。嘉立创官方原理图审查 Skill 将需要额外设计意图的问题留给工程师。我们的切入点是对**准备交付的文件**重放**工程师声明的装配与功能要求**，并提供可以反驳判断的具体位号、行号、引脚和证据缺口。[嘉立创文件准备指南](https://jlcpcb.com/help/article/advice-for-bom-and-cpl-files-preparation) · [Altium 变体输出](https://www.altium.com/documentation/altium-designer/variants-in-design) · [KiCad 10 原理图手册](https://docs.kicad.org/10.0/en/eeschema/eeschema.html) · [嘉立创官方审查 Skill](https://github.com/easyeda/easyeda-schematic-review-skill)

## 用同一块板区分三种机制

| 研究问题 | 最小实验与观察 | 产品决定 |
| --- | --- | --- |
| 工程意图能否改变验收结论？ | R2-DNP 的发单 BOM 与删去 R2 的坐标相配，经检查仍缺 J1.B5 的下拉。工程师声明必须保留 R2 空焊时，恢复 R2 的修复计划与声明冲突。 | 已实现装配约束和指定检查项，分别呈现文件相容性、设计审查和场景要求。所选变体无法满足条件时保留原始失败证据。 |
| 哪一份文件需要换？ | 同版网表的 Basis 和 R2-DNP 两套真实快照，加上 R2-DNP 的 BOM、基础版 CPL。分别对两个候选重跑。目标是 Basis 时只需复核 BOM。选择 R2-DNP 时坐标也要重导，CC2 的电气问题仍在。 | 已实现逐候选对照。文件同样符合两个候选就返回歧义。结果限定于输入候选、受支持的列和检查范围；导出历史需要额外的记录。 |
| 只看装配位号会放过什么？ | 原始两份导出在 13 颗器件上自洽。在坐标副本上仅将 R2 向右移 20 mm，旧版拿着原 PCB、CPL 与 Gerber 仍给 100 分。新版对一份独立保存且同坐标系的基准 CPL，能给出第 8 行和位移向量。整体平移留待确认导出原点。 | 已实现中心坐标差分。每轴 0.001 mm 用于处理导出舍入。实际贴装工艺容差、坐标系审批和板上测量各有自己的依据。[嘉立创贴片坐标说明](https://jlcpcb.com/help/article/pick-place-file-for-pcb-assembly) |

恢复 R2 的内存实验只改变装配，既有审查从 75 恢复到 100。再把网表中的 R2 改为 10 kΩ，审查降到 65，同时命中 CC 与 BOM 一致性。因此，“补回一个位号”不能充当修复成功判据，必须核验受影响的功能及旁路影响。USB-IF 的受电端测试要求可用于说明两路 Rd 的设计目的。两路规则通过只证明该快照具备已检查的条件，板上电压仍需测量。[USB-IF Type-C Functional Test Specification](https://www.usb.org/sites/default/files/USB%20Type%20C%20Functional%20Test%20Specification%202024%2003%2003.pdf)

[实际命令与可运行样例](../README.md) · [场景与混包回归](../tests/test_order_trace.py) · [坐标对照回归](../tests/test_placement_compare.py)

交叉审查又复现了三份会被放行的订单：所有器件转 90°、所有器件翻到底层，以及变体 BOM 与发单坐标一起少了 C2，但已批准贴片表仍有 C2。现在只要给出已批准的同版参考表，这三份订单均会被拦截。另一个反例是所选设计满足两路 CC 下拉，但实际 BOM 少 R2。报告分别给出设计与实际文件的判定，遇到混包先暂停依赖目标变体的修复建议。

## 下一项高价值实验

**首选是固件与装配版本联检。** 找一块同时开放嘉立创工程和可构建固件的 MCU 板，固定工程和固件的修订。以 Zephyr 构建生成的最终 devicetree 为输入，从一个启用的 I²C 外设开始。用可核验的芯片与封装引脚表把固件所选总线接到原理图网络，核对外设地址、上拉和目标 BOM。让报告回答“为什么软件会调用一个这版没有焊的器件”。这项能力目前处于研究阶段。[Zephyr 最终 devicetree 的取得方法](https://docs.zephyrproject.org/latest/build/dts/howtos.html) · [Zephyr 引脚配置](https://docs.zephyrproject.org/latest/hardware/pinctrl/index.html)

样本筛选已检查两份固定版本。现有嘉立创四层胸牌样例提供板级工程，所查树中未见 DTS 或 overlay。Pulse 提供 Nucleo 板的 overlay，所查树中未见可与之绑定的嘉立创专业版工程。这两份材料尚不能组成同一块板的验证证据。[胸牌工程修订](https://github.com/easyeda/using-easyeda-cli-to-design-pcb-with-ai/tree/84560a0) · [Pulse 工程修订](https://github.com/Ayushkothari96/pulse/tree/c76b85aaf77c3f3387cd4d53eae62c9b0ebd6e9e)

Pulse 提供了选题值得追的一个真实线索。它的固件 overlay 把用户指示灯配在 PB4，并在该节点注释灯不工作；作者的硬件问题单也记录了应更换这个引脚。这里仅能确认作者的配置与问题记录，无法从两份文本确定失效机理。将来接入固件时，这种有作者反馈的案例比凭空构造一个引脚错误更有价值。[Pulse 固件配置](https://github.com/Ayushkothari96/pulse/blob/c76b85aaf77c3f3387cd4d53eae62c9b0ebd6e9e/boards/nucleo_l412rb_p.overlay#L22-L26) · [作者的硬件问题记录](https://github.com/Ayushkothari96/pulse/blob/c76b85aaf77c3f3387cd4d53eae62c9b0ebd6e9e/hardware/list_of_hardware_issues.txt)

进入实现的判据是同一个外部工程能复现三个结果：原配置得到可追溯的引脚路径，变体漏装或固件选错总线得到定位到文件的反例，缺少封装映射返回证据不足。如果只能靠网络名相似度猜引脚，暂停这个方向。

**其次是多方案修复重放。** 用同一错误订单比较换 BOM、重导 CPL、恢复装配三种操作，每一步只在副本操作，以同一场景复验。仓内已有一项可复现的反例：在 R2 故障上叠加独立的 U1 旋转 90°，再从 CPL 删掉 R2，归属就与 R2-DNP 相符，但下拉缺失和 U1 放置错误仍同时保留。只有当系统能实际执行两种不同操作并区分各自副作用时，才将其作为自动修复能力展示。当前实现对照既有候选，并保留设计审查结果；多步修复搜索仍待实现。

## 已完成的固件实验

在 Seeed XIAO nRF52840 Sense v1.1 上，基准与改用排针的 Zephyr 固件均成功编译。两份原始 BIN 只差两个字节，对应链接引脚表中的 SDA 和 SCL。工具用原厂 KiCad 焊盘网络区分两者，并可单独识别待烧录镜像拿错、发单 BOM 漏 U3。当前外部案例使用 KiCad v1.1，下一块同类板应优先验证嘉立创原生网表、封装和实际装配输出。[独立重放](../examples/xiao-sense/README.md) · [其余候选的一手文件](firmware-board-candidates.md)
