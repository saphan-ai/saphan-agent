import json
import subprocess
import unittest
from unittest.mock import patch

from saphan_agent.capture import OutputLimitExceeded
from saphan_agent.cli import CLIRefusal, SaphanCLI


class CLITests(unittest.TestCase):
    def setUp(self):
        self.client = SaphanCLI(
            binary="/opt/saphan/bin/saphan",
            workspace="/workspace/example",
            timeout_seconds=5,
            transport="local",
        )

    @patch("saphan_agent.cli.run_bounded")
    def test_compose_reads_json_document_without_a_shell(self, run):
        run.return_value = subprocess.CompletedProcess(
            args=[], returncode=0, stdout=json.dumps({"document": "# ORDER — x"}), stderr=""
        )
        report = self.client.compose("acme-flows", "executor")
        self.assertEqual(report["document"], "# ORDER — x")
        self.assertEqual(
            run.call_args.args[0],
            ["/opt/saphan/bin/saphan", "--workspace", "/workspace/example", "--json", "order", "new", "--stream", "acme-flows", "--role", "executor"],
        )
        self.assertNotIn("shell", run.call_args.kwargs)

    @patch("saphan_agent.cli.run_bounded")
    def test_pending_and_replies_require_json_shapes(self, run):
        run.side_effect = [
            subprocess.CompletedProcess([], 0, '{"pending": []}', ""),
            subprocess.CompletedProcess([], 0, '[{"outcome": "signed"}]', ""),
        ]
        self.assertEqual(self.client.pending()["pending"], [])
        self.assertEqual(self.client.replies("track:acme-flows")[0]["outcome"], "signed")
        self.assertEqual(run.call_args.args[0][-4:], ["order", "replies", "--reply-to", "track:acme-flows"])

    @patch("saphan_agent.cli.run_bounded")
    def test_replies_null_means_no_messages(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b"null\n", b"")
        self.assertEqual(self.client.replies("track:acme-flows"), [])

    @patch("saphan_agent.cli.run_bounded")
    def test_nonzero_failure_does_not_echo_process_output(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, "secret-in-stdout", "secret-in-stderr")
        with self.assertRaises(CLIRefusal) as caught:
            self.client.pending()
        self.assertEqual(caught.exception.code, "saphan-cli-failed")
        self.assertNotIn("secret-in-", str(caught.exception))

    @patch("saphan_agent.cli.run_bounded")
    def test_missing_timeout_and_non_json_fail_closed(self, run):
        for exception, code in (
            (FileNotFoundError(), "saphan-cli-unavailable"),
            (subprocess.TimeoutExpired(cmd=[], timeout=5), "saphan-cli-timeout"),
        ):
            run.side_effect = exception
            with self.assertRaises(CLIRefusal) as caught:
                self.client.pending()
            self.assertEqual(caught.exception.code, code)
        run.side_effect = None
        run.return_value = subprocess.CompletedProcess([], 0, "not json", "")
        with self.assertRaises(CLIRefusal) as caught:
            self.client.pending()
        self.assertEqual(caught.exception.code, "saphan-cli-not-json")

    def test_arguments_and_paths_are_checked_before_a_process_starts(self):
        with self.assertRaises(ValueError):
            SaphanCLI(binary="saphan", workspace="/workspace/example", timeout_seconds=5, transport="local")
        with self.assertRaises(ValueError):
            SaphanCLI(binary="/opt/saphan", workspace="studio", timeout_seconds=5, transport="local")
        with self.assertRaises(ValueError):
            SaphanCLI(binary="/opt/saphan", workspace="/workspace/example", timeout_seconds=0, transport="local")
        with self.assertRaises(ValueError):
            self.client.compose("../other", "executor")
        with self.assertRaises(ValueError):
            self.client.replies("not a valid address!")

    @patch("saphan_agent.cli.run_bounded")
    def test_thin_pending_and_unlanded_write_verbs_refuse_without_running(self, run):
        thin = SaphanCLI(
            binary="/opt/saphan/bin/saphan",
            workspace="/workspace/example",
            timeout_seconds=5,
            transport="thin",
        )
        for operation, code in (
            (thin.pending, "saphan-verb-not-forwarded: order pending"),
            (lambda: thin.sign("/workspace/example/order.md"), "saphan-remote-signing-unavailable"),
            (lambda: thin.dispatch("/workspace/example/order.md"), "saphan-remote-placement-unavailable"),
        ):
            with self.subTest(code=code), self.assertRaises(CLIRefusal) as caught:
                operation()
            self.assertEqual(caught.exception.code, code)
            self.assertIn("NEXT —", str(caught.exception))
        run.assert_not_called()

    @patch("saphan_agent.cli.run_bounded")
    def test_output_overflow_refuses_without_echoing_output(self, run):
        run.side_effect = OutputLimitExceeded()
        with self.assertRaises(CLIRefusal) as caught:
            self.client.pending()
        self.assertEqual(caught.exception.code, "saphan-cli-output-limit")
        self.assertNotIn("secret", str(caught.exception))

    @patch("saphan_agent.cli.run_bounded")
    def test_structured_cli_refusal_preserves_only_class(self, run):
        run.return_value = subprocess.CompletedProcess(
            [], 1, b'{"refused":true,"class":"order-missing","reason":"secret-in-reason"}', b"secret-in-stderr"
        )
        with self.assertRaises(CLIRefusal) as caught:
            self.client.pending()
        self.assertEqual(caught.exception.code, "order-missing")
        self.assertNotIn("secret-in-", str(caught.exception))

    @patch("saphan_agent.cli.run_bounded")
    def test_unsettled_queue_refuses_instead_of_appearing_complete(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, b'{"pending":[],"factsUnread":"record unavailable"}', b"")
        with self.assertRaises(CLIRefusal) as caught:
            self.client.pending()
        self.assertEqual(caught.exception.code, "saphan-pending-facts-unread")

    @patch("saphan_agent.cli.run_bounded")
    def test_pending_keeps_older_and_unreadable_facts(self, run):
        report = {"pending": [], "heldBack": 1, "older": [{"path": "old.md"}], "unreadable": [{"path": "bad.md"}]}
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps(report).encode(), b"")
        self.assertEqual(self.client.pending(), report)

    @patch("saphan_agent.cli.run_bounded")
    def test_role_vocabulary_is_validated_by_engine(self, run):
        run.return_value = subprocess.CompletedProcess([], 1, b'{"refused":true,"class":"role-unknown"}', b"")
        with self.assertRaises(CLIRefusal) as caught:
            self.client.compose("acme-flows", "future-role")
        self.assertEqual(caught.exception.code, "role-unknown")
