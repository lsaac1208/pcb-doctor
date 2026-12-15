"""Pattern-matched MCU, sensor, and series-protection facts for extension rules.

Part strings stay in these tables. Rule code asks for a family or a protection
kind instead of embedding a single manufacturer part number.
"""

import re


_IDENTITY_FIELDS = (
    "Manufacturer Part", "Name", "Value", "DeviceName", "LCSC Part Name",
    "Description", "Comment", "FootprintName",
)
_TRUSTED_IDENTITY_FIELDS = ("Manufacturer Part", "LCSC Part Name", "DeviceName")
_FALLBACK_IDENTITY_FIELDS = ("Name", "Value")
_RESET_FIELDS = (*_TRUSTED_IDENTITY_FIELDS, *_FALLBACK_IDENTITY_FIELDS)

_BEAD_REF = re.compile(r"(?:FB\d+[A-Z0-9]*|FB_[A-Z0-9_]+)", re.IGNORECASE)
_FUSE_REF = re.compile(r"(?:F\d+[A-Z0-9]*|F_[A-Z0-9_]+)", re.IGNORECASE)
_BEAD_TEXT = re.compile(r"(?<![A-Z0-9])BLM[0-9A-Z-]*", re.IGNORECASE)
_PTC_TEXT = re.compile(
    r"(?<![A-Z0-9])(?:MF-MSMF|JK-SMD|PTC)",
    re.IGNORECASE,
)

# STM32F103 before the STM32F4 prefix. ESP32 module names stay exact so a bare
# "ESP32" or "CH340C" cannot inherit another family's reset policy.
RESET_POLICIES = (
    {
        "family": "CH340B",
        "kind": "internal-pullup",
        "allowFloating": True,
        "pattern": re.compile(r"(?<![A-Z0-9])CH340B(?![A-Z0-9])", re.IGNORECASE),
        "note": "WCH CH340B 数据手册：RST# 内置上拉，允许悬空。",
    },
    {
        "family": "STM32F103",
        "kind": "external-rc",
        "pattern": re.compile(r"(?<![A-Z0-9])STM32F103", re.IGNORECASE),
        "note": (
            "STM32F103（RM0008 / DS5319）：NRST 低有效，片内上拉约 40 kΩ，"
            "手册建议 NRST 对 VSS 外接约 100 nF，参考复位电路通常再配约 10 kΩ 上拉。悬空不放行。"
        ),
    },
    {
        "family": "STM32F4",
        "kind": "external-rc",
        "pattern": re.compile(r"(?<![A-Z0-9])STM32F4", re.IGNORECASE),
        "note": (
            "STM32F4（AN4488 / 数据手册）：NRST 低有效且带片内上拉，"
            "硬件设计建议对地约 100 nF，复位网络通常再配约 10 kΩ 上拉。悬空不放行。"
        ),
    },
    {
        "family": "CH32V203",
        "kind": "external-rc",
        "pattern": re.compile(r"(?<![A-Z0-9])CH32V203", re.IGNORECASE),
        "note": (
            "CH32V203（WCH 数据手册最小系统）：NRST 低有效，"
            "参考电路为约 10 kΩ 上拉至 VDD，并对地约 100 nF。悬空不放行。"
        ),
    },
    {
        "family": "CH32V003",
        "kind": "external-rc",
        "pattern": re.compile(r"(?<![A-Z0-9])CH32V003", re.IGNORECASE),
        "note": (
            "CH32V003（WCH 数据手册最小系统）：NRST 建议外接约 10 kΩ 上拉与约 100 nF 对地电容。悬空不放行。"
        ),
    },
    {
        "family": "ESP32-WROOM-32E",
        "kind": "external-rc",
        "extraPins": frozenset({"EN", "CHIPEN", "CHIP_EN"}),
        "pattern": re.compile(r"(?<![A-Z0-9])ESP32-WROOM-32E", re.IGNORECASE),
        "note": (
            "ESP32-WROOM-32E（乐鑫数据手册 EN）：EN/CHIP_PU 高有效使能且明确不可悬空；"
            "硬件设计指南推荐约 10 kΩ 上拉至 3.3 V，并对地约 1 µF 形成上电延时。悬空不放行。"
        ),
    },
    {
        "family": "ESP32-S3",
        "kind": "external-rc",
        "extraPins": frozenset({"EN", "CHIPEN", "CHIP_EN"}),
        "pattern": re.compile(r"(?<![A-Z0-9])ESP32-S3(?![\d])", re.IGNORECASE),
        "note": (
            "ESP32-S3（乐鑫数据手册 CHIP_PU）：高电平使能，引脚不可悬空；"
            "硬件设计指南推荐约 10 kΩ 上拉与约 1 µF 对地。悬空不放行。"
        ),
    },
    {
        "family": "nRF52840",
        "kind": "external-rc",
        "pattern": re.compile(r"(?<![A-Z0-9])NRF52840", re.IGNORECASE),
        "note": (
            "nRF52840（Product Specification，nRESET/P0.18）：低有效，默认片内上拉约 13 kΩ。"
            "复位线引出或接按键时 Nordic 参考设计仍建议外加上拉与对地电容。"
            "本检查不把悬空 nRESET 当作外部 RC 已满足。"
        ),
    },
    {
        "family": "RP2040",
        "kind": "external-rc",
        "extraPins": frozenset({"RUN", "RUN#"}),
        "pattern": re.compile(r"(?<![A-Z0-9])RP2040", re.IGNORECASE),
        "note": (
            "RP2040（Datasheet / Hardware design with RP2040，RUN）：低有效，片内约 50 kΩ 上拉至 IOVDD，"
            "官方允许 RUN 不连接；复位键对地时应串约 1 kΩ。"
            "本检查仍要求可见的外部上拉或 RC，不因片内上拉对悬空 RUN 放行。"
        ),
    },
)

