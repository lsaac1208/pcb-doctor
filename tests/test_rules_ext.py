import json
from pathlib import Path
import unittest

from pcb_doctor import bom_items
from pcb_doctor.repair import build_plan
from pcb_doctor.rules import bom_fields, finding, indexed_components
from pcb_doctor.rules_ext import EXT_RULES, extended_checks


EXAMPLES = Path(__file__).resolve().parents[1] / "examples"
I2C = "R-I2C-PULLUP"
XTAL = "R-XTAL-LOAD"
RESET = "R-MCU-RESET"
LED = "R-LED-LIMIT"


def component(ref, terminals, value="", **props):
    return {
        "props": dict({"Designator": ref, "FootprintName": "SMD", "Supplier Part": "C123",
                       "Value": value}, **props),
        "pinInfoMap": {
            str(number): {"name": name, "number": str(number), "net": net}
            for number, (name, net) in enumerate(terminals, 1)
        },
    }


def passive(ref, first, second, value, **props):
    return component(ref, [("1", first), ("2", second)], value, **props)


def i2c_chip(ref="U1", pin_name="I2C1_SDA2", net="BUS_DATA", rail="3V3"):
    return component(ref, [(pin_name, net), ("VDD", rail), ("GND", "GND")])


def mcu(reset_net, reset_name="NRST"):
    return component("U1", [(reset_name, reset_net), ("VDD", "3V3")] +
                     [(f"PA{index}", "") for index in range(10)])


def ch340b(reset_net, **props):
    pin_names = ("GND", "TXD", "RXD", "V3", "UD+", "UD-", "RST#", "NC", "CTS#", "DSR#",
                 "RI#", "DCD#", "DTR#", "RTS#", "NC", "VCC")
    nets = {"GND": "GND", "RST#": reset_net, "VCC": "3V3"}
    return component("U1", [(name, nets.get(name, "")) for name in pin_names], **props)


def run_checks(*parts, dnp=(), omissions=None, drift=None, ground="GND", external_pullups=None):
    components = indexed_components({"components": dict(enumerate(parts))})
    basis = {ref: dict(bom_fields(part["props"]), **{"Manufacturer Part": part["props"].get("Manufacturer Part", "")})
             for ref, part in components.items()}
    if drift:
        ref, changes = drift
        basis[ref].update(changes)
    effective = {ref: fields for ref, fields in basis.items() if ref not in dnp}
    return extended_checks(components, basis, effective, set(dnp if omissions is None else omissions), ground,
                           external_pullups=external_pullups)


