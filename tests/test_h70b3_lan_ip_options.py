"""H70B3 LAN IP per-integration options (no Home Assistant dependency)."""

from __future__ import annotations

import ast
import asyncio
import ipaddress
from pathlib import Path
from types import SimpleNamespace
import unittest

ROOT = Path(__file__).resolve().parents[1]
FLOW_PATH = ROOT / "custom_components/govee_led_control/config_flow.py"
POWER_PATH = ROOT / "custom_components/govee_led_control/h70b3_lan_power.py"

FLOW_TREE = ast.parse(FLOW_PATH.read_text(encoding="utf-8"))
IP_VALIDATOR = next(
    n for n in FLOW_TREE.body if isinstance(n, ast.FunctionDef)
    and n.name == "valid_h70b3_lan_ip"
)
OPTIONS_CLASS = next(
    n for n in FLOW_TREE.body if isinstance(n, ast.ClassDef)
    and n.name == "GoveeAdvancedOptionsFlow"
)
OPTIONS_STEP = next(
    n for n in OPTIONS_CLASS.body if isinstance(n, ast.AsyncFunctionDef)
    and n.name == "async_step_init"
)
POWER_TREE = ast.parse(POWER_PATH.read_text(encoding="utf-8"))
POWER_METHODS = [
    n for n in POWER_TREE.body if isinstance(n, ast.FunctionDef)
    and n.name in ("validate_host", "resolve_lan_ip")
]


class FakeVol:
    @staticmethod
    def Optional(key, default=None):
        return key

    Required = Optional

    @staticmethod
    def Schema(spec):
        return spec

    @staticmethod
    def All(*args):
        return args

    @staticmethod
    def Coerce(typ):
        return typ

    @staticmethod
    def Range(*, min, max):
        return (min, max)


SCOPE = {
    "ipaddress": ipaddress,
    "vol": FakeVol,
    "CONF_MODEL": "model",
    "CONF_LAN_IP": "lan_ip",
    "CONF_CREATE_PIXEL_ENTITIES": "create_pixel_entities",
    "CONF_DEBOUNCE_MS": "debounce_ms",
    "CONF_IDLE_DISCONNECT_SECONDS": "idle_disconnect_seconds",
    "CONF_PANEL_COUNT": "panel_count",
    "CONF_TOPOLOGY_PT": "topology_pt",
    "MODEL_H6069": "h6069",
    "MODEL_H70B3": "h70b3",
    "DEFAULT_CREATE_PIXEL_ENTITIES": True,
    "DEFAULT_H70B3_DEBOUNCE_MS": 150,
    "DEFAULT_IDLE_DISCONNECT_SECONDS": 15,
    "DEFAULT_H6069_DEBOUNCE_MS": 200,
    "DEFAULT_H6069_PANEL_COUNT": 40,
    "MIN_PANEL_COUNT": 1,
    "MAX_PANEL_COUNT": 70,
    "decode_topology_pt": None,
    "H6069TopologyError": ValueError,
}
SCOPE_POWER = {
    "ipaddress": ipaddress,
    "CONF_LAN_IP": "lan_ip",
    "_ALLOWED_RANGES": tuple(ipaddress.IPv4Network(prefix) for prefix in (
        "10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
    )),
}
def load_method(tree, methods, namespace, path):
    module = ast.fix_missing_locations(
        ast.Module(
            body=[ast.ImportFrom(module="__future__", names=[
                ast.alias(name="annotations")
            ], level=0), *methods],
            type_ignores=[],
        )
    )
    exec(compile(module, str(path), "exec"), namespace)


load_method(FLOW_TREE, [IP_VALIDATOR, OPTIONS_STEP], SCOPE, FLOW_PATH)
load_method(POWER_TREE, POWER_METHODS, SCOPE_POWER, POWER_PATH)


class FakeFlow:
    def __init__(self, lan_ip=""):
        self._entry = SimpleNamespace(
            data={"model": "h70b3"},
            options={"lan_ip": lan_ip},
        )

    def async_show_form(self, *, step_id, data_schema, errors):
        return {"type": "form", "step_id": step_id, "schema": data_schema, "errors": errors}

    def async_create_entry(self, *, title, data):
        return {"type": "create_entry", "data": data}


class TestLanIpOptions(unittest.TestCase):
    def test_address_validator_only_accepts_local_ipv4_or_empty(self):
        valid = SCOPE["valid_h70b3_lan_ip"]
        for ip in ("", "192.168.0.63", "10.10.0.7", "172.16.255.1"):
            with self.subTest(ip=ip):
                self.assertTrue(valid(ip))
        for ip in ("127.0.0.1", "8.8.8.8", "::1", "localhost",
                   "192.168.1.999", "172.32.0.1", "0.0.0.0"):
            with self.subTest(ip=ip):
                self.assertFalse(valid(ip))

    def test_h70b3_options_form_exposes_saved_ip(self):
        step = SCOPE["async_step_init"]
        flow = FakeFlow(lan_ip="192.168.0.63")
        form = asyncio.run(step(flow))
        self.assertEqual(form["type"], "form")
        self.assertIn("lan_ip", form["schema"])
        self.assertEqual(form["errors"], {})

    def test_trimmed_address_is_persisted_without_reconfiguring_dashboard(self):
        flow = FakeFlow()
        entered = {
            "create_pixel_entities": True,
            "debounce_ms": 150,
            "idle_disconnect_seconds": 15,
            "lan_ip": " 192.168.0.63 ",
        }
        result = asyncio.run(SCOPE["async_step_init"](flow, entered))
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["data"]["lan_ip"], "192.168.0.63")

    def test_invalid_ip_keeps_options_form_with_field_error(self):
        flow = FakeFlow()
        result = asyncio.run(SCOPE["async_step_init"](
            flow, {"lan_ip": "8.8.8.8"}
        ))
        self.assertEqual(result["type"], "form")
        self.assertEqual(result["errors"], {"lan_ip": "invalid_ip"})

    def test_blank_address_enables_auto_discovery(self):
        flow = FakeFlow(lan_ip="192.168.0.63")
        result = asyncio.run(SCOPE["async_step_init"](
            flow, {"lan_ip": " "}
        ))
        self.assertEqual(result["type"], "create_entry")
        self.assertEqual(result["data"]["lan_ip"], "")

    def test_lovelace_override_precedes_integration_ip(self):
        resolve = SCOPE_POWER["resolve_lan_ip"]
        entry = SimpleNamespace(options={"lan_ip": "192.168.0.63"})
        hass = SimpleNamespace(config_entries=SimpleNamespace(
            async_get_entry=lambda entry_id: entry
        ))
        self.assertEqual(resolve(hass, "entry", "192.168.0.64"), "192.168.0.64")
        self.assertEqual(resolve(hass, "entry", ""), "192.168.0.63")
        self.assertEqual(resolve(hass, "entry", None), "192.168.0.63")
        entry.options["lan_ip"] = ""
        self.assertIsNone(resolve(hass, "entry", None))
        entry.options["lan_ip"] = "192.168.0.63"
        with self.assertRaises(ValueError):
            resolve(hass, "entry", "8.8.8.8")

    def test_no_entry_means_auto_discovery(self):
        resolve = SCOPE_POWER["resolve_lan_ip"]
        hass = SimpleNamespace(config_entries=SimpleNamespace(
            async_get_entry=lambda entry_id: None
        ))
        self.assertIsNone(resolve(hass, "unknown", None))


if __name__ == "__main__":
    unittest.main()
