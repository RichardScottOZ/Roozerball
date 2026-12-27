"""Tests for v0.5 GodotBridge — direct API and real subprocess --stdio JSON-lines IPC."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

from roozerball.godot_bridge import GodotBridge


REPO_ROOT = Path(__file__).resolve().parent.parent


class GodotBridgeUnitTests(unittest.TestCase):
    def test_standalone_import_and_commands(self):
        bridge = GodotBridge("Wombats", "Dropbears", mode="cvc", seed=5)
        state = bridge.handle_command({"action": "board_state", "_req_id": 1})
        self.assertTrue(state["ok"])
        self.assertEqual(state["_req_id"], 1)
        self.assertEqual(len(state["board"]), 120)

        step = bridge.handle_command({"action": "advance_phase", "_req_id": 2})
        self.assertTrue(step["ok"])
        self.assertEqual(step["phase"], "clock")
        self.assertTrue(step["can_undo"])

        undone = bridge.handle_command({"action": "undo", "_req_id": 3})
        self.assertTrue(undone["undone"])
        self.assertEqual(undone["turn"], 0)

    def test_unknown_action_returns_explicit_error_and_bumps_seq(self):
        bridge = GodotBridge(seed=1)
        s1 = bridge.handle_command({"action": "board_state"})["_seq"]
        err = bridge.handle_command({"action": "bogus_cmd", "_req_id": 99})
        self.assertFalse(err["ok"])
        self.assertGreater(err["_seq"], s1)
        self.assertEqual(err["_req_id"], 99)
        self.assertIn("Unknown bridge action", err["_error"])

    def test_interactive_hvc_mode_exposes_pending_decision_and_submits(self):
        bridge = GodotBridge("Wombats", "Dropbears", mode="hvc", visitor_ai="hard:balanced", seed=12)
        state = bridge.handle_command({"action": "play_turn", "_req_id": 10})
        self.assertIsNotNone(state["pending_decision"])
        self.assertEqual(state["pending_decision"]["type"], "movement")

        after = bridge.handle_command({
            "action": "submit_decision",
            "choice": {"option_index": 0},
            "_req_id": 11,
        })
        self.assertTrue(after["ok"])
        self.assertEqual(after["_req_id"], 11)

    def test_stdio_subprocess_roundtrip_and_eof_exit(self):
        """Spawning godot_bridge.py --stdio communicates cleanly and exits on stdin EOF."""
        script = REPO_ROOT / "roozerball" / "godot_bridge.py"
        proc = subprocess.Popen(
            [sys.executable, str(script), "--stdio"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
        )
        assert proc.stdin is not None and proc.stdout is not None
        try:
            init_line = proc.stdout.readline()
            init_data = json.loads(init_line)
            self.assertTrue(init_data["ok"])

            proc.stdin.write(json.dumps({"action": "advance_phase", "_req_id": 42}) + "\n")
            proc.stdin.flush()
            reply = json.loads(proc.stdout.readline())
            self.assertTrue(reply["ok"])
            self.assertEqual(reply["_req_id"], 42)
            self.assertEqual(reply["turn"], 1)

            # Closing stdin must make the bridge exit cleanly (no orphan process!)
            proc.stdin.close()
            rc = proc.wait(timeout=5)
            self.assertEqual(rc, 0)
        finally:
            if proc.poll() is None:
                proc.kill()
            if proc.stdout is not None:
                proc.stdout.close()
            if proc.stderr is not None:
                proc.stderr.close()


if __name__ == "__main__":
    unittest.main()
