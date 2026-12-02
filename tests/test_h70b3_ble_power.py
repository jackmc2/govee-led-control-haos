"""Test H70B3 encrypted BLE power frames using the real async method bodies."""

from __future__ import annotations

import ast
import asyncio
from pathlib import Path
import unittest

SOURCE = Path(__file__).resolve().parents[1] / "custom_components/govee_led_control/h70b3_ble.py"
TREE = ast.parse(SOURCE.read_text(encoding="utf-8"), filename=str(SOURCE))
CLS = next(node for node in TREE.body if isinstance(node, ast.ClassDef)
           and node.name == "H70B3BleClient")
METHODS = [node for node in CLS.body if isinstance(node, ast.AsyncFunctionDef)
           and node.name in ("async_read_power", "async_write_power")]


class TransportError(RuntimeError):
    pass


def checked_frame(body):
    assert len(body) <= 19
    data = body.ljust(19, b"\x00")
    xor = 0
    for b in data:
        xor ^= b
    return data + bytes((xor,))


SCOPE = {
    "asyncio": asyncio, "checked_frame": checked_frame,
    "H70B3TransportError": TransportError,
}
exec(compile(ast.Module(body=METHODS, type_ignores=[]), str(SOURCE), "exec"), SCOPE)


class FakeBLE:
    def __init__(self, state=True, response_error=None, connect_error=None):
        self._operation_lock = asyncio.Lock()
        self._session_key = b"secret_session_key"
        self.state = state
        self.response_error = response_error
        self.connect_error = connect_error
        self.writes = []
        self.ready_calls = 0
        self.disconnects = 0
        self.last_error = None

    async def _ensure_ready(self):
        self.ready_calls += 1
        if self.connect_error:
            raise self.connect_error

    async def _write_protected(self, packet, key):
        self.writes.append((packet, key))

    async def _next_plain(self, key, prefix, *, timeout=6.0):
        if self.response_error:
            raise self.response_error
        return checked_frame(b"\xAA\x01" + bytes((int(self.state),)))

    async def _disconnect_unlocked(self):
        self.disconnects += 1


class TestBlePower(unittest.IsolatedAsyncioTestCase):
    async def test_query_on_and_off_uses_protected_aa01(self):
        for state in (True, False):
            with self.subTest(state=state):
                fake = FakeBLE(state=state)
                value = await SCOPE["async_read_power"](fake)
                self.assertEqual(value, state)
                self.assertEqual(fake.writes, [
                    (checked_frame(b"\xAA\x01"), fake._session_key)
                ])
                self.assertEqual(fake.disconnects, 1)
                self.assertEqual(fake.ready_calls, 1)

    async def test_power_write_exact_33_01_and_best_effort_readback(self):
        for requested in (True, False):
            with self.subTest(requested=requested):
                fake = FakeBLE(state=requested)
                actual, verified = await SCOPE["async_write_power"](fake, requested)
                self.assertEqual((actual, verified), (requested, True))
                command, key = fake.writes[0]
                self.assertEqual(command, checked_frame(
                    b"\x33\x01" + bytes((int(requested),))
                ))
                self.assertEqual(len(command), 20)
                self.assertEqual(fake.writes[1][0], checked_frame(b"\xAA\x01"))
                self.assertEqual(fake.disconnects, 1)

    async def test_unverified_power_write_does_not_claim_confirmation(self):
        fake = FakeBLE(response_error=TimeoutError("status unavailable"))
        actual, verified = await SCOPE["async_write_power"](fake, False)
        self.assertIs(actual, False)
        self.assertFalse(verified)
        self.assertEqual(fake.writes[0][0], checked_frame(b"\x33\x01\x00"))
        self.assertEqual(fake.disconnects, 1, "BLE must be released")

    async def test_readback_opposite_state_is_not_verified(self):
        fake = FakeBLE(state=False)
        actual, verified = await SCOPE["async_write_power"](fake, True)
        self.assertIs(actual, False)
        self.assertFalse(verified)
        self.assertEqual(fake.disconnects, 1)

    async def test_read_query_failure_always_releases_connection(self):
        fake = FakeBLE(response_error=TimeoutError("firmware does not answer"))
        with self.assertRaises(TimeoutError):
            await SCOPE["async_read_power"](fake)
        self.assertEqual(fake.disconnects, 1)
        self.assertIn("firmware", fake.last_error)

    async def test_connect_failure_releases_connection(self):
        fake = FakeBLE(connect_error=TransportError("no BLE proxy"))
        with self.assertRaisesRegex(TransportError, "no BLE proxy"):
            await SCOPE["async_write_power"](fake, True)
        self.assertEqual(fake.disconnects, 1)
        self.assertEqual(fake.writes, [])


if __name__ == "__main__":
    unittest.main()
