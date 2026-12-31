import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from saphan_agent.capture import OutputLimitExceeded
from saphan_agent.hook import HookClient


MANIFEST_PATH = "/work/flow.manifest.json"
MANIFEST_DIGEST = "sha256:" + "ab" * 32
MANIFEST = {"flow_manifest": MANIFEST_PATH, "flow_manifest_digest": MANIFEST_DIGEST}


class HookTests(unittest.TestCase):
    def setUp(self):
        self.client = HookClient("/opt/saphan-agent", "executor", "loop", 1.0, **MANIFEST)

    @patch("saphan_agent.hook.run_bounded")
    def test_silence_allows_and_carries_payload(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b"", b"")
        verdict = self.client.tool_before("Bash", {"command": "git status"}, "/work")
        self.assertTrue(verdict.allowed)
        self.assertEqual(json.loads(run.call_args.kwargs["input"])["tool_input"]["command"], "git status")
        self.assertEqual(run.call_args.args[0], ["/opt/saphan-agent", "hook", "tool.before", "--vendor", "framework", "--role", "executor", "--mode", "loop", "--framework-input-max-bytes", "65536", "--flow-manifest", MANIFEST_PATH, "--flow-manifest-digest", MANIFEST_DIGEST])
        self.assertEqual(run.call_args.kwargs["cwd"], "/work")

    @patch("saphan_agent.hook.run_bounded")
    def test_default_vendor_deny_envelope_with_exit_zero_denies(self, run):
        answer = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "blocked"}}
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(answer).encode(), b"")
        verdict = self.client.tool_before("Bash", {"command": "git status"}, "/work")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.reason, "blocked")

    @patch("saphan_agent.hook.run_bounded")
    def test_framework_style_exit_two_envelope_keeps_denial_reason(self, run):
        answer = {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": "deny", "permissionDecisionReason": "outside write set"}}
        run.return_value = subprocess.CompletedProcess([], 2, json.dumps(answer).encode(), b"")
        verdict = self.client.tool_before("Write", {"file_path": "/other/result"}, "/work")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.refusal_class, "tool-before-denied")
        self.assertEqual(verdict.reason, "outside write set")

    @patch("saphan_agent.hook.run_bounded")
    def test_missing_verb_denies(self, run):
        run.side_effect = FileNotFoundError("missing")
        verdict = self.client.tool_before("Read", {}, "/work")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.refusal_class, "tool-before-unavailable")

    @patch("saphan_agent.hook.run_bounded")
    def test_timeout_denies(self, run):
        run.side_effect = subprocess.TimeoutExpired("tool.before", 1.0)
        verdict = self.client.tool_before("Read", {}, "/work")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.refusal_class, "tool-before-deadline")
        self.assertEqual(run.call_args.kwargs["timeout"], 1.0)

    @patch("saphan_agent.hook.run_bounded")
    def test_nonzero_and_unrecognised_output_deny(self, run):
        for response in (
            subprocess.CompletedProcess([], 2, b"", b""),
            subprocess.CompletedProcess([], 0, b"not json", b""),
            subprocess.CompletedProcess([], 0, b'{}', b""),
        ):
            run.return_value = response
            with self.subTest(response=response):
                self.assertFalse(self.client.tool_before("Read", {}, "/work").allowed)

    @patch("saphan_agent.hook.run_bounded")
    def test_other_answer_is_unreadable_even_with_exit_two(self, run):
        for exit_code in (0, 2):
            run.return_value = subprocess.CompletedProcess([], exit_code, b'{"permissionDecision":"allow"}', b"")
            verdict = self.client.tool_before("Read", {}, "/work")
            self.assertFalse(verdict.allowed)
            self.assertEqual(verdict.refusal_class, "tool-before-answer-unreadable")

    @patch("saphan_agent.hook.run_bounded")
    def test_output_overflow_denies_without_echoing_output(self, run):
        run.side_effect = OutputLimitExceeded()
        verdict = self.client.tool_before("Read", {}, "/work")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.refusal_class, "tool-before-output-limit")
        self.assertNotIn("secret", verdict.reason)
        self.assertIn("NEXT —", verdict.reason)

    @patch("saphan_agent.hook.run_bounded")
    def test_unserializable_tool_arguments_deny_before_spawn(self, run):
        verdict = self.client.tool_before("Read", {"path": object()}, "/work")
        self.assertEqual(verdict.refusal_class, "tool-before-payload-unserializable")
        run.assert_not_called()

    @patch("saphan_agent.hook.run_bounded")
    def test_oversized_input_denies_before_spawn(self, run):
        client = HookClient("/opt/saphan-agent", "executor", "loop", 1.0, max_input_bytes=128, **MANIFEST)
        with patch("saphan_agent.hook.json.JSONEncoder.iterencode", side_effect=AssertionError("oversized value was serialized")) as encode:
            verdict = client.tool_before("Write", {"content": "x" * 1024}, "/work")
        encode.assert_not_called()
        self.assertEqual(verdict.refusal_class, "tool-before-input-limit")
        run.assert_not_called()

    @patch("saphan_agent.hook.run_bounded")
    def test_argv_carries_manifest_path_and_digest(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b"", b"")
        digest = "sha256:" + "0123456789abcdef" * 4
        client = HookClient("/opt/saphan-agent", "executor", "loop", 1.0, flow_manifest="/srv/flow/flow.manifest.json", flow_manifest_digest=digest)
        self.assertTrue(client.tool_before("Read", {}, "/work").allowed)
        argv = run.call_args.args[0]
        self.assertEqual(argv[argv.index("--flow-manifest") + 1], "/srv/flow/flow.manifest.json")
        self.assertEqual(argv[argv.index("--flow-manifest-digest") + 1], digest)

    def test_relative_manifest_path_is_refused_at_construction(self):
        for path in ("flow.manifest.json", "./flow.manifest.json", "examples/langgraph_demo/flow.manifest.json", ""):
            with self.subTest(path=path):
                with self.assertRaises(ValueError) as caught:
                    HookClient("/opt/saphan-agent", "executor", "loop", 1.0, flow_manifest=path, flow_manifest_digest=MANIFEST_DIGEST)
                self.assertTrue(str(caught.exception).startswith("tool-before-manifest-relative: "))

    def test_malformed_manifest_digest_is_refused_at_construction(self):
        good = "ab" * 32
        for digest in ("", "ab" * 32, "sha256:", "sha256:" + "ab" * 31, "sha256:" + "ab" * 33, "sha256:" + good.upper(), "sha256:" + "zz" * 32, "SHA256:" + good, "sha256:" + good + "\n"):
            with self.subTest(digest=digest):
                with self.assertRaises(ValueError) as caught:
                    HookClient("/opt/saphan-agent", "executor", "loop", 1.0, flow_manifest=MANIFEST_PATH, flow_manifest_digest=digest)
                self.assertTrue(str(caught.exception).startswith("tool-before-manifest-digest-invalid: "))

    @patch("saphan_agent.hook.run_bounded")
    def test_whitespace_is_not_silence(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b"  \n", b"")
        verdict = self.client.tool_before("Read", {}, "/work")
        self.assertFalse(verdict.allowed)
        self.assertEqual(verdict.refusal_class, "tool-before-answer-unreadable")

    def test_relative_redirect_is_judged_from_flow_workdir(self):
        with tempfile.TemporaryDirectory() as root:
            allowed = Path(root, "allowed")
            flow = Path(root, "flow")
            allowed.mkdir()
            flow.mkdir()
            hook = Path(root, "hook")
            hook.write_text(
                f"#!{sys.executable}\n"
                "import json, os, sys\n"
                "payload = json.load(sys.stdin)\n"
                "assert payload['tool_input']['command'] == 'echo x > out'\n"
                f"if not os.path.samefile(os.getcwd(), {str(allowed)!r}):\n"
                " print(json.dumps({'hookSpecificOutput': {'hookEventName': 'PreToolUse', 'permissionDecision': 'deny', 'permissionDecisionReason': 'redirect outside write set'}}))\n"
                " sys.exit(2)\n"
            )
            hook.chmod(0o700)
            previous = os.getcwd()
            try:
                os.chdir(allowed)
                client = HookClient(str(hook), "executor", "loop", 2.0, **MANIFEST)
                verdict = client.tool_before("Bash", {"command": "echo x > out"}, str(flow))
            finally:
                os.chdir(previous)
            self.assertFalse(verdict.allowed)
            self.assertEqual(verdict.reason, "redirect outside write set")


if __name__ == "__main__":
    unittest.main()
