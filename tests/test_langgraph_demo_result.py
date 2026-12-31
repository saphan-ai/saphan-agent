"""Cells for the demo's RESULT.json and for judging it against the
manifest's own outputs.assertions.

build_result_document needs no LangGraph: it only shapes what run_flow
returned. The demo module imports LangGraph, so DemoResultDocumentTests skip
when langgraph is not installed.

ManifestAssertionsTests needs only the manifest file and the standard
library: it evaluates the manifest's outputs.assertions against the allowed
and denied RESULT.json shapes. It is a stand-in for the engine's own check.
This minimal evaluator of the closed language --
<json-pointer> <op> <literal-or-pointer> or len(<json-pointer>) <op>
<number>, op in == != < <= > >= with exactly one space on each side --
lives in the test file only, never in src/.

allowed carries what build_result_document builds from the allowed FlowResult
(outcome done, exit 0, refusal class empty, summary noted); denied carries
what it builds from the denied FlowResult (outcome refused, exit 1, refusal
class tool-before-denied, no summary).
"""

from __future__ import annotations

import importlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

_SRC = Path(__file__).resolve().parents[1] / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

_REPO = Path(__file__).resolve().parents[1]
_DEMO_PATH = _REPO / "examples" / "langgraph_demo" / "flow.py"
_MANIFEST_PATH = _REPO / "examples" / "langgraph_demo" / "flow.manifest.json"


def _load_demo():
    spec = importlib.util.spec_from_file_location("langgraph_demo_flow", _DEMO_PATH)
    if spec is None or spec.loader is None:
        raise unittest.SkipTest("langgraph demo module is not loadable")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


try:
    import langgraph  # noqa: F401
    from saphan_agent.langgraph import FlowResult

    demo = _load_demo()
    HAVE_LANGGRAPH = True
except ImportError as exc:  # langgraph or its imports are not installed
    missing = getattr(exc, "name", "") or ""
    if not (missing == "langgraph" or missing.startswith("langgraph.")):
        raise
    demo = None
    FlowResult = None
    HAVE_LANGGRAPH = False


class DemoResultDocumentTests(unittest.TestCase):
    @unittest.skipUnless(HAVE_LANGGRAPH, "needs langgraph")
    def test_build_result_document_carries_outcome_exit_code_refusal_class(self):
        result = FlowResult(outcome="done", exit_code=0, refusal_class="")
        document = demo.build_result_document(result, summary="noted")
        self.assertEqual(document["outcome"], "done")
        self.assertEqual(document["exit_code"], 0)
        self.assertEqual(document["refusal_class"], "")
        self.assertEqual(document["summary"], "noted")

    @unittest.skipUnless(HAVE_LANGGRAPH, "needs langgraph")
    def test_refused_document_has_no_summary_key(self):
        result = FlowResult(outcome="refused", exit_code=1, refusal_class="tool-before-denied")
        document = demo.build_result_document(result)
        self.assertEqual(document["outcome"], "refused")
        self.assertEqual(document["exit_code"], 1)
        self.assertEqual(document["refusal_class"], "tool-before-denied")
        self.assertNotIn("summary", document)

    @unittest.skipUnless(HAVE_LANGGRAPH, "needs langgraph")
    def test_written_result_is_one_sorted_json_document(self):
        result = FlowResult(outcome="refused", exit_code=1, refusal_class="tool-before-denied")
        with tempfile.TemporaryDirectory() as root:
            demo.write_result(root, result)
            text = Path(root, "RESULT.json").read_text(encoding="utf-8")
        document = json.loads(text)
        self.assertEqual(document, {"exit_code": 1, "outcome": "refused", "refusal_class": "tool-before-denied"})
        self.assertEqual(text, json.dumps(document, sort_keys=True) + "\n")


ALLOWED = {"exit_code": 0, "outcome": "done", "refusal_class": "", "summary": "noted"}
DENIED = {"exit_code": 1, "outcome": "refused", "refusal_class": "tool-before-denied"}


