#!/usr/bin/env python3
import argparse
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pcb_doctor import EvidenceError, SCHEMA, bom_items


CAPTURE = Path(__file__).with_name("easyeda_capture.js").resolve()
MAC_CLI = Path("/Applications/嘉立创EDA(专业版).app/Contents/MacOS/LCEDA-Pro")
EDA_STARTUP_HINT = (
    "请运行 LCEDA-Pro doctor 检查连接。如有残留的 --owner 进程，"
    "运行 LCEDA-Pro stop 清理，然后手动打开一次嘉立创 EDA 专业版客户端再重试。"
)


def eda_call(executable, *args, timeout=75):
    env = os.environ.copy()
    env.pop("ELECTRON_RUN_AS_NODE", None)
    command = [str(executable), *args]
    try:
        if sys.platform == "darwin" and args[:1] == ("open",):
            # A cold-started Electron owner inherits pipes. Waiting for EOF
            # would time out long after the command has returned its session.
            with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
                result = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=out, stderr=err,
                                        start_new_session=True, env=env, timeout=timeout)
                if result.stdout is None:
                    out.seek(0)
                    err.seek(0)
                    result.stdout = out.read().decode("utf-8", "replace")
                    result.stderr = err.read().decode("utf-8", "replace")
        else:
            result = subprocess.run(command, capture_output=True, encoding="utf-8", env=env, timeout=timeout)
    except subprocess.TimeoutExpired as error:
        raise EvidenceError(f"嘉立创 EDA 调用超时（{error.timeout} 秒）。{EDA_STARTUP_HINT}") from error
    try:
        envelope = json.loads(result.stdout)
    except ValueError as error:
        message = f"嘉立创 EDA 没有返回 JSON（退出码 {result.returncode}）"
        if "command-space-missing" in result.stdout or "command-space-missing" in result.stderr:
            message += f"（command-space-missing）。{EDA_STARTUP_HINT}"
        raise EvidenceError(message) from error
    if result.returncode or envelope.get("ok") is not True:
        error = envelope.get("error", {})
        message = error.get("message", "嘉立创 EDA 调用失败")
        if error.get("code") == "command-space-missing" or "command-space-missing" in str(message):
            message = f"{message}。{EDA_STARTUP_HINT}"
        raise EvidenceError(message)
    return envelope["value"]


def _close_scratch_sessions(executable, copy):
    """Only recover a headless CLI session for this fresh temporary project."""
    try:
        if not eda_call(executable, "doctor", timeout=5).get("connected"):
            return
        for item in eda_call(executable, "session", "list", timeout=5):
            if (isinstance(item, dict) and item.get("status") == "alive" and item.get("origin") == "cli"
                    and item.get("headless") is True and item.get("sessionId") and item.get("path")
                    and Path(item["path"]).resolve() == copy.resolve()):
                eda_call(executable, "session", "close", "--session", item["sessionId"], "--destroy", timeout=10)
    except (EvidenceError, OSError, ValueError, KeyError, AttributeError, TypeError, subprocess.TimeoutExpired) as exc:
        print(f"临时会话回收未能确认，{exc}", file=sys.stderr)


def _open_scratch(executable, copy):
    try:
        session = eda_call(executable, "open", "--path", str(copy), "--headless", "true")
        if (not isinstance(session, dict) or not session.get("sessionId") or not session.get("path")
                or session.get("headless", True) is not True or Path(session["path"]).resolve() != copy.resolve()):
            raise EvidenceError("EDA 会话没有打开指定的临时工程副本")
        return session
    except (EvidenceError, OSError, ValueError, KeyError, AttributeError, TypeError, subprocess.TimeoutExpired):
        _close_scratch_sessions(executable, copy)
        raise


def selected_variant(capture, requested):
    matches = [
        variant for variant in capture["variants"]
        if requested in (variant["value"], variant["text"])
    ]
    if len(matches) != 1:
        raise EvidenceError(f"未能唯一确定装配变体 {requested}")
    return matches[0]


