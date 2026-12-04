"""Extract IMU wiring from the final Zephyr DTS for the XIAO BLE Sense."""

from pathlib import Path
from tempfile import TemporaryDirectory

from . import EvidenceError
from .firmware_check import _check_input_size


def _read_tree(path, dtlib, data):
    # dtlib 0.0.2 opens the main file directly. Both /include/ and /incbin/
    # go through _open. Keep restrictions local to this parser instance.
    class FinalDT(dtlib.DT):
        def _open(self, filename, *args, **kwargs):
            raise EvidenceError("Use a self-contained zephyr.dts without /include/ or /incbin/")

        def _parse_node(self, node):
            if node.name == "__overlay__":
                raise EvidenceError("Expected final zephyr.dts without overlay fragments")
            parsed = super()._parse_node(node)
            if node.parent is None and self._peek_token().id != dtlib._T.EOF:
                raise EvidenceError("Expected one final DTS root without overlay amendments")
            return parsed

        def _next_token(self):
            token = super()._next_token()
            if token.id in (dtlib._T.DEL_NODE, dtlib._T.DEL_PROP, dtlib._T.OMIT_IF_NO_REF):
                raise EvidenceError("Expected final zephyr.dts without source overlay directives")
            return token

    if data is None:
        _check_input_size(path)
        return FinalDT(str(path))

    # dtlib 0.0.2 needs a filename even when the original bytes have already been read.
    with TemporaryDirectory() as directory:
        snapshot = Path(directory) / path.name
        snapshot.write_bytes(data)
        return FinalDT(str(snapshot))


def _required(node, name):
    if name not in node.props:
        raise EvidenceError(f"{node.path} is missing {name}")
    return node.props[name]


def _compatible(node, name):
    return node is not None and "compatible" in node.props and name in node.props["compatible"].to_strings()


def _inactive_reason(node):
    while node is not None:
        if "status" in node.props:
            status = node.props["status"].to_string()
            if status not in ("ok", "okay", "disabled", "reserved", "fail", "fail-sss"):
                raise EvidenceError(f"{node.path} has unsupported status {status!r}")
            if status not in ("ok", "okay"):
                return f"{node.path} has status {status!r}"
        node = node.parent
    return None


def _sensor(tree):
    active = []
    inactive = []
    for node in tree.node_iter():
        if _compatible(node, "st,lsm6dsl"):
            reason = _inactive_reason(node)
            if reason:
                inactive.append(reason)
            else:
                active.append(node)
    if len(active) != 1:
        details = ", ".join(node.path for node in active) or ", ".join(inactive)
        suffix = f" ({details})" if details else ""
        raise EvidenceError(f"Expected one enabled st,lsm6dsl sensor, found {len(active)}{suffix}")
    return active[0]


def _default_groups(bus):
    names = _required(bus, "pinctrl-names").to_strings()
    if names.count("default") != 1:
        raise EvidenceError(f"{bus.path} requires exactly one default pinctrl state")
    refs = _required(bus, f"pinctrl-{names.index('default')}")
    state_props = {name for name in bus.props if name.startswith("pinctrl-") and name[8:].isdigit()}
    if state_props != {f"pinctrl-{i}" for i in range(len(names))}:
        raise EvidenceError(f"{bus.path} pinctrl states do not match pinctrl-names")
    # Nordic Z_PINCTRL_STATE_PINS_INIT uses DT_PHANDLE (index zero).
    # Combining groups from additional phandles would invent active wiring.
    states = refs.to_nodes()
    if len(states) != 1:
        raise EvidenceError(f"{bus.path} needs exactly one Nordic default pinctrl phandle")
    state = states[0]
    if not _compatible(state.parent, "nordic,nrf-pinctrl"):
        raise EvidenceError(f"{state.path} must be a state under nordic,nrf-pinctrl")
    if not state.nodes:
        raise EvidenceError(f"{state.path} has no pinctrl groups")
    for group in state.nodes.values():
        reason = _inactive_reason(group)
        if reason:
            raise EvidenceError(f"Inactive default pinctrl group: {reason}")
        yield group


def _twim_pins(bus):
    pins = {}
    for group in _default_groups(bus):
        extra = sorted(set(group.props) - {"psels", "status", "phandle"})
        if extra:
            raise EvidenceError(f"{group.path} has unsupported default pinctrl modifiers: {', '.join(extra)}")
        for psel in _required(group, "psels").to_nums():
            # zephyr/dt-bindings/pinctrl/nrf-pinctrl.h: NRF_PSEL packs
            # the function in bits 31:24 and the GPIO number in bits 8:0.
            role = {11: "scl", 12: "sda"}.get(psel >> 24)
            pin = psel & 0x1ff
            if not role or psel & 0x00fffe00:
                raise EvidenceError(f"{group.path} has unsupported TWIM PSEL {psel:#x}")
            if pin == 0x1ff:
                raise EvidenceError(f"{group.path} has disconnected {role.upper()}")
            if pin >= 48:
                raise EvidenceError(f"{group.path} selects GPIO {pin} outside nRF52840 pin range")
            if role in pins:
                raise EvidenceError(f"{bus.path} has multiple default {role.upper()} assignments")
            pins[role] = f"P{pin // 32}.{pin % 32:02d}"
    for role in ("sda", "scl"):
        if role not in pins:
            raise EvidenceError(f"{bus.path} lacks default {role.upper()}")
    if pins["sda"] == pins["scl"]:
        raise EvidenceError(f"{bus.path} assigns SDA and SCL to the same GPIO")
    return pins


def read_sense_i2c(dts_path, *, data=None):
    """Return the enabled sensor and TWIM paths, 7-bit address, SDA and SCL."""
    try:
        from devicetree import dtlib
    except ImportError as exc:
        raise EvidenceError(
            "读取 zephyr.dts 需要可选依赖 devicetree==0.0.2，请运行 python -m pip install '.[firmware]'。"
        ) from exc

    path = Path(dts_path)
    if path.suffix.lower() in (".overlay", ".dtso", ".dtsi"):
        raise EvidenceError("Use the final zephyr.dts build output instead of a source fragment or overlay")
    try:
        tree = _read_tree(path, dtlib, data)
        if not _compatible(tree.root, "seeed,xiao-ble-sense"):
            raise EvidenceError("Expected root compatible seeed,xiao-ble-sense")
        sensor = _sensor(tree)
        bus = sensor.parent
        if not _compatible(bus, "nordic,nrf-twim"):
            raise EvidenceError(f"{sensor.path} must be a direct child of nordic,nrf-twim")
        if _required(bus, "#address-cells").to_num() != 1 or _required(bus, "#size-cells").to_num() != 0:
            raise EvidenceError(f"{bus.path} requires one I2C address cell and zero size cells")
        address = _required(sensor, "reg").to_num()
        if address > 0x7f:
            raise EvidenceError(f"{sensor.path} reg is outside the 7-bit I2C address range")
        return {"node": sensor.path, "bus": bus.path, "address": address, **_twim_pins(bus)}
    except (dtlib.DTError, OSError, ValueError, ArithmeticError, RecursionError) as exc:
        raise EvidenceError(f"Cannot read final DTS {path}: {exc}") from exc
