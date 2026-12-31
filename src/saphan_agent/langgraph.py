"""Optional LangGraph adapter.

Importing ``saphan_agent`` does not import this module, and this module is the
only place LangGraph is imported. The engine does not launch flows; a caller
runs a compiled graph through :func:`run_flow` and supplies the tool gate.
"""

from __future__ import annotations

import contextvars
import functools
import inspect
import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from langgraph.config import get_config
from langgraph.errors import GraphInterrupt, GraphRecursionError

from .events import Emitter
from .hook import Verdict

# Measured on langgraph==1.2.24: a graph of N node tasks needs recursion_limit
# N+1. Limit N runs the N bodies and then raises, because leaving the graph
# takes one more tick. The task-start check below is what stops a further node
# before its body runs.
_RECURSION_EXIT_TICK = 1

# A node name is emitted as the graph gave it, cut to this many characters.
MAX_NODE_CHARS = 128

OUTCOME_DONE = "done"
OUTCOME_REFUSED = "refused"
OUTCOME_FAILED = "failed"
EXIT_DONE = 0
EXIT_REFUSED = 1
EXIT_FAILED = 2

CLASS_DECISION_UNSUPPORTED = "flow-decision-unsupported"
CLASS_STEP_LIMIT = "flow-step-limit"
CLASS_GATE_BROKEN = "tool-before-broken"
CLASS_GATE_DEADLINE = "tool-before-deadline"
CLASS_GATE_UNREADABLE = "tool-before-answer-unreadable"
CLASS_CWD_RELATIVE = "tool-before-cwd-relative"
CLASS_PAYLOAD = "tool-before-payload-unserializable"

DETAIL_DECISION_UNSUPPORTED = "interrupts are refused"
DETAIL_STEP_LIMIT = "step limit exceeded"
DETAIL_GATE_BROKEN = "tool gate raised"
DETAIL_GATE_DEADLINE = "tool gate did not answer"
DETAIL_GATE_UNREADABLE = "tool gate returned an unrecognised verdict"
DETAIL_CWD_RELATIVE = "tool gate needs an absolute workdir"
DETAIL_PAYLOAD = "tool arguments are not JSON"

_REFUSALS: contextvars.ContextVar[list[ToolRefusal] | None] = contextvars.ContextVar(
    "saphan_langgraph_refusals",
    default=None,
)


@dataclass(frozen=True)
class ToolRefusal:
    """A tool call that did not run. A graph routes on this value."""

    refusal_class: str
    reason: str


@dataclass(frozen=True)
class FlowResult:
    """How :func:`run_flow` ended. ``refusal_class`` is empty when the run finished normally."""

    outcome: str
    exit_code: int
    refusal_class: str = ""


@dataclass
class _Drive:
    executed: int
    started: int = 0
    stop: bool = False
    outcome: str = OUTCOME_DONE
    exit_code: int = EXIT_DONE
    refusal_class: str = ""
    refusals: list[ToolRefusal] = field(default_factory=list)


def gated_tool(
    fn: Callable[..., Any],
    *,
    name: str,
    gate: Any,
    emitter: Emitter,
    cwd: str,
) -> Callable[..., Any]:
    """Return ``fn`` wrapped so the gate is asked before it runs.

    Allowed calls emit ``loop.tool`` and return ``fn``'s result. Every other
    path emits ``loop.refusal``, does not call ``fn``, and returns a
    :class:`ToolRefusal`. Inner events go through a child-mode emitter.

    A function with ``*args`` or ``**kwargs`` is refused here with
    ``ValueError``: the gate is shown the bound arguments by parameter name, and
    a variadic parameter would hide a ``path`` inside a nested ``args`` or
    ``kwargs`` value that a gate looking at top-level keys does not read.
    """

    _refuse_variadic(fn)

    @functools.wraps(fn)
    def wrapped(*args: Any, **kwargs: Any) -> Any:
        refusal = _refusal_for_call(fn, name, gate, cwd, args, kwargs)
        if refusal is not None:
            _emit_refusal(emitter, refusal.refusal_class, refusal.reason)
            return _record(refusal)
        _emit_tool(emitter, name, _call_arguments(fn, args, kwargs) or {})
        return fn(*args, **kwargs)

    return wrapped


def _refuse_variadic(fn: Callable[..., Any]) -> None:
    try:
        parameters = inspect.signature(fn).parameters.values()
    except (TypeError, ValueError):
        return  # an unreadable signature is refused per call by _call_arguments
    for parameter in parameters:
        if parameter.kind in (inspect.Parameter.VAR_POSITIONAL, inspect.Parameter.VAR_KEYWORD):
            raise ValueError(
                f"gated-tool-variadic: parameter {parameter.name!r} is variadic, so the gate could not see its values by name. "
                "NEXT — give the tool named parameters"
            )


