"""Deterministic differences across audits and EasyEDA evidence snapshots."""

from . import EvidenceError, bom_items
from .repair import INPUT_ERRORS
from .rules import REPORT_SCHEMA, audit


DIFF_SCHEMA = "pcb-doctor/diff/v1"


def same_netlist(before, after):
    # EasyEDA assigns a new projectId when collect opens its disposable copy.
    return (isinstance(before, dict) and isinstance(after, dict)
            and {k: v for k, v in before.items() if k != "projectId"}
            == {k: v for k, v in after.items() if k != "projectId"})


def snapshot(data, connector, ground):
    if not isinstance(data, dict):
        raise EvidenceError("差分输入必须是证据或审查报告对象。")
    report = data if data.get("schema") == REPORT_SCHEMA else audit(data, connector, ground)
    variant_check = next((item for item in report["checks"] if item["ruleId"] == "R-EVAR-DIFF"), None)
    omitted = data.get("omittedRefs", variant_check["evidence"].get("omittedRefs", []) if variant_check else [])
    summary = {key: report[key] for key in ("status", "healthScore", "variant")}
    summary["omittedRefs"] = sorted(set(omitted)) if isinstance(omitted, list) and all(
        isinstance(ref, str) for ref in omitted) else []
    return report, summary


def compare(before, after, connector=None, ground="GND"):
    before_report, before_summary = snapshot(before, connector, ground)
    after_report, after_summary = snapshot(after, connector, ground)
    old_checks = {item["id"]: item for item in before_report["checks"]}
    new_checks = {item["id"]: item for item in after_report["checks"]}
    unrelated = []
    for key in ("project", "schematic"):
        if before_report[key] != after_report[key]:
            unrelated.append(key)

    has_netlists = isinstance(before.get("netlist"), dict) and isinstance(after.get("netlist"), dict)
    netlist_unchanged = same_netlist(before.get("netlist"), after.get("netlist"))
    old_variant, new_variant = before.get("variant"), after.get("variant")
    if isinstance(old_variant, dict) and isinstance(new_variant, dict):
        ids = {old_variant.get("value"), new_variant.get("value")}
        if len(ids) == 2 and "basis" not in ids:
            unrelated.append("variant")
    if not netlist_unchanged:
        unrelated.append("netlist" if has_netlists else "netlist-evidence-missing")

    added, removed, changed = [], [], []
    restored = set(before_summary["omittedRefs"]) - set(after_summary["omittedRefs"])
    try:
        old_basis, new_basis = bom_items(before.get("basisBom")), bom_items(after.get("basisBom"))
        old_bom, new_bom = bom_items(before.get("effectiveBom")), bom_items(after.get("effectiveBom"))
    except INPUT_ERRORS:
        unrelated.append("bom-evidence-missing-or-invalid")
    else:
        if old_basis != new_basis:
            unrelated.append("basisBom")
        added = sorted(new_bom.keys() - old_bom.keys())
        removed = sorted(old_bom.keys() - new_bom.keys())
        changed = sorted(ref for ref in old_bom.keys() & new_bom.keys() if old_bom[ref] != new_bom[ref])
        expected = {ref for ref in restored if ref in old_basis and new_bom.get(ref) == old_basis[ref]}
        unrelated.extend(f"bom-added:{ref}" for ref in sorted(set(added) - expected))
        unrelated.extend(f"bom-removed:{ref}" for ref in removed)
        unrelated.extend(f"bom-changed:{ref}" for ref in changed)
        unrelated.extend(f"omission-removed-without-restoration:{ref}" for ref in sorted(restored - set(added)))
    unrelated.extend(f"omission-added:{ref}" for ref in sorted(
        set(after_summary["omittedRefs"]) - set(before_summary["omittedRefs"])))

    transitions = []
    for identifier in sorted(old_checks.keys() | new_checks.keys()):
        old, new = old_checks.get(identifier), new_checks.get(identifier)
        was, now = old["status"] if old else None, new["status"] if new else None
        if was == now:
            continue
        item = new or old
        transitions.append({"id": identifier, "ruleId": item["ruleId"],
                            "from": was, "to": now, "title": item["title"]})
        related = item["target"].get("designator") in restored or bool(
            set(item["evidence"].get("capacitors", [])) & restored)
        if now != "pass" or (not related and item["ruleId"] != "R-EVAR-DIFF"):
            unrelated.append(f"check:{identifier}")

    return {
        "schema": DIFF_SCHEMA, "before": before_summary, "after": after_summary,
        "scoreDelta": after_summary["healthScore"] - before_summary["healthScore"],
        "netlistUnchanged": netlist_unchanged,
        "bomDiff": {"added": added, "removed": removed, "changed": changed},
        "checkTransitions": transitions, "unrelatedChanges": unrelated,
        "verifiedClean": netlist_unchanged and not unrelated and before_summary["status"] != "unknown"
        and after_summary["status"] == "pass",
    }