class ManifestAssertionsTests(unittest.TestCase):
    """The manifest's own outputs.assertions judged against the step-4
    document, allowed-shape and denied-shape."""

    @classmethod
    def setUpClass(cls):
        cls.assertions = json.loads(_MANIFEST_PATH.read_text(encoding="utf-8"))["outputs"]["assertions"]

    def test_allowed_shape_passes_every_assertion(self):
        for assertion in self.assertions:
            self.assertTrue(_evaluate_assertion(ALLOWED, assertion), f"allowed shape failed: {assertion}")

    def test_denied_shape_fails_at_least_one_assertion(self):
        failures = [assertion for assertion in self.assertions if not _evaluate_assertion(DENIED, assertion)]
        self.assertTrue(failures, f"denied shape passed every assertion: {self.assertions}")

    @unittest.skipUnless(HAVE_LANGGRAPH, "needs langgraph")
    def test_documents_match_what_build_result_document_builds_from_a_FlowResult(self):
        self.assertEqual(
            demo.build_result_document(FlowResult(outcome="done", exit_code=0, refusal_class=""), summary="noted"),
            ALLOWED,
        )
        self.assertEqual(
            demo.build_result_document(FlowResult(outcome="refused", exit_code=1, refusal_class="tool-before-denied")),
            DENIED,
        )

    def test_shipped_assertion_verdicts_are_unchanged(self):
        # /outcome == "done": allow -> true, deny -> false
        self.assertTrue(_evaluate_assertion(ALLOWED, '/outcome == "done"'))
        self.assertFalse(_evaluate_assertion(DENIED, '/outcome == "done"'))

    def test_right_operand_with_spaces_is_one_json_literal(self):
        # the operand is everything after the operator: "a b" is one literal
        self.assertFalse(_evaluate_assertion(ALLOWED, '/summary == "a b"'))

    def test_unresolvable_pointer_fails_instead_of_raising(self):
        document = {"outcome": "done", "items": [1, 2]}
        self.assertFalse(_evaluate_assertion(document, "/missing == \"x\""))
        self.assertFalse(_evaluate_assertion(document, "/items/3 == 1"))

    def test_bool_never_equals_a_number(self):
        self.assertFalse(_evaluate_assertion({"exit_code": 1}, "/exit_code == true"))
        self.assertFalse(_evaluate_assertion({"flag": True}, "/flag == 1"))

    def test_cross_type_ordering_and_len_on_scalar_fail(self):
        document = {"name": "a", "count": 5}
        self.assertFalse(_evaluate_assertion(document, "/name < 1"))
        self.assertFalse(_evaluate_assertion(document, "/count < \"b\""))
        self.assertFalse(_evaluate_assertion(document, "len(/count) == 1"))

    def test_same_type_ordering_negates_only_not_equal(self):
        # same-type ordering answers as Python's own comparison; only `!=` is negated
        document = {"count": 5, "name": "ab", "items": [1, 2, 3]}
        cases = [
            # numbers
            ("/count < 10", True),
            ("/count < 5", False),
            ("/count <= 5", True),
            ("/count <= 4", False),
            ("/count > 4", True),
            ("/count > 5", False),
            ("/count >= 5", True),
            ("/count >= 6", False),
            # strings
            ('/name < "b"', True),
            ('/name < "a"', False),
            ('/name <= "ab"', True),
            ('/name <= "aa"', False),
            ('/name > "a"', True),
            ('/name > "b"', False),
            ('/name >= "ab"', True),
            ('/name >= "ac"', False),
            # len()
            ("len(/items) < 5", True),
            ("len(/items) < 3", False),
            ("len(/items) <= 3", True),
            ("len(/items) <= 2", False),
            ("len(/items) > 2", True),
            ("len(/items) > 3", False),
            ("len(/items) >= 3", True),
            ("len(/items) >= 4", False),
        ]
        for assertion, expected in cases:
            with self.subTest(assertion=assertion):
                self.assertEqual(
                    _evaluate_assertion(document, assertion),
                    expected,
                    f"{assertion!r} expected {expected}",
                )


