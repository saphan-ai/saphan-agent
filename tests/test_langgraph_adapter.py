import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from typing import TypedDict

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from saphan_agent.events import EVENTS, Emitter


def _load_demo():
    path = Path(__file__).resolve().parents[1] / "examples" / "langgraph_demo" / "flow.py"
    spec = importlib.util.spec_from_file_location("langgraph_demo_flow", path)
    if spec is None or spec.loader is None:
        raise unittest.SkipTest("langgraph demo module is not loadable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


demo = None


def setUpModule():
    global Verdict, gated_tool, run_flow
    try:
        import langgraph  # noqa: F401
        # Taken here, with the adapter, so both name the same class even when another
        # test module has re-imported ``saphan_agent`` in between.
        from saphan_agent.hook import Verdict as _Verdict
        from saphan_agent.langgraph import gated_tool as _gated_tool
        from saphan_agent.langgraph import run_flow as _run_flow
    except ImportError as exc:
        missing = getattr(exc, "name", "") or ""
        if missing == "langgraph" or missing.startswith("langgraph."):
            raise unittest.SkipTest(f"langgraph is not importable: {exc}") from exc
        raise
    Verdict = _Verdict
    gated_tool = _gated_tool
    run_flow = _run_flow


def _require_graph_api() -> None:
    """Skip a test class that builds real graphs when ``langgraph.graph`` is absent."""
    try:
        import langgraph.graph  # noqa: F401
    except ImportError as exc:
        raise unittest.SkipTest(f"langgraph.graph is not importable: {exc}") from exc


def _assert_library_events(test: unittest.TestCase, output: io.StringIO) -> list[dict]:
    parsed = []
    for line in output.getvalue().splitlines():
        payload = json.loads(line)
        event = payload.pop("event")
        test.assertIn(event, EVENTS)
        replay = io.StringIO()
        Emitter([], output=replay).emit(event, **payload)
        test.assertEqual(replay.getvalue(), line + "\n")
        parsed.append({"event": event, **payload})
    return parsed


class _RaisingGate:
    def tool_before(self, tool, args, cwd):
        raise RuntimeError("gate-broke")


class _TimeoutGate:
    def tool_before(self, tool, args, cwd):
        raise TimeoutError("gate-timed-out")


class LangGraphAdapterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        global demo
        _require_graph_api()
        demo = _load_demo()

    def test_allowing_gate_event_sequence_and_tool_call(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as root:
            Path(root, demo.INPUT_FILE_NAME).write_text("hello\n", encoding="utf-8")
            calls = {"n": 0}
            inner = demo.make_reader(Path(root))

            def read_file(path: str) -> str:
                calls["n"] += 1
                return inner(path)

            result = demo.run_demo(root, demo.DecisionGate("allow"), Emitter([], output=output), reader=read_file)
        events = _assert_library_events(self, output)
        self.assertEqual(
            [event["event"] for event in events],
            ["loop.started", "loop.iteration", "loop.tool", "loop.iteration", "loop.iteration", "loop.finished"],
        )
        self.assertEqual([event["iteration"] for event in events if event["event"] == "loop.iteration"], [1, 2, 3])
        self.assertEqual(events[-1]["outcome"], "done")
        self.assertEqual(events[-1]["exit"], 0)
        self.assertEqual(events[2]["tool"], demo.READ_TOOL_NAME)
        self.assertEqual(events[2]["path"], demo.INPUT_FILE_NAME)
        self.assertNotIn(root, output.getvalue())
        self.assertEqual(calls["n"], 1)
        self.assertEqual(result.outcome, "done")
        self.assertEqual(result.exit_code, 0)

    def test_events_name_the_node_behind_them(self):
        for answer, tool_event in (("allow", "loop.tool"), ("deny", "loop.refusal")):
            with self.subTest(gate=answer):
                output = io.StringIO()
                with tempfile.TemporaryDirectory() as root:
                    Path(root, demo.INPUT_FILE_NAME).write_text("hello\n", encoding="utf-8")
                    demo.run_demo(root, demo.DecisionGate(answer), Emitter([], output=output))
                events = _assert_library_events(self, output)
                nodes = [event.get("node") for event in events if event["event"] == "loop.iteration"]
                if answer == "allow":
                    self.assertEqual(nodes, ["plan", "act", "summarize"])
                self.assertEqual(nodes[:2], ["plan", "act"])
                tool = next(event for event in events if event["event"] == tool_event)
                self.assertEqual(tool["node"], "act")

    def test_a_node_name_is_cut_to_the_bound(self):
        from langgraph.graph import END, START, StateGraph

        from saphan_agent.langgraph import MAX_NODE_CHARS

        long_name = "n" * (MAX_NODE_CHARS + 40)
        graph = StateGraph(_FlowState)
        graph.add_node(long_name, lambda state: {})
        graph.add_edge(START, long_name)
        graph.add_edge(long_name, END)
        output = io.StringIO()
        run_flow(graph.compile(), {}, emitter=Emitter([], output=output), max_steps=3)
        events = _assert_library_events(self, output)
        iteration = next(event for event in events if event["event"] == "loop.iteration")
        self.assertEqual(iteration["node"], long_name[:MAX_NODE_CHARS])

    def test_denying_gate_never_calls_the_tool(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as root:
            Path(root, demo.INPUT_FILE_NAME).write_text("hello\n", encoding="utf-8")
            calls = {"n": 0}

            def read_file(path: str) -> str:
                calls["n"] += 1
                return "should-not-run"

            result = demo.run_demo(root, demo.DecisionGate("deny"), Emitter([], output=output), reader=read_file)
        events = _assert_library_events(self, output)
        refusal = next(event for event in events if event["event"] == "loop.refusal")
        self.assertEqual(calls["n"], 0)
        self.assertEqual(
            [event["event"] for event in events],
            ["loop.started", "loop.iteration", "loop.refusal", "loop.iteration", "loop.finished"],
        )
        self.assertEqual(refusal["class"], "tool-before-denied")
        self.assertEqual(events[-1]["outcome"], "refused")
        self.assertNotEqual(events[-1]["exit"], 0)
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "tool-before-denied")

    def test_raising_or_timing_out_gate_is_a_refusal(self):
        cases = (
            (_RaisingGate(), "tool-before-broken"),
            (_TimeoutGate(), "tool-before-deadline"),
        )
        for gate, refusal_class in cases:
            with self.subTest(refusal_class=refusal_class):
                output = io.StringIO()
                with tempfile.TemporaryDirectory() as root:
                    Path(root, demo.INPUT_FILE_NAME).write_text("hello\n", encoding="utf-8")
                    calls = {"n": 0}

                    def read_file(path: str) -> str:
                        calls["n"] += 1
                        return "should-not-run"

                    result = demo.run_demo(root, gate, Emitter([], output=output), reader=read_file)
                events = _assert_library_events(self, output)
                self.assertEqual(calls["n"], 0)
                self.assertEqual(result.outcome, "refused")
                self.assertNotEqual(result.exit_code, 0)
                refusal = next(event for event in events if event["event"] == "loop.refusal")
                self.assertEqual(refusal["class"], refusal_class)
                self.assertNotIn("gate-broke", output.getvalue())
                self.assertNotIn("gate-timed-out", output.getvalue())

    def test_interrupt_is_refused_and_not_resumed(self):
        from langgraph.graph import END, START, StateGraph
        from langgraph.types import interrupt

        resumed = []

        class State(TypedDict, total=False):
            n: int

        def hit(state: State) -> State:
            interrupt("pause")
            resumed.append("after")
            return {"n": 1}

        graph = StateGraph(State)
        graph.add_node("hit", hit)
        graph.add_edge(START, "hit")
        graph.add_edge("hit", END)
        output = io.StringIO()
        result = run_flow(graph.compile(), {}, emitter=Emitter([], output=output), max_steps=4)
        events = _assert_library_events(self, output)
        self.assertEqual(resumed, [])
        self.assertEqual(
            [event["event"] for event in events],
            ["loop.started", "loop.iteration", "loop.refusal", "loop.finished"],
        )
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "flow-decision-unsupported")
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(events[-2]["event"], "loop.refusal")
        self.assertEqual(events[-2]["class"], "flow-decision-unsupported")
        self.assertEqual(events[-1]["event"], "loop.finished")
        self.assertEqual(events[-1]["outcome"], "refused")

    def test_step_limit_refuses_before_the_next_node(self):
        output = io.StringIO()
        with tempfile.TemporaryDirectory() as root:
            Path(root, demo.INPUT_FILE_NAME).write_text("hello\n", encoding="utf-8")
            calls = {"n": 0}

            def read_file(path: str) -> str:
                calls["n"] += 1
                return "should-not-run"

            result = demo.run_demo(
                root,
                demo.DecisionGate("allow"),
                Emitter([], output=output),
                max_steps=1,
                reader=read_file,
            )
        events = _assert_library_events(self, output)
        self.assertEqual(calls["n"], 0)
        self.assertEqual(
            [event["event"] for event in events],
            ["loop.started", "loop.iteration", "loop.refusal", "loop.finished"],
        )
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "flow-step-limit")
        refusal = next(event for event in events if event["event"] == "loop.refusal")
        self.assertEqual(refusal["class"], "flow-step-limit")
        self.assertEqual(events[-1]["outcome"], "refused")
        self.assertNotEqual(events[-1]["exit"], 0)

    def test_relative_workdir_and_unserializable_arguments_do_not_run_the_tool(self):
        calls = {"n": 0}

        def read_file(path: str) -> str:
            calls["n"] += 1
            return path

        output = io.StringIO()
        wrapped = gated_tool(
            read_file,
            name="read_file",
            gate=demo.DecisionGate("allow"),
            emitter=Emitter([], output=output),
            cwd="relative",
        )
        refused = wrapped("input.txt")
        self.assertEqual(calls["n"], 0)
        self.assertEqual(refused.refusal_class, "tool-before-cwd-relative")

        def takes_object(thing: object) -> str:
            calls["n"] += 1
            return "ran"

        output = io.StringIO()
        wrapped = gated_tool(
            takes_object,
            name="read_file",
            gate=demo.DecisionGate("allow"),
            emitter=Emitter([], output=output),
            cwd="/work",
        )
        refused = wrapped(object())
        self.assertEqual(calls["n"], 0)
        self.assertEqual(refused.refusal_class, "tool-before-payload-unserializable")
        _assert_library_events(self, output)


