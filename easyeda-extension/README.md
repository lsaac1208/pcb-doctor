# PCB Doctor 嘉立创 EDA 专业版扩展

原理图和 PCB 顶部菜单均有 **PCB Doctor**。默认离线运行。连接本机 Python 服务后，扩展把当前快照及选中的发单文件交给 CLI 使用的同一套规则，返回检查项、根因、阻断位号和离线 HTML 报告。

## 安装与连接

1. 在仓库根目录用 Python 3.9+ 打包，无需安装第三方库。

   ```sh
   python3 -B easyeda-extension/build_eext.py --out /tmp/pcb-doctor-ext.eext
   ```

2. 在嘉立创 EDA 专业版桌面客户端（`>=2.2.0`）打开 **设置 → 扩展 → 扩展管理器 → 导入本地扩展**，选择生成的文件。连接本机时需允许扩展外部交互。
3. 在终端运行 `pcb-doctor serve`，或在仓库根目录运行 `python3 -m pcb_doctor serve`。保留终端窗口。启动行包含 `url` 和随机生成的 `token`，请勿转发或截图分享。
4. 在 **PCB Doctor → 关于 PCB Doctor** 的密码框中粘贴令牌，连接默认地址 `http://127.0.0.1:18765`。该设置仅本次扩展会话有效。输入 `off` 断开，终端按 Ctrl+C 停止服务。重启服务后请更新令牌。
5. 运行体检，确认弹窗显示“本机 Python”。若宿主没有输入框，可用下文的扩展配置。没有配置时不会自动发送设计数据。

仅在可信单用户桌面上可用 `pcb-doctor serve --allow-no-token`，在密码框输入 `-`。此模式允许其他本机程序及获准来源无需令牌调用接口。也可用 `--token` 指定非空令牌，注意命令行参数可能被其他本机用户看到。

## 如何看结果

- **一键首板快速体检**读取当前原理图网表和默认装配 BOM。连接时运行 USB-C CC、去耦、BOM 一致性、变体差集、总线模式、I²C 上拉、晶振负载、MCU 复位和 LED 限流共九类规则。实际检查项取决于电路拓扑。
- **核对发单混包**依次选择发单 BOM 和 CPL。连接时运行 `pre-order`，弹窗列出 `orderVerified` 和缺失阶段。仅核对 BOM、CPL 即使通过也不能确认整单。当前桥接不上传 Gerber，请通过 CLI 绑定 PCB 与 Gerber 后再决定投板。
- **导出取证快照 JSON**生成 `pcb-doctor/easyeda-assembly/v1`。PCB 视图可另存 CPL。编辑器默认 BOM 同时填入 `basisBom`、`effectiveBom`，`omittedRefs` 为空。候选变体列表无法证明当前 BOM 属于哪一变体。核验真实差集请先用 CLI 的 `collect` 取证。
- **关于 PCB Doctor**显示版本、MIT 协议、项目地址和本次会话的连接入口。

阻断位号会尝试在当前画布选中。PCB 视图优先按位号查询 PCB 器件 ID。无法高亮时请按弹窗位号定位。宿主支持内嵌窗口和私有消息总线时，报告在沙箱内显示。否则可按提示另存 `pcb-doctor-report.html`。无保存接口时仍显示摘要。

连接失败、令牌错误或请求超过 5 秒时，弹窗会标明“扩展离线子集”，并设置 `bridgeFailed: true`（此时若离线子集原本判为 `pass`，将自动降级为 `unknown`，绝不误报绿灯）。离线体检只查 USB-C CC、去耦、BOM 一致性，离线发单检查只核对装配内容和 CPL 基本格式。两者均标记 `partialRules: true` 和 `orderVerified: false`。以下命令可在仓库根目录复验示例整单。

```sh
python3 -m pcb_doctor pre-order examples/demo-board/basis.json \
  --project "examples/demo-board/project/PCB Doctor USB-C Power Demo.eprj3" \
  --bom examples/demo-board/bom-basis.csv --cpl examples/demo-board/cpl-basis-utf16.csv \
  --gerber examples/demo-board/gerber.zip --require-full
```

## 本机接口和扩展配置

- 仅绑定 `127.0.0.1` 或 `::1`。可用 `--host`、`--port` 修改。扩展只接受本机 HTTP 地址。程序调用可传 `quickAudit({evidence, bridgeUrl, bridgeToken})` 或 `orderCheck({evidence, orderBom, cplText, bridgeUrl, bridgeToken})`。也可设置 `globalThis.__pcbDoctorBridgeUrl` 和 `globalThis.__pcbDoctorBridgeToken`，或通过宿主扩展配置键 `pcbDoctorBridgeUrl` 和 `pcbDoctorBridgeToken` 提供。扩展不会主动把令牌写入配置。
- `GET /v1/health` 公开返回版本及规则目录。POST 要求 `Content-Type: application/json` 和 `Authorization: Bearer <token>` 或 `X-PCB-Doctor-Token`。请求体上限 16 MiB，含 base64 开销，拒绝重复 JSON 键及非有限浮点。所有请求均校验回环 `Host` 头，仅允许无 `Origin`、同端口本机 HTTP（`127.0.0.1` / `localhost` / `[::1]`）、`app://`、`lceda://` 与显式 `--cors-origin` 来源，禁止 `null`；跨端口来源默认拒绝（需通过 `--cors-origin` 显式放行）。
- `POST /v1/audit` 接收 `evidence` 快照对象，可选 `connector`、`ground`、`includeHtml`。结果为 `pcb-doctor/report/v2`。HTTP 200 表示成功执行，须查看 `status` 和 `exitCode` 判断结论。启用 `includeHtml` 后响应内含 `htmlReport`。
- `POST /v1/pre-order` 另支持 `orderBom`、`cplText`、`referenceCpl`（文本或 `{"base64":"..."}` 原始字节）、`compareVariants`（快照对象列表）、`intent`（对象）和 `requireFull`（布尔值）。上传内容使用固定文件名临时暂存，请求结束即清理。服务不接受输出路径或修复命令。
- 默认禁止读取本机工程。只有启动时指定 `--project-root <可信工程目录>`（且不得同时启用 `--allow-no-token`）才可在发单核对中提供该目录下的 `projectPath`（.eprj3）。PCB 与原理图目录不得含符号链接。

打包脚本检查清单、菜单导出与 64×64 PNG，并生成包内 `report.html` 查看器。Node 模拟宿主和本机 HTTP 测试覆盖连接、断线、报告与画布选择。桌面客户端的导入和权限仍需在实际安装环境确认。
