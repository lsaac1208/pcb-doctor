"""Plan and apply precisely scoped EasyEDA assembly-variant restorations."""

import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile

from . import EvidenceError, bom_items


PLAN_SCHEMA = "pcb-doctor/repair-plan/v1"
RESTORE = "restore-variant-assembly"
OVERRIDE = {"Add into BOM": "no"}
PRECONDITIONS = {
    "inBasisBom": True, "inEffectiveBom": False, "evarOverride": OVERRIDE,
}
INPUT_ERRORS = (EvidenceError, OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError, AttributeError)


def build_plan(report):
    actions = []
    planned = set()
    for item in report["checks"]:
        if not item["fixable"]:
            continue
        ref = item["target"]["designator"]
        if ref in planned:
            continue
        planned.add(ref)
        actions.append({
            "actionId": f"FIX-{len(actions) + 1:03d}", "kind": RESTORE,
            "designator": ref, "variant": report["variant"], "reason": item["message"],
            "preconditions": dict(PRECONDITIONS, evarOverride=dict(OVERRIDE)),
            "effect": f"清除 {ref} 在当前变体中的不装配覆盖，恢复基础装配设置。",
        })
    return {
        "schema": PLAN_SCHEMA, "project": report["project"], "schematic": report["schematic"],
        "variant": report["variant"], "applicable": bool(actions), "actions": actions,
    }


