# AuraGoblin

AuraGoblin will help players create, edit and convert ForeverAuras in plain English.
The offline Python 3.14 engine passed M0 with three in-game exports. See the
[specification](auragoblin-spec.md) and [delivery plan](PLAN.md).

## Run the local workspace

From the repository root, run

```sh
uv sync --locked
uv run uvicorn aura_goblin.api:create_app --factory --host 127.0.0.1 --port 8765 --no-access-log --no-proxy-headers
```

Open [AuraGoblin](http://127.0.0.1:8765/) or the [API docs](http://127.0.0.1:8765/docs).
First visit and **New aura** open an empty workspace. With DeepSeek enabled,
describe an icon or a whole HUD in chat. Example buttons fill the composer
so you can edit the request before sending it. Review the proposed design
and apply it to enable export. Undoing the first creation returns to empty.

For a manual start, use **Browse recipes**, **Choose a spell** or **Import**.
On an existing icon try `size 64 and glow below 4 seconds`,
review the proposed changes and apply or discard them. Other commands include
`move to 0 -90` and `what does it do?`. Uncheck **DeepSeek Flash** to use
local commands. Without a server key the workspace starts in local mode.

Refresh to resume a tab. New tabs default to the latest saved draft.
Access requires the same browser session cookie. SQLite stores imports,
messages and revisions in `.local/sessions.db` (override with `AURAGOBLIN_DB`).
Sessions expire after 24 hours of inactivity. Cleanup runs at startup and every
15 minutes. **Start over** deletes the current session immediately. Export
before switching drafts if you want to keep a copy.

Keep this development server on loopback with a single API process.
The compiled browser script is included. After editing
`web/app.ts`, run `npm ci` and `npm run build` and include the generated
`src/aura_goblin/static/app.js` with your changes.

### Import isolation and request limits

Web inspection, editing an import, rebuilding a copy and the CLI import
commands start a fresh Python worker for each paste. The worker receives
the export on standard input. Its environment excludes the API key and
database settings. It processes the export as data, checks the release
pack and returns a JSON report. Only supported icons produce a validated,
re-encoded working copy. The server retains the original separately for
unchanged exports and undo. Blocked imports create no session.

Each worker has 3 seconds of CPU time, 8 seconds of elapsed time and 256 MiB
of memory. Windows uses a [Job Object](https://learn.microsoft.com/en-us/windows/win32/procthread/job-objects)
and Linux uses [process resource limits](https://docs.python.org/3/library/resource.html).
The worker runs as the server user and shares host filesystem and network
permissions. Keep the server private. Set `AURAGOBLIN_IMPORT_WORKERS` to
1–16 for the maximum number of concurrent checks. The default is 2.
Busy workers return HTTP 503 and a retry delay. Failed checks and timeouts
also return 503. The API never retries decoding the paste in process.

The API limits request bodies before JSON parsing, including chunked uploads.
Session creation, inspection and rebuild accept 320 KiB of JSON including
the 256 KiB paste. Other API POSTs accept 8 KiB. The body read deadline is
10 seconds. Editable icons must fit in 32 KiB of serialized data after
validation. Inspection retains the larger codec bounds below.

| Scope | Burst | Refill per minute | Environment name |
| --- | ---: | ---: | --- |
| All application API requests per network | 80 | 240 | `NETWORK` |
| All application API requests per client IP | 40 | 120 | `CLIENT` |
| Session starts, inspections and rebuilds per network | 12 | 30 | `IMPORT` |
| Chat turns per network, including local commands | 12 | 30 | `TURN` |

Use `AURAGOBLIN_<NAME>_BURST` and `AURAGOBLIN_<NAME>_PER_MINUTE` to
adjust the defaults. For example, `AURAGOBLIN_IMPORT_BURST=6` allows six
immediate checks in a full bucket. Each bucket refills continuously.
Networks group IPv4 addresses by /24 and IPv6 by /64. Throttled requests
return HTTP 429 with `Retry-After` in seconds before any model reservation.
Static files remain available. These counters are bounded in memory and
reset on restart. The SQLite daily spend ledger persists independently.
Multiple API processes would each have independent request limits.

### DeepSeek through OpenRouter

Set `OPENROUTER_API_KEY` in the server environment before starting uvicorn.
Use a dedicated key with an independent spend limit. Keep it out of source
control and browser code. Restart the server after changing settings.

| Server setting | Default | Effect |
| --- | --- | --- |
| `OPENROUTER_MODEL` | `deepseek/deepseek-v4.1-flash-1214` | Only this ID enables inference |
| `AURAGOBLIN_AI` | `1` | Set to `0` to disable inference |
| `AURAGOBLIN_DAILY_TOKENS` | `30000` | Per browser owner across sessions |
| `AURAGOBLIN_DAILY_USD` | `2` | Shared across all sessions in this database |

When configured and within budget, DeepSeek is checked by default. Sending
an assisted chat message or suggestion sends the text, up to four recent
assisted messages and selected icon settings through OpenRouter. Imports,
offline chat, approvals, history and exports stay local. API clients opt in
with `"assisted": true` on a turn. Reuse a turn ID for transport retries.
Use a fresh ID to deliberately try again after a provider failure.

Each assisted turn makes at most one request with a 45-second timeout.
The route caps both input and output at $1 per million tokens. SQLite
reserves 8,192 estimated input tokens and up to 1,500 output tokens before
the call, then reconciles reported usage and cost rounded up to microdollars.
Uncertain charges keep the reservation. With less than 9,692 tokens or
$0.009692 of headroom, new requests pause until the next UTC day or until
another reservation settles. Keep the same database across restarts.

Try “Move my seal down 20 pixels and make it glow for the last six seconds.”
Review the exact changes before applying. The agent can ask a question,
explain or propose a [typed design](src/aura_goblin/design.py). The server
checks spell references against the candidates offered on that turn and
compiles the design to local edits. A selectable answer retains the full
proposal and opens it for review without another model call. You can also
reply in your own words. Only the local editor can change the document.

Assisted messages go directly to the agent with the current settings,
capabilities and matching spells. The offline command guide and local
controls use a separate command grammar. A model reply cannot run a text
command or supply an arbitrary path into the imported document.

## Try the offline spike

Install uv, then run these commands from the repository root. No game installation,
model credentials or network access to an inference provider is required.

```sh
uv sync --locked
uv run python -m aura_goblin druid
uv run python -m aura_goblin paladin | uv run python -m aura_goblin inspect
```

The Druid command prints a fresh Rejuvenation import string. The pipeline
prints the Paladin group's inspection report. To inspect a fixture in PowerShell, run
`Get-Content -Raw tests/fixtures/nested.txt | uv run python -m aura_goblin inspect`.
Inspection reads standard input locally and treats embedded Lua as data.
It checks structure, known code fields and eligibility for the editor. It cannot
certify the safety or behaviour of an aura.

The codec accepts printable `!WA:2!` and `!FA:2!` displays with transmission 1421
or 2000 and internal versions up to 94. It keeps a frozen original and infers flat
group links in the display summary. Limits are 256 KiB pasted, 2 MiB inflated,
100 displays, 64 table levels and 100,000 entries. Unsupported values include
shared or cyclic tables, non-UTF-8 strings, non-finite numbers, explicit nil and
keys other than strings or numbers.

## Compatibility and import checks

Open **Compatibility** in the footer for the supported features and release
details. The [bundled pack](src/aura_goblin/packs/fa-1.4.73-m1.json) targets
ForeverAuras 1.4.73, interface 16001 and schema 94. Known 1.4.74 re-exports
must pass the same template checks. Build 70374 identifies the bundled spell
data. The player's actual client build still needs to be recorded separately.

Select **Import → Inspect only** to check an export without creating a session,
changing your draft or contacting DeepSeek. The local API exposes the same
report through `POST /inspect` with a JSON `paste` field. `GET /compatibility`
returns the release manifest. The scanner reports known trigger, action,
text, condition, animation, layout and anchor fields. Expand **Field and rule**
to locate the affected setting. For example, `c[2].actions.start.custom`
identifies the second exported child's start action. Display names, arbitrary
keys and code bodies are excluded from reports.

- **Configured** means the field has an enabling setting or a known code
  context. It does not establish that the code will execute in game.
- **Disabled** means the associated switch is explicitly off.
- **Stored** means the content is present and activation is uncertain.

All three block direct editing. Reports stop at 64 findings and mark further
results as truncated. A separate copy is available only for a single factory
icon that differs solely in identity, custom action fields or custom text.
Approve each omission first. `POST /rebuild` rechecks the original input,
review ID and approved paths. The new name and UID come from a fresh template.
Groups, custom triggers and other unmatched settings stay inspection-only.

The pack ID is saved with each draft. Earlier unversioned M1 sessions use the
first pack. A different ID blocks edits until the original pack is available.
Keep a copy of the previous server build and database when upgrading.

## Edit a standalone icon

The editor accepts standalone Rejuvenation, Seal, Moonfire and Judgement
icons. This PowerShell example creates a new Seal icon, resizes
it, moves it 90 below centre and adds a glow below four seconds.

```powershell
uv run python -m aura_goblin seal | uv run python -m aura_goblin edit --size 60 60 --offset 0 -90 --glow 4
```

To edit an existing Rejuvenation icon, use its own export as input.

```powershell
Get-Content -Raw .local/m0/druid.txt | uv run python -m aura_goblin edit --glow 4
```

The editor writes the change summary to stderr and the import string to stdout.
It keeps the UID, so back up your original before importing an update. Each
command runs once. Use the browser workspace for undo and redo.
The editor accepts whole-pixel dimensions from 1 to 1024 and a glow threshold
from 1 to 3600 whole seconds. Custom code and unrecognised settings on a
standalone icon are inspection-only. All three [M1 examples](#m1-game-checks)
worked in game.

Use **Customize** for a local edit without a model request. Review and apply
the combined changes. The following commands also work in offline chat.

| Setting | Chat | CLI |
| --- | --- | --- |
| Show during the effect | `active only` | `--visibility active` |
| Reminder only during absence | `missing only` | `--visibility missing` |
| Active icon with grey reminder | `grey when missing` | `--visibility always` |
| Target caster | `mine only` or `any caster` | `--caster mine` or `--caster any` |
| Remaining time text, 6–80 px | `countdown 22` or `countdown off` | `--countdown 22` or `--countdown 0` |
| Red text below a time threshold | `red below 2s` or `red off` | `--red-below 2` or `--red-below 0` |

Missing-only mode keeps active timer settings for later. A missing aura has
no remaining time. Hiding the countdown clears the red warning. Each target
recipe starts with your own casts and displays at most one matching debuff.
Use the Paladin group to show multiple Judgements at once.

## Edit a group

Import a ForeverAuras group to list its displays in export order. Select one
and describe a single change. Each revision changes one display. The editor
checks that every other display, the group envelope and all fields outside the
approved settings stay identical, including settings it does not recognise.
Undo restores the exact imported string.

Any icon, bar or texture with a fixed size can be resized. Displays and the
group itself can be moved, except members of a dynamic group, which the group
arranges. Glow, visibility, caster and countdown edits need a member that
matches the Rejuvenation, Seal, Moonfire or Judgement recipe. A group with
custom code, missing UIDs or unknown export metadata stays inspection-only.

Displays are numbered in the order shown, with the group as display 1. The
model receives these numbers, types and sizes but never display names.
From the CLI, pass the display with `--target`.

```powershell
uv run python -m aura_goblin paladin | uv run python -m aura_goblin edit --target node_3 --size 52 40
```

## Any spell

**New aura → Choose a spell…** builds a buff icon on yourself or a debuff icon
on your target for any class spell in ForeverAuras' bundled rank list, or for
one exact spell ID. The icon tracks every listed rank and uses the tested
Modern layout, so every setting in **Customize** works. The aura a spell
applies can have another ID, so check new icons in game.

Choose **Its cooldown** under Track for a cooldown icon instead. It uses the
game's cooldown swipe and numbers and shows while on cooldown, when ready, or
always; size and position are the only other settings. The spell is stored by
one ID without exact matching, so ForeverAuras follows the rank you know.
The rank list holds aura IDs: a cooldown icon only works when the aura shares
its name with a spell you cast. A proc or debuff with a name of its own gives an
icon that never changes, so check cooldown icons in game.

In a new draft you can also describe the aura in chat, for example "show my
Judgement cooldown when it is ready" or "show Blessing of Might on me from any
Paladin". The model can use matching catalog entries and spell IDs you typed.
It can suggest reasonable defaults or ask for details when it needs them.
Check the spell, tracking mode, caster and visibility in the review. You can
discard a proposal and clarify your request, or edit it after acceptance.

## Build a HUD

In a new draft, describe several icons together. For example, try
“Make a row with my 64 px Corruption debuff on my target, glowing below
seven seconds, and a 40 px Judgement cooldown shown only when ready.”
A group can mix sizes, countdowns, warnings and visibility settings. The
whole design has one review and one undo step. The group can hold up to 23
icons. Detailed designs may need several turns to fit the model's response
budget. You can append up to five icons per assisted turn.

Ask for another aura in chat ("add my Judgement cooldown next to it") or use
**Add a spell**. The picker preselects **Add to the current aura**. Your first
icon stays in the new group. An imported group keeps its existing displays.
`arrange in a row` (or column, or grid) lines the icons up.
To keep building later, copy the import string, import it in game, and paste
the group back in next session: the export is your save file.

## Make a separate copy

**Make a separate copy** (or `make a copy` in chat) is a reviewable revision
that gives every display a fresh UID and a distinct name ending in `(copy)`.
It rewrites parent links, group member lists, dynamic group sort keys and
`WeakAuras:` or `ForeverAuras:` anchors and frame glows that point inside the
export. Anchors and glows that target displays outside the export stay
unchanged and the review asks you to check them in game. Custom code blocks copying, because code can refer to the
original by name. Undo returns to the original identities and says so. While a copy is
current, the export says **Separate copy** and the game imports it beside the
original instead of offering an update.

ForeverAuras writes the same `!WA:2!` prefix as WeakAuras. The import check
reads the exporting addon version and reports a ForeverAuras export as needing
no conversion.

## Convert a group

When a group cannot be imported as is, the import check lists every display with
a finding: **Keep**, **Rebuild**, **Rebuild with losses**, **Unsupported** or
**Unknown**, with reasons and the displays it depends on. Choose keep, rebuild
or omit for each one. Omitting a display also omits its members and anything
anchored to it or glowing it. **Create converted copy** builds a separate group
with new names and UIDs; the original stays untouched and the session lists
what was rebuilt and omitted.

WeakAuras displays are never imported directly. Player buff and target debuff
icons that use exact spell IDs are rebuilt as Modern aura icons, which add a
glow below 5 seconds. Displays with custom Lua must be omitted; the code is not
run, converted or sent to a model. Dynamic groups and other display types are
not converted yet. In a ForeverAuras group, an icon on the older Aura trigger, which
cannot read auras in combat, can be rebuilt as a Modern icon in place or kept
as is.

## M1 game checks

The player confirmed all three icons work in game. Fresh 1.4.74 re-exports
passed the Python and Lua round trips. See the [M1 record](PLAN.md#m1--one-playable-icon).

To repeat the checks, import each example with
`/fa` out of combat. Check the class restriction on your other character.

1. [Druid Rejuvenation](examples/m1-druid.txt) should stay grey while absent.
   Cast it on yourself. Check the 22 px countdown, glow below five seconds,
   red text below two seconds and return to grey at expiry.
2. [Druid Moonfire](examples/m1-moonfire.txt) should show a reminder on a
   target missing your Moonfire. Cast it, switch targets and switch back.
   Check that another Druid's Moonfire does not suppress your reminder.
3. [Paladin Judgement](examples/m1-judgement.txt) should show one lasting
   Judgement from any caster on the target. Check the 22 px countdown and
   red text below three seconds. Switch to **Mine only** to compare.

## Developer checks

```sh
uv sync --locked
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
uv run python tools/reference.py --fetch
uv run python tools/build_pack.py --fetch --check
```

The last two commands download pinned, digest-checked files to the ignored
`.reference/` directory. Omit `--fetch` for offline checks. The ordinary
pytest suite uses checked-in fixtures without fetching anything.

To update the pack, review [source pins](tools/pins.py), rule guidance and
the affected Lua changes. Run `uv run python tools/build_pack.py --fetch`
to regenerate, then inspect the JSON diff and rerun all checks above. Keep
the previous release available for existing sessions. Repeat the affected
in-game tests before publishing. The generator reads Lua as text. Only the
separate reference harness loads the selected, digest-checked Lua modules.

The harness uses Lupa's Lua 5.1 runtime with
[ForeverAuras 1.4.73](https://github.com/neroxrw/foreverauras/tree/226154c38d9f4e5452b743520041548a2255e620),
[LibSerialize v1.2.3](https://github.com/rossnichols/LibSerialize/tree/v1.2.3)
and [LibDeflate 1.0.2](https://github.com/SafeteeWoW/LibDeflate/tree/1.0.2-release).
The runtime engine uses a Python implementation of the data format and raw zlib
DEFLATE. Only development tests load trusted Lua files.

The three fixtures in `tests/fixtures/` are synthetic displays passed through
`Transmission.lua` using the stubs in `tools/reference.lua`. Regenerate with
`uv run python tools/reference.py --generate` after reviewing the source pins.
The harness checks both directions by comparing decoded values. For project fixtures
it exercises `WeakAuras.Import` through the handoff to the review dialog, checks
update targets, then re-exports and checks a second import. It runs the Modern
display migration portion of `PreAdd`. Frame events, group traversal, field stripping,
spell lookups, group layout and the actual UI are stubbed. No combat callbacks run.

## Check in-game exports

The [M0 checks](PLAN.md#evidence-so-far) passed for a Druid icon and both
Paladin group layouts. To repeat them, supply your own exports to the local
harness. The repository includes generated examples and synthetic fixtures.

The [nested test group](examples/m0-nested.txt) contains a Paladin Seal icon
and a subgroup with a Judgements icon. It uses separate test names and UIDs.
Import it only for testing. Leaving both trackers enabled can show duplicate rows.

1. Out of combat, back up existing auras and import the test group through `/fa`.
   Review it as a separate group. Record the client build and addon version.
2. Export **AuraGoblin M0 - Seal** by itself, then export **AuraGoblin M0 - Nested**
   as a whole. Save each string as a UTF-8 text file under the Git-ignored
   `.local/m0/` directory. Keep player exports private unless cleared for publication.
3. After fetching the reference files once, run the offline check from the repo root.

```sh
uv run python tools/reference.py --verify .local/m0/icon.txt .local/m0/nested.txt
```

Expect one icon at transmission 1421 and four displays at 2000. This checks each
re-export against its own Python round trip using both decoders. Private strings
reach Lua only as data for the decoder. The command skips import hooks and prints
only structural metadata. Compare the observed game behaviour and settings with
the input separately. Running this command on an example alone tests the codec only.

## Paladin seal tracker

Copy the [single import string](examples/paladin-seals.txt) into `/fa` → Import
out of combat. To generate fresh UIDs, run `uv run python -m aura_goblin paladin`.
The gold YOU row tracks the active seal. Blue TARGET rows show up to seven active
Judgement debuffs from any caster on the current hostile target. Each row has an
icon, a countdown and the effect name. Rows disappear when the effect ends.
An instant hit without a lasting debuff won't create a target row.

This experimental recipe uses the [Paladin rank families](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SecretAuraRanks.lua#L255-L261)
and [build 70374 spell names](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SpellNameData.lua#L2141-L2147).
The player confirmed the tracker worked in game. The [combat screenshot observation](PLAN.md#evidence-so-far)
shows Seal of Fury and Judgement of Wisdom together. The current example uses
fresh UIDs. Keep the existing tracker if it is already installed.

## Druid Rejuvenation game check

The [Rejuvenation import](examples/rejuvenation.txt) tracks your own cast on
yourself. It uses the 11 exact IDs from the
[Druid rank table](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SecretAuraRanks.lua#L52).
The player confirmed the icon worked in game. For repeat tests, record the
game build, addon version, available ranks, input and observations.

1. Back up existing auras. On a Druid, open `/fa` out of combat, choose Import,
   paste the string and review the dialogue.
2. Cast Rejuvenation on yourself. Expect a 48 × 48 icon 80 below centre.
   It should stay visible throughout the buff and glow only below five seconds.
3. Refresh during the glow. The glow should stop immediately and return below
   five seconds. Let the buff expire and check the icon disappears silently.
4. Check combat entry and exit, a UI reload and available ranks. Confirm that the
   icon stays unloaded on your Paladin. Check the reverse for the Paladin group.
5. Check an update with the same UID and a separate copy with a new identity.
   Re-export the icon for the [offline check](#check-in-game-exports).
