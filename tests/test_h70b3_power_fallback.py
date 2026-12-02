"""LAN-first H70B3 power with isolated Bluetooth failover (no HA install)."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/govee_led_control/h70b3_lan_power.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))
METHODS = [
    node for node in TREE.body
    if isinstance(node, ast.AsyncFunctionDef)
    and node.name in ("_get_power_with_fallback", "_set_power_with_fallback")
]


class FakeTransport:
    def __init__(self, state=True, verified=False, read_error=None, write_error=None):
        self.state = state
        self.verified = verified
        self.read_error = read_error
        self.write_error = write_error
        self.reads = 0
        self.writes = []

    async def async_read_power(self):
        self.reads += 1
        if self.read_error:
            raise self.read_error
        return self.state

    async def async_write_power(self, on):
        self.writes.append(on)
        if self.write_error:
            raise self.write_error
        return on, self.verified


class FakeHass:
    async def async_add_executor_job(self, callback, *args):
        return callback(*args)


class TestPowerFallback(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.transport = FakeTransport()
        runtime = SimpleNamespace(controller=SimpleNamespace(
            address="01:23:45:67:89:AB", transport=self.transport
        ))
        self.lan_gets = []
        self.lan_sets = []

        def get_sync(entry_id, ble_mac, ip):
            self.lan_gets.append((entry_id, ble_mac, ip))
            if self.get_error:
                raise self.get_error
            return {"host": "192.168.0.63", "on": True, "verified": True}

        def set_sync(entry_id, ble_mac, ip, on):
            self.lan_sets.append((entry_id, ble_mac, ip, on))
            if self.set_error:
                raise self.set_error
            return {"host": "192.168.0.63", "on": on, "verified": self.lan_verified}

        self.get_error = None
        self.set_error = None
        self.lan_verified = True
        scope = {
            "HomeAssistant": object, "Any": object,
            "_runtime": lambda hass, entry_id: runtime,
            "_get_sync": get_sync, "_set_sync": set_sync,
        }
        exec(compile(ast.Module(body=METHODS, type_ignores=[]), str(SOURCE), "exec"), scope)
        self.get = scope["_get_power_with_fallback"]
        self.set = scope["_set_power_with_fallback"]
        self.hass = FakeHass()

    async def test_lan_get_first_no_ble_connection(self):
        result = await self.get(self.hass, "my_h70b3", None)
        self.assertEqual(result["transport"], "lan")
        self.assertTrue(result["verified"])
        self.assertIs(result["on"], True)
        self.assertEqual(self.transport.reads, 0)
        self.assertEqual(len(self.lan_gets), 1)

    async def test_errno98_falls_back_to_authenticated_ble_read(self):
        self.get_error = OSError(98, "Address already in use")
        self.transport.state = False
        result = await self.get(self.hass, "my_h70b3", "192.168.0.63")
        self.assertEqual(result["transport"], "ble")
        self.assertEqual(result["on"], False)
        self.assertEqual(result["verified"], True)
        self.assertEqual(self.transport.reads, 1)
        self.assertIn("98", result["lan_error"])

    async def test_unsupported_ble_status_returns_unknown_not_guessed(self):
        self.get_error = OSError(98, "Address already in use")
        self.transport.read_error = TimeoutError("AA01 unsupported")
        result = await self.get(self.hass, "my_h70b3", None)
        self.assertEqual(result["transport"], "unavailable")
        self.assertIsNone(result["on"])
        self.assertEqual(result["verified"], False)
        self.assertIn("AA01", result["ble_error"])

    async def test_lan_set_first_and_no_duplicate_ble_send(self):
        result = await self.set(self.hass, "my_h70b3", None, False)
        self.assertEqual(result["transport"], "lan")
        self.assertEqual(result["on"], False)
        self.assertEqual(result["requested"], False)
        self.assertEqual(self.transport.writes, [])

    async def test_lan_unverified_send_must_not_repeat_over_ble(self):
        self.lan_verified = False
        result = await self.set(self.hass, "my_h70b3", "192.168.0.63", True)
        self.assertEqual(result["verified"], False)
        self.assertEqual(result["transport"], "lan")
        self.assertEqual(self.transport.writes, [])

    async def test_errno98_set_uses_ble_and_returns_unverified_state(self):
        self.set_error = OSError(98, "Address already in use")
        result = await self.set(self.hass, "my_h70b3", None, False)
        self.assertEqual(result["transport"], "ble")
        self.assertEqual(result["requested"], False)
        self.assertEqual(result["verified"], False)
        self.assertIsNone(result["on"], "cannot infer state from write only")
        self.assertEqual(self.transport.writes, [False])

    async def test_ble_verified_readback_retains_real_status(self):
        self.set_error = OSError(98, "Address already in use")
        self.transport.verified = True
        result = await self.set(self.hass, "my_h70b3", None, True)
        self.assertIs(result["on"], True)
        self.assertIs(result["verified"], True)

    async def test_both_transports_down_reports_failure(self):
        self.set_error = ConnectionError("LAN offline")
        self.transport.write_error = OSError("BLE unreachable")
        with self.assertRaisesRegex(ConnectionError, "Bluetooth: BLE unreachable"):
            await self.set(self.hass, "my_h70b3", None, True)


if __name__ == "__main__":
    unittest.main()
