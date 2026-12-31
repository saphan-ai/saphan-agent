import json
import sys
import threading
from typing import TextIO


EVENTS = (
    "loop.started",
    "loop.iteration",
    "loop.tool",
    "loop.refusal",
    "loop.reasoning",
    "loop.decision",
    "loop.finished",
)

_LOCK = threading.Lock()
_FIELDS = frozenset({"iteration", "class", "tool", "path", "detail", "outcome", "exit", "base_url", "decision", "node"})


class Emitter:
    def __init__(
        self,
        scrub_values: list[str],
        output: TextIO | None = None,
        max_event_bytes: int = 65536,
        child_mode: bool = False,
        min_scrub_value_bytes: int = 8,
    ):
        if max_event_bytes <= 0:
            raise ValueError("loop-event-limit-invalid: max_event_bytes must be positive")
        if min_scrub_value_bytes <= 0:
            raise ValueError("loop-scrub-min-invalid: min_scrub_value_bytes must be positive")
        if any(0 < len(value.encode("utf-8")) < min_scrub_value_bytes for value in scrub_values):
            raise ValueError("loop-scrub-value-too-short: configured value is too short. NEXT — supply a longer secret or set an explicit minimum")
        self._scrub = sorted({value for value in scrub_values if value}, key=len, reverse=True)
        self._output = output if output is not None else sys.stdout
        self._max_event_bytes = max_event_bytes
        self._child_mode = child_mode

    @property
    def is_child(self) -> bool:
        """True when this emitter cannot set lifecycle events or an outcome."""
        return self._child_mode

    def child(self) -> "Emitter":
        """Return an emitter on the same stream that cannot close the run.

        It shares the output, scrub list and byte ceiling and sets ``child_mode``.
        Its minimum scrub length is 1 because this emitter already enforced its own.
        A child returns itself.
        """
        if self._child_mode:
            return self
        return Emitter(
            list(self._scrub),
            output=self._output,
            max_event_bytes=self._max_event_bytes,
            child_mode=True,
            min_scrub_value_bytes=1,
        )

    def _scrub_value(self, value: object) -> object:
        if isinstance(value, str):
            for secret in self._scrub:
                value = value.replace(secret, "[redacted]")
            return value
        if isinstance(value, dict):
            return {self._scrub_value(key): self._scrub_value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self._scrub_value(item) for item in value]
        return value

    def emit(self, event: str, *, refusal_class: str | None = None, **fields: object) -> None:
        if event not in EVENTS:
            raise ValueError(f"loop-event-unknown: {event}")
        if "event" in fields:
            raise ValueError("loop-event-duplicate: event is positional")
        if refusal_class is not None:
            if "class" in fields:
                raise ValueError("loop-event-field-duplicate: class and refusal_class both set")
            fields["class"] = refusal_class
        unknown = set(fields) - _FIELDS
        if unknown:
            raise ValueError("loop-event-field-unknown: event carries undeclared fields. NEXT — use loop.Event fields")
        if self._child_mode and (event in {"loop.started", "loop.finished"} or "outcome" in fields or "exit" in fields):
            raise ValueError("loop-event-reserved: child cannot set lifecycle or outcome. NEXT — let the adapter close the run")
        line = json.dumps(
            {"event": event, **{key: self._scrub_value(value) for key, value in fields.items() if value is not None}},
            separators=(",", ":"),
            ensure_ascii=False,
        )
        if len(line.encode("utf-8")) + 1 > self._max_event_bytes:
            raise ValueError("loop-event-too-large: event exceeds max_event_bytes. NEXT — reduce the event or raise the configured limit")
        with _LOCK:
            self._output.write(line + "\n")
            self._output.flush()