def variant_omissions(project, capture, variant_id):
    if variant_id == "basis":
        return {}

    schematic = capture["schematic"]
    source = project.parent / "sch" / schematic / f"{schematic}.evar"
    if not source.is_file():
        raise EvidenceError(f"缺少装配变体文件 {source.name}")

    docs = {}
    records = None
    for line in source.read_text(encoding="utf-8-sig").splitlines():
        if not line.strip():
            continue
        outer, inner = line.split("||", 1)
        inner = inner.removesuffix("|").strip()
        head = json.loads(outer)
        data = json.loads(inner) if inner else None
        if head["type"] == "DOCHEAD":
            key = (data["docType"], data["uuid"])
            if key in docs:
                raise EvidenceError("装配变体包含重复文档")
            records = docs[key] = {}
        elif records is None:
            raise EvidenceError("装配变体记录缺少文档头")
        else:
            key = (head["type"], head["id"])
            if key in records:
                raise EvidenceError("装配变体记录含有多个版本")
            records[key] = data

    variant = docs.get(("VARIANT", variant_id), {})
    meta = variant.get(("META", "META")) or {}
    if meta.get("schematicId") != capture["schematicId"]:
        raise EvidenceError("装配变体和当前原理图无法对应")
    grouped = variant.get(("VARIANT_GROUPED", "VARIANT_GROUPED")) or {}
    if grouped.get("notGrouped"):
        raise EvidenceError("当前版本仅支持显式分组的装配变体")

    omissions = {}
    for (doc_type, group_id), group in docs.items():
        if doc_type != "COMPONENT_GROUP":
            continue
        meta = group.get(("META", "META")) or {}
        if meta.get("parent") or meta.get("schematicId") != capture["schematicId"]:
            raise EvidenceError("当前版本仅支持单图页、无嵌套的装配变体")
        linked = group.get(("GROUP_INDEX", variant_id)) is not None
        if meta.get("belong") != variant_id and not linked:
            continue

        expected = f'{capture["pageId"]}@{group_id}'
        for (kind, key), changes in docs.items():
            if kind != "COMPONENT_GROUP_DATA" or not key.endswith(f"@{group_id}"):
                continue
            if key != expected:
                raise EvidenceError("装配变体引用了其它实例图页")
            for (record_type, component_id), data in changes.items():
                if record_type != "GROUP_DATA" or data in ({}, None):
                    continue
                ref = capture["refs"].get(component_id)
                if data != {"Add into BOM": "no"} or not ref:
                    raise EvidenceError("装配变体存在无法核验的器件改动")
                omissions[component_id] = ref
    return omissions


def checked_boms(evidence):
    basis = bom_items(evidence["basisBom"])
    effective = bom_items(evidence["effectiveBom"])
    excluded = set(evidence["omittedRefs"])
    if not excluded <= basis.keys():
        raise EvidenceError("变体引用了基础 BOM 中不存在的器件")
    if effective != {ref: item for ref, item in basis.items() if ref not in excluded}:
        raise EvidenceError("重新导出的 BOM 与变体声明的装配差异不符")
    return basis, effective


def cpl_destination(path, source_directory):
    if path.is_symlink():
        raise EvidenceError("--cpl-out 不能指向符号链接")
    try:
        destination = path.resolve()
    except RuntimeError as error:
        raise EvidenceError("无法解析 --cpl-out 路径") from error
    if destination.is_relative_to(source_directory) or any(
        parent.exists() and parent.samefile(source_directory) for parent in destination.parents
    ):
        raise EvidenceError("--cpl-out 必须位于源工程目录之外")
    return destination


def write_cpl(destination, encoded):
    if not isinstance(encoded, str) or not encoded:
        raise EvidenceError("嘉立创 EDA 没有返回贴片坐标数据")
    try:
        content = base64.b64decode(encoded, validate=True)
    except ValueError as error:
        raise EvidenceError("贴片坐标的 Base64 数据无效") from error
    if not content:
        raise EvidenceError("嘉立创 EDA 返回了空的贴片坐标")

    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".pcb-doctor-") as temp:
        staged = Path(temp) / "cpl"
        staged.write_bytes(content)
        staged.replace(destination)


