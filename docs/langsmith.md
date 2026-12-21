# Reviewed cases in LangSmith

The **AuraGoblin reviewed** dataset holds drafts, approved capabilities
and promoted regressions. LangSmith owns the cloud examples
and experiments. The local [review queue](traces.md) stays separate.
Dataset sync and experiments never read the live application database.

## Setup

Run `uv sync --locked` from the repository root. Configure
`LANGSMITH_API_KEY` in the shell or secret manager. Use
`LANGSMITH_ENDPOINT` for your workspace's region and
`LANGSMITH_WORKSPACE_ID` if your key needs one. See the
[LangSmith dataset guide](https://docs.langchain.com/langsmith/manage-datasets).
Live inference and experiments also need `OPENROUTER_API_KEY`.

For the EU workspace, set the endpoint in PowerShell before running
any of the commands below.

```powershell
$env:LANGSMITH_ENDPOINT = "https://eu.api.smith.langchain.com"
```

## Local development

The development launcher enables full tracing automatically when
`LANGSMITH_API_KEY` is available. Without a key the editor still starts.
Use `--no-tracing` to disable LangSmith even with a key.

```powershell
uv run python tools/serve_monitored.py
```

Open http://127.0.0.1:8765. For a second local instance use a separate port
and database. Keep that database setting for any subsequent review commands.

```powershell
$env:AURAGOBLIN_DB = ".local/monitored.db"
uv run python tools/serve_monitored.py --port 8962
```

The launcher binds to `127.0.0.1` and defaults to the EU endpoint and
`AURAGOBLIN_LANGSMITH_PROJECT=AuraGoblin`. Each assisted turn includes the
model prompt with session memory, current display settings, available tool schemas,
model replies, tool arguments and results. The editor displays a tracing notice.
The local review queue still needs its own checkbox. Use only development data
in this mode. Anyone accessing this launcher through a tunnel or proxy would
also be traced.

## Public server

Use the ordinary application factory for any shared deployment, including
behind a reverse proxy. It always uses per-turn consent, even on loopback.

```powershell
$env:AURAGOBLIN_LANGSMITH_PROJECT = "AuraGoblin public"
$env:LANGSMITH_ENDPOINT = "https://eu.api.smith.langchain.com"
uv run uvicorn aura_goblin.api:create_app --factory --host 127.0.0.1 --port 8765 --no-access-log --no-proxy-headers
```

Without a project and key the sharing option is unavailable. Only the US
and EU API endpoints are accepted. Restrict access to the project and set
retention before accepting public traffic.

Both sharing options start unchecked and reset on submission. A player must
select both and the current request must pass the review filter. Otherwise
LangSmith receives nothing for that turn, including metadata and reports.
Opted-in traces include the current message, display settings, tool schemas,
model calls and tool results. The prompt copy omits earlier chat, open requests
and previous choices, including the extract of older exchanges. Replies and tool calls may still refer to earlier context.
The hosted copy can outlast the draft. Reporting never grants consent.

## Conversation threads

Open **Threads** in the tracing project to see the assisted turns for one
workspace. Each [LangSmith thread](https://docs.langchain.com/langsmith/threads)
uses a random UUID shared by the parent, model and tool runs. A reload or edit
keeps the thread. Different workspaces, destinations and local/public modes
use separate IDs. Only consented public turns appear, so expect gaps.
The mapping expires with the local draft. Existing traces are unchanged.
The editor retrieves memory from its workspace even when LangSmith is off.

## Inspect and retry delivery

Look in the project's tracing view for `assisted.turn` runs. Filter by
`player_report` feedback with score 1 to find reported problems. The value
gives the reason. Filter on `repair=true` in the run metadata to check
which turns attempted validation repair. Inspect the outcome alongside
that flag because an attempted repair can fail. Use the `shared` tag for
public submissions and `local-development` for automatic traces. Expand the
turn to see each [model call](https://docs.langchain.com/langsmith/log-llm-trace),
usage, tool execution and any correction. The final structured reply appears on
the parent run. The recorder excludes HTTP headers, API credentials, raw import
strings, session IDs and provider exception bodies. Avoid private details in chat.

Every 30 seconds the server attempts a batch of up to 20 queued turns.
Run `uv run python -m aura_goblin.traces flush` with the same database,
endpoint and project to deliver manually. Set both variables explicitly in
the shell because the launcher defaults apply only to its own process.
The server drops the queued payload after successful delivery. Pending work
expires with the draft. Removing the draft cannot recall data already sent. Review the
[local samples](traces.md) blind where possible. Write a synthetic case
with independent reference checks before adding it to the dataset.

## Turn a flag into a draft

[**AuraGoblin reviewed**](https://eu.smith.langchain.com/o/e3ee601a-2c54-466b-984d-01f2caef9983/datasets/4fc05892-58de-4f53-a89e-a2c5bca43a87)
is the source of truth for drafts, approved scenarios, reference checks, replay fixtures
and promotion status. The review process runs separately from the editor.

From the repository root with the two keys configured, use one of these commands.

```powershell
uv run python tools/langsmith_cases.py draft --live
uv run python tools/langsmith_cases.py draft --live --watch --limit 5
uv run python tools/langsmith_cases.py draft --live --run <root-run-uuid> --project "AuraGoblin"
```

The first command attempts one eligible report. The watcher checks once a
minute until five model attempts or Ctrl+C. Use `--limit` from 1 to 10.
The project defaults to `AURAGOBLIN_LANGSMITH_PROJECT` or `AuraGoblin`.
The tool uses the EU endpoint by default. It searches the past 30 days via
[LangSmith run queries](https://docs.langchain.com/langsmith/smithdb-sdk-migration-query-runs)
for `assisted.turn` roots with `player_report` scored 1. Run a single watcher
per project. A stable ID derived from the dataset, project and run skips
existing examples across every split. A skipped or failed report without a
draft can be attempted again on a later invocation.

Each eligible attempt sends the current request, starting display settings
and game catalogue matches to the pinned DeepSeek model through OpenRouter.
It can include up to five earlier eligible requests from the same thread and
their questions or explanations, in order, within a 4,800-byte history budget.
It excludes later turns, chat history embedded in prompts, tool output, the
reported reply, raw exports and feedback comments. Legacy unthreaded cases
use just the current turn. Missing or sensitive context can cause a skip.
The writer has no tools. Each attempt is a separate paid call outside the editor's daily
allowance, capped at 3,000 output tokens with retries disabled.

The writer proposes an anonymised request, independent criteria, a synthetic
starting design for edits, and an ideal scripted response. Replay applies
the starter locally, runs the scripted response in an isolated session, then
approves and decodes any generated export to suggest executable assertions.
After validation and offline replay the writer creates one example in the
`draft` split and prints its link. The stable example ID prevents a later
scan from replacing your edits. No local draft file is required. The
writer checks for sensitive text and copied requests before upload. It
omits the trace link, run ID, raw reply and player feedback. A generated
example can still contain mistakes or personal details. Keep dataset access
private and limit write permission to trusted reviewers.

## Review and approve in LangSmith

1. Open [AuraGoblin reviewed](https://eu.smith.langchain.com/o/e3ee601a-2c54-466b-984d-01f2caef9983/datasets/4fc05892-58de-4f53-a89e-a2c5bca43a87).
   In **Examples**, select the latest version and filter by `draft`.
2. Open a case and check anonymisation, expected behaviour, game IDs and
   the starting HUD. Edit the inputs, reference outputs and scripted replies
   as needed. **Save your edits while the example is still in draft.**
3. Select the reviewed row and use **Add to Split**. Select or create
   `capability`, then deselect `draft`. Finish with **only** `capability`
   selected. This approves ten paid live evaluations when the
   [promotion worker](#promote-and-refresh-ci) is enabled. See
   [managing splits in LangSmith](https://docs.langchain.com/langsmith/manage-datasets-in-application#create-and-manage-dataset-splits).
4. To revise an approved case, put it back in `draft`, save the edits, then
   repeat step 3. A case with both splits stays blocked. Putting a draft
   straight into `regression` fails the CI snapshot checks.

Only player messages, selections and the optional starting design belong in
**Inputs**. **Reference outputs** hold the expected decisions and checks.
**Metadata** holds the synthetic `replay` scripts and lookup terms used in
offline CI. Preserve the case name, synthetic marker and source. If you
change an expected outcome, update the corresponding script too.

The evaluator reads the previous example version to confirm a split-only
approval and replays it offline before any paid experiment. It binds the
digest to the current version in memory. Promotion stores the regression
digest on that same example. A later edit invalidates approval. Raw trace
examples, attachments and unexpected fields cannot enter the suite.

Optional operator checks and a single live run are available from the CLI.

```powershell
uv run python tools/langsmith_cases.py list --split draft
uv run python tools/langsmith_cases.py review <example-uuid>
uv run python tools/langsmith_cases.py list --split capability
uv run python tools/langsmith_cases.py evaluate --split capability --id <example-uuid> --live
```

The review command verifies offline replay and prints the capability digest.
For CLI approval instead of changing the split in the UI, run
`uv run python tools/langsmith_cases.py approve <example-uuid> --sha256 <reviewed-digest>`.
Both commands read the hosted example.

## Promote and refresh CI

The local [worker](../tools/watch_promotions.py) checks `capability` once
a minute, including approvals made while it was offline. It processes one
case at a time. The UI split change or CLI approval starts the same workflow.
Each approved version gets one `AuraGoblin-promotion-…` experiment in
**Experiments**. Check the `reviewed_checks` scores there.

1. The worker verifies the approval and replays the case offline. It reserves
   the experiment name before the first paid call. Keep these experiments
   in LangSmith so a restart or second worker can recognise previous attempts.
2. It runs ten fresh conversations against the same inputs and reference
   checks. Each experiment has a separate USD 0.06 ceiling outside the
   editor's daily allowance. Only ten distinct successes and an unchanged
   example move that example to `regression`.
3. Failed checks, provider errors, missing results and interrupted experiments
   leave the case in `capability`. To retry, move it back to `draft`, save
   any corrections and approve again. Each new approval authorises another
   paid batch. Keep dataset write access limited to reviewers.
4. The worker checks for snapshot changes on each pass. A local write
   failure after promotion can be fixed without repeating the experiment.
   Review and commit the generated files yourself. The worker never pushes.

### Run the worker

Configure both keys and install the game data in the checkout. For the
private EU dataset, enable automatic startup with the local development
launcher by saving its UUID in this ignored file.

```powershell
New-Item -ItemType Directory -Force .local | Out-Null
Set-Content .local/promotions.dataset '4fc05892-58de-4f53-a89e-a2c5bca43a87' -Encoding ascii
uv run python tools/serve_monitored.py
```

The launcher starts a separate worker when tracing is enabled and the
keys are present. Check `.local/promotions.log` for startup and results.
The worker can outlive the editor. After reboot, run the launcher again.
Rename `.local/promotions.dataset` to `promotions.disabled` to stop the
managed worker after the current pass and disable future launches.
After model, prompt or code changes, wait for the stop message in the log,
restore the filename and restart the launcher to load the new version.
The public application never starts a worker.

For a foreground process use `uv run python tools/watch_promotions.py --live`.
Add `--once` for a single pass. Both use the named dataset in the configured
workspace. A local lock prevents multiple watchers in one checkout.

### Manual checks

With the worker stopped, the individual commands remain available.

```powershell
uv run python tools/langsmith_cases.py promote <example-uuid> --live
uv run python tools/langsmith_cases.py snapshot
uv run python tools/langsmith_cases.py snapshot --check
uv run pytest tests/test_reviewed_cases.py
```

Manual promotion uses the same approval and experiment checks as the worker.

`snapshot` reads only approved regressions, validates and replays them, then
regenerates `tests/reviewed/*.json` and `snapshot.sha256`. Review and commit
the generated diff. The command refuses an empty split, invalid examples and
locally modified snapshots. `snapshot --check` compares with LangSmith without
writing any files. CI checks the committed digest and runs scripted replies
without network credentials. It cannot detect newer hosted changes offline.
There is no local-to-cloud sync or local promotion path.

## Reference checks

For a multi-turn test, `steps` contains up to five earlier player turns.
The final `request` follows those turns in the same isolated workspace.
Each step can choose a `selected_node` and set `accept` to false to discard
an intermediate proposal. The final request also supports `selected_node`.
The runner checks `expected_steps` against the decision at every earlier
turn. Live evaluation calls the model for each step. Offline CI uses the
corresponding `offline_steps` scripts from replay metadata and the final
`offline` script. This example checks recall.

```json
{
  "source": "synthetic:remember-size",
  "stage": "capability",
  "steps": [{"request": "Remember my preferred width is 57 pixels. Just acknowledge."}],
  "expected_steps": ["explain"],
  "offline_steps": [{"offline": {"kind": "explain", "answer": "Understood."}}],
  "request": "Which width did I prefer?",
  "expected": "explain",
  "criteria": "Recall the earlier preferred width.",
  "answer_contains": ["57 pixels"],
  "offline": {"kind": "explain", "answer": "You preferred 57 pixels."}
}
```

To check catalogue suggestions, `"answer_item_examples": {"potion": 2}`
requires two distinct item names containing the word `potion` in the
response or its visible choice labels. The evaluator checks names against
the game catalogue. Repetition and invented items do not count.

For a follow-up, also supply a `starter` input containing a synthetic
`create` design. See the [consumable revision](../tests/reviewed/consumable-revision.json).
The runner approves that design through Customize in an isolated session
before asking the model to handle the request. No starting export or
conversation history is required.

Supply reference outputs independently of the agent's response.

```json
{
  "expected": "propose",
  "criteria": "The Judgement cooldown stays visible and shows a cooldown edge.",
  "summary": {"spell":"Judgement","recipe":"cooldown","show":"always"},
  "properties": {"cooldownEdge":true}
}
```

* For a standalone item or equipment slot, use `item_source` in place
  of the spell check. For a HUD, use the ordered `members` array and
  put each item or slot under that member's `source`.
* `activation` checks every filter, including thresholds and equipment
  slots. Order does not matter for filters that must all hold.
  `summary.inventory_count` identifies the item whose bag count appears.
* For an aura, `summary.recipe` describes the trigger (`spell`, `rank` or
  `effect`). Check the ordered family keys in `summary.spells` or the listed
  effect names in `summary.effect`. Existing examples that use a starter
  name still check the corresponding filters when replayed.
* `summary.load` checks the complete set of load flags, including false
  values. `summary.display` checks the full bar or standalone text settings.
  Omitting activation, inventory count, load flags, display, glow or
  red countdown requires an icon without those additional settings.
* For `ask` or `explain`, optional `answer_contains` checks short literal
  phrases in the final answer, ignoring case.
  Scoring checks the decision and absence of a proposed change. The
  written criteria are for human review. There is no model judge.

## Run an experiment

```sh
uv run python tools/langsmith_cases.py list --split capability
uv run python tools/langsmith_cases.py evaluate --live
uv run python tools/langsmith_cases.py evaluate --split capability --live
```

The default split is `regression`. Both evaluation commands make paid
OpenRouter requests and record a [LangSmith experiment](https://reference.langchain.com/python/langsmith/client/Client/evaluate).
Select 1–16 examples, or use `--id` to isolate one. Ordinary evaluation takes
one attempt per example and keeps the current split. Each experiment runs
serially with a USD 0.06 ceiling and room for one discovery or repair per
turn. Promotion uses the same evaluator.

The target receives only the approved inputs. It starts a fresh session,
checks for premature changes, accepts a proposal in that temporary session
and reads the decoded export. The experiment stores the observed decisions,
total usage, repair indicator and final answer or structured display settings. The `reviewed_checks` score uses the
same comparisons as [local replay](../tools/replay_cases.py). A score of one
means every specified check passed. In-game behaviour still needs separate
verification.

App-level LangSmith and OTLP delivery stay off during evaluation. To test
the integration without model calls or cloud writes, run the SDK with
the synthetic test doubles in the offline suite.

```sh
uv run pytest tests/test_draft_cases.py tests/test_langsmith_cases.py tests/test_reviewed_cases.py
```
