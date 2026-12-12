"""Offline batch audit of EasyEDA Pro folder projects.

Discovers ``*.eprj3`` indexes, times ``parse_epcb2``, and records
``inspect_project_pcb`` metrics. A skeleton or unsupported project is reported
and the rest of the batch continues.
"""

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from pcb_doctor import EvidenceError  # noqa: E402
from pcb_doctor.pcb_sync import inspect_project_pcb, is_process_mark, parse_epcb2  # noqa: E402


METRIC_FIELDS = (
    "componentCount",
    "indexedComponents",
    "padNetCount",
    "netCount",
    "layerCount",
    "duplicateDesignators",
    "processMarkCount",
    "innerCopperLayers",
    "pcbUuid",
    "outlinePresent",
    "viaCount",
)


_MACOS_ROOT_SYMLINKS = {Path("/tmp"), Path("/var"), Path("/etc")} if sys.platform == "darwin" else set()


def _has_user_symlink(path: Path) -> bool:
    raw = Path(path)
    parts = raw.parts[1:] if raw.is_absolute() else raw.parts
    current = Path(raw.anchor) if raw.is_absolute() else Path(os.path.abspath(os.fspath(Path.cwd())))
    if not raw.is_absolute():
        probe = current
        while probe.parent != probe:
            if probe not in _MACOS_ROOT_SYMLINKS and probe.is_symlink():
                return True
            probe = probe.parent
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            current = current.parent
            continue
        current = current / part
        if current not in _MACOS_ROOT_SYMLINKS and current.is_symlink():
            return True
    return False


def _is_within(child: Path, parent: Path) -> bool:
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def _discover(paths):
    """Return discovered ``*.eprj3`` files plus ``(path, reason)`` rejections."""
    found = []
    rejected = []
    for raw in paths:
        path = Path(raw)
        if path.is_symlink() or _has_user_symlink(path):
            rejected.append((path, "拒绝跟随符号链接"))
            continue
        if not os.path.lexists(path):
            rejected.append((path, "路径不存在"))
            continue
        if path.is_file():
            if path.suffix.lower() != ".eprj3":
                rejected.append((path, "不是有效的 .eprj3 工程索引或目录"))
                continue
            found.append(path.resolve())
            continue
        if not path.is_dir():
            rejected.append((path, "不是有效的 .eprj3 工程索引或目录"))
            continue
        root_resolved = path.resolve()
        for dirpath, dirnames, filenames in os.walk(path, followlinks=False):
            kept_dirs = []
            for name in sorted(dirnames):
                if name == ".git":
                    continue
                subdir = Path(dirpath, name)
                if subdir.is_symlink():
                    rejected.append((subdir, "符号链接目录被拒绝"))
                    continue
                kept_dirs.append(name)
            dirnames[:] = kept_dirs
            for name in sorted(filenames):
                if not name.lower().endswith(".eprj3"):
                    continue
                candidate = Path(dirpath, name)
                if candidate.is_symlink():
                    rejected.append((candidate, "符号链接工程文件被拒绝"))
                    continue
                resolved = candidate.resolve()
                if not _is_within(resolved, root_resolved):
                    rejected.append((candidate, "越界工程路径被拒绝"))
                    continue
                found.append(resolved)
    unique = sorted(set(found), key=lambda item: str(item))
    return unique, rejected


def discover_projects(paths):
    """Return ``*.eprj3`` files in deterministic path order."""
    unique, rejected = _discover(paths)
    return unique, [path for path, _ in rejected]


def _empty_metrics():
    return {field: None for field in METRIC_FIELDS}


def _metrics_from_parsed(parsed):
    components = parsed.get("components") or {}
    marks = [ref for ref, component in components.items() if is_process_mark(ref, component)]
    layers = parsed.get("layers") or {}
    return {
        "componentCount": parsed.get("componentCount"),
        "indexedComponents": len(components),
        "padNetCount": parsed.get("padNetCount"),
        "netCount": len(parsed.get("nets") or []),
        "layerCount": len(layers),
        "duplicateDesignators": list(parsed.get("duplicateDesignators") or []),
        "processMarkCount": len(marks),
        "innerCopperLayers": parsed.get("innerCopperLayers"),
        "pcbUuid": parsed.get("pcbUuid"),
        "outlinePresent": bool(parsed.get("outlinePaths")),
        "viaCount": len(parsed.get("vias") or []),
        "processMarks": marks,
        "pcbFile": parsed.get("pcbFile"),
    }


