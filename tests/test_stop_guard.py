import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

from codex_fleet.watch import Event, Inbox

ROOT = Path(__file__).resolve().parent.parent
GUARD = ROOT / "examples" / "claude-stop-guard.sh"
SESSION = "orchestrator-session"


class StopGuardTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.state = Path(temp.name)
        Inbox(self.state, "operator").close()
        # A long-lived child whose command line the listener check can match.
        self.marker = f"stop-guard-listener-{os.getpid()}"
        self.listener = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", self.marker])
        self.addCleanup(self.listener.wait)
        self.addCleanup(self.listener.kill)

    def guard(self, session=SESSION, pattern=None, flags=None):
        env = dict(os.environ,
                   FLEET_ORCHESTRATOR_SESSION=SESSION,
                   FLEET_STATE=str(self.state),
                   FLEET_LISTENER_PATTERN=pattern or self.marker,
                   FLEET_PYTHON=sys.executable,
                   PYTHONPATH=str(ROOT))
        if flags is not None:
            env["FLEET_FLAGS_COMMAND"] = flags
        done = subprocess.run(["/bin/sh", str(GUARD)], input=json.dumps({"session_id": session}),
                              capture_output=True, text=True, env=env, check=True)
        return json.loads(done.stdout) if done.stdout.strip() else None

    def ingest(self, key):
        box = Inbox(self.state, "operator")
        try:
            box.ingest([Event(key, "agent", "engine", "worker", "a" * 40)], 0.0)
        finally:
            box.close()

    def test_clean_inbox_with_listener_allows_turn_end(self):
        self.assertIsNone(self.guard())

    def test_unhandled_event_blocks_until_acknowledged(self):
        self.ingest("agent:engine:turn1")
        verdict = self.guard()
        self.assertEqual(verdict["decision"], "block")
        self.assertIn("1 unhandled", verdict["reason"])
        box = Inbox(self.state, "operator")
        try:
            box.ack(["agent:engine:turn1"])
        finally:
            box.close()
        self.assertIsNone(self.guard())

    def test_missing_listener_blocks(self):
        verdict = self.guard(pattern="no-such-listener-process-anywhere")
        self.assertEqual(verdict["decision"], "block")
        self.assertIn("listener", verdict["reason"])

    def test_other_sessions_pass_through(self):
        self.ingest("agent:engine:turn2")
        self.assertIsNone(self.guard(session="someone-else"))

    def test_flags_command_output_blocks_turn_end(self):
        verdict = self.guard(flags="printf 'NOT STARTED engine\\nANSWER DIRECTION\\n'")
        self.assertEqual(verdict["decision"], "block")
        self.assertIn("NOT STARTED engine", verdict["reason"])
        self.assertIn("ANSWER DIRECTION", verdict["reason"])

    def test_silent_flags_command_allows_turn_end(self):
        self.assertIsNone(self.guard(flags="printf '\\n'"))

    def test_inbox_check_runs_before_flags(self):
        self.ingest("agent:engine:turn2")
        verdict = self.guard(flags="echo QUEUED WORK engine")
        self.assertIn("1 unhandled", verdict["reason"])


if __name__ == "__main__":
    unittest.main()