def collect(project, schematic, requested_variant, executable, *, cpl_out=None, pcb_name=None):
    from pcb_doctor.repair import schematic_digest

    project = project.resolve(strict=True)
    if project.suffix.lower() != ".eprj3" or not project.is_file():
        raise EvidenceError("请选择嘉立创 EDA 的 .eprj3 工程索引")
    if cpl_out is not None:
        cpl_destination(cpl_out, project.parent)
    executable = executable or Path(shutil.which("lceda-pro") or MAC_CLI)
    if not executable.is_file():
        raise EvidenceError("找不到嘉立创 EDA CLI，请通过 --eda-cli 指定其执行文件")
    executable = executable.resolve()

    with tempfile.TemporaryDirectory(prefix="pcb-doctor-") as temp:
        copy = Path(temp) / project.name
        shutil.copy2(project, copy)
        for folder in ("sch", "pcb", "panel"):
            source = project.parent / folder
            if source.is_dir():
                shutil.copytree(source, copy.parent / folder)

        sheet_sha = schematic_digest(copy.parent)
        session = _open_scratch(executable, copy)
        session_id = session["sessionId"]
        invoke = (
            "invoke", "--session", session_id, "--ext-uuid", "eda",
            "--timeout", "60000", "--code-file", str(CAPTURE),
        )
        try:
            params = {"schematic": schematic, "projectPath": session["path"]}
            raw = eda_call(executable, *invoke, "--args", json.dumps(params))
            variant = selected_variant(raw, requested_variant)
            omissions = variant_omissions(copy, raw, variant["value"])
            effective = raw["basisBom"]
            if omissions:
                params = {"pageId": raw["pageId"], "omit": omissions}
                effective = eda_call(executable, *invoke, "--args", json.dumps(params))

            capture = {
                "schema": SCHEMA,
                "edaVersion": raw["edaVersion"],
                "project": project.name,
                "schematic": raw["schematic"],
                "schematicSha256": sheet_sha,
                "variant": variant,
                "netlist": raw["netlist"],
                "basisBom": raw["basisBom"],
                "effectiveBom": effective,
                "omittedRefs": sorted(omissions.values()),
                "bomSource": "easyeda-scratch-project" if omissions else "easyeda-basis",
            }
            checked_boms(capture)
            if cpl_out is not None:
                params = {"includeCpl": True}
                if pcb_name is not None:
                    params["pcb"] = pcb_name
                cpl = eda_call(executable, *invoke, "--args", json.dumps(params))
                write_cpl(cpl_destination(cpl_out, project.parent), cpl.get("cplBase64"))
            return capture
        finally:
            try:
                eda_call(executable, "session", "close", "--session", session_id, "--destroy")
            except (EvidenceError, OSError, subprocess.TimeoutExpired) as error:
                print(f"关闭临时 EDA 会话失败：{error}", file=sys.stderr)
                _close_scratch_sessions(executable, copy)


def check(evidence, connector, ground):
    if evidence.get("schema") != SCHEMA or evidence["netlist"].get("version") != "2.0.0":
        raise EvidenceError("证据或嘉立创原理图网表格式不受支持")
    from pcb_doctor.rules import indexed_components, usb_checks

    basis, effective = checked_boms(evidence)
    components = indexed_components(evidence["netlist"])
    roles = {pin["number"]: pin["name"].upper()
             for pin in components.get(connector, {}).get("pinInfoMap", {}).values()}
    findings = []
    for item in usb_checks(components, basis, effective, set(evidence["omittedRefs"]), connector, ground):
        target, detail = item["target"], item["evidence"]
        pin = target.get("pin")
        if not pin:
            raise EvidenceError(item["message"])
        row = {"role": roles[pin.rsplit(".", 1)[1]], "pin": pin, "net": target["net"],
               "status": item["status"], "message": item["message"]}
        if target["designator"] != connector:
            row["resistor"] = target["designator"]
            if detail.get("effectivePresent"):
                row.update(value=detail["value"], supplierPart=detail["supplierPart"])
        findings.append(row)
    findings.sort(key=lambda item: item["role"])
    statuses = {finding["status"] for finding in findings}
    status = "pass"
    if "fail" in statuses:
        status = "fail"
    elif "unknown" in statuses:
        status = "unknown"
    return {
        "status": status,
        "project": evidence["project"],
        "schematic": evidence["schematic"],
        "variant": evidence["variant"]["text"],
        "checks": findings,
    }


def read_json(path):
    from pcb_doctor.repair import read_json as _read_json

    return _read_json(path)


