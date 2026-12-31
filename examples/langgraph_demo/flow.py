"""One LangGraph flow: plan, then read a file through the tool gate, then summarize.

The model is a recorded script. Nothing in this demo opens a network connection.
The engine does not launch this flow; run it with the optional LangGraph extra.

    python examples/langgraph_demo/flow.py --workdir <absolute-directory> --gate allow|deny
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, TypedDict

_SRC = Path(__file__).resolve().parents[2] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from langgraph.graph import END, START, StateGraph

from saphan_agent.events import Emitter
from saphan_agent.hook import Verdict
from saphan_agent.langgraph import (
    EXIT_REFUSED,
    FlowResult,
    ToolRefusal,
    gated_tool,
    run_flow,
)

# The demo graph is plan → act → summarize. max_steps matches that count.
DEMO_MAX_STEPS = 3
INPUT_FILE_NAME = "input.txt"
READ_TOOL_NAME = "read_file"
PLAN_REPLY = "read input.txt"
SUMMARY_REPLY = "noted"
CLASS_WORKDIR = "flow-workdir-unusable"
DETAIL_WORKDIR = "workdir must be an absolute directory"


class DemoState(TypedDict, total=False):
    plan: str
    tool_result: str
    summary: str
    refused: bool


class RecordedModel:
    """Returns scripted replies in order. It has no network client."""

    def __init__(self, replies: tuple[str, ...]) -> None:
        self._replies = replies
        self._index = 0

    def complete(self, prompt: str) -> str:
        if self._index >= len(self._replies):
            raise IndexError("recorded-model-exhausted")
        reply = self._replies[self._index]
        self._index += 1
        return reply


class DecisionGate:
    """Gate double with the same ``tool_before`` shape as ``HookClient``."""

    def __init__(self, decision: str) -> None:
        self._decision = decision

    def tool_before(self, tool: str, args: dict[str, object], cwd: str) -> Verdict:
        if self._decision == "allow":
            return Verdict(True)
        return Verdict(False, "tool-before-denied", "denied")


def make_reader(root: Path):
    """Read a file that stays inside ``root`` after resolution."""

    def read_file(path: str) -> str:
        if os.path.isabs(path):
            raise ValueError("path-outside-workdir")
        base = root.resolve()
        candidate = (base / path).resolve()
        if not candidate.is_relative_to(base):
            raise ValueError("path-outside-workdir")
        return candidate.read_text(encoding="utf-8")

    return read_file


def build_graph(model: RecordedModel, tool: Any):
    """Compile plan → act → summarize. Act ends the graph when the tool is refused."""

    def plan(state: DemoState) -> DemoState:
        return {"plan": model.complete("plan")}

    def act(state: DemoState) -> DemoState:
        result = tool(INPUT_FILE_NAME)
        if isinstance(result, ToolRefusal):
            return {"refused": True, "tool_result": ""}
        return {"refused": False, "tool_result": result}

    def summarize(state: DemoState) -> DemoState:
        return {"summary": model.complete("summarize")}

    def after_act(state: DemoState) -> str:
        if state.get("refused"):
            return END
        return "summarize"

    graph = StateGraph(DemoState)
    graph.add_node("plan", plan)
    graph.add_node("act", act)
    graph.add_node("summarize", summarize)
    graph.add_edge(START, "plan")
    graph.add_edge("plan", "act")
    graph.add_conditional_edges("act", after_act, {"summarize": "summarize", END: END})
    graph.add_edge("summarize", END)
    return graph.compile()


def run_demo(
    workdir: str,
    gate: Any,
    emitter: Emitter,
    *,
    max_steps: int = DEMO_MAX_STEPS,
    reader: Any = None,
) -> FlowResult:
    """Run the demo graph. Events are written by ``emitter``."""

    if not os.path.isabs(workdir) or not os.path.isdir(workdir):
        emitter.emit("loop.started", detail="langgraph")
        emitter.emit("loop.refusal", refusal_class=CLASS_WORKDIR, detail=DETAIL_WORKDIR)
        emitter.emit("loop.finished", outcome="refused", exit=EXIT_REFUSED)
        return FlowResult("refused", EXIT_REFUSED, CLASS_WORKDIR)
    root = Path(workdir)
    read_file = reader if reader is not None else make_reader(root)
    tool = gated_tool(read_file, name=READ_TOOL_NAME, gate=gate, emitter=emitter, cwd=str(root))
    model = RecordedModel((PLAN_REPLY, SUMMARY_REPLY))
    return run_flow(build_graph(model, tool), {}, emitter=emitter, max_steps=max_steps)


def build_result_document(result: FlowResult, summary: str | None = None) -> dict:
    """Build the RESULT.json document from a FlowResult.

    At least outcome, exit_code and refusal_class; the summary, when there is
    one, is the recorded model's final reply passed in by main: no graph state
    is read. Needs no LangGraph: it only shapes what run_flow already returned.
    """

    document = {
        "exit_code": result.exit_code,
        "outcome": result.outcome,
        "refusal_class": result.refusal_class,
    }
    if summary is not None:
        document["summary"] = summary
    return document


def write_result(workdir: str, result: FlowResult, summary: str | None = None) -> None:
    """Write <workdir>/RESULT.json: one JSON document with sorted keys."""

    document = build_result_document(result, summary)
    path = Path(workdir) / "RESULT.json"
    path.write_text(json.dumps(document, sort_keys=True) + "\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    """Print the demo's event lines to stdout and return the flow's exit code."""

    parser = argparse.ArgumentParser(description="Run the recorded LangGraph demo")
    parser.add_argument("--workdir", required=True)
    parser.add_argument("--gate", required=True, choices=("allow", "deny"))
    args = parser.parse_args(argv)
    result = run_demo(args.workdir, DecisionGate(args.gate), Emitter([]))
    summary = SUMMARY_REPLY if args.gate == "allow" and result.outcome == "done" else None
    if result.outcome == "refused" and result.refusal_class == CLASS_WORKDIR:
        return result.exit_code
    write_result(args.workdir, result, summary)
    return result.exit_code


if __name__ == "__main__":
    raise SystemExit(main())
