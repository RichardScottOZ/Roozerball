"""Tests for v1.1 Online / LAN Two-Player Multiplayer (TCP JSON-lines & RFC 6455 WebSocket)."""
from __future__ import annotations

import asyncio
import base64
import json
import os
import socket
import time
import unittest

from roozerball.net import (
    EmbeddedServerThread,
    RoozerballNetClient,
    RoozerballServer,
    compute_ws_accept,
    encode_ws_frame,
    read_ws_frame,
)


def _wait_for_packet(client: RoozerballNetClient, ptype: str, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        for pkt in client.poll():
            if pkt.get("type") == ptype:
                return pkt
        time.sleep(0.01)
    raise AssertionError(f"Timed out waiting for packet type {ptype!r}")


class MultiplayerTests(unittest.TestCase):
    def test_two_player_tcp_handshake_turn_sync_and_side_authority(self) -> None:
        srv_thread = EmbeddedServerThread(host="127.0.0.1", port=0, seed=123)
        port = srv_thread.start()
        self.assertGreater(port, 0)

        c_home = RoozerballNetClient("127.0.0.1", port)
        c_vis = RoozerballNetClient("127.0.0.1", port)
        try:
            c_home.connect()
            w_home = _wait_for_packet(c_home, "welcome")
            self.assertEqual(w_home["role"], "home")
            self.assertEqual(c_home.role, "home")

            c_vis.connect()
            w_vis = _wait_for_packet(c_vis, "welcome")
            self.assertEqual(w_vis["role"], "visitor")
            self.assertEqual(c_vis.role, "visitor")

            # Advance until movement phase creates a pending_decision for either home or visitor
            c_home.send({"action": "play_turn"})
            st_home = _wait_for_packet(c_home, "state")
            st_vis = _wait_for_packet(c_vis, "state")

            pending = st_home.get("pending_decision")
            self.assertIsNotNone(pending)
            assert pending is not None
            self.assertEqual(pending, st_vis.get("pending_decision"))

            owner = pending["team"]
            right_client = c_home if owner == "home" else c_vis
            wrong_client = c_vis if owner == "home" else c_home

            # Wrong side attempting to move opponent's figure is rejected by server!
            wrong_client.send({"action": "submit_decision", "choice": {"option_index": 0}})
            err_pkt = _wait_for_packet(wrong_client, "error")
            self.assertIn("Cannot submit decision", err_pkt["error"])

            # Authorized side submits decision and both clients receive synced board update!
            right_client.send({"action": "submit_decision", "choice": {"option_index": 0}})
            upd_home = _wait_for_packet(c_home, "state")
            upd_vis = _wait_for_packet(c_vis, "state")
            self.assertEqual(upd_home["state"]["log"], upd_vis["state"]["log"])
        finally:
            c_home.close()
            c_vis.close()
            srv_thread.stop()

    def test_websocket_rfc6455_upgrade_and_roundtrip(self) -> None:
        async def _run_ws() -> None:
            server = RoozerballServer(seed=77)
            port = await server.start("127.0.0.1", 0)
            try:
                reader, writer = await asyncio.open_connection("127.0.0.1", port)
                raw_key = base64.b64encode(os.urandom(16)).decode("ascii")
                req = (
                    "GET / HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{port}\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Key: {raw_key}\r\n"
                    "Sec-WebSocket-Version: 13\r\n\r\n"
                )
                writer.write(req.encode("ascii"))
                await writer.drain()

                status_line = (await reader.readline()).decode("ascii")
                self.assertIn("101 Switching Protocols", status_line)
                headers = {}
                while True:
                    hl = (await reader.readline()).decode("ascii")
                    if hl in ("\r\n", "\n", ""):
                        break
                    if ":" in hl:
                        k, v = hl.split(":", 1)
                        headers[k.strip().lower()] = v.strip()
                self.assertEqual(headers.get("sec-websocket-accept"), compute_ws_accept(raw_key))

                # Read initial welcome frame
                opcode, payload = await read_ws_frame(reader)
                self.assertEqual(opcode, 0x1)
                welcome = json.loads(payload.decode("utf-8"))
                self.assertEqual(welcome["type"], "welcome")
                self.assertEqual(welcome["role"], "home")

                # Drain roster broadcast frame
                opcode2, payload2 = await read_ws_frame(reader)
                self.assertEqual(opcode2, 0x1)
                self.assertEqual(json.loads(payload2.decode("utf-8"))["type"], "roster")

                # Send masked client WebSocket command ("advance_phase")
                masked_cmd = encode_ws_frame(
                    json.dumps({"action": "advance_phase"}),
                    opcode=0x1,
                    mask_key=b"\x12\x34\x56\x78",
                )
                writer.write(masked_cmd)
                await writer.drain()

                op3, pay3 = await read_ws_frame(reader)
                self.assertEqual(op3, 0x1)
                st = json.loads(pay3.decode("utf-8"))
                self.assertEqual(st["type"], "state")
                self.assertEqual(st["state"]["turn_number"], 1)

                writer.write(encode_ws_frame("", opcode=0x8, mask_key=b"\x01\x02\x03\x04"))
                await writer.drain()
                writer.close()
            finally:
                await server.close()

        asyncio.run(_run_ws())


if __name__ == "__main__":
    unittest.main()
