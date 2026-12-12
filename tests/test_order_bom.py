import codecs
import csv
import io
import json
import unittest
from pathlib import Path

from pcb_doctor.order_bom import check_order_bom


DEMO = Path(__file__).resolve().parents[1] / "examples" / "demo-board"


def snapshot(name="basis"):
    return json.loads((DEMO / f"{name}.json").read_text(encoding="utf-8"))


def upload(name="basis"):
    return (DEMO / f"bom-{name}.csv").read_bytes()


def split_rows():
    reader = csv.DictReader(io.StringIO(upload().decode()), delimiter="\t")
    rows = []
    for row in reader:
        for ref in row["Designator"].split(","):
            rows.append(dict(row, Designator=ref, Quantity="1"))
    return rows


def csv_text(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=list(rows[0]))
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


class OrderBomTests(unittest.TestCase):
    def test_non_procurement_mark_requires_matching_pcb_and_no_material(self):
        rows = split_rows()
        mark = dict.fromkeys(rows[0], "")
        mark.update(Designator="U42", Quantity="1", Footprint="JLC-QRCODE-5x5")
        pcb = {"components": {"U42": {"padCount": 0, "pads": {}, "uniqueId": "",
                                      "footprintName": mark["Footprint"]}}}

        def compare(**fields):
            return check_order_bom(snapshot(), csv_text(rows + [dict(mark, **fields)]).encode(), pcb_data=pcb)

        result = compare()
        self.assertEqual(result["status"], "pass")
        self.assertEqual(result["checks"][0]["id"], "ORDER-BOM-MARK-U42")
        self.assertEqual(result["checks"][-1]["evidence"]["comparedRefs"], 13)
        for change in ({"Value": "1k"}, {"Manufacturer Part": "part"}, {"Supplier Part": "C1"}, {"Footprint": "R0603"}):
            with self.subTest(change=change):
                self.assertEqual(compare(**change)["status"], "fail")
        pcb["components"]["U42"]["padCount"] = 2
        self.assertEqual(compare()["status"], "fail")

    def test_real_exports_and_both_wrong_variants(self):
        for name, count in (("basis", 13), ("r2-dnp", 12)):
            result = check_order_bom(snapshot(name), upload(name))
            self.assertEqual(result["status"], "pass")
            self.assertEqual(result["checks"][0]["evidence"]["comparedRefs"], count)

        for evidence_name, file_name, kind in (("basis", "r2-dnp", "MISSING"), ("r2-dnp", "basis", "EXTRA")):
            result = check_order_bom(snapshot(evidence_name), upload(file_name))
            self.assertEqual(result["status"], "fail")
            check, = result["checks"]
            self.assertEqual(set(check), {"id", "ruleId", "category", "title", "status", "severity",
                                          "target", "message", "evidence", "standardRef", "fixable", "fixHint"})
            self.assertEqual(check["ruleId"], f"R-ORDER-BOM-{kind}")
            self.assertEqual(check["id"], f"ORDER-BOM-{kind}-R2")
            self.assertEqual(check["target"]["designator"], "R2")
            if kind == "MISSING":
                self.assertEqual(check["evidence"]["source"], "expected-only")
                self.assertNotIn("line", check["evidence"])
            else:
                self.assertEqual(check["evidence"]["line"], 8)

    def test_split_sort_and_encodings(self):
        reordered = csv_text(split_rows()[::-1])
        for encoding, prefix in (("utf-8", b""), ("utf-8-sig", b""),
                                 ("utf-16-le", codecs.BOM_UTF16_LE), ("utf-16-be", codecs.BOM_UTF16_BE)):
            with self.subTest(encoding=encoding):
                self.assertEqual(check_order_bom(snapshot(), prefix + reordered.encode(encoding))["status"], "pass")

    def test_match_declares_the_compared_fields(self):
        rows = split_rows()
        rows[0].update(Manufacturer="Other display name", Comment="free text")
        result = check_order_bom(snapshot(), csv_text(rows).encode())
        self.assertEqual(result["status"], "pass")
        check, = result["checks"]
        self.assertEqual(check["evidence"]["comparedFields"], ["Value", "Footprint", "Manufacturer Part", "Supplier Part"])
        self.assertIn("Manufacturer Part", check["message"])

    def test_differences_have_distinct_ids_and_physical_line_numbers(self):
        rows = split_rows()
        rows[0]["Comment"] = 'comment with a comma, quote " and\r\nsecond line'
        rows[1]["Designator"] = "C99"
        fields = ["Value", "Footprint", "Manufacturer Part", "Supplier Part"]
        original = rows[2].copy()
        rows[2].update(dict.fromkeys(fields, "changed"))
        # Header line 1, empty line 2, first record spans lines 3–4.
        raw = csv_text(rows).replace("\r\n", "\r\n\r\n", 1)
        result = check_order_bom(snapshot(), raw.encode())
        self.assertEqual(result["status"], "fail")
        checks = {item["id"]: item["evidence"] for item in result["checks"]}
        self.assertEqual(len(result["checks"]), 3)
        self.assertEqual(checks["ORDER-BOM-EXTRA-C99"]["line"], 5)
        self.assertEqual(checks["ORDER-BOM-MISSING-C3"]["source"], "expected-only")
        drift = checks["ORDER-BOM-DRIFT-C2"]
        self.assertEqual(drift["line"], 6)
        self.assertEqual(drift["differences"], {k: {"expected": original[k], "actual": "changed"} for k in fields})

    def test_invalid_file_is_unknown(self):
        good = upload()
        for raw in (None, b"", b"\xff", b"\xff\xfe\x00", b"parts,qty\nR1,1", good.replace(b"Value", b"Value\tValue", 1),
                    good.replace(b"Comment", b" value ", 1), good.replace(b"R1,R2", b"R1,R1"),
                    good.replace(b"R1,R2", b"R1,r1"), good.replace(b"R1,R2", b"R1"),
                    good.replace(b"Quantity", b"DNP"), good.replace(b"\t10uF", b'\t"10uF', 1),
                    good + b"\x00"):
            with self.subTest(raw=str(raw)[:40]):
                result = check_order_bom(snapshot(), raw)
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["checks"][0]["ruleId"], "R-ORDER-BOM-FILE")

    def test_netlist_excludes_a_bom_part(self):
        evidence = snapshot()
        part = next(comp for comp in evidence["netlist"]["components"].values()
                    if comp["props"]["Designator"] == "R2")
        part["props"]["Add into BOM"] = "no"
        result = check_order_bom(evidence, upload())
        self.assertEqual(result["status"], "unknown")
        self.assertIn("R2", result["checks"][0]["message"])

    def test_invalid_evidence_precedes_file_verdict(self):
        valid = snapshot("r2-dnp")
        for evidence in (None, {}, dict(valid, schema="wrong"), dict(valid, variant={"text": "R2-DNP"}),
                         dict(valid, variant={"value": "basis", "text": "Basis"}),
                         dict(valid, effectiveBom="", expectedBom=valid["effectiveBom"]),
                         dict(valid, bomSource="expected-bom"), dict(valid, effectiveBom=valid["basisBom"]),
                         dict(valid, effectiveBom=valid["effectiveBom"].replace("Comment", "Value", 1)),
                         dict(valid, effectiveBom=valid["effectiveBom"].replace("C15850", "C99999")),
                         dict(valid, omittedRefs=["R2", "R2"]), dict(valid, omittedRefs=[]),
                         dict(valid, netlist={"version": "2.0.0", "components": {}})):
            with self.subTest(keys=list(evidence or {})):
                result = check_order_bom(evidence, b"")
                self.assertEqual(result["status"], "unknown")
                self.assertEqual(result["checks"][0]["ruleId"], "R-ORDER-BOM-EVIDENCE")