def run_flow(graph: Any, inputs: Any, *, emitter: Emitter, max_steps: int) -> FlowResult:
    """Stream ``graph`` and close the run on ``emitter``.

    Emits ``loop.started``, one ``loop.iteration`` per finished node task, and
    ``loop.finished``. A refused tool, an ``interrupt()``, or ``max_steps``
    means the run closes ``refused``; for a refused tool the graph is not
    stopped at the refusal and keeps running to its end. An exception ends it
    ``failed`` with the exception's class name and never its message. The run
    is not resumed.
    """

    if emitter.is_child:
        raise ValueError(
            "loop-event-reserved: run_flow needs the parent emitter. NEXT — pass an emitter that can close the run"
        )
    refusals: list[ToolRefusal] = []
    token = _REFUSALS.set(refusals)
    drive = _Drive(executed=0, refusals=refusals)
    started = False
    try:
        emitter.emit("loop.started", detail="langgraph")
        started = True
        if type(max_steps) is not int or max_steps < 1:
            _stop_steps(drive, emitter.child())
        else:
            _drive_graph(graph, inputs, emitter, max_steps, drive)
    except Exception as exc:
        if drive.outcome == OUTCOME_DONE:
            drive.outcome = OUTCOME_FAILED
            drive.exit_code = EXIT_FAILED
            drive.refusal_class = type(exc).__name__
    finally:
        _REFUSALS.reset(token)
    if started:
        _emit_finished(emitter, drive)
    return FlowResult(drive.outcome, drive.exit_code, drive.refusal_class)


def _drive_graph(graph: Any, inputs: Any, emitter: Emitter, max_steps: int, drive: _Drive) -> None:
    child = emitter.child()
    config = {"recursion_limit": max_steps + _RECURSION_EXIT_TICK}
    stream = graph.stream(inputs, config, stream_mode="tasks")
    try:
        for chunk in stream:
            _on_chunk(chunk, child, max_steps, drive)
            if drive.stop:
                break
    except GraphRecursionError:
        if drive.outcome == OUTCOME_DONE:
            _stop_steps(drive, child)
    except GraphInterrupt:
        if drive.outcome == OUTCOME_DONE:
            _stop_interrupt(drive, child)
    except Exception as exc:
        if drive.outcome == OUTCOME_DONE:
            drive.outcome = OUTCOME_FAILED
            drive.exit_code = EXIT_FAILED
            drive.refusal_class = type(exc).__name__
    finally:
        _close_stream(stream, drive)
    if drive.outcome == OUTCOME_DONE and drive.refusals:
        drive.outcome = OUTCOME_REFUSED
        drive.exit_code = EXIT_REFUSED
        drive.refusal_class = drive.refusals[0].refusal_class


def _on_chunk(chunk: object, child: Emitter, max_steps: int, drive: _Drive) -> None:
    if not isinstance(chunk, dict) or not isinstance(chunk.get("name"), str):
        raise RuntimeError("langgraph-task-unreadable")
    if chunk["name"].startswith("__"):
        return
    if "result" not in chunk and "error" not in chunk:
        # Counting started tasks, not finished ones: parallel tasks of one
        # superstep all start before any finishes, so a count of finished tasks
        # would let a fan-out run past max_steps.
        if drive.started >= max_steps:
            _stop_steps(drive, child)
        else:
            drive.started += 1
        return
    if chunk.get("error") is not None:
        drive.executed += 1
        child.emit("loop.iteration", iteration=drive.executed, node=_node_label(chunk["name"]))
        drive.stop = True
        drive.outcome = OUTCOME_FAILED
        drive.exit_code = EXIT_FAILED
        drive.refusal_class = _exception_class(chunk.get("error"))
        return
    drive.executed += 1
    child.emit("loop.iteration", iteration=drive.executed, node=_node_label(chunk["name"]))
    if chunk.get("interrupts"):
        _stop_interrupt(drive, child)


def _refusal_for_call(
    fn: Callable[..., Any],
    name: str,
    gate: Any,
    cwd: str,
    args: tuple[Any, ...],
    kwargs: dict[str, Any],
) -> ToolRefusal | None:
    if not os.path.isabs(cwd):
        return ToolRefusal(CLASS_CWD_RELATIVE, DETAIL_CWD_RELATIVE)
    tool_args = _call_arguments(fn, args, kwargs)
    if tool_args is None:
        return ToolRefusal(CLASS_PAYLOAD, DETAIL_PAYLOAD)
    try:
        verdict = gate.tool_before(name, tool_args, cwd)
    except (subprocess.TimeoutExpired, TimeoutError):
        return ToolRefusal(CLASS_GATE_DEADLINE, DETAIL_GATE_DEADLINE)
    except Exception:
        return ToolRefusal(CLASS_GATE_BROKEN, DETAIL_GATE_BROKEN)
    return _refusal_from_verdict(verdict)