def project_digest(root):
    files, directories = {}, []
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            raise EvidenceError(f"工程目录包含符号链接：{name}")
        if path.is_dir():
            directories.append(name)
            continue
        if not path.is_file():
            raise EvidenceError(f"工程目录包含无法安全复制的条目：{name}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
        files[name] = digest.hexdigest()
    manifest = json.dumps({"files": files, "directories": directories}, sort_keys=True)
    return {"sha256": hashlib.sha256(manifest.encode("utf-8")).hexdigest(),
            "files": files, "directories": directories}


def unique_object(items):
    result = {}
    for key, value in items:
        if key in result:
            raise EvidenceError(f"日志包含重复 JSON 字段 {key}")
        result[key] = value
    return result


def log_documents(raw):
    """Index log records while retaining their original line offsets."""
    documents = {}
    records = None
    for index, line in enumerate(raw.splitlines(keepends=True)):
        encoding = "utf-8-sig" if index == 0 else "utf-8"
        content = line.decode(encoding).strip()
        if not content:
            continue
        outer, inner = content.split("||", 1)
        inner = inner.removesuffix("|").strip()
        head = json.loads(outer, object_pairs_hook=unique_object)
        data = json.loads(inner, object_pairs_hook=unique_object) if inner else None
        kind = head["type"]
        if kind == "DOCHEAD":
            key = (data["docType"], data["uuid"])
            if key in documents:
                raise EvidenceError(f"日志包含重复文档 {key[1]}")
            records = documents[key] = {}
        else:
            key = (kind, head["id"])
            if records is None or key in records:
                raise EvidenceError(f"日志缺少文档头或存在未解析的重复记录 {key[1]}")
            records[key] = (index, data)
    return documents


def data_for(records, kind, key):
    return records.get((kind, key), (None, None))[1]


def component_index(project, index, schematic):
    profile = index["profile"]
    schematics = [key for key, item in profile["schematics"].items() if item["name"] == schematic]
    if len(schematics) != 1:
        raise EvidenceError(f"无法在工程索引唯一定位原理图 {schematic}")
    schematic_id = schematics[0]
    sheets = [(key, item["title"]) for key, item in profile["sheets"].items()
              if item["schematic_uuid"] == schematic_id]
    if len(sheets) != 1:
        raise EvidenceError("当前修复仅支持单图页原理图")
    page_id, title = sheets[0]
    if Path(title).name != title or title in (".", ".."):
        raise EvidenceError("原理图页名称无效")
    folder = project.parent / "sch" / schematic
    documents = log_documents((folder / f"{title}.esch2").read_bytes())
    page = documents[("SCH_PAGE", page_id)]
    attrs = {}
    for (kind, _), (_, data) in page.items():
        if kind != "ATTR" or not data or not data.get("parentId"):
            continue
        key = data.get("key")
        if key not in ("Designator", "Device", "Add into BOM"):
            continue
        props = attrs.setdefault(data["parentId"], {})
        if key in props:
            raise EvidenceError(f"图元 {data['parentId']} 存在重复的 {key} 属性")
        props[key] = data.get("value")
    refs = {}
    for component_id, props in attrs.items():
        ref = props.get("Designator")
        if not ref or not data_for(page, "COMPONENT", component_id):
            continue
        defaults = data_for(documents.get(("DEVICE", props.get("Device")), {}), "META", "META") or {}
        assembly = props.get("Add into BOM", defaults.get("attributes", {}).get("Add into BOM"))
        refs.setdefault(ref, []).append((component_id, assembly))
    return folder / f"{schematic}.evar", schematic_id, page_id, refs


def variant_records(documents, requested, schematic_id, page_id):
    variants = {}
    for (kind, key), records in documents.items():
        if kind == "VARIANT":
            meta = data_for(records, "META", "META") or {}
            variants[key] = (records, meta)
    matches = [key for key, (_, meta) in variants.items() if requested in (key, meta.get("title"))]
    if len(matches) != 1:
        raise EvidenceError(f"无法唯一定位装配变体 {requested}")
    variant_id = matches[0]
    records, meta = variants[variant_id]
    grouped = data_for(records, "VARIANT_GROUPED", "VARIANT_GROUPED") or {}
    if meta.get("schematicId") != schematic_id or grouped.get("notGrouped"):
        raise EvidenceError("装配变体与原理图无法对应，或使用了非显式分组")

    result = {}
    for (kind, group_id), group in documents.items():
        if kind != "COMPONENT_GROUP":
            continue
        meta = data_for(group, "META", "META") or {}
        members = {key for (kind, key), (_, data) in group.items()
                   if kind == "GROUP_INDEX" and data is not None}
        if meta.get("belong"):
            members.add(meta["belong"])
        if variant_id not in members:
            continue
        if meta.get("parent") or meta.get("schematicId") != schematic_id:
            raise EvidenceError("目标变体引用嵌套分组或其他原理图")
        for (kind, key), changes in documents.items():
            if kind != "COMPONENT_GROUP_DATA" or not key.endswith(f"@{group_id}"):
                continue
            if key != f"{page_id}@{group_id}":
                raise EvidenceError("目标变体引用其他实例图页")
            for (kind, component_id), (index, data) in changes.items():
                if kind == "GROUP_DATA" and data:
                    result.setdefault(component_id, []).append((index, key, data, members - {variant_id}))
    return variant_id, result


def plan_actions(plan, project, schematic):
    if (plan["schema"] != PLAN_SCHEMA or plan["applicable"] is not True
            or plan["project"] != project.name or plan["schematic"] != schematic
            or not isinstance(plan["variant"], str) or not plan["variant"] or plan["variant"] == "basis"):
        raise EvidenceError("修复计划不可执行，或工程、原理图和目标变体与计划不符")
    actions = plan["actions"]
    if not isinstance(actions, list) or not actions:
        raise EvidenceError("修复计划没有可执行动作")
    refs, ids = set(), set()
    for action in actions:
        ref, action_id = action["designator"], action["actionId"]
        conditions = action["preconditions"]
        if (not isinstance(ref, str) or not ref or ref in refs or
                not isinstance(action_id, str) or not action_id or action_id in ids or
                action["kind"] != RESTORE or action["variant"] != plan["variant"] or
                conditions.get("inBasisBom") is not True or conditions.get("inEffectiveBom") is not False or
                conditions.get("evarOverride") != OVERRIDE):
            raise EvidenceError(f"修复动作 {action_id} 的范围或前置条件无效")
        refs.add(ref)
        ids.add(action_id)
    return actions


def patch_preview(actions, refs, active_records):
    preview, selected = [], set()
    for action in actions:
        ref = action["designator"]
        matches = refs.get(ref, [])
        unique = len(matches) == 1
        component_id, assembly = matches[0] if unique else (None, None)
        records = active_records.get(component_id, [])
        conditions = {
            "uniqueDesignator": unique,
            "inBasisBom": assembly == "yes",
            "inEffectiveBom": False if records and all(data == OVERRIDE for _, _, data, _ in records) else None,
            "evarOverride": bool(records) and all(data == OVERRIDE for _, _, data, _ in records),
            "exclusiveToVariant": bool(records) and not any(others for _, _, _, others in records),
        }
        valid = (conditions["uniqueDesignator"] and conditions["inBasisBom"] and
                 conditions["inEffectiveBom"] is False and conditions["evarOverride"] and conditions["exclusiveToVariant"])
        preview.append({
            "actionId": action["actionId"], "designator": ref, "componentId": component_id,
            "preconditions": conditions, "valid": valid,
            "records": [{"document": key, "line": index + 1, "before": data, "after": None,
                         "otherVariants": sorted(others)} for index, key, data, others in records],
        })
        if valid:
            selected.update(index for index, _, _, _ in records)
    return preview, selected


def _publish_staged_dir(copy: Path, out: Path) -> None:
    try:
        copy.rename(out)
        return
    except FileExistsError:
        # On Windows, os.rename cannot replace an existing empty directory.
        if not out.is_dir() or out.is_symlink():
            raise EvidenceError("输出目录已存在且不是空目录")
        try:
            out.rmdir()
        except OSError as error:
            raise EvidenceError("输出目录已存在且不是空目录") from error
        try:
            copy.rename(out)
        except OSError:
            out.mkdir(exist_ok=True)
            raise


def fix(project, plan, out, *, schematic=None, approve=False, verify=False,
        eda_cli=None, collector=None):
    result = {"status": "rejected" if approve else "dry-run", "actions": []}
    try:
        if project.is_symlink():
            raise EvidenceError("工程索引不能是符号链接")
        project = project.resolve(strict=True)
        if project.suffix.lower() != ".eprj3" or not project.is_file():
            raise EvidenceError("请选择嘉立创 EDA 的 .eprj3 工程索引")
        root = project.parent
        if out.is_symlink():
            raise EvidenceError("输出目录不能是符号链接")
        out = out.resolve()
        if out == root or root in out.parents or out in root.parents:
            raise EvidenceError("输出目录必须与源工程目录隔离")
        if out.exists() and (not out.is_dir() or any(out.iterdir())):
            raise EvidenceError("输出目录已存在且不是空目录")

        schematic = schematic or plan["schematic"]
        if Path(schematic).name != schematic or schematic in ("", ".", ".."):
            raise EvidenceError("原理图名称无效")
        actions = plan_actions(plan, project, schematic)
        original = project_digest(root)
        result["sourceSha256Before"] = original["sha256"]
        index = json.loads(project.read_text(encoding="utf-8-sig"), object_pairs_hook=unique_object)
        if index.get("format") != "folder":
            raise EvidenceError("当前修复仅支持目录格式的 .eprj3 工程")
        evar, schematic_id, page_id, refs = component_index(project, index, schematic)
        relative_evar = evar.relative_to(root).as_posix()
        raw = evar.read_bytes()
        variant_id, active = variant_records(log_documents(raw), plan["variant"], schematic_id, page_id)
        preview, selected = patch_preview(actions, refs, active)
        valid = all(item["valid"] for item in preview)
        result.update(actions=preview, preconditionsPassed=valid, variant=plan["variant"], evar=relative_evar)
        if not valid:
            result["message"] = "一项或多项修复前置条件未满足。"
        if not approve or not valid:
            return result

        if verify:
            before = collector(project, schematic, variant_id, eda_cli)
            basis, effective = bom_items(before["basisBom"]), bom_items(before["effectiveBom"])
            if any(action["designator"] not in basis or action["designator"] in effective for action in actions):
                raise EvidenceError("EDA 导出 BOM 与计划的装配前置条件不符")

        patched = b"".join(line for index, line in enumerate(raw.splitlines(keepends=True)) if index not in selected)
        out.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=".pcb-doctor-", dir=out.parent) as staging:
            copy = Path(staging) / "project"
            shutil.copytree(root, copy, symlinks=True)
            if project_digest(copy) != original:
                raise EvidenceError("复制过程中源工程文件发生变化")
            destination = copy / relative_evar
            destination.write_bytes(patched)
            _, remaining = variant_records(log_documents(destination.read_bytes()), variant_id, schematic_id, page_id)
            changed_components = {item["componentId"] for item in preview}
            # Compare payloads and group identity; removing lines shifts their offsets.
            expected = {key: [record[1:] for record in value] for key, value in active.items()
                        if key not in changed_components}
            actual = {key: [record[1:] for record in value] for key, value in remaining.items()}
            if actual != expected:
                raise EvidenceError("写入后的变体记录与计划不符")

            if verify:
                from .diff import compare
                from .rules import audit

                after = collector(copy / project.name, schematic, variant_id, eda_cli)
                report = audit(after)
                difference = compare(before, after)
                intended = sorted(action["designator"] for action in actions)
                if (not difference["netlistUnchanged"] or difference["unrelatedChanges"]
                        or difference["bomDiff"]["added"] != intended):
                    raise EvidenceError("EDA 重新取证的网表或 BOM 变化超出修复计划")
                result.update(evidence=after, report=report, diff=difference)

            output = project_digest(copy)
            expected_files = dict(original["files"])
            expected_files[relative_evar] = hashlib.sha256(patched).hexdigest()
            if output["files"] != expected_files or output["directories"] != original["directories"]:
                raise EvidenceError("隔离工程出现计划之外的文件变更")
            source_after = project_digest(root)
            result.update(sourceSha256After=source_after["sha256"], sourceUnchanged=source_after == original)
            if source_after != original:
                raise EvidenceError("修复期间源工程发生变化")
            _publish_staged_dir(copy, out)
        result.update(status=result["report"]["status"] if verify else "pass",
                      outputProject=str(out / project.name), outputSha256=output["sha256"],
                      changedFiles=[relative_evar], verification="eda" if verify else "offline")
    except INPUT_ERRORS as error:
        result.update(preconditionsPassed=result.get("preconditionsPassed", False), message=str(error))
    return result
