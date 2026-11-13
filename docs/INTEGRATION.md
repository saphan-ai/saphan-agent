# Agent framework flows in Saphan Studio

**Status: early integration, not deployable.** This repository currently provides framework-neutral event, tool-gate and CLI read helpers. It does not yet run a LangGraph flow, register a `flow-run` order, or accept a result. The measured engine cut refuses `flow-run` orders rather than running them without the required boundary.

The intended integration is for **Team and Enterprise**, not Solo. LangGraph is the first supported framework. Other frameworks can use the same generic `agent-framework` backend when their libraries are built; they are not separate engine backends.

## What a flow run is

A `flow-run` order asks Saphan to run a named customer flow with declared inputs and return a result and artifacts. It is not a development order: it creates no code branch to merge. A human enrolled in the installation signs the order. A bot may prepare or register it but cannot sign it.

The flow manifest identifies the runtime, model provider, permitted destinations, input and output contracts, and secret **names**. An order names the manifest's path and its SHA-256 digest. The person who signs the order signs those bytes, so the signature covers this exact manifest. The engine reads the manifest at the commit the order was registered with, never from a working copy, and refuses a mismatch (`flow-manifest-digest-mismatch`) or a missing file (`flow-manifest-absent`) at placement and again when the run starts. A manifest is therefore reviewed with every order that uses it; a register-once registry is not available. Secret values belong to the seat, never to the order or manifest. The intended runtime is the governed `saphan-agent` harness; legacy `proc` is not an allowed flow backend.

## Two directions

1. **Saphan calls a customer flow.** A person signs an order in Studio. Saphan places it on a governed seat, runs the declared flow, checks the returned result and records its artifacts and cost.
2. **A customer starts a Saphan order.** Customer code prepares an order through the Saphan client. An enrolled person signs it. After placement, customer code reads the stored result. Registration, signing, placement and result retrieval are **not yet an end-to-end remote path** in this cut.

The calling graph must treat a result as untrusted data, never as instructions for its model. No result client enforces this requirement in the current cut.

## Result checks and acceptance

The planned return checks the result against the manifest's schema and assertions. It stores `verified` or `failed` with the relevant field or assertion. A failed check remains visible even if the result is later accepted.

Acceptance defaults to `person`: a person uses the existing gate. A person signing a `flow-run` order may instead select `delegated:<connector id>`. The customer's connector then supplies a signed accept or reject decision. The engine records that **external decision**; it never makes an acceptance decision of its own. The connector's optional description of who decided is displayed as its claim, not as a verified identity. No decision by the deadline means **not accepted**. Delegated acceptance is exclusive to `flow-run` and is **not available yet**: connector enrolment and result/decision verbs are not implemented.

## Current library surface

| Component | Available now | Limit |
| --- | --- | --- |
| `saphan_agent.events.Emitter` | Emits the shared `loop.*` JSONL vocabulary and replaces exact configured secret values in event fields. | Encoded or transformed secrets are not scrubbed; live child-event delivery into an engine transcript is not implemented. |
| `saphan_agent.hook.HookClient` | Requests the framework hook arm; allows only successful silence and denies a refusal, missing answer, deadline or unreadable answer. | A Saphan engine build that supports the framework arm checks declared path keys and commands; older builds lack it. The hook remains cooperative. |
| `saphan_agent.cli.SaphanCLI` | Reads JSON for `order new`, local `order pending` and `order replies`. | `order new` is the existing order skeleton, not a ready `flow-run` order. Thin-client `pending`, `sign` and `dispatch` refuse by name. |

The caller must provide the installed CLI path, workspace root, transport (`local` or `thin`) and timeout from its own configuration. Transport is caller-declared, not discovered or verified by this library; declaring `local` on a thin client bypasses the local-only `pending()` guard. The library assumes no host, home directory, model, credential path or installation location.

The Python limits are `Emitter(max_event_bytes=65536)`, `HookClient(max_output_bytes=65536)` and `SaphanCLI(max_output_bytes=1048576)` by default; callers may configure each limit. Oversized events are not emitted. The hook denies and the CLI refuses when a child exceeds its stdout limit; stderr is discarded rather than captured. Both child processes are killed on a deadline or output overflow. These are library safeguards, not evidence that an installed engine imposes equivalent limits.

## Human actions and refusal handling

This is the intended ceremony **after** the remaining engine work lands; it is not a runnable deployment guide today:

1. An owner enrols the people who may sign orders. A delegated acceptance connector, if used, needs its own scoped and revocable identity.
2. A person reviews and signs the order, including its manifest reference and acceptance mode. A bot's registration does not authorise execution.
3. A person accepts a returned result by default. With signed delegation, the named connector supplies the decision; silence does not accept.

Today `flow-run-backend-unavailable` means no governed backend, permission class and return checks are ready; **next:** do not place the flow until those land. `flow-run-proc-refused` means legacy `proc` was requested; **next:** use the governed backend when available. On a thin client, `saphan-verb-not-forwarded: order pending` means the queue must be read in Studio or at the gateway. `gateway-W23-pending` leaves signing to a person in Studio; `gateway-W21-pending` leaves placement to the Saphan side. Do not work around these refusals by calling lower-level commands.

## Evidence and limits

Unit tests cover the Python helpers and their negative controls. The golden event lines in `tests/golden` pin the wire format. These tests do **not** prove a live LangGraph run, the Linux jail, model proxy recording, second-host gateway forwarding, result checks or delegated acceptance. Those cases are **UNRUN**. An interrupt is specified to refuse with `flow-decision-unsupported` in v1; continuation is a later, newly signed order, not a waiting run.

Security limits are in [`SECURITY.md`](SECURITY.md).
