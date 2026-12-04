"""Self-contained ELF32 fixtures, independent of the Zephyr toolchain."""

import importlib.util
import struct
import sys
import unittest
from unittest.mock import patch

from pcb_doctor.firmware_image import check_linked_pins


BUS = "/soc/i2c@40004000"
FW = {"bus": BUS, "sda": "P0.07", "scl": "P0.27"}
NODE = "DT_N_S_soc_S_i2c_40004000"
HEADER = f"""#define DT_N_COMPAT_MATCHES_seeed_xiao_ble_sense 1
#define {NODE}_PATH "{BUS}"
#define {NODE}_COMPAT_MATCHES_nordic_nrf_twim 1
#define {NODE}_ORD 73
#define {NODE}_PINCTRL_NAME_default_IDX 2
#define {NODE}_PINCTRL_IDX_2_TOKEN default
""".encode()


def fixture(words=(0x0b00001b, 0x0c000007), *, ordinal=73, symbols=1, load_gap=0, ram_table=False):
    # First segment carries two flash sections with 4 alignment bytes
    # between them. Second segment initializes a different RAM address.
    flash = 0x3000
    ram = 0x20000000
    pins = b"".join(struct.pack("<I", word) for word in words)
    raw = b"CODE" + b"\xff" * 4 + pins + b"DATA"
    stream = bytearray(128)
    stream.extend(b"CODE" + bytes(4) + pins + b"DATA")
    data_off = 136 + len(pins)
    strings = b"\0__pinctrl_state_pins_2__device_dts_ord_" + str(ordinal).encode() + b"\0"
    name_off = len(stream)
    stream.extend(strings)
    shnames = b"\0.text\0.rodata\0.data\0.strtab\0.symtab\0.shstrtab\0"
    shname_off = len(stream)
    stream.extend(shnames)
    sym_off = len(stream)
    stream.extend(bytes(16))
    for _ in range(symbols):
        stream.extend(struct.pack("<IIIBBH", 1, ram if ram_table else flash + 8,
                                  4 if ram_table else len(pins), 1, 0, 3 if ram_table else 2))
    shoff = len(stream)
    stream.extend(bytes(40))
    sections = [
        (b".text", 1, 6, flash, 128, 4, 0, 0, 4, 0),
        (b".rodata", 1, 2, flash + 8, 136, len(pins), 0, 0, 4, 0),
        (b".data", 1, 2, ram, data_off, 4, 0, 0, 4, 0),
        (b".strtab", 3, 0, 0, name_off, len(strings), 0, 0, 1, 0),
        (b".symtab", 2, 0, 0, sym_off, 16 * (symbols + 1), 4, symbols + 1, 4, 16),
        (b".shstrtab", 3, 0, 0, shname_off, len(shnames), 0, 0, 1, 0),
    ]
    for name, *fields in sections:
        stream.extend(struct.pack("<10I", shnames.index(name + b"\0"), *fields))
    ident = b"\x7fELF\x01\x01\x01" + bytes(9)
    struct.pack_into("<16sHHIIIIIHHHHHH", stream, 0, ident, 2, 40, 1, flash, 52, shoff,
                     0, 52, 32, 2, 40, 7, 6)
    rom_size = 8 + len(pins)
    struct.pack_into("<8I", stream, 52, 1, 128, flash, flash, rom_size, rom_size, 5, 4)
    struct.pack_into("<8I", stream, 84, 1, data_off, ram, flash + rom_size + load_gap, 4, 32, 6, 4)
    return bytes(stream), raw


@unittest.skipUnless(importlib.util.find_spec("elftools"), "pyelftools is optional")
class LinkedPinsTests(unittest.TestCase):
    def check(self, *, header=HEADER, fw=FW, **options):
        elf, raw = fixture(**options)
        return check_linked_pins(elf, header, raw, fw)

    def test_resolves_generated_state_ordinal_and_full_image(self):
        result = self.check()
        self.assertEqual(result["status"], "pass", result)
        info = result["evidence"]
        self.assertEqual(info["symbol"], "__pinctrl_state_pins_2__device_dts_ord_73")
        self.assertEqual(info["binaryOffset"], 8)
        self.assertEqual(info["actualPins"], {"sda": "P0.07", "scl": "P0.27"})

    def test_binary_size_padding_and_other_segments_are_verified(self):
        elf, raw = fixture()
        for binary in [raw[:-1], raw + b"X", raw[:4] + b"\0" + raw[5:], raw[:-1] + b"X"]:
            with self.subTest(binary=binary):
                result = check_linked_pins(elf, HEADER, binary, FW)
                self.assertEqual(result["status"], "fail", result)
                self.assertNotIn("actualPins", result["evidence"])

    def test_pin_disagreements_and_additional_entries(self):
        result = self.check(fw={**FW, "scl": "P1.04"})
        self.assertEqual(result["status"], "fail")
        self.assertEqual(result["evidence"]["actualPins"]["scl"], "P0.27")
        for word in [0x0c000007, 0x0b0001ff, 0x02000001]:
            self.assertEqual(self.check(words=(0x0b00001b, 0x0c000007, word))["status"], "fail")

    def test_electrical_modifier_bits_in_linked_word_fail(self):
        # Bits 9..18 encode Nordic pull, drive (e.g. D0S1), low-power, and invert.
        for sda_word in (0x0c000207, 0x0c000407, 0x0c002007, 0x0c010007):
            with self.subTest(word=hex(sda_word)):
                result = self.check(words=(0x0b00001b, sda_word))
                self.assertEqual(result["status"], "fail", result)
        # Bits 19..23 remain unknown encoding bits.
        self.assertEqual(self.check(words=(0x0b00001b, 0x0c080007))["status"], "unknown")

    def test_missing_or_ambiguous_mapping_is_unknown(self):
        for kwargs in [dict(symbols=0), dict(symbols=2), dict(ordinal=74), dict(load_gap=4),
                       dict(ram_table=True), dict(header=HEADER.replace(b"TOKEN default", b"TOKEN sleep")),
                       dict(header=HEADER + HEADER), dict(fw={**FW, "bus": "/another"})]:
            with self.subTest(kwargs=kwargs):
                self.assertEqual(self.check(**kwargs)["status"], "unknown")

    def test_malformed_or_missing_artifacts_are_unknown(self):
        elf, raw = fixture()
        for data, hdr, binary in [(elf[:53], HEADER, raw), (elf, b"", raw), (elf, HEADER, b""),
                                  (b"garbage", HEADER, raw)]:
            self.assertEqual(check_linked_pins(data, hdr, binary, FW)["status"], "unknown")


class MissingDependencyTests(unittest.TestCase):
    def test_dependency_diagnostic(self):
        with patch.dict(sys.modules, {"elftools.elf.elffile": None}):
            result = check_linked_pins(b"", b"", b"", {})
        self.assertEqual(result["status"], "unknown")
        self.assertIn("pyelftools", result["message"])
