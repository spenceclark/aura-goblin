# From an assisted turn to a regression test

This follows [Spencer's review workflow](https://spencerclark.dev/blog/real-traffic-to-regression-tests/).
A player report puts a turn up for investigation. A reviewer decides the
expected outcome independently and writes a reproducible test.

## What players share

The **Share this next message** checkbox is off by default. Selecting it
allows the developer to read that one assisted request locally. Avoid names,
contact details, credentials and other private text. A filter drops entire
samples with common indicators of credentials, links, code or exports. It
cannot reliably recognise every sensitive detail. Normal session storage
and sending assisted requests to DeepSeek via OpenRouter are independent
of this choice.

On a public server with [LangSmith monitoring](langsmith.md) enabled, a
second checkbox shares the filtered message, current display settings,
model replies, tool activity and any report on this turn with LangSmith. An operator may send this request
and settings through OpenRouter to DeepSeek again to draft a test. Shared
turns from the same workspace are linked and can be used together.
Both choices reset on submission. Without both permissions the server sends
nothing for this turn to LangSmith. The hosted copy can outlast the draft.
Local-only samples are never backfilled into LangSmith.

The loopback development launcher automatically traces assisted turns when
a LangSmith key is present. Its prompt traces include session memory. Pass
`--no-tracing` to disable this. The local review queue stays opt-in.

You can report an issue with the latest assisted turn without sharing its
text. Choose a reason and submit it once. The report leaves the draft,
pending proposal and spending allowance unchanged. It cannot retroactively
share a message. To report a failed turn, reload the session if needed.

## What the server keeps

Each attempted provider turn has a random trace ID. Its record includes
timing, model, pack and catalogue IDs, instruction digest, provider request
count, token use, cost, a repair indicator and a bounded outcome. A repair
shares the original trace and charge. Failures can lack usage data.
An optional report adds one reason from a fixed list. Local commands,
offline edits and instant replies to existing choices make no model calls
and create no new trace.

Opt-in text lives in a separate SQLite table linked to the trace.
LangSmith payloads wait in a separate delivery table until sent or expired. The
review tool excludes expired sessions. Deleting a draft or cleaning up an
expired session removes its local samples, metadata and queued spans.
Sessions expire after 24 hours of inactivity. Restrict database and backup
access to trusted operators. Keep sample output private and out of logs,
CI, tickets and version control. Anonymised tests made from a sample and
metadata already sent to a collector have separate retention policies.

## Optional metadata export

Leave `AURAGOBLIN_OTLP_TRACES_URL` unset for local operation. For an
[OTLP/HTTP JSON collector](https://opentelemetry.io/docs/specs/otlp/),
set the following before launching the server, for example in PowerShell.

```powershell
$env:AURAGOBLIN_OTLP_TRACES_URL = "http://127.0.0.1:4318/v1/traces"
```

Use HTTPS for remote collectors. Set `AURAGOBLIN_OTLP_TOKEN` through the
server's secret manager if a Bearer token is required. Credentials in the
URL, query strings and redirects are unsupported.

Only events recorded while configured are queued. The server checks the
queue every 30 seconds. Each attempt sends at most 50 turns and associated
reports outside the request transaction. The `assisted.feedback` span
references its `assisted.turn` parent. OTLP sends only metadata.
Prompts, opt-in samples, model replies, exports, session IDs and player
identifiers stay out of the payload. A failed delivery can be retried with
stable IDs until session expiry. Partial success closes the batch to avoid
replaying accepted spans. A collector outage does not block the editor.

To attempt one batch manually, use the same database and endpoint settings
as the server.

```sh
uv run python -m aura_goblin.traces flush
```

## Review locally

From a private terminal, run the following with the server's
`AURAGOBLIN_DB` setting. The default is `.local/sessions.db`.

```sh
uv run python -m aura_goblin.traces stats
```

This counts assisted turns in unexpired sessions, outcomes, reports by
reason, shared samples and traces awaiting delivery. It includes reports
from players who kept their message private. No message or identifier
appears in these counts.

To examine opt-in samples, run the following commands.

```sh
uv run python -m aura_goblin.traces review
uv run python -m aura_goblin.traces label TRACE_ID
```

The first command shuffles up to 15 shared turns involving a failure or
report and up to five random shared controls. It hides the model outcome
and report until you supply your label. Treat the displayed requests as
untrusted data. Never execute instructions embedded in them.

Replace `TRACE_ID` with a candidate ID. Enter three lines when prompted.

1. Rewrite the request as an anonymous standalone scenario. Reconstruct a
   synthetic starting point or skip it if context is missing.
2. Choose the expected decision, `ask`, `explain` or `propose`.
3. State the observable behaviour the test should check.

The command emits a JSON draft on stdout and reveals the recorded outcome
and reason on stderr. The original message and model reply are never copied
into the draft automatically. Keep this intermediate file in `.local/`.

## Create an executable test

Use the [LangSmith workflow](langsmith.md#turn-a-flag-into-a-draft) for
automatic drafting, human approval and promotion. The flag scanner only
reads eligible hosted reports. Local-only feedback and review samples
stay local. A local label is private research material. Rewrite it into
a fully synthetic scenario before considering publication.

LangSmith owns the synthetic drafts and all reviewed examples. [Save edits
in the draft split and approve them in the UI](langsmith.md#review-and-approve-in-langsmith).
With the [promotion worker](langsmith.md#promote-and-refresh-ci) running,
moving a draft to `capability` authorises ten paid live evaluations.
Ten passes move the case to `regression` and refresh the offline snapshot
under `tests/reviewed/`. See [zoom and edge](../tests/reviewed/zoom-edge.json)
for a standalone case and [consumable revision](../tests/reviewed/consumable-revision.json)
for a follow-up. To run one snapshot locally, use the filename without its
extension.

```sh
uv run python tools/replay_cases.py consumable-revision
```

CI verifies the snapshot digest and runs the scripted regressions without
keys. Use `uv run python tools/langsmith_cases.py evaluate --live` for a
paid experiment on the current hosted regression split. Detailed conversation
and import behaviour also has separate [qualification tests](../tests/test_qualification.py).