def _demo_board():
    candidates = [Path(__file__).resolve().parents[1], Path.cwd()]
    for root in candidates:
        board = root / "examples" / "demo-board"
        if board.is_dir():
            return root, board
    raise EvidenceError("找不到 examples/demo-board。请在 PCB Doctor 源码根目录运行 demo。")


def _path_inside(destination, root) -> bool:
    from pcb_doctor.preorder import _inside_project

    return _inside_project(Path(destination), Path(root))


def _demo_case(report):
    from pcb_doctor.report_html import group_root_causes

    causes = group_root_causes(report)
    failed_designators = []
    failed_rules = []
    for check in report.get("checks") or []:
        if not isinstance(check, dict) or check.get("status") == "pass":
            continue
        rule = check.get("ruleId")
        if isinstance(rule, str) and rule and rule not in failed_rules:
            failed_rules.append(rule)
        target = check.get("target") if isinstance(check.get("target"), dict) else {}
        ref = target.get("designator")
        if isinstance(ref, str) and ref and ref not in failed_designators:
            failed_designators.append(ref)
    trace = report.get("orderTrace") if isinstance(report.get("orderTrace"), dict) else {}
    return {
        "status": report.get("status"),
        "healthScore": report.get("healthScore"),
        "orderVerified": report.get("orderVerified") is True,
        "classification": trace.get("classification"),
        "rootCauses": [
            {
                "designator": item["designator"],
                "ruleIds": list(item["ruleIds"]),
                "stages": list(item["stages"]),
                "explanation": item["explanation"],
                "repairable": item["repairable"] is True,
            }
            for item in causes
        ],
        "failedDesignators": failed_designators,
        "failedRuleIds": failed_rules,
    }


def _demo_text(result) -> str:
    mixed = result["mixedCase"]
    healthy = result["healthyCase"]
    refs = "、".join(mixed.get("failedDesignators") or []) or "（无）"
    rules = "、".join(mixed.get("failedRuleIds") or []) or "（无）"
    lines = [
        "PCB Doctor 10 秒演示",
        (
            f"混包：status={mixed.get('status')} healthScore={mixed.get('healthScore')} "
            f"orderVerified={'是' if mixed.get('orderVerified') else '否'} "
            f"classification={mixed.get('classification')}"
        ),
        f"根因位号：{refs}",
        f"失败规则：{rules}",
        (
            f"健康单：status={healthy.get('status')} healthScore={healthy.get('healthScore')} "
            f"orderVerified={'是' if healthy.get('orderVerified') else '否'}"
        ),
    ]
    if result.get("htmlOutput"):
        lines.append(f"HTML：{result['htmlOutput']}")
    lines.append("演示命令本身已完成。混包 status=fail 表示拦住了错误发单。")
    return "\n".join(lines) + "\n"


def run_demo(args):
    """Run the Basis/R2-DNP mixup and the clean Basis order without writing examples/."""
    repo, board = _demo_board()
    project = board / "project" / "PCB Doctor USB-C Power Demo.eprj3"
    basis_path = board / "basis.json"
    variant_path = board / "r2-dnp.json"
    bom_mixed = board / "bom-r2-dnp.csv"
    bom_healthy = board / "bom-basis.csv"
    cpl = board / "cpl-basis-utf16.csv"
    gerber = board / "gerber.zip"
    required = (project, basis_path, variant_path, bom_mixed, bom_healthy, cpl, gerber)
    missing = [path.name for path in required if not path.is_file()]
    if missing:
        raise EvidenceError("演示文件缺失：" + "、".join(missing))
    from pcb_doctor.preorder import run_preorder

    basis = read_json(basis_path)
    variant = read_json(variant_path)
    shared = {"project_path": project, "cpl_path": cpl, "gerber_path": gerber}
    mixed = run_preorder(
        basis, bom_path=bom_mixed, compare_variants=[variant], **shared,
    )
    healthy = run_preorder(basis, bom_path=bom_healthy, **shared)
    result = {
        "schema": "pcb-doctor/demo/v1",
        "mixedCase": _demo_case(mixed),
        "healthyCase": {
            "status": healthy.get("status"),
            "healthScore": healthy.get("healthScore"),
            "orderVerified": healthy.get("orderVerified") is True,
        },
    }
    if args.html_out is None:
        return result
    from pcb_doctor.preorder import atomic_write_bytes, validate_output_path
    from pcb_doctor.report_html import render_html_report

    if args.html_out.suffix.lower() not in (".html", ".htm"):
        raise EvidenceError("演示报告需要 .html 或 .htm 输出路径。")
    if _path_inside(args.html_out, repo / "examples"):
        raise EvidenceError("--html-out 不能写入 examples/ 目录。")
    protected = list(required)
    _, guard = validate_output_path(
        args.html_out, protected_paths=protected, project_path=project,
    )
    if guard:
        raise EvidenceError(f"--html-out 路径不安全：{guard}")
    atomic_write_bytes(
        args.html_out,
        render_html_report(mixed).encode("utf-8"),
        protected_paths=protected,
        project_path=project,
        suffix=".html",
    )
    result["htmlOutput"] = str(args.html_out)
    return result


