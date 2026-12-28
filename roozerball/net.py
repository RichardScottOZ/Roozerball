"""Online & LAN Two-Player Multiplayer Server and Client for Roozerball (v1.1+).

Zero external dependencies — uses pure Python ``asyncio`` and ``socket`` stdlib!
Supports BOTH:
  1. Newline-delimited JSON over TCP (Desktop Pygame & CLI clients)
  2. Standard RFC 6455 WebSockets on the exact same port (auto-detected from
     an initial ``GET ... Upgrade: websocket`` HTTP handshake, enabling browser
     / WebSocket clients without installing third-party packages).
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import json
import socket
import struct
import threading
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple

from roozerball.engine.constants import TeamSide
from roozerball.engine.controllers import AIController
from roozerball.engine.game import Game

_WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"


# ---------------------------------------------------------------------------
# Minimal RFC 6455 WebSocket Frame Helpers (stdlib only)
# ---------------------------------------------------------------------------

def compute_ws_accept(sec_key: str) -> str:
    digest = hashlib.sha1((sec_key.strip() + _WS_GUID).encode("ascii")).digest()
    return base64.b64encode(digest).decode("ascii")


def encode_ws_frame(text: str, *, opcode: int = 0x1, mask_key: Optional[bytes] = None) -> bytes:
    payload = text.encode("utf-8") if isinstance(text, str) else text
    length = len(payload)
    first_byte = 0x80 | (opcode & 0x0F)
    mask_bit = 0x80 if mask_key else 0x00

    header = bytearray([first_byte])
    if length < 126:
        header.append(mask_bit | length)
    elif length < 65536:
        header.append(mask_bit | 126)
        header.extend(struct.pack("!H", length))
    else:
        header.append(mask_bit | 127)
        header.extend(struct.pack("!Q", length))

    if mask_key:
        header.extend(mask_key)
        masked = bytes(b ^ mask_key[i % 4] for i, b in enumerate(payload))
        return bytes(header) + masked
    return bytes(header) + payload


async def read_ws_frame(reader: asyncio.StreamReader) -> Tuple[int, bytes]:
    hdr = await reader.readexactly(2)
    opcode = hdr[0] & 0x0F
    masked = bool(hdr[1] & 0x80)
    length = hdr[1] & 0x7F
    if length == 126:
        length = struct.unpack("!H", await reader.readexactly(2))[0]
    elif length == 127:
        length = struct.unpack("!Q", await reader.readexactly(8))[0]
    mask_key = await reader.readexactly(4) if masked else b""
    data = await reader.readexactly(length) if length > 0 else b""
    if masked:
        data = bytes(b ^ mask_key[i % 4] for i, b in enumerate(data))
    return opcode, data


# ---------------------------------------------------------------------------
# Connected Client Session & Authoritative Multiplayer Server
# ---------------------------------------------------------------------------

@dataclass
class _ClientConn:
    client_id: int
    role: str  # "home" | "visitor" | "spectator"
    writer: asyncio.StreamWriter
    is_websocket: bool = False

    async def send_json(self, payload: Dict[str, Any]) -> None:
        raw = json.dumps(payload, separators=(",", ":"))
        if self.is_websocket:
            self.writer.write(encode_ws_frame(raw, opcode=0x1))
        else:
            self.writer.write((raw + "\n").encode("utf-8"))
        await self.writer.drain()


class RoozerballServer:
    """Authoritative 2-player Roozerball server supporting TCP JSON-lines & WebSockets."""

    def __init__(
        self,
        home_name: str = "Wombats",
        visitor_name: str = "Dropbears",
        seed: Optional[int] = None,
    ) -> None:
        self.home_name = home_name
        self.visitor_name = visitor_name
        self.seed = seed
        self.game = self._create_authoritative_game(home_name, visitor_name, seed)
        self._dirty_by_side: Dict[str, bool] = {"home": False, "visitor": False}
        self._clients: Dict[int, _ClientConn] = {}
        self._next_client_id = 1
        self._server: Optional[asyncio.AbstractServer] = None
        self._lock = asyncio.Lock()
        self.port: int = 0

    @staticmethod
    def _create_authoritative_game(
        home_name: str,
        visitor_name: str,
        seed: Optional[int],
    ) -> Game:
        return Game(
            home_name=home_name,
            visitor_name=visitor_name,
            seed=seed,
            home_controller=AIController.from_spec("normal:balanced"),
            visitor_controller=AIController.from_spec("normal:balanced"),
            human_sides={TeamSide.HOME, TeamSide.VISITOR},
            interactive_mode=True,
            tactical_prompts=True,
        )

    async def start(self, host: str = "127.0.0.1", port: int = 8765) -> int:
        self._server = await asyncio.start_server(self._handle_client, host, port)
        sockets = self._server.sockets or []
        if sockets:
            self.port = int(sockets[0].getsockname()[1])
        else:
            self.port = port
        return self.port

    async def close(self) -> None:
        for conn in list(self._clients.values()):
            try:
                conn.writer.close()
            except Exception:
                pass
        self._clients.clear()
        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None

    def _assign_role(self, preferred: Optional[str] = None) -> str:
        taken = {c.role for c in self._clients.values()}
        if preferred in ("home", "visitor") and preferred not in taken:
            return preferred
        if "home" not in taken:
            return "home"
        if "visitor" not in taken:
            return "visitor"
        return "spectator"

    def _state_packet(
        self,
        *,
        pkt_type: str = "state",
        messages: Optional[List[str]] = None,
        events: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        return {
            "type": pkt_type,
            "state": self.game.to_dict(include_rng=False),
            "pending_decision": self.game.pending_decision,
            "dirty_by_side": dict(self._dirty_by_side),
            "players_connected": {c.client_id: c.role for c in self._clients.values()},
            "messages": messages or [],
            "events": events or [],
        }

    async def _broadcast(self, payload: Dict[str, Any]) -> None:
        dead: List[int] = []
        for cid, conn in list(self._clients.items()):
            try:
                await conn.send_json(payload)
            except Exception:
                dead.append(cid)
        for cid in dead:
            self._clients.pop(cid, None)

    async def _handle_client(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
    ) -> None:
        cid = self._next_client_id
        self._next_client_id += 1
        conn: Optional[_ClientConn] = None

        try:
            first_line_bytes = await reader.readline()
            if not first_line_bytes:
                writer.close()
                return
            first_line = first_line_bytes.decode("utf-8", errors="replace").strip()

            # Auto-detect HTTP WebSocket Upgrade vs raw JSON-line!
            if first_line.upper().startswith("GET "):
                headers: Dict[str, str] = {}
                while True:
                    hline = (await reader.readline()).decode("utf-8", errors="replace")
                    if hline in ("\r\n", "\n", ""):
                        break
                    if ":" in hline:
                        k, v = hline.split(":", 1)
                        headers[k.strip().lower()] = v.strip()
                sec_key = headers.get("sec-websocket-key", "")
                if not sec_key:
                    writer.close()
                    return
                accept = compute_ws_accept(sec_key)
                resp = (
                    "HTTP/1.1 101 Switching Protocols\r\n"
                    "Upgrade: websocket\r\n"
                    "Connection: Upgrade\r\n"
                    f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                )
                writer.write(resp.encode("ascii"))
                await writer.drain()

                role = self._assign_role()
                conn = _ClientConn(client_id=cid, role=role, writer=writer, is_websocket=True)
                self._clients[cid] = conn
                welcome = self._state_packet(pkt_type="welcome")
                welcome["client_id"] = cid
                welcome["role"] = role
                await conn.send_json(welcome)
                await self._broadcast({"type": "roster", "players_connected": {c.client_id: c.role for c in self._clients.values()}})

                while True:
                    opcode, raw_data = await read_ws_frame(reader)
                    if opcode == 0x8:  # CLOSE
                        break
                    if opcode == 0x9:  # PING -> PONG
                        writer.write(encode_ws_frame(raw_data.decode("utf-8", errors="ignore"), opcode=0xA))
                        await writer.drain()
                        continue
                    if opcode == 0x1 and raw_data:
                        cmd = json.loads(raw_data.decode("utf-8"))
                        await self._dispatch_command(conn, cmd)
            else:
                # Raw TCP JSON-lines client
                init_cmd: Optional[Dict[str, Any]] = None
                preferred_role: Optional[str] = None
                if first_line.startswith("{"):
                    parsed = json.loads(first_line)
                    if parsed.get("action") == "hello":
                        preferred_role = parsed.get("preferred_role")
                    else:
                        init_cmd = parsed

                role = self._assign_role(preferred_role)
                conn = _ClientConn(client_id=cid, role=role, writer=writer, is_websocket=False)
                self._clients[cid] = conn
                welcome = self._state_packet(pkt_type="welcome")
                welcome["client_id"] = cid
                welcome["role"] = role
                await conn.send_json(welcome)
                await self._broadcast({"type": "roster", "players_connected": {c.client_id: c.role for c in self._clients.values()}})

                if init_cmd is not None:
                    await self._dispatch_command(conn, init_cmd)

                while True:
                    line_bytes = await reader.readline()
                    if not line_bytes:
                        break
                    line = line_bytes.decode("utf-8", errors="replace").strip()
                    if not line:
                        continue
                    cmd = json.loads(line)
                    if cmd.get("action") == "quit":
                        break
                    await self._dispatch_command(conn, cmd)

        except (asyncio.IncompleteReadError, ConnectionError, OSError):
            pass
        finally:
            self._clients.pop(cid, None)
            try:
                writer.close()
            except Exception:
                pass
            if self._clients:
                await self._broadcast(
                    {"type": "roster", "players_connected": {c.client_id: c.role for c in self._clients.values()}}
                )

    def _sync_dirty_flag_for_active_phase(self) -> None:
        # Enable dirty play if either side with dirty_play=True is currently acting
        self.game.human_dirty_play = bool(
            self._dirty_by_side.get("home") or self._dirty_by_side.get("visitor")
        )

    async def _dispatch_command(self, conn: _ClientConn, cmd: Dict[str, Any]) -> None:
        async with self._lock:
            action = str(cmd.get("action", ""))

            if action == "ping":
                await conn.send_json({"type": "pong"})
                return

            if action == "chat":
                text = str(cmd.get("text", ""))[:240]
                if text:
                    await self._broadcast({"type": "chat", "sender": conn.role, "text": text})
                return

            if conn.role not in ("home", "visitor"):
                await conn.send_json({"type": "error", "error": "Spectators cannot issue match commands."})
                return

            try:
                if action == "advance_phase":
                    if self.game.pending_decision is not None:
                        await conn.send_json({
                            "type": "error",
                            "error": f"Waiting on {self.game.pending_decision.get('team')} decision.",
                        })
                        return
                    self._sync_dirty_flag_for_active_phase()
                    res = self.game.advance_phase()
                    await self._broadcast(
                        self._state_packet(
                            messages=list(res.messages),
                            events=[e.to_dict() for e in getattr(res, "events", [])],
                        )
                    )

                elif action == "play_turn":
                    if self.game.pending_decision is not None:
                        await conn.send_json({
                            "type": "error",
                            "error": f"Waiting on {self.game.pending_decision.get('team')} decision.",
                        })
                        return
                    self._sync_dirty_flag_for_active_phase()
                    results = self.game.play_turn()
                    msgs: List[str] = []
                    evs: List[Dict[str, Any]] = []
                    for r in results:
                        msgs.extend(r.messages)
                        evs.extend(e.to_dict() for e in getattr(r, "events", []))
                    await self._broadcast(self._state_packet(messages=msgs, events=evs))

                elif action == "submit_decision":
                    pending = self.game.pending_decision
                    if pending is None:
                        await conn.send_json({"type": "error", "error": "No pending decision."})
                        return
                    expected_team = str(pending.get("team", ""))
                    if conn.role != expected_team:
                        await conn.send_json({
                            "type": "error",
                            "error": f"Cannot submit decision for {expected_team} (you are {conn.role}).",
                        })
                        return
                    self.game.human_dirty_play = bool(self._dirty_by_side.get(conn.role, False))
                    res = self.game.submit_decision(dict(cmd.get("choice", {})))
                    await self._broadcast(
                        self._state_packet(
                            messages=list(res.messages),
                            events=[e.to_dict() for e in getattr(res, "events", [])],
                        )
                    )

                elif action == "manual_substitute":
                    on_name = str(cmd.get("on_field", ""))
                    sub_name = str(cmd.get("bench", ""))
                    on_fig = next((f for f in self.game.all_figures() if f.name == on_name), None)
                    if on_fig is None or on_fig.team.value != conn.role:
                        await conn.send_json({
                            "type": "error",
                            "error": "You can only substitute your own on-track figures.",
                        })
                        return
                    cands = self.game.available_bench_subs_for(on_fig)
                    bench_fig = next((c for c in cands if c.name == sub_name), None) if sub_name else (cands[0] if cands else None)
                    if bench_fig is None:
                        await conn.send_json({"type": "error", "error": f"No ready substitute for {on_name}."})
                        return
                    ok, msg = self.game.manual_substitute(on_fig, bench_fig)
                    if not ok:
                        await conn.send_json({"type": "error", "error": msg})
                        return
                    await self._broadcast(self._state_packet(messages=[msg]))

                elif action == "toggle_dirty_play":
                    cur = not self._dirty_by_side.get(conn.role, False)
                    self._dirty_by_side[conn.role] = cur
                    self._sync_dirty_flag_for_active_phase()
                    await self._broadcast(
                        self._state_packet(messages=[f"{conn.role.upper()} dirty play: {'ON' if cur else 'OFF'}"])
                    )

                elif action == "new_game":
                    if conn.role != "home":
                        await conn.send_json({"type": "error", "error": "Only the host (home) can reset the match."})
                        return
                    h = str(cmd.get("home", self.home_name))
                    v = str(cmd.get("visitor", self.visitor_name))
                    self.game = self._create_authoritative_game(h, v, cmd.get("seed"))
                    await self._broadcast(self._state_packet(messages=["New online match started!"]))

                else:
                    await conn.send_json({"type": "error", "error": f"Unknown action {action!r}"})

            except Exception as exc:  # noqa: BLE001
                await conn.send_json({"type": "error", "error": f"{type(exc).__name__}: {exc}"})


# ---------------------------------------------------------------------------
# Background Embedded Server Thread (for ``python -m roozerball --host``)
# ---------------------------------------------------------------------------

class EmbeddedServerThread:
    """Runs :class:`RoozerballServer` inside a background daemon thread."""

    def __init__(
        self,
        host: str = "0.0.0.0",
        port: int = 8765,
        home_name: str = "Wombats",
        visitor_name: str = "Dropbears",
        seed: Optional[int] = None,
    ) -> None:
        self.host = host
        self.requested_port = port
        self.server = RoozerballServer(home_name=home_name, visitor_name=visitor_name, seed=seed)
        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="RoozerballServerThread", daemon=True)

    @property
    def port(self) -> int:
        return self.server.port

    def start(self) -> int:
        self._thread.start()
        self._ready.wait(timeout=5.0)
        return self.server.port

    def _run(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        loop.run_until_complete(self.server.start(self.host, self.requested_port))
        self._ready.set()
        try:
            loop.run_forever()
        finally:
            loop.run_until_complete(self.server.close())
            loop.close()

    def stop(self) -> None:
        if self._loop is not None and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread.is_alive():
            self._thread.join(timeout=3.0)


# ---------------------------------------------------------------------------
# Pollable Non-Blocking TCP Client (safe for 60 FPS Pygame main thread!)
# ---------------------------------------------------------------------------

class RoozerballNetClient:
    """Non-blocking JSON-lines multiplayer client polled on the GUI main thread."""

    def __init__(self, host: str = "127.0.0.1", port: int = 8765, preferred_role: Optional[str] = None) -> None:
        self.host = host
        self.port = int(port)
        self.preferred_role = preferred_role
        self.role: str = "spectator"
        self.client_id: int = 0
        self.connected: bool = False
        self.players_connected: Dict[str, str] = {}
        self.last_error: str = ""
        self._sock: Optional[socket.socket] = None
        self._rx_buf: bytearray = bytearray()

    def connect(self, timeout: float = 5.0) -> None:
        sock = socket.create_connection((self.host, self.port), timeout=timeout)
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        hello: Dict[str, Any] = {"action": "hello"}
        if self.preferred_role:
            hello["preferred_role"] = self.preferred_role
        sock.sendall((json.dumps(hello) + "\n").encode("utf-8"))
        sock.setblocking(False)
        self._sock = sock
        self.connected = True

    def close(self) -> None:
        self.connected = False
        if self._sock is not None:
            try:
                self._sock.close()
            except OSError:
                pass
            self._sock = None

    def send(self, cmd: Dict[str, Any]) -> None:
        if not self.connected or self._sock is None:
            return
        data = (json.dumps(cmd, separators=(",", ":")) + "\n").encode("utf-8")
        try:
            self._sock.setblocking(True)
            self._sock.sendall(data)
        except OSError as exc:
            self.last_error = str(exc)
            self.close()
        finally:
            if self._sock is not None:
                try:
                    self._sock.setblocking(False)
                except OSError:
                    pass

    def poll(self) -> List[Dict[str, Any]]:
        """Drain any complete JSON packets received from the server without blocking."""
        if not self.connected or self._sock is None:
            return []
        for _ in range(32):
            try:
                chunk = self._sock.recv(65536)
            except BlockingIOError:
                break
            except OSError as exc:
                self.last_error = str(exc)
                self.close()
                break
            if not chunk:
                self.close()
                break
            self._rx_buf.extend(chunk)

        packets: List[Dict[str, Any]] = []
        while True:
            nl = self._rx_buf.find(b"\n")
            if nl < 0:
                break
            raw_line = bytes(self._rx_buf[:nl]).decode("utf-8", errors="replace").strip()
            del self._rx_buf[: nl + 1]
            if not raw_line:
                continue
            pkt = json.loads(raw_line)
            ptype = pkt.get("type")
            if ptype == "welcome":
                self.role = str(pkt.get("role", "spectator"))
                self.client_id = int(pkt.get("client_id", 0))
                self.players_connected = dict(pkt.get("players_connected", {}))
            elif ptype in ("state", "roster"):
                if "players_connected" in pkt:
                    self.players_connected = dict(pkt["players_connected"])
            elif ptype == "error":
                self.last_error = str(pkt.get("error", ""))
            packets.append(pkt)
        return packets


def parse_host_port(spec: str, default_port: int = 8765) -> Tuple[str, int]:
    if ":" in spec:
        h, p = spec.rsplit(":", 1)
        return (h.strip() or "127.0.0.1", int(p))
    return (spec.strip() or "127.0.0.1", default_port)


async def _serve_forever(host: str, port: int, home: str, visitor: str, seed: Optional[int]) -> None:
    srv = RoozerballServer(home_name=home, visitor_name=visitor, seed=seed)
    actual_port = await srv.start(host, port)
    print(f"Roozerball v1.1 Multiplayer Server listening on {host}:{actual_port} (TCP JSON + WebSocket)")
    print(f"Match: {home} (Home) vs {visitor} (Visitor) — waiting for players to connect...")
    stop_ev = asyncio.Event()
    try:
        await stop_ev.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):
        pass
    finally:
        await srv.close()


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Run standalone Roozerball v1.1 Multiplayer Server")
    parser.add_argument("--bind", default="0.0.0.0", help="Bind address (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=8765, help="TCP & WebSocket port (default: 8765)")
    parser.add_argument("--home", default="Wombats", help="Home team name")
    parser.add_argument("--visitor", default="Dropbears", help="Visitor team name")
    parser.add_argument("--seed", type=int, default=None, help="Optional deterministic RNG seed")
    args = parser.parse_args(argv)
    try:
        asyncio.run(_serve_forever(args.bind, args.port, args.home, args.visitor, args.seed))
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