def _refusal_from_verdict(verdict: object) -> ToolRefusal | None:
    if isinstance(verdict, Verdict) and verdict.allowed is True:
        return None
    if not isinstance(verdict, Verdict) or verdict.allowed is not False:
        return ToolRefusal(CLASS_GATE_UNREADABLE, DETAIL_GATE_UNREADABLE)
    if isinstance(verdict.refusal_class, str) and verdict.refusal_class:
        refusal_class = verdict.refusal_class
    else:
        refusal_class = CLASS_GATE_UNREADABLE
    reason = verdict.reason if isinstance(verdict.reason, str) else ""
    return ToolRefusal(refusal_class, reason)


def _call_arguments(fn: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> dict[str, Any] | None:
    try:
        bound = inspect.signature(fn).bind(*args, **kwargs)
        bound.apply_defaults()
    except (TypeError, ValueError):
        return None
    payload = dict(bound.arguments)
    try:
        json.dumps(payload, allow_nan=False)
    except (TypeError, ValueError):
        return None
    return payload


def _record(refusal: ToolRefusal) -> ToolRefusal:
    bucket = _REFUSALS.get()
    if bucket is not None:
        bucket.append(refusal)
    return refusal


def _node_label(name: str) -> str:
    """A graph node's own name, cut to ``MAX_NODE_CHARS`` characters."""
    return name[:MAX_NODE_CHARS]


def _running_node() -> str | None:
    """The node whose body is running now, from LangGraph's own run context.

    ``None`` outside a graph run, so a tool called by hand emits no ``node``.
    ``get_config`` raises ``RuntimeError`` when there is no runnable context;
    any other error is a real fault and is not swallowed here.
    """
    try:
        config = get_config()
    except RuntimeError:
        return None
    metadata = config.get("metadata") if isinstance(config, dict) else None
    name = metadata.get("langgraph_node") if isinstance(metadata, dict) else None
    if isinstance(name, str) and name:
        return _node_label(name)
    return None


def _emit_refusal(emitter: Emitter, refusal_class: str, reason: str) -> None:
    child = emitter.child()
    node = _running_node()
    if reason:
        child.emit("loop.refusal", refusal_class=refusal_class, detail=reason, node=node)
        return
    child.emit("loop.refusal", refusal_class=refusal_class, node=node)


def _emit_tool(emitter: Emitter, name: str, tool_args: dict[str, Any]) -> None:
    path = tool_args.get("path")
    node = _running_node()
    if isinstance(path, str) and path and not os.path.isabs(path):
        emitter.child().emit("loop.tool", tool=name, path=path, node=node)
        return
    emitter.child().emit("loop.tool", tool=name, node=node)


def _emit_finished(emitter: Emitter, drive: _Drive) -> None:
    if drive.outcome == OUTCOME_FAILED and drive.refusal_class:
        emitter.emit("loop.finished", outcome=drive.outcome, exit=drive.exit_code, refusal_class=drive.refusal_class)
        return
    emitter.emit("loop.finished", outcome=drive.outcome, exit=drive.exit_code)


def _stop_steps(drive: _Drive, child: Emitter) -> None:
    _emit_refusal(child, CLASS_STEP_LIMIT, DETAIL_STEP_LIMIT)
    drive.stop = True
    drive.outcome = OUTCOME_REFUSED
    drive.exit_code = EXIT_REFUSED
    drive.refusal_class = CLASS_STEP_LIMIT


def _stop_interrupt(drive: _Drive, child: Emitter) -> None:
    _emit_refusal(child, CLASS_DECISION_UNSUPPORTED, DETAIL_DECISION_UNSUPPORTED)
    drive.stop = True
    drive.outcome = OUTCOME_REFUSED
    drive.exit_code = EXIT_REFUSED
    drive.refusal_class = CLASS_DECISION_UNSUPPORTED


def _exception_class(error: object) -> str:
    if isinstance(error, BaseException):
        return type(error).__name__
    return "Exception"


def _close_stream(stream: Any, drive: _Drive) -> None:
    close = getattr(stream, "close", None)
    if close is None:
        return
    try:
        close()
    except Exception as exc:
        if drive.outcome == OUTCOME_DONE:
            drive.outcome = OUTCOME_FAILED
            drive.exit_code = EXIT_FAILED
            drive.refusal_class = type(exc).__name__