class DemoWorkdirRefusalTests(unittest.TestCase):
    """A refused-workdir run must not raise and must not write RESULT.json.

    The demo module imports LangGraph, so these cells skip without it.
    """

    @unittest.skipUnless(HAVE_LANGGRAPH, "needs langgraph")
    def test_missing_workdir_returns_one_without_traceback_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as root:
            missing = Path(root) / "does-not-exist"
            rc = None
            raised = None
            try:
                rc = demo.main(["--workdir", str(missing), "--gate", "allow"])
            except BaseException as exc:  # the cell asserts nothing escapes main
                raised = exc
            self.assertIsNone(raised, f"main raised {raised!r}")
            self.assertEqual(rc, 1)
            written = [str(p) for p in Path(root).rglob("RESULT.json")]
            self.assertEqual(written, [], f"RESULT.json written: {written}")

    @unittest.skipUnless(HAVE_LANGGRAPH, "needs langgraph")
    def test_relative_workdir_writes_nothing_inside_it(self):
        with tempfile.TemporaryDirectory() as root:
            relative = os.path.relpath(root)
            rc = None
            raised = None
            try:
                rc = demo.main(["--workdir", relative, "--gate", "allow"])
            except BaseException as exc:  # the cell asserts nothing escapes main
                raised = exc
            self.assertIsNone(raised, f"main raised {raised!r}")
            self.assertEqual(rc, 1)
            self.assertFalse(Path(root, "RESULT.json").exists())


def _json_pointer_get(document, pointer):
    """Resolve a JSON pointer, returning (value, ok).

    A missing key, an out-of-range or non-numeric array index, or traversal
    into a scalar yields (None, False) instead of an exception.
    """
    if pointer == "":
        return document, True
    if not pointer.startswith("/"):
        return None, False
    current = document
    for token in pointer[1:].split("/"):
        token = token.replace("~1", "/").replace("~0", "~")
        if isinstance(current, dict):
            if token not in current:
                return None, False
            current = current[token]
        elif isinstance(current, list):
            try:
                index = int(token)
            except ValueError:
                return None, False
            if index < 0 or index >= len(current):
                return None, False
            current = current[index]
        else:
            return None, False
    return current, True


def _parse_operand(operand):
    """Parse the right-hand side: a JSON pointer or one JSON literal.

    Returns (kind, value); kind is None when the literal is malformed so the
    assertion fails instead of raising.
    """
    if operand.startswith("/"):
        return ("pointer", operand)
    try:
        return ("literal", json.loads(operand))
    except ValueError:
        return (None, None)


def _json_equal(a, b):
    """Strict JSON-typed equality.

    A bool never equals a number; an int and a float compare by numeric
    value only; otherwise the types must match exactly, compared
    recursively for containers.
    """
    if isinstance(a, bool) or isinstance(b, bool):
        return isinstance(a, bool) and isinstance(b, bool) and a == b
    if isinstance(a, (int, float)) and isinstance(b, (int, float)):
        return a == b
    if type(a) is not type(b):
        return False
    if isinstance(a, dict):
        if set(a) != set(b):
            return False
        return all(_json_equal(a[key], b[key]) for key in a)
    if isinstance(a, list):
        return len(a) == len(b) and all(_json_equal(x, y) for x, y in zip(a, b))
    return a == b


def _json_ordered(a, b, op):
    """Ordering within one JSON type family only; None means a failed check."""
    if (
        isinstance(a, (int, float))
        and isinstance(b, (int, float))
        and not isinstance(a, bool)
        and not isinstance(b, bool)
    ):
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    if type(a) is str and type(b) is str:
        return {"<": a < b, "<=": a <= b, ">": a > b, ">=": a >= b}[op]
    return None


def _evaluate_assertion(document, assertion):
    """Evaluate one closed-language assertion without ever raising.

    <json-pointer> <op> <literal-or-pointer>, op in == != < <= > >=, exactly
    one space on each side of the operator. The right operand is everything
    after the operator and is parsed as one JSON literal or one pointer. A
    malformed assertion, an unresolvable pointer, a malformed literal, a
    cross-type ordering or len() on a scalar is a failed check (False).
    """
    parts = assertion.split(" ", 2)
    if len(parts) != 3:
        return False
    left, op, right = parts
    if op not in ("==", "!=", "<", "<=", ">", ">="):
        return False
    if left.startswith("len(") and left.endswith(")"):
        value, ok = _json_pointer_get(document, left[4:-1])
        if not ok or not isinstance(value, (str, list, dict)):
            return False
        value = len(value)
    else:
        value, ok = _json_pointer_get(document, left)
        if not ok:
            return False
    kind, operand = _parse_operand(right)
    if kind is None:
        return False
    if kind == "pointer":
        operand, ok = _json_pointer_get(document, operand)
        if not ok:
            return False
    if op in ("==", "!="):
        result = _json_equal(value, operand)
    else:
        result = _json_ordered(value, operand, op)
        if result is None:
            return False
    return not result if op == "!=" else result


if __name__ == "__main__":
    unittest.main()