def _blank_row(project):
    return {
        "project": str(project),
        "ok": False,
        "error": None,
        "inspectSeconds": None,
        "epcb2ParseSeconds": None,
        **_empty_metrics(),
        "processMarks": [],
        "pcbFile": None,
    }


def _pcb_titles(project):
    """List PCB titles when the index contains more than one board."""
    try:
        index = json.loads(Path(project).read_text(encoding="utf-8-sig"))
        pcbs = index.get("profile", {}).get("pcbs", {})
    except (OSError, UnicodeError, json.JSONDecodeError, AttributeError, TypeError):
        pcbs = {}
    titles = []
    if isinstance(pcbs, dict):
        for entry in pcbs.values():
            title = entry.get("title") if isinstance(entry, dict) else None
            if isinstance(title, str) and title.strip() and Path(title).name == title:
                titles.append(title)
    if not titles:
        directory = Path(project).parent / "pcb"
        titles = [path.stem for path in sorted(directory.glob("*.epcb2")) if path.is_file()]
    return titles


def _check_project_paths(project: Path):
    if project.is_symlink() or _has_user_symlink(project):
        raise EvidenceError(f"拒绝跟随符号链接工程文件：{project}")
    project_root = project.parent
    if project_root.is_symlink() or _has_user_symlink(project_root):
        raise EvidenceError(f"拒绝跟随符号链接工程目录：{project_root}")
    root_resolved = project_root.resolve()
    pcb_dir = project_root / "pcb"
    if pcb_dir.is_symlink():
        raise EvidenceError(f"拒绝跟随符号链接 PCB 目录：{pcb_dir}")
    if pcb_dir.is_dir():
        for entry in sorted(pcb_dir.iterdir()):
            if entry.suffix.lower() == ".epcb2":
                if entry.is_symlink() or not _is_within(entry.resolve(), root_resolved):
                    raise EvidenceError(f"拒绝跟随符号链接或越界 PCB 文件：{entry}")


def audit_project(project, pcb_name=None):
    """Inspect one ``.eprj3``. Errors stay on the row; they do not abort the batch."""
    label = str(project) if pcb_name is None else f"{project}#{pcb_name}"
    row = _blank_row(label)
    started = time.perf_counter()
    try:
        _check_project_paths(Path(project))
        parsed = inspect_project_pcb(project, pcb_name)
    except EvidenceError as error:
        row["inspectSeconds"] = round(time.perf_counter() - started, 6)
        row["error"] = str(error)
        return row
    except Exception as error:
        row["inspectSeconds"] = round(time.perf_counter() - started, 6)
        row["error"] = f"{type(error).__name__}: {error}"
        return row
    row["inspectSeconds"] = round(time.perf_counter() - started, 6)
    try:
        pcb_path = Path(parsed["pcbFile"])
        if pcb_path.is_symlink() or not _is_within(pcb_path.resolve(), Path(project).parent.resolve()):
            raise EvidenceError(f"拒绝跟随符号链接或越界 PCB 文件：{pcb_path}")
        parse_started = time.perf_counter()
        parsed_again = parse_epcb2(pcb_path)
        row["epcb2ParseSeconds"] = round(time.perf_counter() - parse_started, 6)
        parsed = parsed_again
    except EvidenceError as error:
        row["error"] = str(error)
        return row
    except Exception as error:
        row["error"] = f"{type(error).__name__}: {error}"
        return row
    row.update(_metrics_from_parsed(parsed))
    row["ok"] = True
    return row


def audit_projects(project):
    """Audit one index. A multi-board project is split per PCB title instead of aborting."""
    row = audit_project(project)
    if row["ok"] or not row["error"] or "无法唯一定位" not in row["error"]:
        return [row]
    titles = _pcb_titles(project)
    if len(titles) < 2:
        return [row]
    return [audit_project(project, title) for title in titles]