class ExtendedChecksTests(unittest.TestCase):
    def assert_verdict(self, item, rule, status, severity, fixable=False):
        self.assertEqual((item["ruleId"], item["status"], item["severity"], item["fixable"]),
                         (rule, status, severity, fixable))
        self.assertEqual(set(item), set(finding("R-USBC-CC", "id", "", "pass", "")))
        self.assertEqual((item["category"], item["standardRef"]), EXT_RULES[rule])
        self.assertEqual(set(item["target"]), {"designator", "pin", "net"})

    def assert_value_source(self, item, source, name):
        self.assertEqual((item["evidence"]["valueSource"], item["evidence"]["lcscPartName"]), (source, name))

    def test_rule_catalog(self):
        self.assertEqual({rule: category for rule, (category, _) in EXT_RULES.items()}, {
            I2C: "i2c-bus", XTAL: "clock-integrity", RESET: "mcu-boot", LED: "led-protection",
            "R-BUS-MODE": "bus-mode",
        })

    def test_multiplexed_imu_requires_correlated_spi_peer_and_distinct_nets(self):
        snapshot = json.loads((EXAMPLES / "badge-firmware/badge-snapshot.json").read_text(encoding="utf-8"))
        parts = indexed_components(snapshot["netlist"])
        imu, host = parts["U5"], parts["U1"]
        results = run_checks(imu, host)
        mode = next(i for i in results if i["ruleId"] == "R-BUS-MODE")
        self.assertEqual(mode["evidence"]["peer"], "U1")
        self.assertFalse(any(i["id"] in ("I2C-PULLUP-IMU_SCK", "I2C-PULLUP-IMU_MOSI") for i in results))
        # A genuine I²C pin from another part on that same net still needs a pull-up.
        mixed = run_checks(imu, host, i2c_chip("U9", "SDA", "IMU_MOSI"))
        self.assertIn("I2C-PULLUP-IMU_MOSI", {i["id"] for i in mixed if i["status"] == "fail"})
        for part, net in ((host, "IMU_MISO"), (imu, "IMU_CS")):
            pin = next(p for p in part["pinInfoMap"].values() if p["net"] == net)
            pin["net"] = "3V3"
            results = run_checks(imu, host)
            pin["net"] = net
            self.assertNotIn("R-BUS-MODE", {c["ruleId"] for c in results})
            self.assertIn("I2C-PULLUP-IMU_MOSI", {i["id"] for i in results})

    def test_all_existing_snapshots_have_no_false_reports(self):
        snapshots = ("usb-c-cc/basis", "usb-c-cc/r2-dnp", "power-mcu/healthy",
                     "power-mcu/faulty", "demo-board/basis", "demo-board/r2-dnp")
        for name in snapshots:
            with self.subTest(snapshot=name):
                snapshot = json.loads((EXAMPLES / f"{name}.json").read_text(encoding="utf-8"))
                results = extended_checks(
                    indexed_components(snapshot["netlist"]), bom_items(snapshot["basisBom"]),
                    bom_items(snapshot["effectiveBom"]), set(snapshot["omittedRefs"]),
                )
                if name.startswith("demo-board/"):
                    self.assertEqual([item["target"]["designator"] for item in results], ["LED1", "LED2"])
                    for item in results:
                        self.assert_verdict(item, LED, "pass", "warning")
                else:
                    self.assertEqual(results, [])

    def test_i2c_bounds_and_deduplication_with_pin_detected_supply(self):
        for value in ("1 kΩ", "22k", "4K7"):
            with self.subTest(value=value):
                first = i2c_chip(pin_name="PB7/SDA", rail="LOGIC_SUPPLY")
                second = i2c_chip("U2", rail="LOGIC_SUPPLY")
                result, = run_checks(second, first, passive("R1", "LOGIC_SUPPLY", "BUS_DATA", value))
                self.assert_verdict(result, I2C, "pass", "critical")
                self.assertEqual(result["target"]["net"], "BUS_DATA")

    def test_i2c_detects_net_names_even_without_named_pins(self):
        chip = i2c_chip(pin_name="P0.2", net="I2C1_SCL")
        result, = run_checks(chip, passive("R1", "I2C1_SCL", "VBUS_5V", "2.2kΩ"))
        self.assert_verdict(result, I2C, "pass", "critical")

    def test_i2c_missing_pullup_on_single_pin_net(self):
        result, = run_checks(i2c_chip(), passive("R1", "BUS_DATA", "GND", "10k"))
        self.assert_verdict(result, I2C, "fail", "critical")

    def test_i2c_skips_unpopulated_bus_and_targets_fitted_chip(self):
        for pin, net in (("SDA", "SDA"), ("P0.2", "I2C1_SDA"), ("SDA", "BUS_DATA")):
            with self.subTest(pin=pin, net=net):
                chip = i2c_chip(pin_name=pin, net=net)
                pull = passive("R1", "3V3", net, "4.7k")
                self.assertEqual(run_checks(chip, pull, dnp=("U1",)), [])
                active = i2c_chip("U2", pin_name=pin, net=net)
                result, = run_checks(chip, active, dnp=("U1",))
                self.assert_verdict(result, I2C, "fail", "critical")
                self.assertEqual(result["target"]["designator"], "U2")

    def test_i2c_checks_equivalent_parallel_resistance(self):
        for count, value, status, severity in ((2, "1k", "fail", "warning"), (2, "2k", "pass", "critical"),
                                               (4, "88k", "pass", "critical"), (2, "50k", "fail", "warning")):
            with self.subTest(value=value, count=count):
                pulls = [passive(f"R{i + 1}", "3V3", "BUS_DATA", value) for i in range(count)]
                result, = run_checks(i2c_chip(), *pulls)
                self.assert_verdict(result, I2C, status, severity)
                if status == "fail":
                    self.assertIn("并联等效阻值超出 1–22 kΩ", result["message"])

    def test_i2c_library_pullups_contribute_to_parallel_resistance_and_repair(self):
        name = "4.7KΩ(4701) ±1% 编带"
        other_name = "1KΩ(1001) ±1% 编带"
        pull = passive("R1", "3V3", "BUS_DATA", "", **{"LCSC Part Name": name, "Supplier Part": "C23162"})
        other = passive("R2", "3V3", "BUS_DATA", "", **{"LCSC Part Name": other_name, "Supplier Part": "C21190"})
        single, = run_checks(i2c_chip(), pull)
        self.assert_verdict(single, I2C, "pass", "critical")
        self.assert_value_source(single, "LCSC Part Name", name)
        parallel, = run_checks(i2c_chip(), pull, other)
        self.assert_verdict(parallel, I2C, "fail", "warning")
        self.assertIn("824.6 Ω", parallel["message"])
        self.assertEqual(parallel["evidence"]["resistorValueSources"], {
            "R1": {"valueSource": "LCSC Part Name", "lcscPartName": name},
            "R2": {"valueSource": "LCSC Part Name", "lcscPartName": other_name},
        })
        dnp, = run_checks(i2c_chip(), pull, dnp=("R1",))
        self.assert_verdict(dnp, I2C, "fail", "critical", fixable=True)
        self.assert_value_source(dnp, "LCSC Part Name", name)

        # Mixed explicit + fallback parallel resistors must not paste R2's source onto top-level R1 evidence.
        explicit = passive("R1", "3V3", "BUS_DATA", "4.7k")
        fallback_r2 = passive("R2", "3V3", "BUS_DATA", "", **{"LCSC Part Name": "10kΩ ±1%"})
        mixed, = run_checks(i2c_chip(), explicit, fallback_r2)
        self.assert_verdict(mixed, I2C, "pass", "critical")
        self.assertEqual(mixed["evidence"]["value"], "4.7k")
        self.assertNotIn("valueSource", mixed["evidence"])
        self.assertNotIn("lcscPartName", mixed["evidence"])
        self.assertEqual(mixed["evidence"]["resistorValueSources"], {
            "R2": {"valueSource": "LCSC Part Name", "lcscPartName": "10kΩ ±1%"},
        })

        # Two high-value pull-ups plus an unknown parallel resistor cannot be proven above 22 kΩ.
        high_mixed, = run_checks(
            i2c_chip(),
            passive("R1", "3V3", "BUS_DATA", "100k"),
            passive("R2", "3V3", "BUS_DATA", "100k"),
            passive("R3", "3V3", "BUS_DATA", "TBD"),
        )
        self.assert_verdict(high_mixed, I2C, "unknown", "critical")

    def test_unverified_library_values_have_actionable_hints(self):
        cases = ((I2C, i2c_chip(), "BUS_DATA", "critical"), (RESET, mcu("RESET"), "RESET", "warning"),
                 (LED, component("LED1", [("A", "LED_A"), ("K", "GND")]), "LED_A", "warning"))
        for rule, device, net, severity in cases:
            for value, name, drift in (
                ("TBD", "4.7kΩ", None), ("DNP", "4.7kΩ", None), ("", "1kΩ/10kΩ", None),
                ("", "4.7kΩ", ("R1", {"Supplier Part": "C456"})),
                ("", "4.7kΩ", ("R1", {"Manufacturer Part": "another-part"})),
            ):
                with self.subTest(rule=rule, value=value, name=name, drift=drift):
                    pull = passive("R1", "3V3", net, value, **{"LCSC Part Name": name, "Manufacturer Part": "part"})
                    check, = run_checks(device, pull, drift=drift)
                    self.assert_verdict(check, rule, "unknown", severity)
                    self.assertNotIn("valueSource", check["evidence"])
                    self.assertIn("Value", check["fixHint"])
                    self.assertIn("LCSC Part Name", check["fixHint"])

    def test_i2c_ignores_unconnected_muxed_and_unrelated_but_flags_dedicated_shorts(self):
        for name, net in (("SDA", ""), ("PB7/SDA", "GND"), ("PB7/SCL", "3V3"), ("USDA", "BUS_SDATA")):
            with self.subTest(name=name, net=net):
                self.assertEqual(run_checks(i2c_chip(pin_name=name, net=net)), [])
        for name, net in (("SDA", "GND"), ("SCL", "3V3")):
            with self.subTest(short=(name, net)):
                result, = run_checks(i2c_chip(pin_name=name, net=net))
                self.assert_verdict(result, I2C, "fail", "critical")

    def test_i2c_recognizes_regulator_out_rail(self):
        ldo = component("U2", [("VIN", "VBUS"), ("GND", "GND"), ("OUT", "LDO_OUT")])
        result, = run_checks(ldo, i2c_chip(rail="LDO_OUT"), passive("R1", "LDO_OUT", "BUS_DATA", "4.7k"))
        self.assert_verdict(result, I2C, "pass", "critical")

    def test_i2c_bad_resistance(self):
        for value, severity in (("0 Ω", "critical"), ("0R", "critical"), ("999", "warning"),
                                ("22.1k", "warning"), ("1 MΩ", "warning")):
            with self.subTest(value=value):
                result, = run_checks(i2c_chip(), passive("R1", "BUS_DATA", "3V3", value))
                self.assert_verdict(result, I2C, "fail", severity)

    def test_i2c_zero_ohm_shunt_takes_precedence(self):
        result, = run_checks(i2c_chip(), passive("R1", "BUS_DATA", "3V3", "4k7"),
                             passive("R2", "BUS_DATA", "3V3", "0R"))
        self.assert_verdict(result, I2C, "fail", "critical")

    def test_i2c_external_pullup_checks_connector_population_and_both_nets(self):
        contract = {"BUS_DATA": {"connector": "J1", "rail": "3V3"}}
        for bus, rail, dnp, expected in (
            ("BUS_DATA", "3V3", (), (True, True, True, True, True)),
            ("BUS_DATA", "3V3", ("J1",), (False, False, False, False, False)),
            ("OTHER_BUS", "3V3", (), (True, True, False, True, False)),
            ("BUS_DATA", "4V", (), (True, True, True, False, False)),
        ):
            with self.subTest(bus=bus, rail=rail, dnp=dnp):
                result, = run_checks(i2c_chip(), passive("J1", bus, rail, ""), dnp=dnp, external_pullups=contract)
                status, severity = ("pass", "info") if all(expected) else ("fail", "critical")
                self.assert_verdict(result, I2C, status, severity)
                self.assertEqual(result["id"], "I2C-PULLUP-BUS_DATA")
                self.assertIn("J1", result["message"])
                keys = ("connectorFitted", "isConnector", "carriesNet", "carriesRail", "distinctContacts")
                self.assertEqual(result["evidence"]["externalPullup"], {
                    **contract["BUS_DATA"], **dict(zip(keys, expected)),
                })
                self.assertEqual(bool(result["fixHint"]), status != "pass")

    def test_i2c_external_pullup_rejects_non_connector_duplicate_pins_and_local_conflicts(self):
        # An IC (U2, UFAKE1, or J2 carrying compact/suffixed IC footprints SOIC8/SOIC8N/QFN32EP) cannot qualify.
        for bad_ref, bad_props in (
            ("U2", {}),
            ("UFAKE1", {"Connector Type": "header", "FootprintName": "SOIC-8"}),
            ("J2", {"FootprintName": "SOIC8"}),
            ("J2", {"FootprintName": "QFN32"}),
            ("J2", {"FootprintName": "SOIC8N"}),
            ("J2", {"FootprintName": "QFN32EP"}),
        ):
            ic_fake, = run_checks(i2c_chip(), component(bad_ref, [("SDA", "BUS_DATA"), ("VCC", "3V3")], **bad_props),
                                  external_pullups={"BUS_DATA": {"connector": bad_ref, "rail": "3V3"}})
            self.assert_verdict(ic_fake, I2C, "fail", "critical")
            self.assertFalse(ic_fake["evidence"]["externalPullup"]["isConnector"])
        same_pin = {
            "props": {"Designator": "J1", "FootprintName": "HDR", "Supplier Part": "C1", "Value": "J1"},
            "pinInfoMap": {
                "a": {"name": "1", "number": "1", "net": "BUS_DATA"},
                "b": {"name": "2", "number": "1", "net": "3V3"},
            },
        }
        dup_pin, = run_checks(i2c_chip(), same_pin,
                              external_pullups={"BUS_DATA": {"connector": "J1", "rail": "3V3"}})
        self.assert_verdict(dup_pin, I2C, "fail", "critical")
        self.assertFalse(dup_pin["evidence"]["externalPullup"]["distinctContacts"])

        # AGND 0R short, 2-hop 0R short, local 5V pullup, and 0R->MID->5V (even with DNP direct/ferrite) fail critically.
        conn = passive("J1", "BUS_DATA", "3V3", "")
        contract = {"BUS_DATA": {"connector": "J1", "rail": "3V3"}}
        agnd_short, = run_checks(i2c_chip(), conn, passive("R1", "BUS_DATA", "AGND", "0R"),
                                 external_pullups=contract)
        two_hop, = run_checks(i2c_chip(), conn, passive("R1", "BUS_DATA", "MID", "0R"),
                              passive("R2", "MID", "GND", "0R"), external_pullups=contract)
        rail_conflict, = run_checks(i2c_chip(), conn, passive("R1", "BUS_DATA", "5V", "4k7"),
                                    external_pullups=contract)
        bridged_conflict, = run_checks(i2c_chip(), conn, passive("R1", "BUS_DATA", "MID", "0R"),
                                       passive("R2", "MID", "5V", "4k7"), external_pullups=contract)
        bridged_with_dnp, = run_checks(
            i2c_chip(), conn, passive("R_DNP", "BUS_DATA", "3V3", "4k7"),
            passive("R1", "BUS_DATA", "MID", "0R"), passive("R2", "MID", "5V", "4k7"),
            dnp=("R_DNP",), external_pullups=contract,
        )
        bridged_with_dnp_ferrite, = run_checks(
            i2c_chip(), conn, passive("FB1", "BUS_DATA", "3V3", "0R"),
            passive("R1", "BUS_DATA", "MID", "0R"), passive("R2", "MID", "5V", "4k7"),
            dnp=("FB1",), external_pullups=contract,
        )
        # Unreadable local pullup cannot mask a missing/unwired external connector failure.
        bad_conn_and_unknown, = run_checks(i2c_chip(), passive("R1", "BUS_DATA", "3V3", ""),
                                           external_pullups=contract)
        for item in (agnd_short, two_hop, rail_conflict, bridged_conflict,
                     bridged_with_dnp, bridged_with_dnp_ferrite, bad_conn_and_unknown):
            self.assert_verdict(item, I2C, "fail", "critical", fixable=False)
        result, = run_checks(i2c_chip(), external_pullups=contract)
        self.assert_verdict(result, I2C, "fail", "critical")
        self.assertFalse(result["evidence"]["externalPullup"]["connectorFitted"])

    def test_i2c_external_pullup_keeps_local_faults_and_functional_parts(self):
        contract = {"BUS_DATA": {"connector": "J1", "rail": "3V3"}}
        connector = passive("J1", "BUS_DATA", "3V3", "")
        correct, = run_checks(i2c_chip(), connector, passive("R_SDA", "BUS_DATA", "3V3", "4k7"),
                              external_pullups=contract)
        self.assertEqual(correct["evidence"]["installedPullups"], ["R_SDA"])
        self.assert_verdict(correct, I2C, "pass", "critical")
        omitted, = run_checks(i2c_chip(), connector, passive("R_SDA", "BUS_DATA", "3V3", "4k7"),
                              dnp=("J1",), external_pullups=contract)
        self.assert_verdict(omitted, I2C, "fail", "critical")
        self.assertFalse(omitted["evidence"]["externalPullup"]["connectorFitted"])
        for ref, rail, value, props, dnp, severity in (
            ("R_SDA", "3V3", "0R", {}, (), "critical"),
            ("R_SDA", "GND", "0R", {}, (), "critical"),
            ("R_SDA", "3V3", "47k", {}, (), "warning"),
            ("R_SDA", "3V3", "4k7", {}, ("R_SDA",), "critical"),
            ("F_USB", "3V3", "0R", {}, (), "warning"),
            ("FB_3V3", "3V3", "0R", {}, (), "warning"),
            ("R1", "3V3", "0R", {"Manufacturer Part": "BLM18"}, (), "warning"),
            ("R1", "3V3", "0R", {"Manufacturer Part": "PTC"}, (), "warning"),
        ):
            with self.subTest(ref=ref, rail=rail, value=value, props=props, dnp=dnp):
                result, = run_checks(i2c_chip(), connector, passive(ref, "BUS_DATA", rail, value, **props),
                                     external_pullups=contract, dnp=dnp)
                self.assert_verdict(result, I2C, "fail", severity, fixable=bool(dnp))
                self.assertNotIn("externalPullup", result["evidence"])
        result, = run_checks(i2c_chip(pin_name="SDA", net="GND"), connector,
                             external_pullups={"GND": contract["BUS_DATA"]})
        self.assert_verdict(result, I2C, "fail", "critical")
        self.assertIn("直接短接", result["message"])

    def test_i2c_missing_variant_resistor_gates_repair(self):
        chip = i2c_chip()
        for value, omissions, drift, fixable in (
            ("4k7", None, None, True),
            ("0R", None, None, False),
            ("4k7", (), None, False),
            ("4k7", None, ("R1", {"Footprint": "TH"}), False),
            ("4k7", None, ("R1", {"Value": "10k"}), False),
            ("4k7", None, ("R1", {"Supplier Part": "C456"}), False),
        ):
            with self.subTest(value=value, omissions=omissions, drift=drift):
                result, = run_checks(chip, passive("R1", "BUS_DATA", "3V3", value), dnp=("R1",),
                                     omissions=omissions, drift=drift)
                self.assert_verdict(result, I2C, "fail", "critical", fixable)
                if fixable:
                    self.assertEqual(result["target"], {"designator": "R1", "pin": "U1.1", "net": "BUS_DATA"})
                    plan = build_plan({"project": "Example", "schematic": "Schematic1", "variant": "DNP",
                                       "checks": [result]})
                    self.assertEqual([action["designator"] for action in plan["actions"]], ["R1"])

    def test_crystal_passes_with_two_grounded_load_capacitors(self):
        crystal = component("Y1", [("X1", "OSC_IN"), ("CASE", "GND"), ("X2", "OSC_OUT"), ("NC", "")])
        for value in ("68pF", "0.022 nF", "22pF/50V", "22pF 50V C0G", "18p0"):
            with self.subTest(value=value):
                results = run_checks(crystal, passive("C1", "OSC_IN", "GND", "2 pF"),
                                     passive("C2", "GND", "OSC_OUT", value))
                self.assertEqual([item["target"]["pin"] for item in results], ["Y1.1", "Y1.3"])
                for item in results:
                    self.assert_verdict(item, XTAL, "pass", "critical")

    def test_crystal_unparseable_value_is_unknown_and_oversized_dnp_not_fixable(self):
        crystal = component("Y1", [("X1", "OSC_IN"), ("CASE", "GND"), ("X2", "OSC_OUT"), ("NC", "")])
        first, second = run_checks(
            crystal,
            passive("C1", "OSC_IN", "GND", "22pF"),
            passive("C2", "OSC_OUT", "GND", "unmarked"),
        )
        self.assert_verdict(first, XTAL, "pass", "critical")
        self.assert_verdict(second, XTAL, "unknown", "critical")

        # Real-world oversized formats must warn, never pass.
        for bad_value in ("1uF/16V", "104", "4u7"):
            with self.subTest(value=bad_value):
                _, bad = run_checks(
                    crystal,
                    passive("C1", "OSC_IN", "GND", "22pF"),
                    passive("C2", "OSC_OUT", "GND", bad_value),
                )
                self.assert_verdict(bad, XTAL, "fail", "warning")

        # DNP oversized load cap must NOT be marked fixable.
        _, dnp_big = run_checks(
            crystal,
            passive("C1", "OSC_IN", "GND", "22pF"),
            passive("C2", "OSC_OUT", "GND", "1uF"),
            dnp=("C2",),
        )
        self.assert_verdict(dnp_big, XTAL, "fail", "critical", fixable=False)

    def test_crystal_missing_and_omitted_loads(self):
        crystal = component("X2A", [("1", "OSC_IN"), ("2", "OSC_OUT")])
        cap = passive("C1", "OSC_IN", "GND", "22p")
        for omissions, drift, fixable in ((None, None, True), ((), None, False),
                                           (None, ("C1", {"Value": "10pF"}), False)):
            with self.subTest(omissions=omissions, drift=drift):
                omitted, absent = run_checks(crystal, cap, dnp=("C1",), omissions=omissions, drift=drift)
                self.assert_verdict(omitted, XTAL, "fail", "critical", fixable)
                self.assert_verdict(absent, XTAL, "fail", "critical")
                if fixable:
                    self.assertEqual(omitted["target"], {"designator": "C1", "pin": "X2A.1", "net": "OSC_IN"})

    def test_crystal_ground_short_and_oversized_capacitor(self):
        crystal = component("Y1", [("X1", "GND"), ("CASE", "GND"), ("X2", "OSC_OUT"), ("NC", "")])
        for value in ("1uF", "1µF", "1000nF", "100pF"):
            with self.subTest(value=value):
                grounded, oversized = run_checks(crystal, passive("C1", "OSC_OUT", "GND", value))
                self.assert_verdict(grounded, XTAL, "fail", "critical")
                self.assert_verdict(oversized, XTAL, "fail", "warning")

    def test_crystal_ignores_active_oscillators(self):
        for pin_name in ("VCC", "VDD", "EN", "OE", "OE/NC"):
            with self.subTest(pin=pin_name):
                oscillator = component("Y2", [("X1", "CLK"), ("X2", "REF"), (pin_name, "3V3"), ("GND", "GND")])
                self.assertEqual(run_checks(oscillator), [])

    def test_reset_passes_with_external_circuit(self):
        for external in (passive("R1", "3V3", "RESET", "10k"),
                         passive("C1", "RESET", "GND", "100nF"),
                         component("U2", [("RESET_OUT", "RESET"), ("VCC", "3V3"), ("GND", "GND")]),
                         component("J1", [("SRST", "RESET"), ("GND", "GND")])):
            with self.subTest(part=external["props"]["Designator"]):
                result, = run_checks(mcu("RESET"), external)
                self.assert_verdict(result, RESET, "pass", "warning")

    def test_reset_ground_short_and_empty_net(self):
        for net, severity in (("GND", "critical"), ("", "warning")):
            with self.subTest(net=net):
                result, = run_checks(mcu(net))
                self.assert_verdict(result, RESET, "fail", severity)

    def test_ch340b_unconnected_reset_accepts_only_whole_part_name(self):
        for field, name, matched in (("Manufacturer Part", "CH340B", "CH340B"), ("Name", "WCH ch340b", "ch340b"),
                                     ("Value", "CH340B", "CH340B"), ("DeviceName", "CH340B-SOP16", "CH340B"),
                                     ("LCSC Part Name", "USB 转串口 (CH340B)", "CH340B")):
            with self.subTest(field=field, name=name):
                result, = run_checks(ch340b("", **{field: name}))
                self.assert_verdict(result, RESET, "pass", "info")
                self.assertEqual(result["target"]["pin"], "U1.7")
                self.assertEqual(result["evidence"], {"internalResetPullup": True, "matchedPart": matched})
                self.assertEqual(result["message"], f"U1（{matched}）的 RST# 引脚内置上拉，数据手册允许悬空。")
                self.assertEqual(result["fixHint"], "")
        for name in ("CH340C", "CH340B2", "XCH340B", "STM32G030", "ESP32", ""):
            with self.subTest(name=name):
                result, = run_checks(ch340b("", **{"Manufacturer Part": name}))
                self.assert_verdict(result, RESET, "fail", "warning")
                self.assertNotIn("internalResetPullup", result["evidence"])

    def test_ch340b_connected_reset_retains_short_and_dnp_checks(self):
        identity = {"Manufacturer Part": "CH340B"}
        grounded, = run_checks(ch340b("GND", **identity))
        self.assert_verdict(grounded, RESET, "fail", "critical")
        zero_name = "0Ω ±5% 100mW"
        zero = passive("R1", "RESET", "GND", "", **{"LCSC Part Name": zero_name})
        shorted, = run_checks(ch340b("RESET", **identity), zero)
        self.assert_verdict(shorted, RESET, "fail", "critical")
        self.assert_value_source(shorted, "LCSC Part Name", zero_name)
        pull = passive("R1", "3V3", "RESET", "", Description="阻值：4.7kΩ；精度:1%")
        dnp, = run_checks(ch340b("RESET", **identity), pull, dnp=("R1",))
        self.assert_verdict(dnp, RESET, "fail", "critical", fixable=True)
        self.assert_value_source(dnp, "Description", "")
        for result in (grounded, shorted, dnp):
            self.assertNotIn("internalResetPullup", result["evidence"])
        fitted, = run_checks(mcu("RESET"), pull)
        self.assert_verdict(fitted, RESET, "pass", "warning")
        self.assert_value_source(fitted, "Description", "")

        # One valid pull-up paired with an ambiguous parallel pull-up or pulldown must stay unknown.
        mixed_pull, = run_checks(
            mcu("RESET"),
            passive("R1", "3V3", "RESET", "", **{"LCSC Part Name": "10kΩ ±1%"}),
            passive("R2", "3V3", "RESET", "", **{"LCSC Part Name": "1kΩ/10kΩ"}),
        )
        self.assert_verdict(mixed_pull, RESET, "unknown", "warning")
        mixed_pulldown, = run_checks(
            mcu("RESET"),
            passive("R1", "3V3", "RESET", "", **{"LCSC Part Name": "10kΩ ±1%"}),
            passive("R2", "RESET", "GND", "", **{"LCSC Part Name": "0Ω/10kΩ"}),
        )
        self.assert_verdict(mixed_pulldown, RESET, "unknown", "warning")

    def test_reset_unverified_pullup_needs_valid_capacitor_or_external_driver(self):
        parts = (mcu("RESET"), passive("R1", "3V3", "RESET", "TBD"))
        for extra, status in (((), "unknown"), ((passive("C1", "RESET", "GND", "TBD"),), "unknown"),
                              ((passive("C1", "RESET", "GND", "100nF"),), "pass"),
                              ((component("J1", [("SRST", "RESET"), ("GND", "GND")]),), "pass"),
                              ((passive("R2", "3V3", "RESET", "0R"),), "fail")):
            with self.subTest(extra=extra):
                result, = run_checks(*parts, *extra)
                self.assert_verdict(result, RESET, status, "warning")
                if status == "unknown":
                    self.assertIn("无法核验", result["message"])

    def test_reset_omitted_only_pullup_even_with_ground_capacitor(self):
        parts = (mcu("RESET"), passive("R1", "3V3", "RESET", "10k"), passive("C1", "RESET", "GND", "100nF"))
        for drift in (None, ("R1", {"Supplier Part": "C456"})):
            with self.subTest(drift=drift):
                result, = run_checks(*parts, dnp=("R1",), drift=drift)
                self.assert_verdict(result, RESET, "fail", "critical", fixable=drift is None)
                if drift is None:
                    self.assertEqual(result["target"], {"designator": "R1", "pin": "U1.1", "net": "RESET"})
        result, = run_checks(*parts, passive("R2", "RESET", "3V3", "10k"), dnp=("R1",))
        self.assert_verdict(result, RESET, "pass", "warning")

    def test_reset_ignores_output_pins_small_ics_and_named_unverified_nets(self):
        for name in ("RESET_OUT", "RST_OUT", "NRST"):
            with self.subTest(name=name):
                self.assertEqual(run_checks(mcu("NRST", name), component("U2", [("RESET", ""), ("VDD", "3V3")])), [])

    def test_reset_zero_pulldown_all_dnp_pullups_and_two_mcu_peer_guard(self):
        # 0R to GND must critical-fail.
        shorted, = run_checks(mcu("RESET"), passive("R1", "RESET", "GND", "0R"))
        self.assert_verdict(shorted, RESET, "fail", "critical")

        # Multiple pullups all DNP must fail (not silently pass) and stay non-fixable.
        both_dnp, = run_checks(
            mcu("RESET"),
            passive("R1", "3V3", "RESET", "10k"),
            passive("R2", "3V3", "RESET", "10k"),
            dnp=("R1", "R2"),
        )
        self.assert_verdict(both_dnp, RESET, "fail", "critical", fixable=False)

        # Single DNP 0R pullup must NOT be auto-restored; fitted 0R pullup warns.
        dnp_zero, = run_checks(mcu("RESET"), passive("R1", "3V3", "RESET", "0R"), dnp=("R1",))
        self.assert_verdict(dnp_zero, RESET, "fail", "critical", fixable=False)
        fitted_zero, = run_checks(mcu("RESET"), passive("R1", "3V3", "RESET", "0R"))
        self.assert_verdict(fitted_zero, RESET, "fail", "warning")

        # RESET_N and RESET# pin names are recognized.
        for pin_name in ("RESET_N", "RESET#", "RST#"):
            with self.subTest(pin_name=pin_name):
                found, = run_checks(mcu("GND", pin_name))
                self.assert_verdict(found, RESET, "fail", "critical")

        # Two large MCUs tying only their NRST pins together must not falsely pass.
        mcu2 = component("U2", [("NRST", "RESET"), ("VDD", "3V3")] + [(f"PB{i}", "") for i in range(10)])
        self.assertEqual(run_checks(mcu("RESET"), mcu2), [])

    def test_led_unparseable_dnp_resistor_is_not_fixable_and_html_labels_match(self):
        from pcb_doctor.report_html import render_html_report

        led = component("LED1", [("A", "LED_A"), ("K", "GND")])
        result, = run_checks(led, passive("R1", "3V3", "LED_A", "DNP"), dnp=("R1",))
        self.assert_verdict(result, LED, "fail", "warning", fixable=False)
        self.assertIn("seriesResistors", result["evidence"])
        html = render_html_report({"schema": "pcb-doctor/report/v2", "status": "fail", "checks": [result]})
        self.assertIn("候选串联限流电阻", html)
        self.assertNotIn("候选下拉电阻", html)

    def test_led_passes_with_resistor_on_either_side_and_custom_ground(self):
        for direct, other in (("VBUS_5V", "BOARD_GND"), ("BOARD_GND", "VBUS_5V")):
            with self.subTest(direct=direct):
                led = component("D1", [("A", direct), ("K", "LED_5V_K")], **{"FootprintName": "LED0603"})
                result, = run_checks(led, passive("R1", "LED_5V_K", other, "330R"), ground="BOARD_GND")
                self.assert_verdict(result, LED, "pass", "warning")
                self.assertEqual(result["target"]["designator"], "D1")

    def test_led_directly_across_rails_and_zero_resistor(self):
        direct, = run_checks(component("LED1", [("A", "3V3"), ("K", "GND")]))
        zero, = run_checks(component("LED1", [("A", "LED_A"), ("K", "GND")]),
                           passive("R1", "3V3", "LED_A", "0R"))
        self.assert_verdict(direct, LED, "fail", "critical")
        self.assert_verdict(zero, LED, "fail", "critical")

    def test_led_minimum_series_resistance(self):
        led = component("LED1", [("A", "LED_A"), ("K", "GND")])
        for value, status in (("1R", "fail"), ("22R", "pass")):
            with self.subTest(value=value):
                result, = run_checks(led, passive("R1", "5V", "LED_A", value))
                self.assert_verdict(result, LED, status, "warning")
                if status == "fail":
                    self.assertIn("低于 22 Ω", result["message"])

    def test_led_library_values_enforce_minimum_and_dnp_repair_gate(self):
        led = component("LED1", [("A", "LED_A"), ("K", "GND")])
        for name, supplier, status, severity in (
            ("330Ω(3300) ±1% 编带", "C23138", "pass", "warning"),
            ("100Ω(1000) ±1% 编带", "C22775", "pass", "warning"),
            ("10Ω(10R0) 100mW", "C22859", "fail", "warning"),
            ("0Ω ±5% 100mW", "C21189", "fail", "critical"),
        ):
            with self.subTest(name=name):
                limit = passive("R1", "5V", "LED_A", "", **{"LCSC Part Name": name, "Supplier Part": supplier})
                fitted, = run_checks(led, limit)
                self.assert_verdict(fitted, LED, status, severity)
                self.assert_value_source(fitted, "LCSC Part Name", name)
                dnp, = run_checks(led, limit, dnp=("R1",))
                self.assert_verdict(dnp, LED, "fail", "warning", fixable=status == "pass")
                self.assert_value_source(dnp, "LCSC Part Name", name)

    def test_led_omitted_resistor_gates_repair(self):
        led = component("LED1", [("A", "LED_A"), ("K", "GND")])
        for value, omissions, drift, fixable in (
            ("330R", None, None, True),
            ("330R", (), None, False),
            ("330R", None, ("R1", {"Footprint": "TH"}), False),
            ("0R", None, None, False),
            ("1R", None, None, False),
            ("22R", None, None, True),
        ):
            with self.subTest(value=value, omissions=omissions, drift=drift):
                result, = run_checks(led, passive("R1", "3V3", "LED_A", value),
                                     dnp=("R1",), omissions=omissions, drift=drift)
                self.assert_verdict(result, LED, "fail", "warning", fixable)
                if fixable:
                    self.assertEqual(result["target"], {"designator": "R1", "pin": "LED1.1", "net": "LED_A"})

    def test_led_ignores_matrix_current_sinks_and_other_diodes(self):
        driver = component("U1", [("ROW0", "ROW0"), ("COL0", "COL0"), ("VDD", "3V3")], "HT16K33A")
        matrix = component("LED1", [("A", "ROW0"), ("K", "COL0")])
        scanned = component("LED2", [("A", "3V3"), ("K", "COL0")])
        sink = component("LED3", [("A", "3V3"), ("K", "CURRENT_SINK")])
        diodes = [component(f"D{index}", [("A", "3V3"), ("K", "GND")], value, Name="LED0603")
                  for index, value in enumerate(("1N4148", "SS34", "ESD", "TVS"), 1)]
        self.assertEqual(run_checks(driver, matrix, scanned, sink, *diodes), [])


if __name__ == "__main__":
    unittest.main()
