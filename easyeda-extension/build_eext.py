#!/usr/bin/env python3
"""Pack the PCB Doctor EasyEDA Pro extension into a deterministic .eext zip."""

import argparse
import json
import re
import struct
import sys
import zipfile
from pathlib import Path


REQUIRED_FIELDS = (
    "name",
    "uuid",
    "displayName",
    "version",
    "publisher",
    "engines",
    "license",
    "categories",
    "entry",
    "images",
    "homepage",
    "headerMenus",
)
MENU_ITEMS = (
    ("quickAudit", "一键首板快速体检"),
    ("orderCheck", "核对发单混包"),
    ("exportSnapshot", "导出取证快照 JSON（供 CLI / MCP 复验）"),
    ("about", "关于 PCB Doctor"),
)
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
ZIP_TIME = (2026, 12, 4, 0, 0, 0)
PACK_FILES = ("extension.json", "README.md", "dist/index.js", "images/logo.png")


# openIFrame loads a package entry. Keep dynamic HTML in memory and isolated
# from the extension API with a sandboxed, opaque-origin child frame.
REPORT_VIEWER = """<!doctype html>
<html lang="zh-CN"><meta charset="utf-8"><title>PCB Doctor · 离线报告</title>
<style>body{margin:0}iframe{border:0;width:100vw;height:100vh;display:block}</style>
<body><iframe title="PCB Doctor" sandbox="allow-scripts"></iframe>
<script>
eda.sys_MessageBus.subscribeOnce('pcb-doctor:report', function (html) {
  document.querySelector('iframe').srcdoc = html;
});
eda.sys_MessageBus.publish('pcb-doctor:ready', true);
</script></body></html>
"""


def _fail(message):
    return message


def load_manifest(root):
    path = root / "extension.json"
    if not path.is_file():
        return None, [_fail("缺少 extension.json")]
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return None, [_fail(f"extension.json 无法解析：{error}")]
    if not isinstance(manifest, dict):
        return None, [_fail("extension.json 必须是对象")]
    return manifest, []


def entry_path(root, entry):
    if not isinstance(entry, str) or not entry.startswith("./"):
        return None
    relative = Path(entry[2:])
    if relative.is_absolute() or ".." in relative.parts:
        return None
    return root / relative.with_suffix(".js")


def logo_path(root, images):
    if not isinstance(images, dict):
        return None
    logo = images.get("logo")
    if not isinstance(logo, str) or not logo.startswith("./"):
        return None
    relative = Path(logo[2:])
    if relative.is_absolute() or ".." in relative.parts:
        return None
    return root / relative


def iter_register_fns(manifest):
    menus = manifest.get("headerMenus")
    if not isinstance(menus, dict):
        return
    for groups in menus.values():
        if not isinstance(groups, list):
            continue
        for group in groups:
            if not isinstance(group, dict):
                continue
            items = group.get("menuItems")
            if not isinstance(items, list):
                continue
            for item in items:
                if isinstance(item, dict) and isinstance(item.get("registerFn"), str):
                    yield item["registerFn"]