def audit_paths(paths):
    projects, rejected = _discover(paths)
    rows = []
    for path, reason in rejected:
        row = _blank_row(path)
        row["error"] = reason
        rows.append(row)
    for project in projects:
        rows.extend(audit_projects(project))
    rows.sort(key=lambda row: row["project"])
    return rows


def _cell(value):
    if value is None:
        return ""
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return "、".join(str(item) for item in value)
    return str(value).replace("|", "\\|").replace("\n", " ")


def render_markdown(rows):
    ok = sum(1 for row in rows if row["ok"])
    lines = [
        "# EasyEDA Pro 外部工程审计",
        "",
        f"共 {len(rows)} 个工程，成功 {ok}，失败 {len(rows) - ok}。",
        "",
        "| 工程 | 状态 | componentCount | indexedComponents | padNetCount | netCount | layerCount | viaCount | outline | duplicateDesignators | processMarkCount | innerCopperLayers | pcbUuid | inspectSeconds | epcb2ParseSeconds | 错误 |",
        "| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: | --- | --- | ---: | ---: | --- |",
    ]
    for row in rows:
        lines.append("| " + " | ".join((
            f"`{_cell(row['project'])}`",
            "ok" if row["ok"] else "fail",
            _cell(row["componentCount"]),
            _cell(row["indexedComponents"]),
            _cell(row["padNetCount"]),
            _cell(row["netCount"]),
            _cell(row["layerCount"]),
            _cell(row["viaCount"]),
            _cell(row["outlinePresent"]),
            _cell(row["duplicateDesignators"]),
            _cell(row["processMarkCount"]),
            _cell(row["innerCopperLayers"]),
            _cell(row["pcbUuid"]),
            _cell(row["inspectSeconds"]),
            _cell(row["epcb2ParseSeconds"]),
            _cell(row["error"]),
        )) + " |")
    lines.append("")
    return "\n".join(lines)


def render_json(rows):
    payload = {
        "tool": "audit_external_projects",
        "summary": {
            "count": len(rows),
            "ok": sum(1 for row in rows if row["ok"]),
            "failed": sum(1 for row in rows if not row["ok"]),
        },
        "projects": rows,
    }
    return json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _write_output(text, destination):
    if destination is None:
        return
    if destination == "-":
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
        return
    dest = Path(destination)
    if dest.is_symlink() or _has_user_symlink(dest):
        raise EvidenceError(f"拒绝写入符号链接输出路径：{dest}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if _has_user_symlink(dest.parent):
        raise EvidenceError(f"拒绝写入符号链接目录：{dest.parent}")
    resolved_parent = dest.parent.resolve()
    resolved_target = resolved_parent / dest.name
    if resolved_target.is_symlink():
        raise EvidenceError(f"拒绝写入符号链接输出路径：{dest}")
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=str(resolved_parent), prefix=f".{dest.name}.", delete=False,
        ) as handle:
            tmp_path = Path(handle.name)
            handle.write(text)
        os.replace(tmp_path, resolved_target)
        tmp_path = None
    finally:
        if tmp_path is not None and tmp_path.exists():
            tmp_path.unlink(missing_ok=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description="离线批量审计嘉立创 EDA 专业版 .eprj3 工程")
    parser.add_argument("paths", nargs="*", help="目录或 .eprj3 文件")
    parser.add_argument("--repo-root", action="append", default=[], help="额外的仓库根目录，可重复")
    parser.add_argument("--json", nargs="?", const="-", metavar="FILE", help="写出 JSON；省略路径则打印到标准输出")
    parser.add_argument("--md", nargs="?", const="-", metavar="FILE", help="写出 Markdown 表；省略路径则打印到标准输出")
    args = parser.parse_args(argv)
    targets = [*args.paths, *args.repo_root]
    if not targets:
        parser.error("请至少提供一个目录、.eprj3 文件或 --repo-root")
    rows = audit_paths(targets)
    if not rows:
        sys.stderr.write("未发现任何 .eprj3 工程文件。\n")
        return 1
    markdown = render_markdown(rows)
    document = render_json(rows)
    try:
        if args.json is None and args.md is None:
            _write_output(markdown, "-")
        else:
            _write_output(document, args.json)
            _write_output(markdown, args.md)
    except (EvidenceError, OSError) as error:
        sys.stderr.write(f"{error}\n")
        return 1
    return 0 if all(row["ok"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
