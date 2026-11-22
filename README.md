# saphan-agent

**Python helpers that let an AI agent flow report what it does and ask before it acts, under [Saphan Studio](https://saphan.ai).**

[![License: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)
![Python 3.12+](https://img.shields.io/badge/python-3.12%2B-blue.svg)
![Dependencies: none](https://img.shields.io/badge/dependencies-none-brightgreen.svg)

Saphan Studio runs AI coding agents inside a jail and a network wall, records what they do, and lets a person decide what lands. `saphan-agent` is the small Python piece that sits inside an agent flow — LangGraph, LangChain or a loop of your own — and speaks Saphan's language from there:

- **It reports.** Every step of the flow becomes one line of JSON that Saphan records and the console shows: started, each iteration, each tool call, each refusal, finished.
- **It asks before acting.** Before a tool runs, the flow asks Saphan's tool gate. A refusal, a missing answer, a late answer or an unreadable answer all mean *no*.
- **It reads Saphan's state.** A small client calls the Saphan command line with `--json`, so a flow can compose an order and read its replies without parsing human text.

The library has no third-party dependencies and starts no network connection of its own.

> **Status: 0.1, an early integration.** The helpers above are complete and tested. A flow cannot yet be *run* by Saphan end to end: the LangGraph adapter, flow manifests and signed `flow-run` orders are being built now. Until they land, use this package to instrument your flow and wire it to the tool gate. See [Roadmap](#roadmap).

---

## Install

```bash
pip install "git+https://github.com/saphan-ai/saphan-agent.git"
```

Python 3.12 or newer. The package is not on PyPI yet.

## Quick start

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

There are seven events: `loop.started`, `loop.iteration`, `loop.tool`, `loop.refusal`, `loop.reasoning`, `loop.decision` and `loop.finished`. An event larger than `max_event_bytes` (64 KiB by default) is refused, never truncated.

Code that runs **inside** a flow step should use `Emitter(..., child_mode=True)`. In child mode the emitter refuses `loop.started`, `loop.finished`, `outcome` and `exit`, so a step can never declare the whole run finished; only the surrounding adapter can.

### 2. Ask before a tool runs

```python
from saphan_agent.hook import HookClient

gate = HookClient(
    "/absolute/path/to/saphan-agent",   # the Saphan agent binary on this machine
    role="executor",
    mode="loop",
    timeout_seconds=5,
)

verdict = gate.tool_before("Bash", {"command": "git status"}, cwd="/absolute/workdir")
if verdict.allowed:
    ...  # run the tool
else:
    events.emit("loop.refusal", refusal_class=verdict.refusal_class, detail=verdict.reason)
```

`tool_before` runs the gate as a bounded child process and returns a `Verdict` (`allowed`, `refusal_class`, `reason`). Only a clean, empty answer allows the call. Input and output are both size-bounded, and the child is killed on timeout or overflow.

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

`SaphanCLI.pending()` reads local pending orders (`local` transport only). `sign()` and `dispatch()` exist but always refuse in 0.1: signing and placing orders stay with Saphan itself for now.

Every path you pass — binaries, workspace, workdir — must be absolute. The library never guesses an install location.

### 4. Run any child process with hard limits

```python
from saphan_agent.capture import run_bounded, OutputLimitExceeded

result = run_bounded(["git", "status"], input=b"", timeout=10, max_output_bytes=65536, cwd="/absolute/workdir")
```

`run_bounded` enforces a deadline and an output ceiling. On either, it kills the child's whole process group, and it discards stderr.

## Security model, in plain words

- **The tool gate is cooperative.** It stops a flow that asks. A flow that calls a tool directly, without asking, is not stopped by this library. The real boundary is Saphan's own jail, network wall and model proxy around the whole run. See [`docs/SECURITY.md`](docs/SECURITY.md).
- **It fails closed.** No answer, a late answer or a malformed answer from the gate is a refusal.
- **Secret masking is exact-match.** The emitter replaces the exact secret strings you configure, in every field, including nested ones. It does not detect encoded or transformed secrets. Keep secrets out of events in the first place.
- **Everything is bounded.** Input to the gate, output from every child, and the size of every event are capped.

## Roadmap

| | |
|---|---|
| ✅ 0.1 | Event emitter, tool gate client, JSON CLI reader, bounded child runner; MIT; no dependencies |
| 🔨 next | LangGraph adapter: run a LangGraph flow as a Saphan run, with its events and tool gate wired in |
| 🔨 next | Flow manifests (runtime, permitted destinations, input/output contracts, secret names) pinned by digest in a signed `flow-run` order |
| 🔨 next | Result verification and delegated acceptance |
| later | PyPI release; more frameworks on the same generic `agent-framework` backend |

## Develop

```bash
git clone https://github.com/saphan-ai/saphan-agent.git
cd saphan-agent
python3 -m pip install -e .
python3 -m pytest -q          # or: python3 -m unittest discover -s tests -q
```

The tests check every helper in isolation with mocked child processes, including the refusal paths. They do not run against a live Saphan engine.

## License

MIT. See [`LICENSE`](LICENSE).
