# saphan-agent

Small Python helpers (standard library only, Python 3.12+) for agent-framework flows that run under Saphan Studio: a JSONL event emitter, a tool-permission hook client, and a JSON-only reader for the Saphan CLI.

**Status: early, version 0.1.0, not deployable end to end.** This library does not run LangGraph or any other framework, does not register or sign a `flow-run` order, and does not accept a result. It provides building blocks only. The import name is `saphan_agent`.

## What is here

| Module | What it does today |
| --- | --- |
| `saphan_agent.events.Emitter` | Writes one JSON line per event to a stream (stdout by default). Seven event names: `loop.started`, `loop.iteration`, `loop.tool`, `loop.refusal`, `loop.reasoning`, `loop.decision`, `loop.finished`. Replaces exact, caller-configured secret strings with `[redacted]`, refuses undeclared fields and oversized lines (default 65536 bytes). |
| `saphan_agent.hook.HookClient` | Runs `<binary> hook tool.before --vendor framework ...` as a bounded child process and returns a `Verdict`. Only a successful empty answer allows the tool call; a denial, nonzero exit, timeout, oversized or unreadable answer all deny. |
| `saphan_agent.cli.SaphanCLI` | Calls the Saphan CLI with `--json` for `order new` (`compose`), `order pending` (`pending`, local transport only) and `order replies` (`replies`). Failures surface as `CLIRefusal` with a code. |
| `saphan_agent.capture` | `run_bounded`: runs a child with a deadline and an output ceiling, kills its process group on overflow or timeout, discards stderr. |

### Event format

Each event is a single line of compact JSON with an `event` key and any of these fields: `iteration`, `class`, `tool`, `path`, `detail`, `outcome`, `exit`, `base_url`, `decision`. Unset (`None`) fields are omitted. Examples, as pinned by the files in `tests/golden/`:

```
{"event":"loop.iteration","iteration":1}
{"event":"loop.tool","tool":"Read","path":"input.json","detail":"read input"}
{"event":"loop.refusal","class":"tool-before-denied","detail":"denied"}
{"event":"loop.finished","outcome":"done","exit":0}
```

With `child_mode=True` the emitter refuses `loop.started`, `loop.finished`, `outcome` and `exit`, so a flow's own code cannot close the run; the surrounding adapter must.

### Flow manifests and runs

In Saphan's design a flow manifest declares a flow's runtime, permitted destinations, input/output contracts and secret names, and a signed `flow-run` order pins it by SHA-256 digest. That checking happens in the Saphan engine, not in this library; the library neither reads nor validates manifests. See [`docs/INTEGRATION.md`](docs/INTEGRATION.md).

### Minimal use

```python
from saphan_agent.events import Emitter
from saphan_agent.hook import HookClient

emitter = Emitter(scrub_values=["my-long-secret-value"])
emitter.emit("loop.iteration", iteration=1)

hook = HookClient("/absolute/path/to/saphan-agent", role="executor", mode="loop", timeout_seconds=5)
verdict = hook.tool_before("Bash", {"command": "git status"}, cwd="/absolute/workdir")
if not verdict.allowed:
    emitter.emit("loop.refusal", refusal_class=verdict.refusal_class, detail=verdict.reason)
```

The hook binary, CLI binary and workspace must be absolute paths that you supply; the library assumes no install location. The CLI `transport` (`local` or `thin`) is declared by the caller and not verified.

## What is NOT supported yet

- Running a LangGraph (or any) flow; no framework adapter exists in this package.
- Signing and placing orders: `SaphanCLI.sign` and `SaphanCLI.dispatch` always refuse (`gateway-W23-pending`, `gateway-W21-pending`).
- `order pending` from a thin client refuses; a remote or second-host path is not part of v1.
- `interrupt()`: the design is for the engine to refuse it in v1 (`flow-decision-unsupported`); this library does not implement interrupt handling. `loop.decision` is an event shape only.
- Result verification and delegated acceptance: not implemented here.
- Secret scrubbing covers exact configured strings only, not encoded or transformed forms. The tool hook is cooperative: a flow can bypass it by calling tools directly. See [`docs/SECURITY.md`](docs/SECURITY.md).

The test suite checks the helpers in isolation with mocked child processes. It does not prove behaviour against a live Saphan engine.

## Install from source

```
git clone <this repository>
cd saphan-agent
python3 -m pip install -e .
```

The package is not published on PyPI.

## Run the tests

```
python3 -m pytest -q
# or, without pytest:
python3 -m unittest discover -s tests -q
```

(Without installing, prefix with `PYTHONPATH=src`.)

## Licence

MIT. See [`LICENSE`](LICENSE).