_LSM6_PINS = (
    {"role": "MISO", "number": "1", "aliases": ("SDO", "SA0", "MISO")},
    {"role": "CS", "number": "12", "aliases": ("CS", "CSB", "NCS")},
    {"role": "SCK", "number": "13", "aliases": ("SCL", "SPC", "SCK")},
    {"role": "MOSI", "number": "14", "aliases": ("SDA", "SDI", "MOSI")},
)
_BOSCH_PINS = (
    {"role": "CS", "number": "2", "aliases": ("CS", "CSB", "NCS")},
    {"role": "MOSI", "number": "3", "aliases": ("SDI", "SDA", "MOSI")},
    {"role": "SCK", "number": "4", "aliases": ("SCK", "SCL", "SPC")},
    {"role": "MISO", "number": "5", "aliases": ("SDO", "MISO")},
)

MULTIPLEXED_PARTS = (
    {
        "family": "LSM6DS3TR-C",
        "pattern": re.compile(r"(?<![A-Z0-9])LSM6DS3TR-C(?![A-Z0-9])"),
        "pins": _LSM6_PINS,
    },
    {
        "family": "LSM6DSL",
        "pattern": re.compile(r"(?<![A-Z0-9])LSM6DSL(?![A-Z0-9])"),
        "pins": _LSM6_PINS,
    },
    {
        "family": "LSM6DSO",
        "pattern": re.compile(r"(?<![A-Z0-9])LSM6DSO(?![A-Z0-9])"),
        "pins": _LSM6_PINS,
    },
    {
        "family": "BME280",
        "pattern": re.compile(r"(?<![A-Z0-9])BME280(?![A-Z0-9])"),
        "pins": _BOSCH_PINS,
    },
    {
        "family": "BMP280",
        "pattern": re.compile(r"(?<![A-Z0-9])BMP280(?![A-Z0-9])"),
        "pins": _BOSCH_PINS,
    },
)