def exported_functions(source):
    declared = set(re.findall(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", source))
    assigned = set(re.findall(r"\b([A-Za-z_$][\w$]*)\s*:\s*\1\b", source))
    return declared & assigned


def validate_menu(manifest, editor):
    errors = []
    menus = manifest.get("headerMenus")
    if not isinstance(menus, dict):
        return [f"headerMenus.{editor} 缺少菜单"]
    groups = menus.get(editor)
    if not isinstance(groups, list) or not groups:
        return [f"headerMenus.{editor} 缺少菜单"]
    matched = [
        group for group in groups
        if isinstance(group, dict) and group.get("title") == "PCB Doctor"
    ]
    if len(matched) != 1:
        return [f"headerMenus.{editor} 必须有且仅有一个标题为 PCB Doctor 的菜单"]
    items = matched[0].get("menuItems")
    if not isinstance(items, list) or len(items) != len(MENU_ITEMS):
        return [f"headerMenus.{editor} 的 PCB Doctor 菜单必须包含 {len(MENU_ITEMS)} 个菜单项"]
    for item, (register_fn, title) in zip(items, MENU_ITEMS):
        if not isinstance(item, dict):
            errors.append(f"{editor} 菜单项格式无效")
            continue
        if item.get("id") != register_fn or item.get("registerFn") != register_fn or item.get("title") != title:
            errors.append(f"{editor} 菜单项必须是 {register_fn} / {title}")
    return errors


def validate(root):
    root = Path(root)
    manifest, errors = load_manifest(root)
    if manifest is None:
        return errors
    for field in REQUIRED_FIELDS:
        if field not in manifest or manifest[field] in ("", None, {}):
            errors.append(f"extension.json 缺少必填字段 {field}")
    uuid = manifest.get("uuid")
    if not isinstance(uuid, str) or not re.fullmatch(r"[0-9a-fA-F]{32}", uuid):
        errors.append("uuid 必须是 32 位十六进制")
    engines = manifest.get("engines")
    if not isinstance(engines, dict) or not isinstance(engines.get("eda"), str) or not engines.get("eda"):
        errors.append("engines.eda 必须是非空字符串")
    if manifest.get("entry") != "./dist/index":
        errors.append("entry 必须是 ./dist/index")
    script = entry_path(root, manifest.get("entry"))
    if script is None or not script.is_file():
        errors.append("entry 指向的 dist/index.js 不存在")
        source = ""
    else:
        source = script.read_text(encoding="utf-8")
    logo = logo_path(root, manifest.get("images"))
    if logo is None or not logo.is_file():
        errors.append("images.logo 指向的 PNG 不存在")
    else:
        data = logo.read_bytes()
        if not data.startswith(PNG_MAGIC) or len(data) < 24:
            errors.append("images/logo.png 不是合法 PNG")
        else:
            width, height = struct.unpack(">II", data[16:24])
            if (width, height) != (64, 64):
                errors.append(f"images/logo.png 尺寸应为 64×64，实际为 {width}×{height}")
    if not (root / "README.md").is_file():
        errors.append("缺少 README.md")
    errors.extend(validate_menu(manifest, "sch"))
    errors.extend(validate_menu(manifest, "pcb"))
    exports = exported_functions(source)
    register_fns = list(dict.fromkeys(iter_register_fns(manifest)))
    if not register_fns:
        errors.append("headerMenus 没有 registerFn")
    for name in register_fns:
        if name not in exports:
            errors.append(f"registerFn {name} 没有在 dist/index.js 中导出")
    return errors


def _zip_info(name, directory=False):
    info = zipfile.ZipInfo(name, ZIP_TIME)
    info.create_system = 3
    info.compress_type = zipfile.ZIP_STORED if directory else zipfile.ZIP_DEFLATED
    info.external_attr = (0o40755 if directory else 0o100644) << 16
    return info


def pack(root, destination):
    root = Path(root)
    destination = Path(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    directories = ("dist/", "images/")
    with zipfile.ZipFile(destination, "w") as archive:
        for name in directories:
            archive.writestr(_zip_info(name, directory=True), b"")
        archive.writestr(_zip_info("report.html"), REPORT_VIEWER.encode("utf-8"))
        for name in PACK_FILES:
            payload = (root / name).read_bytes()
            archive.writestr(_zip_info(name), payload)
    return destination


def main(argv=None):
    parser = argparse.ArgumentParser(description="把 PCB Doctor 嘉立创扩展打包为 .eext")
    parser.add_argument("--out", required=True, type=Path, help="输出的 .eext 路径，不写入仓库")
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parent)
    args = parser.parse_args(argv)
    errors = validate(args.root)
    if errors:
        for error in errors:
            print(error, file=sys.stderr)
        return 2
    pack(args.root, args.out)
    print(args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