class _FixedGate:
    """Answers every ``tool_before`` call with ``answer`` and records what it was asked."""

    def __init__(self, answer):
        self._answer = answer
        self.asked = []

    def tool_before(self, tool, args, cwd):
        self.asked.append((tool, args, cwd))
        return self._answer


class _PathGate:
    """Refuses a call whose top-level ``path`` is ``secret.txt``, allows everything else."""

    def tool_before(self, tool, args, cwd):
        if args.get("path") == "secret.txt":
            return Verdict(False, "tool-before-denied", "denied")
        return Verdict(True)


class GatedToolFailClosedTests(unittest.TestCase):
    """These need only the adapter module, not a compiled graph."""

    def _wrap(self, fn, gate, output):
        return gated_tool(fn, name="read_file", gate=gate, emitter=Emitter([], output=output), cwd="/work")

    def test_a_gate_answer_that_is_not_a_verdict_refuses_the_call(self):
        for answer in (True, {"allowed": True}, None):
            with self.subTest(answer=answer):
                calls = []
                output = io.StringIO()
                wrapped = self._wrap(lambda path: calls.append(path), _FixedGate(answer), output)
                refused = wrapped("input.txt")
                self.assertEqual(calls, [])
                self.assertEqual(refused.refusal_class, "tool-before-answer-unreadable")
                self.assertNotIn("loop.tool", output.getvalue())

    def test_a_truthy_non_bool_allowed_flag_refuses_the_call(self):
        calls = []
        output = io.StringIO()
        wrapped = self._wrap(lambda path: calls.append(path), _FixedGate(Verdict(1)), output)
        refused = wrapped("input.txt")
        self.assertEqual(calls, [])
        self.assertEqual(refused.refusal_class, "tool-before-answer-unreadable")

    def test_a_keyword_call_is_gated_like_a_positional_call(self):
        for label, call in (
            ("positional", lambda tool: tool("secret.txt")),
            ("keyword", lambda tool: tool(path="secret.txt")),
        ):
            with self.subTest(call=label):
                calls = []
                wrapped = self._wrap(lambda path: calls.append(path), _PathGate(), io.StringIO())
                refused = call(wrapped)
                self.assertEqual(calls, [])
                self.assertEqual(refused.refusal_class, "tool-before-denied")

    def test_a_variadic_tool_is_refused_when_it_is_wrapped(self):
        def takes_kwargs(**kwargs):
            return "ran"

        def takes_args(*args):
            return "ran"

        for fn in (takes_kwargs, takes_args):
            with self.subTest(tool=fn.__name__):
                with self.assertRaises(ValueError) as caught:
                    self._wrap(fn, _PathGate(), io.StringIO())
                self.assertIn("gated-tool-variadic", str(caught.exception))

    def test_a_path_passed_through_kwargs_cannot_reach_the_tool_unchecked(self):
        calls = []

        def read_any(**kwargs):
            calls.append(kwargs)
            return "ran"

        try:
            wrapped = self._wrap(read_any, _PathGate(), io.StringIO())
        except ValueError:
            return
        wrapped(path="secret.txt")
        self.assertEqual(calls, [])

    def test_an_absolute_path_is_not_written_to_the_tool_event(self):
        output = io.StringIO()
        wrapped = self._wrap(lambda path: "ran", _FixedGate(Verdict(True)), output)
        self.assertEqual(wrapped("/etc/passwd"), "ran")
        events = _assert_library_events(self, output)
        self.assertEqual(events, [{"event": "loop.tool", "tool": "read_file"}])
        self.assertNotIn("/etc/passwd", output.getvalue())


