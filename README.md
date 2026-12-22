# AuraGoblin

AuraGoblin will help players create, edit and convert ForeverAuras in plain English.
The offline Python 3.14 engine passed M0 with three in-game exports. See the
[specification](auragoblin-spec.md) and [delivery plan](PLAN.md).

## Run the local workspace

From the repository root, run

```sh
uv sync --locked
uv run python tools/serve_monitored.py
```

The development launcher binds to loopback. With `LANGSMITH_API_KEY` available,
it sends full assisted traces to LangSmith EU by default. This includes the
session memory and display settings in the model prompt. Use `--no-tracing` to
disable LangSmith. Use the [public configuration](docs/langsmith.md#public-server)
for shared installations, including behind a proxy.

Open [AuraGoblin](http://127.0.0.1:8765/) or the [API docs](http://127.0.0.1:8765/docs).
First visit and **New aura** open an empty workspace. With DeepSeek enabled,
describe an icon or a whole HUD in chat. Example buttons fill the composer
so you can edit the request before sending it. Review the proposed design
and apply it to enable export. Undoing the first creation returns to empty.

For a manual start, use **Browse recipes**, **Choose a spell**,
**Item or equipment slot** or **Import**.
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

For a local database directly under `.local/`, you can put a daily token
count such as `1000000` in `.local/daily_tokens` and restart the editor.
This file is ignored by Git. `AURAGOBLIN_DAILY_TOKENS` takes precedence.
The shared dollar limit still applies.

When configured, DeepSeek is checked by default. Assisted turns go through
OpenRouter with the selected display settings, recent exchanges, relevant
earlier discussion and any open question. The workspace remembers assisted
dialogue across edits, selection changes, reloads and undo/redo. It sends
a bounded selection of earlier exchanges, so recall can be incomplete.
Start a new workspace for a separate conversation. Deleting the workspace
or letting it expire clears the local memory.

Changing the selection or revision retires active instructions and answer
buttons. Earlier messages can explain a preference but cannot authorize old
IDs or override the current display. Review text, raw imports, local-only
chat and exports stay local. API clients opt in
with `"assisted": true` on a turn. Reuse a turn ID for transport retries.
Use a fresh ID to deliberately try again after a provider failure.

Each assisted turn has a 45-second deadline and at most two model requests.
The route caps both input and output at $1 per million tokens. SQLite
reserves 11,200 estimated input tokens and up to 1,500 output tokens before
the call, then reconciles reported usage and cost rounded up to microdollars.
Uncertain charges keep the reservation. With less than 12,700 tokens or
$0.012700 of headroom, new requests pause until the next UTC day or until
another reservation settles. Keep the same database across restarts.

**Out of credits** beside DeepSeek Flash tells you which limit paused chat.
Your checkbox preference stays in place. The tab checks again at midnight
UTC and on return while paused. Use **Check credits** to retry the balance
check without sending a message. Untick DeepSeek to use local commands.

When the budget allows, the agent can look up display, icon, trigger, subregion,
load or condition metadata, search the [local game index](docs/items.md)
for item and spell names, or compare competing auras by duration.
One lookup reserves another 16,248 tokens before returning
up to 2,048 bytes of catalogue data to the model. A second request uses the
remaining time. Billing totals both responses. The browser and model use
the same reviewed native settings, including zoom, cooldown edge and swipe.

If a design fails a correctable check, the model can use the same second
request for one correction. It receives the original request, a bounded
diagnostic and, when available, a small validated design that failed a
compatibility rule. The correction must preserve the action and target.
It still needs approval. Any compromise gets an open question. Repeated
failures leave the previous export intact. The two requests share one
deadline, charge and diagnostic record.

**Share this next message** opts one assisted request into a separate
local review queue. The checkbox starts off. **Report a problem** flags
the latest AI turn, including failed turns, without adding chat text.
See [tracing, review and regression replay](docs/traces.md) for retention,
optional metadata-only OTLP delivery and the ten-run promotion check.

The [LangSmith tracing guide](docs/langsmith.md) covers local development,
public consent and hosted evaluations. Public servers send a turn to LangSmith
only when the player selects both sharing options and the request passes
the review filter. Reports attach only to turns already selected for tracing.

Try “Move my seal down 20 pixels and make it glow for the last six seconds.”
Review the exact changes before applying. The agent can ask a question,
explain or propose a [typed design](src/aura_goblin/design.py). The server
checks spell references against the candidates offered on that turn and
compiles the design to local edits. A selectable answer retains the full
proposal and opens it for review without another model call. You can also
reply in your own words. Only the local editor can change the document.

Assisted messages go directly to the agent with the current settings,
capabilities and matching spells. Customize sends typed changes for review.
Local chat keeps a separate command grammar. A model reply cannot run a text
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
ForeverAuras 1.4.73, interface 16001 and schema 94. Build 70374 identifies
the bundled spell data. The player's actual client build still needs to be
recorded separately.

The editor checks numeric FA 1.x releases against the transmission (1421 or
2000), envelope, group structure and settings of each display.
The pack's `accepted` list records tested versions (1.4.73 and 1.4.74).
Other 1.x releases show a warning and have the same editing capabilities
after validation. Import checks show the exporter's version and reference
pack separately. Edits preserve the FA version written by the exporter.

**Newer FA schemas** show an in-game verification warning. If the known
fields match, the usual display controls remain available. For example, a
schema 95 icon with an extra display field can still change visibility.
If its trigger structure has changed, the editor can still change a compatible
size or position. It checks each pair of numbers independently. Unsupported
edits leave the draft unchanged. Extra data and original schema numbers survive
the round trip. A newer schema limits work to existing displays and disables
copying, adding, rearranging and conversion until those operations are verified.

An older or missing schema on any member blocks a direct edit. A reviewed
conversion may still offer a separate copy with incompatible members omitted.
For an unknown transmission the inspector reports only the
metadata it can read. A matching schema alone cannot distinguish FA from WA.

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

The editor recognises standalone icons by their trigger and layout. The four
starter examples use the same settings as custom icons.
This PowerShell example creates a new Seal icon, resizes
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
display or describe changes to several members in chat. You can append new
displays in the same review. The editor checks each member against its
approved settings and preserves unrelated fields, including settings it
does not recognise. If any change fails, the whole draft stays as it was.
Undo rolls back the entire review in one step.

Any icon, bar or texture with a fixed size can be resized. Displays and the
group itself can be moved, except members of a dynamic group, which the group
arranges. The trigger and display settings determine which glow, visibility,
caster and countdown edits are available for each member. A group with
custom code, missing UIDs or unknown export metadata stays inspection-only.

Displays are numbered in the order shown, with the group as display 1. The
model receives these numbers, types and sizes but never display names.
From the CLI, pass the display with `--target`.

```powershell
uv run python -m aura_goblin paladin | uv run python -m aura_goblin edit --target node_3 --size 52 40
```

## Refresh game data after a patch

Once the Forever client has updated, launch it to populate its hotfix cache.
From the repository root on Windows x64 with .NET 10, run

```powershell
uv run python tools/refresh_game_data.py
```

Restart AuraGoblin. The command reads the installed build from
`D:\Blizzard\World of Warcraft` by default. Use `--wow "D:\Games\World of Warcraft"`
to point it elsewhere. The first run downloads two checksum-verified extraction
tools. The generated data and tools stay under ignored `.local/`.
See [the extraction guide](docs/items.md) for FrameCraft import, CSV input
and verification. Without the file, exact IDs, slot timers and FA's bundled
spell families still work.

## Any spell

**New aura → Choose a spell…** lets you track a buff or debuff on yourself
or your target. Choose a class spell to track its listed ForeverAuras ranks
or enter one exact spell ID. A cast can apply an aura with a different ID.

AuraGoblin offers active visibility for player debuffs and blocks combat-only
loading for these icons. An empty Load section allows both combat states.
Blizzard's aura container can reject spell-ID matches for harmful auras on
friendly units **even outside combat**. Spells classified as `NeverSecret`
are exempt. ForeverAuras also resolves name selections to IDs.

With [spell attributes](docs/items.md#aura-secrecy) installed, the assistant
can check for an explicit `NeverSecret` flag before drafting the icon.
When the exemption is uncertain, it can offer exact spell matching
and a known total duration as alternatives on the first request. An
unmarked spell might still work. Duration matching can show unrelated
debuffs with the same duration.

If an active player debuff stays invisible, duplicate the icon in `/fa` and
clear its spell filters on the copy. Compare with only that debuff present
and the options window closed. A visible copy and hidden original point to
the spell filter. The copy can match *any* player debuff. A duration filter
can also match unrelated effects. An item cooldown cannot establish who
received a bandage or whether the recipient still has a debuff.

The refreshed client index identifies some debuffs explicitly. Other spells
need a filter choice.

### Total duration

If the spell filter fails, select the icon and tell the assistant what
you observed. For example, “The unfiltered copy works but this icon stays
hidden. What workaround can I use?” When the [local spell data](docs/items.md#spell-durations)
gives a single fixed duration, the assistant can suggest it directly.
If the effect lasts a different time in game, give the observed duration.
Review the proposed change before applying it.

**Duration matching is approximate.** A different effect with a matching
duration can show, and a shorter or longer version of the intended effect
can be missed. The filter compares the full duration at application.
An expiry glow or countdown still uses the time left.

**Glow when missing** is available for aura icons that can show an absent
aura. Choose it in Customize or ask “Always show my buff and glow while it’s
missing.” With `glow_when_missing: true`, an active-only icon becomes grey
and glowing during absence. Use `visibility: "missing"` to hide it while the
aura is present. Set `glow_when_missing: false` to remove just the reminder.
An optional `glow_below` threshold works independently while the aura is
active. Set it to `"clear"` to remove an unwanted expiry glow. Player debuffs,
duration-only matches, cooldowns, bars and text cannot use the missing glow.

For a new display use `type: "duration_aura"` with `unit`, `aura_type`,
`caster` and `match_by_duration`. The same field on an edit replaces
spell IDs or changes the duration on an existing duration display.
Choose `=`, `<=` or `>=` and a positive number of seconds. These displays
use active visibility. Omitting the field on an edit keeps the trigger.

```json
{
  "type": "edit",
  "target": "root",
  "match_by_duration": { "operator": "=", "seconds": 45 }
}
```

### Dispel types and aura flags

Use `aura_filters` alongside a spell or total duration on player and
target auras. For example, this edit matches a 27-second Magic or Poison
debuff that is crowd control and excludes boss auras. It retains the
existing unit and caster.

```json
{
  "type": "edit",
  "target": "root",
  "match_by_duration": { "operator": "=", "seconds": 27 },
  "aura_filters": {
    "include_dispel_types": ["Magic", "Poison"],
    "aura_flags": { "CROWD_CONTROL": true, "isBossAura": false }
  }
}
```

An aura must match every specified flag and any one included dispel type.
Use `exclude_dispel_types` to reject named types. Both lists accept Magic,
Curse, Disease, Poison, Bleed and Enrage. An untyped aura is distinct
from Enrage. `DISPELLABLE` checks whether an effect can be removed.

Each flag accepts `true` to require it or `false` to exclude it. Omit it
to accept either value. On edits, supplying `aura_filters` replaces the
whole property filter. Omit the object to preserve the current settings
or use `"aura_filters": "clear"` to remove them. The separate `caster`
setting controls matching your own casts.

| Applies to | Flags |
| --- | --- |
| Buffs and debuffs | `isFromPlayerOrPlayerPet`, `canApplyAura`, `RAID`, `RAID_IN_COMBAT`, `RAID_PLAYER_DISPELLABLE`, `DISPELLABLE` |
| Debuffs | `CROWD_CONTROL`, `isBossAura`, `isRoleAura`, `isBossOrRoleAura`, `isPriorityAura` |
| Buffs | `CANCELABLE`, `EXTERNAL_DEFENSIVE`, `BIG_DEFENSIVE`, `IMPORTANT`, `isStealable` |

[Game data](docs/items.md#dispel-types-and-aura-flags) can suggest
some properties. In-game observations take precedence. A duration and
matching properties still allow unrelated effects to appear. Adding
properties to a blocked spell ID filter leaves that restriction in place.

### Checking for competing auras

Select an aura and ask “What else could match this duration? Check the
game data and suggest ways to narrow it down.” You can also give the
exact name or ID and an observed duration. The assistant can compare
[other indexed spells](docs/items.md#competing-auras) by dispel type
and aura flags before suggesting a filter.

These are potential matches. An unknown property stays in the pool.
Confirm the intended aura's properties in game before excluding other
effects. The comparison itself leaves the draft unchanged.

### Spell cooldowns

Choose **Its cooldown** under Track for a cooldown icon. It uses the
game's cooldown swipe and numbers and shows while on cooldown, when ready, or
always. **Always** keeps the icon in colour. Choose **Customize → Shows →
Always · grey on cooldown** for full colour when ready and grey while the
timer runs. **Always · grey when ready** reverses those colours.
This also works on item and equipment-slot
icons. A ready timer alone cannot confirm stock or usability.

In a cooldown design, use `"show": "always", "grey_when": "on_cooldown"`.
Use `"grey_when": "ready"` for the reverse.
On an existing icon, enabling greying selects always-visible mode.
Set `grey_when` to `"never"` to remove the effect. Choosing a single
state such as **While on cooldown** also clears the effect.
Item requirements and load filters still control when the icon appears.

Customize can change the swipe, edge and zoom. The spell is stored by
one ID without exact matching, so ForeverAuras follows the rank you know.
The rank list holds aura IDs: a cooldown icon only works when the aura shares
its name with a spell you cast. A proc or debuff with a name of its own gives an
icon that never changes, so check cooldown icons in game.

In a new draft you can also describe the aura in chat, for example "show my
Judgement cooldown when it is ready" or "show Blessing of Might on me from any
Paladin". The model can use FA rank families, exact spell IDs you typed and
individual spell IDs returned by a local game search.
It can suggest reasonable defaults or ask for details when it needs them.
Check the spell, tracking mode, caster and visibility in the review. You can
discard a proposal and clarify your request, or edit it after acceptance.

### Track all ranks of a buff

Choose the named spell to track its verified spellbook ranks. For example,
**Power Word: Fortitude** covers six ranks. Select **Any caster** to include
buffs from other players. Use **Mine only** to restrict it to your own casts.
Chat defaults new buffs to **Any caster**. A spell ID by itself selects
one rank.

To fix an existing icon, select it and open **Customize → Track aura**.
When a single ID belongs to a known family, its all-ranks option appears
near the top. Choose it, check the caster and review the change. The
display keeps its position, appearance, name, unit, aura type and load
conditions. A class restriction controls who can see the display, independently
of who cast the buff. Check the class setting when tracking another class's spell.

### Match several auras on one display

Under **Choose a spell**, select a class and the first spell. Open **Also
match other spells** and tick the others. For example, one icon can match
either Rejuvenation or Regrowth. The same unit, caster and buff or debuff
filter apply to every choice. Use separate displays for independent timers.

Combined families use ForeverAuras' **Name(s)** filter. It can include
same-name variants outside the spellbook ranks. Choose **Exact spell ID
instead** to track one specific ID.

In chat, the model can search the pinned rank catalogue for a group such
as “Seals”. Item search also handles simple wording differences like
“major health potion”. Check the suggested item and ID before applying.

### Choose a Judgement effect

Under **Choose a spell**, select Paladin and Judgement. For a target debuff,
**Aura effect** defaults to any listed Judgement. Choose one, such as
[Judgement of Wisdom](examples/m2-judgement-wisdom.txt), then use **Also
match other effects** to include more. In chat, try
“Show just my Judgement of Wisdom on the target. Beside it show Judgement
when ready.” The first display filters target auras by the name that
ForeverAuras resolves. The second follows the spell you cast, ID 20271.

In game, apply Wisdom and then a different Judgement. Confirm the filtered
icon appears only for the chosen lasting debuff and follows target changes.
Check your own casts and another Paladin's casts separately. A listed name
can also identify a spell that leaves no lasting effect on your client.

## Items and load conditions

Choose **Item or equipment slot** and search by name or ID. Select the
matching result to track a [client item](docs/items.md),
an exact item ID, or whatever is equipped in a slot. For example, try
“Show Diamond Flask beside my upper trinket slot. Keep both visible.”
The first timer follows item 20130 and the second follows slot 13 after a
gear swap. Chat offers up to three typed IDs of 4–10 digits per message.
Use the manual picker for shorter IDs. Both sources support always-visible
and on-cooldown displays. A finished timer cannot establish stock, equipment
eligibility or a bandage recipient's lockout. Ready alerts are unavailable.
Verify the native timers and swap behaviour in game before relying on them.
The [five-icon example](examples/m2-items.txt) combines those two timers
with Major Healing Potion, Major Mana Potion and Heavy Runecloth Bandage.
Paste the whole line into AuraGoblin or ForeverAuras to try it.

Change an existing item or slot timer in **Customize** or chat. When you
switch items, a bag count for the old item follows the new one. Separate
counts and visibility requirements keep their own IDs unless you edit them.
The [consumable row](examples/m2-consumables.txt) tracks Superior Healing
Potion, Greater Mana Potion, Heavy Mageweave Bandage and Healthstone.
The [alternate row](examples/m2-major-consumables.txt) keeps the two Major
potions and Heavy Runecloth Bandage. Both track four exact IDs with counts
and cooldowns. Healthstone uses item 5509. For other ranks and improved
versions, choose the [matching item ID](docs/items.md).

Under **Customize → Item requirements**, add up to two checks to any
cooldown icon. A count checks an exact item ID and excludes bank stock
and charges. An equipment check can target any slot or a particular slot.
The timer and every requirement must match. For example, track the upper
trinket slot on cooldown only while Diamond Flask is equipped there and
you have at least two Major Healing Potions. These checks control visibility.
They can be used independently of the visible count.

Select **Show quantity in bags** when adding a fixed item or use
**Customize → Show bag count** on any cooldown. Choose the item to count.
The number appears at the bottom right and includes zero unless another
rule hides the icon. A matching minimum and count share one FA trigger.
The timer keeps its original source. Bank stock and charges are excluded.

Under **Customize → Load conditions**, choose **Player Class** or **Any class**.
Set **In combat**, **Alive** and **Mounted** to Yes, No or Either. Each display
loads when all specified conditions match. Never load overrides these settings.
For a whole HUD, ask AuraGoblin to apply the class to every member. Close FA's
options before checking these filters in game.

Older AuraGoblin exports may contain an inactive class field. If a display
reports that warning, choose its intended Player Class, approve the edit and
import the updated string. Unrelated edits preserve the original field.

The [stock and load example](examples/m2-stock.txt) combines two
[reviewed](tests/reviewed/potion-stock.json) potion timers with a
[trinket timer](tests/reviewed/trinket-load.json). Check the following
on a Paladin or Druid with the options closed.

| Position | Expected behaviour |
|---|---|
| Left | Major Healing Potion timer with its bag count, including zero |
| Middle | Major Mana Potion timer with its bag count, hidden below two |
| Right | Upper trinket slot timer with the healing potion count, visible only in combat while alive and unmounted |

The stock and load example passed offline and pinned Lua checks. Verify
updates after bag changes, equipment swaps and combat transitions in the
game client. A visible count and an expired timer cannot prove usability.

## Icon text

In chat, try “Set both the countdown and bag count to 10 px on each icon.
Make the counts gold and leave the timers white.” Review the changes for
each member, then apply or undo the group edit in one step.

Use `countdown` for remaining time and `count_text` for the digits of an
existing or newly added `inventory_count`. Both take partial settings.
Omitted fields keep their current values. For example, on a cooldown icon
that already shows a bag count, use

```json
{
  "type": "edit",
  "target": "root",
  "countdown": {"size": 10, "font": "Friz Quadrata TT", "color": "#FFFFFF"},
  "count_text": {"size": 10, "color": "#FFD700", "anchor": "BOTTOMRIGHT"}
}
```

Sizes range from 6 to 80 px. Both layers support visibility, opacity,
outline, shadow colour and offsets, positioning, alignment and rotation.
Use a SharedMedia font name installed in your game. A custom countdown
replaces the client digits. Only aura timers support the red expiry warning.
New aura countdowns use compact units such as 38m and 10s. Font edits
preserve the format of an existing countdown. To repair an older aura that
shows total seconds, choose **Customize → Time format → Compact** or ask
for compact aura timers. The aura field `countdown.time_format` accepts
`compact` and `seconds`.

To crop the artwork on every icon in a flat icon group, ask for 20% zoom.
The corresponding design is `{"type":"style_all","native":{"zoom":0.2}}`.
On square icons this crops 5% from each edge. Skins can draw their own borders.
Verify rendering in game, especially in combat.

### Switching between aura timers

A Modern aura bar can count down a buff or debuff. It cannot switch to
a second Modern aura when the first disappears. A duration filter matches
an aura already on the unit. It does not start a new timer.

The [Shield and 15-second debuff example](examples/shield-and-15s-debuff-bars.txt)
uses two independent bars that can be visible together. The gold bar
tracks Power Word: Shield from any caster on the player. The violet bar
matches **any** 15-second player debuff, so other effects can appear.
If the shield ends early, only the actual time left on a matching debuff
remains. If the debuff has already ended, the second bar stays hidden.

The [layered example](examples/shield-over-15s-debuff.txt) puts both
bars in the same position. Shield comes last in the group, with an
opaque background to cover the lower bar while Shield is present.
Both timers still run independently. Check the stacking and text
in game, especially when the shield breaks early.

### Health and power

Choose **Health or power** in the workshop, or ask “Make a blue mana bar
with my current mana centred on it.” Try the [sample FA import](examples/blue-mana-bar.txt)
or use the equivalent design in JSON.

```json
{
  "type": "create",
  "icons": [{
    "type": "resource",
    "resource": {"kind": "mana", "unit": "player", "value": "current"},
    "display": {"type": "bar", "color": "#0000FF"}
  }]
}
```

Choose `primary` to follow the active power type when changing forms.
Choose `mana`, `rage`, `focus` or `energy` to keep a fixed resource.
Both `player` and `target` support these choices and `health`.
Use `combo_points` with `player` for points on the current target.

The fill tracks the current value against its maximum. Choose `current`,
`maximum`, `current_max` or `percent` for the number. A bar centres the
number by default. Set `resource.value_text` to style, move or hide it.
For a number alone choose `"display": {"type": "text"}` and style that text
directly. Change the source or readout later in **Customize**.

Ask for “Turn the mana bar yellow below 50% and red below 20%.”
The corresponding edit leaves the number and base colour alone.

```json
{
  "type": "edit", "target": "root",
  "conditions": [
    {"when": "resource_percent", "op": "<", "value": 50,
     "effects": [{"property": "bar_color", "value": "#FFFF00"}]},
    {"when": "resource_percent", "op": "<", "value": 20,
     "effects": [{"property": "bar_color", "value": "#FF0000"}]}
  ]
}
```

Use up to eight ordered rules. The last match for each property wins.
Use `text_color` for standalone text. A bar's number has its own static
style. Use `alpha` between 0 and 1 for the whole display. **At zero the
display is invisible and tracking continues.**

Compare `resource_percent` (0–100), `resource_current` or
`resource_deficit` (maximum minus current) using `<`, `<=`, `>`, `>=`,
`==` or `~=`. Absolute amounts use whole units. Targets need a readable
maximum for absolute checks, so choose a percentage or explicitly set
`load.combat` to false. Check combat transitions in game.

For actual trigger activation, `resource.filters` supports `maximum` on
the player and also `current`, `percent` and `deficit` for combo points.
For example, set `"filters": [{"metric":"current","op":">=","value":3}]`
on a player combo point resource. All comparisons must pass, with at most
two per metric. Omit filters or conditions to keep them, or use `[]`
to clear either list.

### Conditions and effects

Try “Make the countdown yellow below 50% remaining and red below 20%.”
On an aura icon, the equivalent edit is

```json
{
  "type": "edit",
  "target": "root",
  "countdown": {"visible": true},
  "conditions": [
    {"when": "remaining_percent", "op": "<", "value": 50,
     "effects": [{"property": "timer_color", "value": "#FFFF00"}]},
    {"when": "remaining_percent", "op": "<", "value": 20,
     "effects": [{"property": "timer_color", "value": "#FF0000"}]}
  ]
}
```

Rules run in order. The last matching change to each property wins.
At exactly 20% the digits are yellow. At 50% they return to the base colour.
Omit `conditions` to preserve the list or send `[]` to clear it.
Existing glow, greying and red countdown shortcuts stay independent.
Clear a conflicting shortcut before assigning its property to a rule.

| Check | Supported effects |
| --- | --- |
| `remaining_seconds`, `remaining_percent`, `elapsed_seconds`, `elapsed_percent`, `total_seconds` | Modern aura digits only. Use `timer_color` or `timer_visible` for an icon countdown or bar time label, and `text_color` for standalone remaining time. Use one basis per timer with `<` or `>=`. |
| `present`, `missing` | Style the visible aura state. Missing requires an icon with always or missing visibility. |
| `ready`, `on_cooldown` | Style a spell, item or slot timer with `show` set to `always`. Check in combat, where the game can restrict access to cooldown state. |

State rules omit `op` and `value`. They can set opacity, tint artwork, colour
a bar or change existing layers. For example, use `bar_color` for the fill
and `background_color` for the track. Ask for the supported effects on a
selected display to see which layers apply. Each display accepts eight rules
with up to eight effects each. Colours use opaque `#RRGGBB`. Use
`alpha` from 0 to 1 for whole-display opacity. Timed glow uses `glow_below`.

### Icon appearance and glow

Try “Make the entire icon 60% opaque and turn its existing glow red.”
In **Customize → Icon appearance**, set the tint, opacity, aspect ratio
or swipe direction. Enter a texture FileDataID to change the picture
while tracking the same spell or item. Clear it to restore automatic
artwork. Verify that the texture is available in game.

`icon_style` accepts `color` (RGB hex, white restores the original colours),
`alpha` (0–1 for the entire display), `keepAspectRatio`, `inverse` and
`displayIcon` (a positive texture FileDataID or `"auto"`). A `style_all`
design applies these values to each icon in a flat group. Inverse changes
the swipe direction. Use `grey_when` to change cooldown greying.

**Customize → Glow appearance** styles enabled aura glows. In chat you
can enable and style one in the same edit. This example creates a red
pixel glow during the last five seconds.

```json
{
  "type": "edit",
  "target": "root",
  "glow_below": 5,
  "glow_style": {
    "target": "expiry",
    "glowType": "Pixel",
    "color": "#FF0000",
    "glowThickness": 3
  }
}
```

Choose `expiry`, `missing` or `both` when two glows are active. Each
supports `color` (RGB hex or `"default"`), `glowXOffset` and `glowYOffset`.
Offsets expand or inset the glowing area on each side.

| FA glow type | Additional settings |
|---|---|
| `buttonOverlay` | `glowFrequency` |
| `Pixel` | `glowFrequency`, `glowLines`, `glowThickness`, `glowLength`, `glowBorder` |
| `ACShine` | `glowFrequency`, `glowLines`, `glowScale` |
| `Proc` | `glowDuration` in seconds, `glowScale` |

### Icon borders

Try “Give each icon a thin black outline” or “Hide the second frame and leave
the artwork alone.” **Customize → Icon borders** lets you select an existing
border or add another. A hidden frame keeps its settings. Zoom crops the icon
texture. Masque manages its own skin, and the cooldown edge follows the swipe.

For precise edits use the native field names in chat or the typed `border`
object on an icon, an edit or a `style_all` design. For example, this adds or
updates a single frame on each icon in a flat group.

```json
{
  "type": "style_all",
  "border": {"visible": true, "color": "#101010", "size": 1, "offset": 1, "pixel_perfect": true}
}
```

| Design field | ForeverAuras setting |
|---|---|
| `visible` | `border_visible` |
| `size`, `offset` | `border_size`, `border_offset` in pixels. Positive offsets expand the frame. |
| `color`, `opacity` | `border_color` as RGB hex and opacity from 0 to 1 |
| `texture` | `border_edge`, an installed SharedMedia border name |
| `pixel_perfect` | `border_ppscale`, physical pixel scaling |
| `layer_alpha` | `border_alpha`, a separate opacity multiplier |

The optional `layer` selects a border by number starting at 1, `"new"` adds
another frame, and `"all"` updates existing frames together. If several
borders exist, specify which to change. Omitted fields retain their values.

## Progress bars and standalone text

Choose a display in the spell or item picker, or describe it in chat.
Bars show remaining or elapsed time and can run either way along each axis.
Text shows a name or remaining time at 6–80 px. Select an existing display
to edit its colour, size and other settings. Text height reserves layout
space. ForeverAuras measures the rendered text in game.

Use an active player buff, target debuff, spell cooldown, item or equipment
slot. Ready-only spells support name text. Glow, countdown warnings and
bag-count overlays stay on icons. No custom Lua or free-form text tokens.

### Styling a bar

Try “Put the spell name on the left and the remaining time on the right.
Give the bar a black background at 30% opacity and show its icon on the left.”
Use **Customize** to adjust the fill, background, texture and attached icon.
The two labels have separate visibility, anchors, offsets and type settings.
Hiding a label keeps its style.

An edit to an existing bar can use the same fields as creation.

```json
{
  "type": "edit",
  "target": "root",
  "display": {
    "type": "bar",
    "texture": "Blizzard",
    "background_color": "#000000",
    "background_opacity": 0.3,
    "icon": true,
    "icon_side": "left",
    "name_text": {"visible": true, "anchor": "LEFT"},
    "time_text": {"visible": true, "anchor": "RIGHT", "size": 13}
  }
}
```

Use left or right on horizontal bars and top or bottom on vertical ones.
`opacity` controls the fill, while `alpha` affects the whole display.
Cooldown and resource bars also support a gradient and moving spark. FA's Modern buff
and debuff renderer ignores those effects, so the editor leaves them
unavailable on aura bars.

### Styling standalone text

Try “Right-align the timer in Arial Narrow with a thick outline. Keep
the time units.” Use the exact installed SharedMedia font or bar texture
name. Availability depends on the player's client. You can change the
font, colour, opacity, shadow, alignment and wrapping independently of
the source name or remaining-time binding. For standalone aura timers,
`time_format` accepts `compact`, `seconds` or `client`. Omit it to preserve
the existing formatter.

Try the [mixed Druid HUD](examples/m2-mixed.txt) out of combat in `/fa`.
Cast Rejuvenation on yourself. Check that the icon, green bar and white
timer appear together, refresh together and disappear on expiry. Compare
the time while in combat and check another druid's cast does not trigger
the displays. Rendering and combat behaviour still need in-game checks.

## Build a HUD

In a new draft, describe several displays together. For example, try
“Make a row with my 64 px Corruption debuff on my target, glowing below
seven seconds, and a 40 px Judgement cooldown shown only when ready.”
A group can mix sizes, countdowns, warnings and visibility settings. The
whole design has one review and one undo step. The group can hold up to 23
displays. Detailed designs may need several turns to fit the model's response
budget. You can append up to five displays per assisted turn. Rows, columns
and grids use edge-to-edge gaps. Grid rows align left by default. Ask for
centred rows to keep a shorter row under the middle of the first one.
For example, three 48 px icons above two 36 px icons with zero spacing
leave 36 px of margin at each end of the second row. The icons touch.
For a layout change, ask to centre the grid rows. In chat, changes to
multiple members of a flat fixed group use the layout for positioning.
You can still move a single member manually, which clears the saved layout.
AuraGoblin stores the grid with the draft and exports fixed positions
relative to the group. A hidden buff leaves its slot empty in game.
The [Priest tracker](examples/priest-tracker.txt) uses this arrangement
with three cooldowns that grey when ready and two active buffs from any caster.
Existing positions change only when you edit or rearrange the layout,
including adding a display to a saved grid.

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
glow below 5 seconds. Displays with active custom Lua must be omitted. The
code stays local and is never executed. Dynamic WeakAuras groups remain
unsupported. In a ForeverAuras group, an icon on the older Aura trigger, which
cannot read auras in combat, can be rebuilt as a Modern icon in place or kept
as is.

### Convert a Classic spell cooldown

Paste the [synthetic WeakAuras 5.22.1 timers](examples/wa-classic-spell-timers.txt)
into **Import → Inspect only**. Review each display, then select
**Create converted copy**. Compare with the [ForeverAuras example](examples/m2-spell-timers.txt).
The group has a Judgement timer while on cooldown, a Holy Shock icon when
ready and a Hammer of Justice icon that stays visible. Each conversion gets
fresh names and UIDs. You can also convert one standalone spell cooldown.

The supported WeakAuras 5.x shape uses one player spell ID, automatic
tracking and one of the three visibility modes. The new icon follows
the learned rank and spell overrides. Size, offsets, a single class,
combat, alive, mounted and Never load settings carry over. Review any
loss of styling, anchors, actions or conditions before creating the copy.
Exact-rank tracking, charge filters, global cooldown options, additional
triggers and unknown trigger fields block that timer's rebuild.

Check the learned rank and visibility in combat. A restricted timer may
still show its icon without a swipe. For imported Cooldown Manager entries,
check the current spec and the displayed entry in game. The client supplies
linked spells and overrides at runtime.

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
uv run python tools/build_catalogue.py --fetch --check
```

The last three commands download pinned, digest-checked files to the ignored
`.reference/` directory. Omit `--fetch` for offline checks. The ordinary
pytest suite uses checked-in fixtures without fetching anything.

To update the pack, review [source pins](tools/pins.py), rule guidance and
the affected Lua changes. Run `uv run python tools/build_pack.py --fetch`
to regenerate, then inspect the JSON diff and rerun all checks above. Keep
the previous release available for existing sessions. Repeat the affected
in-game tests before publishing. The native catalogue generator uses a Lua
syntax tree and isolated Lua 5.1 helpers for inherited properties. It never
executes player imports. Run `uv run python tools/build_catalogue.py` to
regenerate from the verified offline cache.

Run `uv run pytest tests/test_aura_filters.py --m1-live -s` with the
refreshed local database to check live model searches and decoded item
and spell exports, including a mixed HUD. This uses paid model calls.

Run `uv run pytest tests/test_discovery.py --m1-live -s` for four
synthetic item conversations, each limited to two provider calls.
Run `uv run pytest tests/test_followup_live.py --m1-live -s` to exercise
DeepSeek on two full conversations and the final step of three scripted
scenarios. The six-turn conversation checks a size preference. The three-turn
one separates a consumable from its related debuff, selects a duration
filter and edits countdown fonts across five icons. The scripted cases cover an
answer after intervening questions, a rejected design that can be fixed
and a conflicting request that needs clarification. Each case has its
own temporary database. Each full conversation uses the evaluation
ceiling of USD 0.06. The scripted cases each have a USD 0.025 ceiling.
[LangSmith owns the reviewed regressions](docs/langsmith.md#turn-a-flag-into-a-draft).
Run `uv run python tools/langsmith_cases.py draft --live --watch --limit 5`
to turn flagged traces into examples in the LangSmith `draft` split. This
uses paid calls outside the editor budget. [Review and edit in LangSmith](docs/langsmith.md#review-and-approve-in-langsmith),
then approve by changing the split from `draft` to `capability`. The
[promotion worker](docs/langsmith.md#promote-and-refresh-ci) checks every
minute when enabled. It runs ten paid evaluations, moves the same example
to `regression` on 10/10 and refreshes the generated CI files for review.
Ordinary pytest and CI verify the snapshot and use deterministic replies.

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