def main():
    parser = argparse.ArgumentParser(prog="pcb-doctor", description="核验嘉立创 EDA 原理图、装配变体、生产包与固件跨层证据")
    commands = parser.add_subparsers(dest="command", required=True)
    export = commands.add_parser("collect", help="用嘉立创 EDA 导出原理图网表和装配 BOM")
    export.add_argument("project", type=Path)
    export.add_argument("--schematic", required=True)
    export.add_argument("--variant", default="basis")
    export.add_argument("--eda-cli", type=Path)
    export.add_argument("--cpl-out", type=Path, help="将贴片坐标原始文件写到源工程目录之外")
    export.add_argument("--pcb", help="与 --cpl-out 配合指定 PCB 名称（单板工程可省略）")
    review = commands.add_parser("check", help="根据已导出的证据检查 USB-C CC 下拉")
    review.add_argument("evidence", type=Path)
    review.add_argument("--connector", required=True)
    review.add_argument("--ground", default="GND")
    report_commands = {
        "audit": "检查 USB-C、电源去耦、BOM、装配变体及 I²C/晶振/复位/LED 高频硬件规则",
        "plan": "从证据生成受控修复计划",
        "diff": "比较两份装配证据或审查报告",
        "report": "渲染 HTML 审查报告",
    }
    for name, help_text in report_commands.items():
        command = commands.add_parser(name, help=help_text)
        if name == "diff":
            command.add_argument("before", type=Path)
            command.add_argument("after", type=Path)
        else:
            command.add_argument("evidence", type=Path)
        if name == "report":
            command.add_argument("--out", type=Path, required=True)
            command.add_argument("--diff", type=Path)
        command.add_argument("--connector")
        command.add_argument("--ground", default="GND")

    restore = commands.add_parser("fix", help="在隔离工程目录中恢复变体装配")
    restore.add_argument("project", type=Path)
    restore.add_argument("--plan", type=Path, required=True)
    restore.add_argument("--out", type=Path, required=True)
    restore.add_argument("--schematic")
    approval = restore.add_mutually_exclusive_group()
    approval.add_argument("--approve", action="store_true")
    approval.add_argument("--dry-run", action="store_true")
    restore.add_argument("--verify", action="store_true")
    restore.add_argument("--eda-cli", type=Path)

    sync = commands.add_parser("pcb-sync", help="离线核验原理图证据与 .epcb2 PCB 焊盘网络同步")
    sync.add_argument("evidence", type=Path)
    sync.add_argument("project", type=Path)
    sync.add_argument("--pcb", help="指定 PCB 名称（单板工程可省略）")

    pack = commands.add_parser("pack-check", help="核验贴片坐标 CPL 与有效装配 BOM、网表及可选 PCB 放置")
    pack.add_argument("evidence", type=Path)
    pack.add_argument("cpl", type=Path)
    pack.add_argument("--project", type=Path, help="可选 .eprj3 工程路径，用于核对旋转角与顶底层")
    pack.add_argument("--pcb", help="可选 PCB 名称（与 --project 配合使用）")

    pack_fix = commands.add_parser("pack-fix", help="隔离清洗贴片坐标 CPL 中的 DNP 泄漏与非 BOM 幽灵位号")
    pack_fix.add_argument("evidence", type=Path)
    pack_fix.add_argument("cpl", type=Path)
    pack_fix.add_argument("--out", type=Path, required=True, help="隔离输出清洗后的 CPL 路径")
    pack_fix.add_argument("--project", type=Path, help="可选 .eprj3 工程路径，用于复验与禁止越界写回")
    pack_fix.add_argument("--pcb", help="可选 PCB 名称（与 --project 配合使用）")
    pack_approval = pack_fix.add_mutually_exclusive_group()
    pack_approval.add_argument("--approve", action="store_true")
    pack_approval.add_argument("--dry-run", action="store_true")

    preorder = commands.add_parser("pre-order", help="一键投板总检：原理图 × 变体 × PCB 同步 × 贴片坐标 × Gerber 归档")
    preorder.add_argument("evidence", type=Path)
    preorder.add_argument("--project", type=Path, help="可选 .eprj3 工程路径（启用 PCB 同步与 CPL 中心、角度、图层校验）")
    preorder.add_argument("--cpl", type=Path, help="可选贴片坐标 CPL 路径")
    preorder.add_argument("--bom", type=Path, help="实际准备发单的嘉立创 BOM 文件")
    preorder.add_argument("--compare-variant", type=Path, action="append", default=[],
                          help="同版设计的另一份变体快照，可重复；与实际 BOM、CPL 对照")
    preorder.add_argument("--reference-cpl", type=Path, help="同版同坐标系的已批准 CPL，复核位号、中心、顶底层和旋转")
    preorder.add_argument("--intent", type=Path, help="装配和功能意图 JSON（pcb-doctor/order-intent/v1）")
    preorder.add_argument("--gerber", type=Path, help="可选 Gerber ZIP 归档路径")
    preorder.add_argument("--require-full", action="store_true", help="要求完整发单核验。缺项返回 unknown，已确认冲突仍返回 fail")
    preorder.add_argument("--connector")
    preorder.add_argument("--ground", default="GND")
    preorder.add_argument("--pcb", help="可选 PCB 名称")
    preorder.add_argument("--html-out", type=Path, help="可选：同步输出离线单页 HTML 总检仪表盘")

    firmware = commands.add_parser("firmware-check", help="核验 XIAO BLE Sense v1.1 的 Zephyr IMU 配置与板级装配")
    firmware.add_argument("build_dir", type=Path, help="同一构建输出的 build/zephyr 目录")
    firmware.add_argument("--pcb", required=True, type=Path, help="XIAO Sense v1.1 的 .kicad_pcb")
    firmware.add_argument("--schematic", required=True, type=Path, help="含 U1、U3 的 KiCad 原理图子页")
    firmware.add_argument("--bom", type=Path, help="核对发单位号、器件值和封装")
    firmware.add_argument("--image", type=Path, help="与所选构建 zephyr.bin 核对的待烧录原始 BIN")
    firmware.add_argument("--html-out", type=Path, help="输出固件、焊盘与订单的离线核验报告")

    fw_eeda = commands.add_parser("firmware-easyeda", help="零依赖核验嘉立创原生 .enet/.eprj3 硬件拓扑与通用固件外设清单")
    fw_eeda.add_argument("evidence", type=Path, help="嘉立创 .enet 2.0.0 装配证据 JSON")
    fw_eeda.add_argument("manifest", type=Path, help="固件外设清单 JSON（pcb-doctor/firmware-manifest/v1）")
    fw_eeda.add_argument("--project", type=Path, help="可选 .eprj3 工程路径，交叉核验 .epcb2 焊盘网络")
    fw_eeda.add_argument("--pcb", help="可选 PCB 名称（多板工程使用）")
    fw_eeda.add_argument("--ground", default="GND")
    fw_eeda.add_argument("--html-out", type=Path, help="可选：同步输出离线单页 HTML 报告")

    commands.add_parser("mcp", help="启动零依赖 stdio MCP Server（JSON-RPC 2.0）")
    bridge = commands.add_parser("serve", help="为嘉立创扩展启动只读本机 HTTP 桥接服务")
    bridge.add_argument("--host", default="127.0.0.1", help="仅限 127.0.0.1 或 ::1")
    bridge.add_argument("--port", type=int, default=18765)
    auth = bridge.add_mutually_exclusive_group()
    auth.add_argument("--token", help="指定访问令牌，默认随机生成")
    auth.add_argument("--allow-no-token", action="store_true", help="允许本机无令牌请求，限可信桌面环境")
    bridge.add_argument("--project-root", type=Path, help="允许只读核对该目录下的 .eprj3 工程，默认关闭")
    bridge.add_argument("--cors-origin", action="append", default=[], help="额外允许受信任的本机 Origin，可重复")

    demo = commands.add_parser("demo", help="零参数演示 Basis 设计错配 R2-DNP 发单 BOM，并对照健康 BOM")
    demo.add_argument("--html-out", type=Path, help="可选：把混包总检 HTML 写到 examples/ 与源工程之外")
    demo.add_argument("--text", action="store_true", help="终端打印中文摘要；默认输出 JSON")
    args = parser.parse_args()

    if args.command == "mcp":
        from pcb_doctor.mcp_server import main as mcp_main

        return mcp_main()

    try:
        if args.command == "serve":
            from pcb_doctor.local_bridge import serve

            return serve(host=args.host, port=args.port, token=args.token,
                         allow_no_token=args.allow_no_token, project_root=args.project_root,
                         cors_origins=args.cors_origin)
        if args.command == "collect":
            result = collect(args.project, args.schematic, args.variant, args.eda_cli,
                             cpl_out=args.cpl_out, pcb_name=args.pcb)
        elif args.command == "firmware-check":
            from pcb_doctor.firmware_check import check_firmware

            result = check_firmware(args.build_dir, args.pcb, args.schematic, args.bom, args.image)
            if args.html_out is not None:
                from pcb_doctor.firmware_report import render_firmware_report
                from pcb_doctor.preorder import atomic_write_bytes

                if args.html_out.suffix.lower() not in (".html", ".htm"):
                    raise EvidenceError("固件核验报告需要 .html 或 .htm 输出路径。")
                protected = [p for p in (args.pcb, args.schematic, args.bom, args.image) if p is not None]
                atomic_write_bytes(args.html_out, render_firmware_report(result).encode("utf-8"),
                                   protected_paths=protected, project_path=args.build_dir, suffix=".html")
                result["htmlOutput"] = str(args.html_out)
        elif args.command == "firmware-easyeda":
            from pcb_doctor.firmware_easyeda import check_easyeda_firmware
            from pcb_doctor.preorder import atomic_write_bytes, validate_output_path

            protected = [p for p in (args.evidence, args.manifest, args.project) if p is not None]
            if args.html_out is not None:
                _, guard = validate_output_path(
                    args.html_out, protected_paths=protected, project_path=args.project,
                )
                if guard:
                    raise EvidenceError(f"--html-out 路径不安全：{guard}")
            result = check_easyeda_firmware(
                read_json(args.evidence),
                read_json(args.manifest),
                project_path=args.project,
                pcb_name=args.pcb,
                ground=args.ground,
            )
            if args.html_out is not None:
                from pcb_doctor.report_html import render_html_report

                atomic_write_bytes(
                    args.html_out,
                    render_html_report(result).encode("utf-8"),
                    protected_paths=protected,
                    project_path=args.project,
                    suffix=".html",
                )
                result["htmlOutput"] = str(args.html_out)
        elif args.command == "check":
            evidence = read_json(args.evidence)
            result = check(evidence, args.connector, args.ground)
        elif args.command == "fix":
            from pcb_doctor.repair import fix

            result = fix(args.project, read_json(args.plan), args.out, schematic=args.schematic,
                         approve=args.approve, verify=args.verify, eda_cli=args.eda_cli, collector=collect)
        elif args.command == "diff":
            from pcb_doctor.diff import compare

            result = compare(read_json(args.before), read_json(args.after), args.connector, args.ground)
        elif args.command == "pcb-sync":
            from pcb_doctor.pcb_sync import check_pcb_sync

            result = check_pcb_sync(read_json(args.evidence), args.project, pcb_name=args.pcb)
        elif args.command == "pack-check":
            from pcb_doctor.pack_check import check_production_pack

            pcb_data = None
            if args.project:
                from pcb_doctor.pcb_sync import inspect_project_pcb

                pcb_data = inspect_project_pcb(args.project, pcb_name=args.pcb)
            result = check_production_pack(read_json(args.evidence), args.cpl, pcb_data=pcb_data)
        elif args.command == "pack-fix":
            from pcb_doctor.preorder import clean_cpl

            result = clean_cpl(
                read_json(args.evidence),
                args.cpl,
                args.out,
                approve=args.approve,
                project_path=args.project,
                pcb_name=args.pcb,
                protected_paths=(args.evidence,),
            )
        elif args.command == "demo":
            result = run_demo(args)
        elif args.command == "pre-order":
            from pcb_doctor.preorder import atomic_write_bytes, run_preorder, validate_output_path

            protected = [p for p in (args.evidence, args.cpl, args.gerber, args.project, args.bom,
                                     args.reference_cpl, args.intent, *args.compare_variant) if p is not None]
            intent = read_json(args.intent) if args.intent else None
            if args.intent and not isinstance(intent, dict):
                raise EvidenceError("场景文件的 JSON 根节点必须是对象。")
            if args.html_out is not None:
                _, guard = validate_output_path(
                    args.html_out, protected_paths=protected, project_path=args.project,
                )
                if guard:
                    raise EvidenceError(f"--html-out 路径不安全：{guard}")
            result = run_preorder(
                read_json(args.evidence),
                project_path=args.project,
                cpl_path=args.cpl,
                gerber_path=args.gerber,
                connector=args.connector,
                ground=args.ground,
                pcb_name=args.pcb,
                bom_path=args.bom,
                reference_cpl=args.reference_cpl,
                compare_variants=[read_json(p) for p in args.compare_variant],
                intent=intent,
                require_full=args.require_full,
            )
            if args.html_out is not None:
                from pcb_doctor.report_html import render_html_report

                atomic_write_bytes(
                    args.html_out,
                    render_html_report(result).encode("utf-8"),
                    protected_paths=protected,
                    project_path=args.project,
                    suffix=".html",
                )
                result["htmlOutput"] = str(args.html_out)
        else:
            from pcb_doctor.rules import REPORT_SCHEMA, audit

            data = read_json(args.evidence)
            if args.command == "report":
                try:
                    from pcb_doctor.report_html import render_html_report
                except ModuleNotFoundError as error:
                    if error.name != "pcb_doctor.report_html":
                        raise
                    raise EvidenceError("当前版本未安装 HTML 报告渲染模块") from error
                from pcb_doctor.preorder import atomic_write_bytes

                if isinstance(data, dict) and "verification" in data and "report" not in data:
                    raise EvidenceError("该 fix 结果未开启 --verify，缺少可渲染的审查报告")
                if isinstance(data, dict) and isinstance(data.get("report"), dict) and data["report"].get("schema") == REPORT_SCHEMA:
                    report = data["report"]
                    difference = read_json(args.diff) if args.diff else data.get("diff")
                else:
                    report = data if isinstance(data, dict) and data.get("schema") == REPORT_SCHEMA else audit(
                        data, args.connector, args.ground)
                    difference = read_json(args.diff) if args.diff else None
                protected = [p for p in (args.evidence, args.diff) if p is not None]
                atomic_write_bytes(
                    args.out,
                    render_html_report(report, diff_data=difference).encode("utf-8"),
                    protected_paths=protected,
                    suffix=".html",
                )
                result = {"status": "pass", "reportStatus": report["status"], "output": str(args.out)}
            else:
                report = audit(data, args.connector, args.ground)
                result = report["repairPlan"] if args.command == "plan" else report
    except (EvidenceError, OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError, IndexError, RuntimeError) as error:
        status = "unknown"
        if args.command in ("fix", "pack-fix"):
            status = "rejected" if args.approve else "dry-run"
        result = {"status": status, "message": str(error)}
    if args.command == "demo" and getattr(args, "text", False):
        payload = _demo_text(result) if "mixedCase" in result else (result.get("message") or "demo 未能完成") + "\n"
    else:
        payload = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
    if hasattr(sys.stdout, "buffer"):
        sys.stdout.buffer.write(payload.encode("utf-8"))
        sys.stdout.buffer.flush()
    else:
        sys.stdout.write(payload)
        sys.stdout.flush()
    if args.command in ("fix", "pack-fix") and result.get("status") == "dry-run" and result.get("preconditionsPassed") is not True:
        return 2
    return {"pass": 0, "fail": 1, "unknown": 2, "rejected": 2}.get(result.get("status"), 0)


if __name__ == "__main__":
    sys.exit(main())