class _FlowState(TypedDict, total=False):
    n: int
    left: int
    right: int


class LangGraphBehaviourTests(unittest.TestCase):
    """Graph shapes the demo does not cover. They need a real LangGraph and skip without it."""

    @classmethod
    def setUpClass(cls):
        _require_graph_api()

    def _run(self, build, *, max_steps, inputs=None):
        from langgraph.graph import StateGraph

        graph = StateGraph(_FlowState)
        build(graph)
        output = io.StringIO()
        result = run_flow(graph.compile(), inputs or {}, emitter=Emitter([], output=output), max_steps=max_steps)
        return result, _assert_library_events(self, output), output.getvalue()

    def _fan_out(self, ran, *, left=None):
        from langgraph.graph import END, START

        def build(graph):
            def first(state):
                ran.append("first")
                return {"n": 1}

            def default_left(state):
                ran.append("left")
                return {"left": 1}

            def right(state):
                ran.append("right")
                return {"right": 1}

            graph.add_node("first", first)
            graph.add_node("left", left or default_left)
            graph.add_node("right", right)
            graph.add_edge(START, "first")
            graph.add_edge("first", "left")
            graph.add_edge("first", "right")
            graph.add_edge("left", END)
            graph.add_edge("right", END)

        return build

    def test_a_node_that_raises_fails_the_run_with_the_class_name_only(self):
        from langgraph.graph import END, START

        def build(graph):
            def boom(state):
                raise ValueError("boom-secret-message")

            graph.add_node("boom", boom)
            graph.add_edge(START, "boom")
            graph.add_edge("boom", END)

        result, events, raw = self._run(build, max_steps=4)
        self.assertEqual(result.outcome, "failed")
        self.assertEqual(result.refusal_class, "ValueError")
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(events[-1], {"event": "loop.finished", "outcome": "failed", "exit": result.exit_code, "class": "ValueError"})
        self.assertNotIn("boom-secret-message", raw)

    def test_an_interrupt_in_a_middle_node_is_refused_and_later_nodes_do_not_run(self):
        from langgraph.graph import END, START
        from langgraph.types import interrupt

        ran = []

        def build(graph):
            def first(state):
                ran.append("first")
                return {"n": 1}

            def middle(state):
                interrupt("pause")
                ran.append("middle-resumed")
                return {"n": 2}

            def last(state):
                ran.append("last")
                return {"n": 3}

            graph.add_node("first", first)
            graph.add_node("middle", middle)
            graph.add_node("last", last)
            graph.add_edge(START, "first")
            graph.add_edge("first", "middle")
            graph.add_edge("middle", "last")
            graph.add_edge("last", END)

        result, events, _ = self._run(build, max_steps=6)
        self.assertEqual(ran, ["first"])
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "flow-decision-unsupported")
        refusals = [event for event in events if event["event"] == "loop.refusal"]
        self.assertEqual([event["class"] for event in refusals], ["flow-decision-unsupported"])
        self.assertEqual(events[-1]["outcome"], "refused")

    def test_the_step_limit_stops_a_fan_out_before_its_branches_start(self):
        ran = []
        result, events, _ = self._run(self._fan_out(ran), max_steps=1)
        iterations = [event["iteration"] for event in events if event["event"] == "loop.iteration"]
        self.assertEqual(iterations, [1])
        self.assertEqual(ran, ["first"])
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "flow-step-limit")
        self.assertEqual([event["class"] for event in events if event["event"] == "loop.refusal"], ["flow-step-limit"])

    def test_the_step_limit_does_not_let_parallel_branches_run_past_it(self):
        ran = []
        result, events, _ = self._run(self._fan_out(ran), max_steps=2)
        iterations = [event["iteration"] for event in events if event["event"] == "loop.iteration"]
        self.assertLessEqual(len(iterations), 2)
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "flow-step-limit")
        self.assertEqual(len([event for event in events if event["event"] == "loop.refusal"]), 1)

    def test_a_refusal_inside_a_parallel_branch_is_recorded(self):
        gate = _FixedGate(Verdict(False, "tool-before-denied", "denied"))
        calls = []
        ran = []
        output = io.StringIO()
        tool = gated_tool(lambda path: calls.append(path), name="read_file", gate=gate, emitter=Emitter([], output=output), cwd="/work")

        def left(state):
            ran.append("left")
            tool("input.txt")
            return {"left": 1}

        from langgraph.graph import StateGraph

        graph = StateGraph(_FlowState)
        self._fan_out(ran, left=left)(graph)
        result = run_flow(graph.compile(), {}, emitter=Emitter([], output=output), max_steps=6)
        events = _assert_library_events(self, output)
        self.assertEqual(calls, [])
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "tool-before-denied")
        self.assertEqual([event["class"] for event in events if event["event"] == "loop.refusal"], ["tool-before-denied"])

    def test_a_graph_that_ignores_a_refusal_and_continues_still_closes_refused(self):
        from langgraph.graph import END, START

        gate = _FixedGate(Verdict(False, "tool-before-denied", "denied"))
        output = io.StringIO()
        ran = []
        tool = gated_tool(lambda path: "read", name="read_file", gate=gate, emitter=Emitter([], output=output), cwd="/work")

        def build(graph):
            def act(state):
                tool("input.txt")  # the refusal value is dropped on purpose
                ran.append("act")
                return {"n": 1}

            def after(state):
                ran.append("after")
                return {"n": 2}

            graph.add_node("act", act)
            graph.add_node("after", after)
            graph.add_edge(START, "act")
            graph.add_edge("act", "after")
            graph.add_edge("after", END)

        from langgraph.graph import StateGraph

        graph = StateGraph(_FlowState)
        build(graph)
        result = run_flow(graph.compile(), {}, emitter=Emitter([], output=output), max_steps=4)
        events = _assert_library_events(self, output)
        self.assertEqual(ran, ["act", "after"])
        self.assertEqual(result.outcome, "refused")
        self.assertEqual(result.refusal_class, "tool-before-denied")
        self.assertNotEqual(result.exit_code, 0)
        self.assertEqual(events[-1]["outcome"], "refused")


