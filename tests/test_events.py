import io
import json
import unittest
from pathlib import Path

from saphan_agent.events import Emitter, EVENTS


class EventTests(unittest.TestCase):
    def test_each_event_is_one_json_line(self):
        output = io.StringIO()
        emitter = Emitter([], output=output)
        for event in EVENTS:
            emitter.emit(event, iteration=1, detail="ok")
        lines = output.getvalue().splitlines()
        self.assertEqual(len(lines), len(EVENTS))
        self.assertEqual([json.loads(line)["event"] for line in lines], list(EVENTS))

    def test_detail_scrubs_each_secret_value(self):
        output = io.StringIO()
        emitter = Emitter(["secret-one", "secret-two"], output=output)
        emitter.emit("loop.refusal", detail="secret-one and secret-two")
        line = output.getvalue()
        self.assertNotIn("secret-one", line)
        self.assertNotIn("secret-two", line)
        self.assertEqual(json.loads(line)["detail"], "[redacted] and [redacted]")

    def test_secret_values_do_not_escape_in_other_event_fields(self):
        output = io.StringIO()
        emitter = Emitter(["secret-value"], output=output)
        emitter.emit(
            "loop.decision",
            path="secret-value",
            decision={"id": "d1", "session": "run1", "asked": "secret-value?", "choices": ["secret-value", "deny"]},
        )
        line = output.getvalue()
        self.assertNotIn("secret-value", line)
        self.assertEqual(json.loads(line)["decision"]["choices"][0], "[redacted]")

    def test_unknown_event_refuses_without_output(self):
        output = io.StringIO()
        emitter = Emitter([], output=output)
        with self.assertRaisesRegex(ValueError, "loop-event-unknown"):
            emitter.emit("loop.unlisted")
        self.assertEqual(output.getvalue(), "")

    def test_oversized_event_refuses_before_writing(self):
        output = io.StringIO()
        emitter = Emitter([], output=output, max_event_bytes=64)
        with self.assertRaisesRegex(ValueError, "loop-event-too-large"):
            emitter.emit("loop.reasoning", detail="x" * 64)
        self.assertEqual(output.getvalue(), "")

    def test_event_limit_counts_utf8_bytes(self):
        output = io.StringIO()
        emitter = Emitter([], output=output, max_event_bytes=64)
        with self.assertRaisesRegex(ValueError, "loop-event-too-large"):
            emitter.emit("loop.reasoning", detail="ą" * 32)
        self.assertEqual(output.getvalue(), "")

    def test_unknown_field_refuses_without_output(self):
        output = io.StringIO()
        emitter = Emitter([], output=output)
        with self.assertRaisesRegex(ValueError, "loop-event-field-unknown"):
            emitter.emit("loop.tool", foo="bar", outcome="done")
        self.assertEqual(output.getvalue(), "")

    def test_child_mode_refuses_lifecycle_and_outcome_fields(self):
        output = io.StringIO()
        emitter = Emitter([], output=output, child_mode=True)
        for event, fields in (
            ("loop.started", {}),
            ("loop.finished", {"outcome": "done", "exit": 0}),
            ("loop.tool", {"outcome": "done"}),
        ):
            with self.subTest(event=event), self.assertRaisesRegex(ValueError, "loop-event-reserved"):
                emitter.emit(event, **fields)
        self.assertEqual(output.getvalue(), "")

    def test_refusal_class_alias_uses_wire_key(self):
        output = io.StringIO()
        Emitter([], output=output, child_mode=True).emit("loop.refusal", refusal_class="tool-before-denied")
        self.assertEqual(json.loads(output.getvalue()), {"event": "loop.refusal", "class": "tool-before-denied"})

    def test_short_scrub_value_is_refused_before_output(self):
        with self.assertRaisesRegex(ValueError, "loop-scrub-value-too-short"):
            Emitter(["a"])
        Emitter(["a"], min_scrub_value_bytes=1)

    def test_golden_wire_lines(self):
        golden_dir = Path(__file__).parent / "golden"
        cases = {
            "loop.started": {"detail": "began"},
            "loop.iteration": {"iteration": 1},
            "loop.tool": {"tool": "Read", "path": "input.json", "detail": "read input"},
            "loop.refusal": {"class": "tool-before-denied", "detail": "denied"},
            "loop.reasoning": {"detail": "reason"},
            "loop.decision": {"decision": {"id": "approve", "session": "run-1", "asked": "Proceed?", "choices": ["yes", "no"]}},
            "loop.finished": {"outcome": "done", "exit": 0},
        }
        self.assertEqual(set(cases), set(EVENTS))
        for event, fields in cases.items():
            with self.subTest(event=event):
                output = io.StringIO()
                Emitter([], output=output).emit(event, **fields)
                self.assertEqual(output.getvalue(), (golden_dir / f"{event}.jsonl").read_text())


if __name__ == "__main__":
    unittest.main()
