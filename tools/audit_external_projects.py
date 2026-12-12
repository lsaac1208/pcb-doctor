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


def discover_projects(paths):
    """Return ``*.eprj3`` files in deterministic path order."""
    found = []
    missing = []
    for raw in paths:
        path = Path(raw)
        if not path.exists():
            missing.append(path)
            continue
        if path.is_file():
            if path.suffix.lower() == ".eprj3":
                found.append(path.resolve())
            continue
        for dirpath, dirnames, filenames in os.walk(path):
            dirnames[:] = sorted(name for name in dirnames if name != ".git")
            for name in sorted(filenames):
                if name.lower().endswith(".eprj3"):
                    found.append(Path(dirpath, name).resolve())
    unique = sorted(set(found), key=lambda item: str(item))
    return unique, missing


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


def audit_project(project, pcb_name=None):
    """Inspect one ``.eprj3``. Errors stay on the row; they do not abort the batch."""
    label = str(project) if pcb_name is None else f"{project}#{pcb_name}"
    row = _blank_row(label)
    started = time.perf_counter()
    try:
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
        parse_started = time.perf_counter()
        parsed_again = parse_epcb2(parsed["pcbFile"])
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
    projects, missing = discover_projects(paths)
    rows = []
    for path in missing:
        row = _blank_row(path)
        row["error"] = "路径不存在"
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
    Path(destination).write_text(text, encoding="utf-8")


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
    markdown = render_markdown(rows)
    document = render_json(rows)
    if args.json is None and args.md is None:
        _write_output(markdown, "-")
    else:
        _write_output(document, args.json)
        _write_output(markdown, args.md)
    return 0 if all(row["ok"] for row in rows) else 1


if __name__ == "__main__":
    sys.exit(main())