class _NodeAttributionTests(unittest.TestCase):
    """The ``node`` on ``loop.tool`` and ``loop.refusal`` is the node whose body called the tool."""

    @classmethod
    def setUpClass(cls):
        _require_graph_api()

    def _flow(self, gate, nodes, edges, *, max_steps=8):
        """Compile a graph of ``nodes`` (name -> callable taking the tool) and run it."""
        from langgraph.graph import END, START, StateGraph

        output = io.StringIO()
        tool = gated_tool(
            lambda path="": "read", name="read_file", gate=gate, emitter=Emitter([], output=output), cwd="/work"
        )
        graph = StateGraph(_FlowState)
        for name, call in nodes.items():
            graph.add_node(name, self._node(call, tool))
        for source, target in edges:
            graph.add_edge(START if source == "START" else source, END if target == "END" else target)
        run_flow(graph.compile(), {}, emitter=Emitter([], output=output), max_steps=max_steps)
        return _assert_library_events(self, output)

    @staticmethod
    def _node(call, tool):
        def body(state):
            call(tool)
            return {"n": 1}

        return body

    def test_a_refusal_with_an_empty_reason_names_the_node(self):
        gate = _FixedGate(Verdict(False, "tool-before-denied", ""))
        events = self._flow(gate, {"act": lambda tool: tool("input.txt")}, [("START", "act"), ("act", "END")])
        refusal = next(event for event in events if event["event"] == "loop.refusal")
        self.assertNotIn("detail", refusal)
        self.assertEqual(refusal["node"], "act")

    def test_a_tool_called_without_a_relative_path_names_the_node(self):
        for label, call in (
            ("no path", lambda tool: tool()),
            ("absolute path", lambda tool: tool("/work/input.txt")),
        ):
            with self.subTest(call=label):
                events = self._flow(_FixedGate(Verdict(True)), {"act": call}, [("START", "act"), ("act", "END")])
                tool_event = next(event for event in events if event["event"] == "loop.tool")
                self.assertNotIn("path", tool_event)
                self.assertEqual(tool_event["node"], "act")

    def test_parallel_nodes_each_name_themselves(self):
        nodes = {"a": lambda tool: tool("a.txt"), "b": lambda tool: tool("b.txt")}
        edges = [("START", "a"), ("START", "b"), ("a", "END"), ("b", "END")]
        events = self._flow(_FixedGate(Verdict(True)), nodes, edges)
        seen = {event["path"]: event["node"] for event in events if event["event"] == "loop.tool"}
        self.assertEqual(seen, {"a.txt": "a", "b.txt": "b"})

    def test_consecutive_tool_calling_nodes_carry_no_stale_node(self):
        nodes = {"first": lambda tool: tool("one.txt"), "second": lambda tool: tool("two.txt")}
        edges = [("START", "first"), ("first", "second"), ("second", "END")]
        events = self._flow(_FixedGate(Verdict(True)), nodes, edges)
        seen = [(event["path"], event["node"]) for event in events if event["event"] == "loop.tool"]
        self.assertEqual(seen, [("one.txt", "first"), ("two.txt", "second")])

    def test_a_tool_inside_a_subgraph_names_the_inner_node(self):
        from langgraph.graph import END, START, StateGraph

        output = io.StringIO()
        tool = gated_tool(
            lambda path: "read", name="read_file", gate=_FixedGate(Verdict(True)), emitter=Emitter([], output=output), cwd="/work"
        )
        inner = StateGraph(_FlowState)
        inner.add_node("inner_act", self._node(lambda t: t("in.txt"), tool))
        inner.add_edge(START, "inner_act")
        inner.add_edge("inner_act", END)
        outer = StateGraph(_FlowState)
        outer.add_node("outer", inner.compile())
        outer.add_edge(START, "outer")
        outer.add_edge("outer", END)
        run_flow(outer.compile(), {}, emitter=Emitter([], output=output), max_steps=6)
        events = _assert_library_events(self, output)
        tool_event = next(event for event in events if event["event"] == "loop.tool")
        self.assertEqual(tool_event["node"], "inner_act")
        iterations = [event["node"] for event in events if event["event"] == "loop.iteration"]
        self.assertEqual(iterations, ["outer"])

    def test_step_limit_and_interrupt_refusals_carry_no_node(self):
        from langgraph.graph import END, START, StateGraph

        graph = StateGraph(_FlowState)
        graph.add_node("loop", lambda state: {"n": state.get("n", 0) + 1})
        graph.add_edge(START, "loop")
        graph.add_conditional_edges("loop", lambda state: "loop", {"loop": "loop", "end": END})
        output = io.StringIO()
        run_flow(graph.compile(), {}, emitter=Emitter([], output=output), max_steps=2)
        events = _assert_library_events(self, output)
        refusal = next(event for event in events if event["event"] == "loop.refusal")
        self.assertNotIn("node", refusal)


if __name__ == "__main__":
    unittest.main()
