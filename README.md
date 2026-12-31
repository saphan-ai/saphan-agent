# saphan-agent

**Python helpers that let an AI agent flow report what it does and ask before it acts, under [Saphan Studio](https://saphan.ai).**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

Saphan Studio runs AI coding agents inside a jail and a network wall, records what they do, and lets a person decide what lands. `saphan-agent` is the small Python piece that sits inside an agent flow — LangGraph, LangChain or a loop of your own — and speaks Saphan's language from there:

- **It reports.** A step of the flow becomes one line of JSON in Saphan's event format: started, each iteration, each tool call, each refusal, finished.
- **It asks before acting.** Before a tool runs, the flow asks Saphan's tool gate. A refusal, a missing answer, a late answer or an unreadable answer all mean *no*.
- **It reads Saphan's state.** A small client calls the Saphan command line with `--json`, so a flow can compose an order and read its replies without parsing human text.

The core library has no third-party dependencies and starts no network connection of its own. The optional LangGraph adapter adds LangGraph and its dependencies.

> **Status: 0.2, an early integration.** A flow cannot yet be *run* by Saphan end to end: Saphan Studio does not launch flows or read their events, and this package does not register or sign a `flow-run` order or accept a result. Use it to instrument your flow, to wire it to the tool gate, and to run a compiled LangGraph graph from your own code. See [Roadmap](#roadmap).

---

## Install

Python 3.12 or newer. The package is not on PyPI. Install it into a virtual environment:

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install "git+https://github.com/saphan-ai/saphan-agent.git"
```

The bounded child runner is written for POSIX systems (Linux, macOS).

## Quick start

The `/absolute/...` paths below are placeholders: put your own. With a placeholder left in, the gate answers *no* and the CLI reader raises a named refusal.

### 1. Report what the flow does

```python
from saphan_agent.events import Emitter

events = Emitter(scrub_values=["my-long-secret-value"])   # exact secret strings to mask in every event

events.emit("loop.started")
events.emit("loop.iteration", iteration=1)
events.emit("loop.tool", tool="Read", path="input.json", detail="read the input")
events.emit("loop.finished", outcome="done", exit=0)
```

Each call writes one line of compact JSON to stdout (or to the stream you pass as `output=`):

```json
{"event":"loop.tool","tool":"Read","path":"input.json","detail":"read the input"}
```

There are seven events: `loop.started`, `loop.iteration`, `loop.tool`, `loop.refusal`, `loop.reasoning`, `loop.decision` and `loop.finished`. An event larger than `max_event_bytes` (64 KiB by default) is refused, never truncated. A secret to mask must be at least 8 bytes long (`min_scrub_value_bytes`).

Code that runs **inside** a flow step should use `Emitter(..., child_mode=True)`. In child mode the emitter refuses `loop.started`, `loop.finished`, `outcome` and `exit`, so a step can never declare the whole run finished; only the surrounding adapter can.

### 2. Ask before a tool runs

The gate judges a call against a flow manifest, so the client takes the manifest's absolute path and the SHA-256 digest of its bytes. This example continues the one above and uses the demo's manifest, so run it from the root of a clone of this repository:

```python
from pathlib import Path

from saphan_agent.flowrun import manifest_digest
from saphan_agent.hook import HookClient

manifest = Path("examples/langgraph_demo/flow.manifest.json").resolve()

gate = HookClient(
    "/absolute/path/to/saphan-agent",   # the Saphan agent binary on this machine
    role="executor",
    mode="loop",
    timeout_seconds=5,
    flow_manifest=str(manifest),
    flow_manifest_digest=manifest_digest(manifest.read_bytes()),
)

verdict = gate.tool_before("Bash", {"command": "git status"}, cwd="/absolute/workdir")
if verdict.allowed:
    ...  # run the tool
else:
    events.emit("loop.refusal", refusal_class=verdict.refusal_class, detail=verdict.reason)
```

`tool_before` runs the gate as a bounded child process and returns a `Verdict` (`allowed`, `refusal_class`, `reason`). Only a clean, empty answer allows the call. Input and output are both size-bounded, and the child is killed on timeout or output overflow. The gate needs a Saphan engine build that supports framework flows; an older build refuses the request, so every call is denied.

### 3. Read Saphan's state

```python
from saphan_agent.cli import SaphanCLI, CLIRefusal

saphan = SaphanCLI(
    binary="/absolute/path/to/saphan",
    workspace="/absolute/path/to/workspace",
    timeout_seconds=30,
    transport="local",            # "local" or "thin"
)

try:
    draft = saphan.compose(stream="my-flow", role="executor")    # saphan order new --json
    print(draft["document"])                                     # the order document Saphan composed
    replies = saphan.replies("track:my-flows")                   # saphan order replies --json
    for reply in replies:
        print(reply["outcome"])                                  # e.g. "signed"
except CLIRefusal as refusal:
    print(refusal.code, refusal)                                 # every failure is a named refusal
```

A stream or role name is lowercase letters, digits and hyphens. A reply address is `track:<name>` or a plain identifier. Anything else is refused before the CLI is called.

`SaphanCLI.pending()` reads local pending orders (`local` transport only). `sign()` and `dispatch()` exist but always refuse in 0.2: signing and placing orders stay with Saphan itself.

Every path you pass to a client — binaries, workspace, workdir, manifest — must be absolute. The library never guesses an install location.

### 4. Run any child process with hard limits

```python
import os

from saphan_agent.capture import run_bounded, OutputLimitExceeded

result = run_bounded(["git", "status"], input=b"", timeout=10, max_output_bytes=65536, cwd=os.getcwd())
```

`run_bounded` enforces a deadline and an output ceiling. On either, it kills the child's whole process group, and it discards stderr.

## LangGraph adapter

`saphan_agent.langgraph` is optional; `import saphan_agent` does not import it. It is installed with the `langgraph` extra. From a clone of this repository, with the pinned set of packages in `requirements/langgraph.lock`:

```bash
python3 -m pip install -r requirements/langgraph.lock -e ".[langgraph]"
```

`gated_tool` wraps a tool so that the gate you supply (a `HookClient`, or any object with the same `tool_before` method) is asked before the tool runs. A function with `*args` or `**kwargs` is refused. `run_flow` runs one compiled graph, emits the `loop.*` events and returns a `FlowResult` (`outcome`, `exit_code`, `refusal_class`). A refused tool, an `interrupt()` or the step limit closes the run as `refused`; an interrupted run is not resumed.

## Demo flow

The demo plans, reads `input.txt` through the gate, then summarizes. Its model is a recorded script and its gate is a stand-in that does what `--gate` says, so it needs no Saphan installation and calls no model. After installing the `langgraph` extra, from the root of the clone:

```bash
mkdir -p demo-work
echo "hello" > demo-work/input.txt
python3 examples/langgraph_demo/flow.py --workdir "$PWD/demo-work" --gate allow
python3 examples/langgraph_demo/flow.py --workdir "$PWD/demo-work" --gate deny
```

`--workdir` must be an absolute path. Both runs print `loop.*` event lines and write `demo-work/RESULT.json`. With `allow` the outcome is `done` (exit code 0); with `deny` the file is not read and the outcome is `refused` (exit code 1).

## The `node` field

`loop.iteration`, `loop.tool` and `loop.refusal` events from the LangGraph adapter can carry a `node` field: the name of the graph node, cut to 128 characters. Only the name is emitted, never the node's input or output.

```json
{"event":"loop.iteration","iteration":2,"node":"act"}
```

The field is optional. A reader may ignore it, and events from other callers do not have it.

## Flow manifest digest

`saphan_agent.flowrun` writes the two lines that pin a flow manifest in a `flow-run` order. `manifest_digest(data)` returns `sha256:` and the hex digest of the manifest's exact bytes; `flow_run_bullets(path, data)` returns both lines. From the root of the clone:

```python
from pathlib import Path

from saphan_agent.flowrun import flow_run_bullets

path = "examples/langgraph_demo/flow.manifest.json"
for line in flow_run_bullets(path, Path(path).read_bytes()):
    print(line)
```

It does not validate the manifest, and it does not sign or register an order. See [`docs/INTEGRATION.md`](docs/INTEGRATION.md).

## Changed in 0.2.0

**Breaking:** `HookClient` now requires `flow_manifest` (an absolute path) and `flow_manifest_digest` (`sha256:` and 64 lowercase hex characters). The 0.1 call raises `TypeError`.

```python
# 0.1
HookClient(binary, role="executor", mode="loop", timeout_seconds=5)

# 0.2.0
HookClient(binary, role="executor", mode="loop", timeout_seconds=5,
           flow_manifest=manifest_path, flow_manifest_digest=digest)
```

`SaphanCLI.sign()` and `dispatch()` still always refuse; their refusal codes are now `saphan-remote-signing-unavailable` and `saphan-remote-placement-unavailable`.

Also new: the LangGraph adapter, the demo flow, the `node` event field and `saphan_agent.flowrun`.

## Security model, in plain words

- **The tool gate is cooperative.** It stops a flow that asks. A flow that calls a tool directly, without asking, is not stopped by this library. The real boundary is Saphan's own jail, network wall and model proxy around the whole run. See [`docs/SECURITY.md`](docs/SECURITY.md).
- **It fails closed.** No answer, a late answer or a malformed answer from the gate is a refusal.
- **Secret masking is exact-match.** The emitter replaces the exact secret strings you configure, in every field, including nested ones. It does not detect encoded or transformed secrets. Keep secrets out of events in the first place.
- **Everything is bounded.** Input to the gate, output from every child, and the size of every event are capped.

## Roadmap

| | |
|---|---|
| ✅ 0.1 | Event emitter, tool gate client, JSON CLI reader, bounded child runner; MIT; no dependencies |
| ✅ 0.2 | Optional LangGraph adapter with events and tool gate wired in; demo flow; flow manifest digest helper |
| 🔨 next | Saphan launches a flow as a Saphan run, from a signed `flow-run` order |
| 🔨 next | Result verification and delegated acceptance |
| later | PyPI release; more frameworks on the same generic `agent-framework` backend |

## Develop

```bash
git clone https://github.com/saphan-ai/saphan-agent.git
cd saphan-agent
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e .
python3 -m unittest discover -s tests -q
```

The tests check the helpers with mocked or local stand-in child processes, including the refusal paths. Without the `langgraph` extra, the tests that need LangGraph are skipped. They do not run against a live Saphan engine.

## License

MIT. See [`LICENSE`](LICENSE).