KNOWN_I2C_PARTS = (
    {"family": "LSM6DS3TR-C", "pattern": MULTIPLEXED_PARTS[0]["pattern"], "addresses": ("0x6A", "0x6B")},
    {"family": "LSM6DSL", "pattern": MULTIPLEXED_PARTS[1]["pattern"], "addresses": ("0x6A", "0x6B")},
    {"family": "LSM6DSO", "pattern": MULTIPLEXED_PARTS[2]["pattern"], "addresses": ("0x6A", "0x6B")},
    {"family": "BME280", "pattern": MULTIPLEXED_PARTS[3]["pattern"], "addresses": ("0x76", "0x77")},
    {"family": "BMP280", "pattern": MULTIPLEXED_PARTS[4]["pattern"], "addresses": ("0x76", "0x77")},
)

SERIES_PROTECTION_PARTS = (
    {
        "kind": "ptc",
        "ref": _FUSE_REF,
        "text": _PTC_TEXT,
        "note": "可复位 PTC（位号 F*，或料号/描述中的 PTC、MF-MSMF、JK-SMD）不是 0 Ω 跳线。",
    },
    {
        "kind": "ferrite",
        "ref": _BEAD_REF,
        "text": _BEAD_TEXT,
        "note": "铁氧体磁珠（位号 FB*，或料号 BLM*）直流阻抗很低，但不能当成故意的 0 Ω 短接。",
    },
)


def _blob(props, fields):
    if not isinstance(props, dict):
        return ""
    return " ".join(str(props.get(key) or "") for key in fields)


def component_identity(props):
    """Identity string used for reset-policy matching. Field set is fixed."""
    return _blob(props, _RESET_FIELDS)


def _collect_reset_policies(identity):
    found = []
    for policy in RESET_POLICIES:
        match = policy["pattern"].search(identity)
        if not match:
            continue
        found.append({
            "family": policy["family"],
            "kind": policy["kind"],
            "note": policy["note"],
            "extraPins": policy.get("extraPins", frozenset()),
            "matchedPart": match.group(0),
            "allowFloating": bool(policy.get("allowFloating")),
        })
    return found


def match_reset_policies(props):
    """Return reset policies, restricting fallback to entries with empty trusted fields."""
    trusted_text = _blob(props, _TRUSTED_IDENTITY_FIELDS)
    if trusted_text.strip():
        return _collect_reset_policies(trusted_text)
    return _collect_reset_policies(_blob(props, _FALLBACK_IDENTITY_FIELDS))


def match_multiplexed_part(schematic_part, effective_part):
    """Return a SPI-mux spec only when schematic and fitted BOM name the same family."""
    schematic = str(schematic_part or "")
    effective = str(effective_part or "")
    if not schematic or not effective:
        return None
    for spec in MULTIPLEXED_PARTS:
        if spec["pattern"].search(schematic) and spec["pattern"].search(effective):
            return spec
    return None


def match_known_i2c(part):
    text = str(part or "")
    if not text:
        return None
    for spec in KNOWN_I2C_PARTS:
        match = spec["pattern"].search(text)
        if match:
            return {"family": spec["family"], "addresses": spec["addresses"], "matchedPart": match.group(0)}
    return None


def protection_kind(ref, props):
    """Return ``ptc``, ``ferrite``, or ``None``.

    Reference designators are checked first. Free-text prose fields such as
    ``Description`` and ``Comment`` never reclassify an ``R*`` 0 Ω resistor as
    a fuse or bead, and ``Name``/``Value`` only apply when trusted part fields
    are absent.
    """
    ref_text = str(ref or "").strip()
    if _BEAD_REF.fullmatch(ref_text):
        return "ferrite"
    if _FUSE_REF.fullmatch(ref_text):
        return "ptc"
    trusted = _blob(props, _TRUSTED_IDENTITY_FIELDS)
    blob = trusted if trusted.strip() else _blob(props, _FALLBACK_IDENTITY_FIELDS)
    if _BEAD_TEXT.search(blob):
        return "ferrite"
    if _PTC_TEXT.search(blob):
        return "ptc"
    return None


def is_fuse_or_bead(ref, props):
    """True for a resettable PTC or a ferrite bead, false for ordinary resistors and 0 Ω jumpers."""
    return protection_kind(ref, props) is not None
