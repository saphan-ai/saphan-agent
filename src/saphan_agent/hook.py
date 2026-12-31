import json
import os
import re
import subprocess
from dataclasses import dataclass

from .capture import OutputLimitExceeded, run_bounded


@dataclass(frozen=True)
class Verdict:
    allowed: bool
    refusal_class: str = ""
    reason: str = ""


_DIGEST = re.compile(r"sha256:[0-9a-f]{64}")


class HookClient:
    def __init__(self, binary: str, role: str, mode: str, timeout_seconds: float, max_output_bytes: int = 65536, max_input_bytes: int = 65536, *, flow_manifest: str, flow_manifest_digest: str):
        if not os.path.isabs(binary):
            raise ValueError("tool-before-binary-relative: provide an absolute binary path")
        if not role or not mode:
            raise ValueError("tool-before-class-unnamed: role and mode are required")
        if timeout_seconds <= 0:
            raise ValueError("tool-before-timeout-invalid: timeout must be positive")
        if max_output_bytes <= 0:
            raise ValueError("tool-before-output-limit-invalid: max_output_bytes must be positive")
        if max_input_bytes <= 0:
            raise ValueError("tool-before-input-limit-invalid: max_input_bytes must be positive")
        if not isinstance(flow_manifest, str) or not os.path.isabs(flow_manifest):
            raise ValueError("tool-before-manifest-relative: provide an absolute flow manifest path")
        if not isinstance(flow_manifest_digest, str) or _DIGEST.fullmatch(flow_manifest_digest) is None:
            raise ValueError("tool-before-manifest-digest-invalid: flow manifest digest must be sha256: followed by 64 lowercase hex characters")
        self._argv = [binary, "hook", "tool.before", "--vendor", "framework", "--role", role, "--mode", mode, "--framework-input-max-bytes", str(max_input_bytes), "--flow-manifest", flow_manifest, "--flow-manifest-digest", flow_manifest_digest]
        self._timeout = timeout_seconds
        self._max_output_bytes = max_output_bytes
        self._max_input_bytes = max_input_bytes

    def tool_before(self, tool: str, args: dict[str, object], cwd: str) -> Verdict:
        if not os.path.isabs(cwd):
            return Verdict(False, "tool-before-cwd-relative", "tool.before needs an absolute workdir. NEXT — provide the run workdir")
        try:
            document = {"tool_name": tool, "tool_input": args, "cwd": cwd}
            if not _pieces_bounded(document, self._max_input_bytes):
                return Verdict(False, "tool-before-input-limit", "tool.before input exceeds its configured ceiling. NEXT — reduce tool arguments")
            payload = bytearray()
            for piece in json.JSONEncoder(allow_nan=False).iterencode(document):
                encoded = piece.encode()
                if len(payload) + len(encoded) > self._max_input_bytes:
                    return Verdict(False, "tool-before-input-limit", "tool.before input exceeds its configured ceiling. NEXT — reduce tool arguments")
                payload.extend(encoded)
        except (TypeError, ValueError, RecursionError):
            return Verdict(False, "tool-before-payload-unserializable", "tool.before payload is not JSON. NEXT — pass JSON tool arguments")
        try:
            response = run_bounded(
                self._argv,
                input=bytes(payload),
                timeout=self._timeout,
                max_output_bytes=self._max_output_bytes,
                cwd=cwd,
            )
        except OutputLimitExceeded:
            return Verdict(
                False,
                "tool-before-output-limit",
                "tool.before exceeded its configured output limit. NEXT — inspect the hook and its configured limit",
            )
        except FileNotFoundError:
            return Verdict(False, "tool-before-unavailable", "tool.before is unavailable")
        except subprocess.TimeoutExpired:
            return Verdict(False, "tool-before-deadline", "tool.before did not answer before its configured deadline")
        except OSError:
            return Verdict(False, "tool-before-broken", "tool.before could not start")

        if response.stdout == b"":
            if response.returncode == 0:
                return Verdict(True)
            return Verdict(False, "tool-before-broken", "tool.before exited unsuccessfully")
        try:
            answer = json.loads(response.stdout)
            hook_output = answer["hookSpecificOutput"]
            if (
                hook_output["hookEventName"] == "PreToolUse"
                and hook_output["permissionDecision"] == "deny"
                and isinstance(hook_output["permissionDecisionReason"], str)
            ):
                return Verdict(False, "tool-before-denied", hook_output["permissionDecisionReason"])
        except (ValueError, TypeError, KeyError):
            pass
        return Verdict(False, "tool-before-answer-unreadable", "tool.before returned an unrecognised verdict")


def _pieces_bounded(value: object, ceiling: int) -> bool:
    if isinstance(value, str):
        return len(value) <= ceiling
    if isinstance(value, dict):
        return len(value) <= ceiling and all(_pieces_bounded(key, ceiling) and _pieces_bounded(item, ceiling) for key, item in value.items())
    if isinstance(value, (list, tuple)):
        return len(value) <= ceiling and all(_pieces_bounded(item, ceiling) for item in value)
    if isinstance(value, int):
        return value.bit_length() <= ceiling * 4
    return True
