import json
import os
import re
import subprocess

from .capture import OutputLimitExceeded, run_bounded


_STREAM = re.compile(r"[a-z0-9][a-z0-9-]*\Z")
_REPLY_TO = re.compile(r"(?:track:[a-z0-9][a-z0-9-]*|[A-Za-z0-9][A-Za-z0-9._-]*)\Z")
_REFUSAL_CLASS = re.compile(r"[a-z][a-z0-9-]*\Z")


class CLIRefusal(RuntimeError):
    def __init__(self, code: str, message: str, next_action: str = "check the configured Saphan CLI and gateway"):
        self.code = code
        super().__init__(f"{message} NEXT — {next_action}. [{code}]")


class SaphanCLI:
    def __init__(self, *, binary: str, workspace: str, timeout_seconds: float, transport: str, max_output_bytes: int = 1048576):
        if not os.path.isabs(binary) or not os.path.isabs(workspace):
            raise ValueError("binary and workspace must be absolute paths")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_output_bytes <= 0:
            raise ValueError("max_output_bytes must be positive")
        if transport not in {"local", "thin"}:
            raise ValueError("transport must be local or thin")
        self.binary = binary
        self.workspace = workspace
        self.timeout_seconds = timeout_seconds
        self.transport = transport
        self.max_output_bytes = max_output_bytes

    def compose(self, stream: str, role: str) -> dict:
        if not _STREAM.fullmatch(stream) or not _STREAM.fullmatch(role):
            raise ValueError("stream or role is outside the safe argument grammar")
        report = self._json("order", "new", "--stream", stream, "--role", role)
        if not isinstance(report, dict) or not isinstance(report.get("document"), str):
            raise CLIRefusal("saphan-cli-shape", "The order composer returned no JSON document.")
        return report

    def pending(self) -> dict:
        if self.transport == "thin":
            raise CLIRefusal(
                "saphan-verb-not-forwarded: order pending",
                "The measured gateway does not forward order pending from a thin client.",
                "read the queue in Studio or on the gateway host until a forwarding test lands",
            )
        report = self._json("order", "pending")
        if not isinstance(report, dict) or not isinstance(report.get("pending"), list):
            raise CLIRefusal("saphan-cli-shape", "The pending-order reader returned no JSON queue.")
        if report.get("factsUnread"):
            raise CLIRefusal(
                "saphan-pending-facts-unread",
                "The pending-order queue could not be settled against the record.",
                "read the record on the gateway before relying on this queue",
            )
        return report

    def sign(self, order_path: str) -> None:
        raise CLIRefusal(
            "gateway-W23-pending",
            "The measured gateway does not carry a remote order-signing ceremony.",
            "have an enrolled person sign in the Studio console until gateway W23 lands",
        )

    def dispatch(self, order_path: str) -> None:
        raise CLIRefusal(
            "gateway-W21-pending",
            "The measured gateway does not forward dispatch place from this wrapper.",
            "have the signed order placed on the Saphan side until gateway W21 lands",
        )

    def replies(self, reply_to: str) -> list:
        if not _REPLY_TO.fullmatch(reply_to):
            raise ValueError("reply_to is outside the CLI address vocabulary")
        report = self._json("order", "replies", "--reply-to", reply_to)
        if report is None:
            return []
        if not isinstance(report, list):
            raise CLIRefusal("saphan-cli-shape", "The order reply reader returned no JSON list.")
        return report

    def _json(self, *arguments):
        argv = [self.binary, "--workspace", self.workspace, "--json", *arguments]
        try:
            result = run_bounded(
                argv, input=b"", timeout=self.timeout_seconds, max_output_bytes=self.max_output_bytes
            )
        except OutputLimitExceeded:
            raise CLIRefusal("saphan-cli-output-limit", "The Saphan CLI exceeded its configured output limit.") from None
        except subprocess.TimeoutExpired:
            raise CLIRefusal("saphan-cli-timeout", "The Saphan CLI did not answer before its configured deadline.") from None
        except OSError:
            raise CLIRefusal("saphan-cli-unavailable", "The configured Saphan CLI could not start.") from None
        if result.returncode != 0:
            try:
                refusal = json.loads(result.stdout)
            except (ValueError, TypeError):
                refusal = None
            if isinstance(refusal, dict) and refusal.get("refused") is True:
                refusal_class = refusal.get("class")
                if isinstance(refusal_class, str) and _REFUSAL_CLASS.fullmatch(refusal_class):
                    raise CLIRefusal(refusal_class, "The Saphan CLI refused the request.")
            raise CLIRefusal("saphan-cli-failed", "The Saphan CLI refused the request.")
        try:
            return json.loads(result.stdout)
        except (ValueError, TypeError):
            raise CLIRefusal("saphan-cli-not-json", "The Saphan CLI returned no valid JSON document.") from None
