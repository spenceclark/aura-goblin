# AuraGoblin implementation plan

The [product spec](auragoblin-spec.md) defines acceptance. Keep the engine usable without
a web server, a model account or a game installation.

**In-game testing uses Paladin and Druid only.** Use Paladin for seals, target
Judgements and groups. Use Druid for self-cast Rejuvenation and target Moonfire.
Use each class to check that the other class's auras stay unloaded.

## Current position

The 20 December 2026 review estimated **80–85% of the core product** and
**65–70% of the public release** complete. These are engineering estimates.
These estimates predate the builder and item work. The [remaining work](#remaining-work)
lists seven priorities in delivery order. **Build the schema-driven
ForeverAuras builder next.** Item, consumable and equipment-slot cooldowns
are its first major feature, followed by bars and standalone text.

| Area | Estimated completion | Remaining work |
|---|---:|---|
| Import/export codec | 100% | Maintain compatibility as the addon changes |
| Document model, validation and history | 95% | Cover additional edge cases |
| Conversational AI and typed designs | 85% | Improve clarification and recover from invalid proposals |
| Schema-driven FA builder | Planned | Extract a versioned catalogue offline and let the agent discover and combine native capabilities |
| Buff and debuff icons | 95% | Finish in-game verification |
| Spell resolution | 80% | Expand cast-to-effect mappings |
| Spell cooldown icons | 85% | Verify ranks and behaviour in combat |
| Item, consumable and equipment-slot cooldowns | Planned | Build native item and slot trackers and verify combat behaviour |
| Groups and HUD creation | 90% | Check larger HUDs and make group editing more flexible |
| WeakAura conversion | 80% | Support more conversion patterns |
| Bars and standalone text | 10% | Create and edit both display types |
| Browser workspace | 85% | Polish the interface and test usability |
| Budget, privacy and isolation | 85% | Harden the production deployment |
| Deployment and distribution | 25% | Package, document and review licensing |

The milestone notes below preserve earlier test results and design decisions.
The current checklist takes precedence where the implementation has changed.

## M0 • Prove compatibility first

**Complete.** The player confirmed both trackers worked in game. All three real
exports passed the Python round trip and the pinned Lua decoder independently
confirmed the original and regenerated tables contained the same values.

### Evidence so far

| Check | Result |
|---|---|
| Python 3.14 on Windows and Linux | Locked install, Ruff, strict Pyright, pytest and the Lua 5.1 harness pass. |
| Printable v2 codec | Reads both prefixes, bounds the input and decoded tables, freezes the original and checks generated strings by decoding them again. |
| Synthetic displays | The pinned exporter and Python codec agree on an icon, flat group and nested group, including order, identity, mixed keys and unknown fields. Import preparation, matching and mismatched UID targets, Modern migration and a second export pass with partial WoW stubs. |
| [Paladin group](examples/paladin-seals.txt) in game | Player screenshot shows **YOU** with Seal of Fury at 12 seconds and **TARGET** with Judgement of Wisdom at 40 seconds on a Blazing Elemental. Both rows have distinct icons, names and timer values. |
| Paladin re-export | The game export reports **1.4.74**, interface 16001, schema 94 and transmission 1421. Python re-encoded the group and two ordered icons. Python and the pinned Lua decoder both found identical typed contents, including all UIDs and the moved group position. |
| [Druid Rejuvenation](examples/rejuvenation.txt) re-export | The single icon uses transmission 1421. The UID, Druid load rule, 11 exact ranks, player unit, own-cast filter and five-second glow condition matched the example. The actions stayed empty. |
| [Nested Paladin group](examples/m0-nested.txt) re-export | Transmission 2000 preserved all four UIDs, names, parent links and display order. The root contains the Seal icon followed by the Debuffs subgroup, which contains the Judgements icon. |

The flat Paladin re-export retained the recipe's two trigger selections, countdowns,
labels, load rules and child offsets. The game added fields including text
defaults and moved the group relative to the example. The regenerated public
example has fresh UIDs, so the original import-to-game UID match is unconfirmed.
For the Druid icon and nested Paladin group, every field supplied by the examples
matched the game exports except the exporting addon version and root X/Y offsets.
The round trips preserved those offsets and the additional fields supplied by the game.
The screenshot and raw exports stay out of Git. The [offline check](README.md#check-in-game-exports)
can be repeated with the local files.

The reference remains **1.4.73**. All three game exports report **1.4.74**,
interface 16001 and schema 94. Compatibility evidence is limited to the tested
recipes. The actual game build and active spell IDs are unknown.
Build 70374 identifies the bundled spell data only.

### M0 checklist

- [x] Player confirmed the Paladin tracker and Druid Rejuvenation worked in game.
- [x] Round-trip a real flat group and review differences against the recipe.
- [x] Round-trip an in-game export of the Rejuvenation icon.
- [x] Round-trip the [nested Paladin group](examples/m0-nested.txt) after
  [exporting it from the game](README.md#check-in-game-exports).

### Release coverage

The player reported an overall pass for both trackers. Individual ranks, casters,
class loading, seal swaps, target changes, simultaneous Judgements, glow timing,
refresh, expiry, combat transitions, reloads, updates and separate copies have
no separate observations recorded yet. Use the [game checklist](README.md#druid-rejuvenation-game-check)
to capture these details during release testing.

## M1 • One playable icon

**Complete.** The exit condition was met on 2026-12-19. The player ran the
spec's example conversation in the browser with DeepSeek, made a single-icon
browser edit, then imported, tested and re-exported both in game.
 The [offline editor](README.md#edit-a-standalone-icon) supports
Rejuvenation, Seal, Moonfire and Judgement. Changes to visibility, caster,
countdown, size, position and glow share a revision and preserve the UID.
The pinned Lua harness checks both edited recipes after migration and re-export.

The [local workspace](README.md#run-the-local-workspace) uses FastAPI, SQLite
and TypeScript. Offline commands propose edits for approval. API tests cover
both classes, session ownership, expiry, deletion, restart recovery, concurrent
approval, stale revisions, retry deduplication and undo/redo across edits.
Browser checks verified a Druid resize, pending review across reload, approval,
undo, redo and re-import of the displayed export.

**DeepSeek integration verified locally.** The [OpenRouter configuration](README.md#deepseek-through-openrouter)
pins `deepseek/deepseek-v4.1-flash-1214`. A single Pydantic AI tool result
asks, explains or proposes a validated edit. SQLite reserves visitor tokens
and shared spend before each call. Fake-agent tests cover competing turns,
unknown charges, retries, stale proposals and projection of allowed fields.

Live synthetic checks on 2026-12-19 used the following four successful turns.
The Druid run followed a fix to serializing prior messages. An earlier resize
also cost $0.00004038. No private game exports were sent.

| Check | Outcome | Tokens | USD | Seconds |
| --- | --- | ---: | ---: | ---: |
| Druid combined edit | Proposed 62 × 62 at (0, -95), approved | 1,399 | 0.000040380 | 1.48 |
| Druid explanation | Correct active state, mentioned the unrelated seal | 1,420 | 0.000032432 | 1.00 |
| Druid glow and sound | Asked before omitting unsupported sound | 1,473 | 0.000035060 | 0.91 |
| Paladin browser edit | Applied 58 × 58 and glow below 6 seconds in revision 1 | 1,386 | 0.000034552 | 1.16 |

**Target debuffs, reminders and countdowns verified offline.** The pinned Lua
harness imports, migrates, re-exports and validates 18 combinations across
four recipes, three visibility modes and both target caster filters. The
browser applied any caster, grey when missing, 22 px text and a two-second
red warning to a Judgement in one revision without spending tokens.
Three live DeepSeek checks proposed the requested Rejuvenation reminder,
any-caster Judgement timer and missing-only Moonfire. Together they used
5,861 tokens and cost $0.00014338. Each took under 1.2 seconds.

- [x] The player confirmed all [three M1 examples](README.md#m1-game-checks)
  work in game. These cover Druid Rejuvenation, Druid Moonfire and Paladin
  Judgement. Individual test steps were not reported separately.
- [x] Generate and bundle [the first compatibility pack](src/aura_goblin/packs/fa-1.4.73-m1.json).
  The runtime uses pinned ranks, seal families, icon defaults, schemas and
  release metadata. The build checks source hashes and regenerated output.
- [x] Add [local inspection and custom-code diagnostics](README.md#compatibility-and-import-checks).
  The browser showed a disabled action at `d.actions.start.custom` without
  changing the current revision or token balance. The prior Druid icon passed
  editing checks and the flat and nested groups stayed inspection-only.
  Separate copies require an exact factory match outside identity, custom text
  and supported action fields, with explicit approval for each omission.
- [x] Isolate web and CLI imports in single-use workers with CPU, memory,
  elapsed time and concurrency bounds. Preserve the original input separately
  from the validated working copy. Verified unchanged Judgement export and
  unchanged allowance through the running API.
- [x] Apply [request limits](README.md#import-isolation-and-request-limits)
  before body parsing and AI billing. Windows and Linux tests cover native
  limits, timeout recovery, saturated workers, malformed imports, oversized
  streams, IPv4 and IPv6 grouping, refill and zero spend on throttled turns.
- [x] Compare fresh in-game re-exports of the three M1 icons with the
  examples. On 2026-12-19 all three exports reported addon **1.4.74**,
  interface 16001, schema 94 and transmission 1421, and passed the Python and
  pinned Lua round trips. Each kept its name, UID, class load, trigger, rank or
  spell IDs, caster filter, visibility, conditions and text settings. The game
  added only recognized addon defaults and moved every icon on screen.
  Rejuvenation and Moonfire matched apart from the moved X/Y offsets.
  The Judgement export also had **Never load** (`load.use_never`) switched on,
  so the editor rejected it as an unknown setting. The player switched it on
  after testing to disable the icon.
- [x] Record the client build for the M1 re-exports: **1.60.1.71542**.
- [x] Support **Never load** (`load.use_never`). Supported edits keep the
  toggle unchanged. The workspace shows the icon as disabled and the model
  receives `never_load`. Re-export review reports toggling it. The player's
  Judgement re-export now opens, resizes and keeps its UID and Never load.
  The comparison reports only the moved position and Never load. A live
  A01–A03 rerun with the new context passed using 13,056 tokens for
  $0.00094. That is about four times the earlier cost at similar token use.
- [x] Run the budgeted DeepSeek qualification for A01–A03
  (`uv run pytest tests/test_qualification.py --m1-live -s`). On 2026-12-19 the
  pinned `deepseek/deepseek-v4.1-flash-1214` model, pack `fa-1.4.73-m1-cae22b143b80`
  and prompt `93308825dc01` passed three consecutive runs. A01 completed in one draft
  with no question and the explanation did not mutate it. A02 asked mine-or-any
  before choosing a caster. A03 explained the unsupported sound and waited before
  applying the glow. Every decoded result matched the approved changes.
  No unnecessary questions, unsupported promises, silent losses or budget overruns.

  | Run | Tokens | USD | Slowest turn (s) |
  | --- | ---: | ---: | ---: |
  | 1 | 12,985 | 0.000255188 | 1.01 |
  | 2 | 12,999 | 0.000254972 | 0.95 |
  | 3 | 12,979 | 0.000251356 | 1.27 |

- [x] Map A07–A10 to deterministic tests that run in CI with a fake model.

  | ID | Tests |
  | --- | --- |
  | A07 | `test_admission.py::test_bad_imports_leave_the_working_revision_and_meter_untouched` (malformed, oversized, 2 MiB, nesting, newer schema), `test_resource_and_input_limits`, `test_body_limits`, `test_codec.py` limits |
  | A08 | `test_inference.py::test_a08_replay_after_failure` (timeout, invalid tool output, provider failure), `test_api.py` retry, stale revision and concurrent approval tests |
  | A09 | `test_inference.py::test_a09_final_global_reservation`, `test_last_reservation_and_inflight` |
  | A10 | `test_inference.py::test_a10_import_instructions_and_session_isolation`, `test_api.py::test_ownership_delete_and_expiry` |

- [x] Verify browser creation and editing with in-game re-exports. On
  2026-12-19 the player edited a Paladin seal tracker in the browser. The edit
  added red countdown text below two seconds with a 16 px countdown. The player
  imported it, tested it in game and re-exported it from client 1.60.1.71542 with
  addon 1.4.74. The re-export passed the Python and Lua round trips. It matched
  the browser's exported revision, including the UID and red-countdown condition.
  The only difference was the X/Y position moved in game.
- [x] Run the spec's [example session](auragoblin-spec.md#example-session) in the
  browser with DeepSeek. The approved Rejuvenation icon disappears on expiry,
  glows below five seconds, has no sound or actions and sits at (0, -80). The
  in-game re-export passed both round trips and matched the browser revision
  exactly. The only change was the name, which the game made unique on import.
  Two replies differed from the spec. The recipe defaults already matched, so
  the first reply skipped the disappear-or-grey question. The sound reply also
  offered no alternative. The model now receives `new_icon` and asks about
  expiry for fresh creations, and it offers red countdown text in place of
  timed sounds. The qualification test adds this conversation as EX.1–EX.3.
  It passed three live runs with about 20,400 tokens and $0.00043 each.
  A sound on expiry, listed in the spec, is not offered because the editor
  does not support it.

### Reference pins

The harness and pack remain pinned to ForeverAuras **1.4.73**
(`226154c38d9f`), the newest upstream tag and `main` on 2026-12-19. Game exports
report 1.4.74, but 1.4.74 is not yet published upstream. Move the pins when its
source appears. Then rebuild the pack, review the Lua diff and repeat the
affected game checks.

## M2 • Groups and conversion

Implement scoped group edits, reference-safe copies, tested schema migrations and
per-child conversion findings. Require approval for each omission. Run A04–A06
and verify the surviving children of a mixed group in game.

Bars, text and cooldown recipes from the spec's M2 row are deferred. Custom
spells, in-combat load and flash when missing remain candidates only.

- [x] **A04 scoped group edits.** The [group editor](README.md#edit-a-group)
  opens flat and nested FA groups in the browser, API and CLI. One display
  changes per revision. `test_groups.py` resizes one child carrying an unknown
  data-only table and checks that only its width and height change, with UIDs,
  sibling order, load rules and the unknown value preserved. Undo returns the
  exact imported string. Recipe members accept the M1 settings and other sized
  displays accept size and position. The Lua harness re-imports a resized
  Judgement row and a glowing Seal row in the flat and nested Paladin groups.
  Browser check on 2026-12-19: selected the Judgement row of the seal tracker,
  resized it to 52 × 40, applied it and saw the Seal row keep its recipe summary.
  The model prompt and tool schema gained group targets, so the A01–A03
  qualification ran again (see below).
- [x] **A05 safe copies.** A [separate copy](README.md#make-a-separate-copy) is
  an undoable revision with fresh UIDs and names. It rewrites `parent`,
  `controlledChildren`, `sortHybridTable` keys and every in-export frame target
  that the pinned addon resolves with `AuraFrameTarget`: SELECTFRAME anchors, and
  FRAMESELECTOR glows in start and finish actions and in external glow condition
  changes. A search of the whole pinned tree for `AuraFrameTarget` callers found
  no other name references in saved data; targets outside the export are left
  alone and reported. Custom code blocks it. `test_copies.py` imports the `!WA:2!` nested FA
  example, sees it reported as a ForeverAuras export needing no conversion,
  copies it and checks distinct names and UIDs, matching parent links, undo,
  copies of copies and anchor and glow rewriting. The Lua harness installs each
  original and imports its copy, which matches no installed UID or name, resolves
  every parent inside itself and anchors or glows no original display.
  `tools/reference.py --verify` now also resizes a display and copies each
  code-free private game export, then imports both in Lua; the M0 flat and
  nested 1.4.74 groups and the M1 icons all pass. Browser check on 2026-12-19: copied the edited seal
  tracker and saw **Separate copy** and three renamed displays.
- [x] **Schema migrations 78 to 94.** [`migrations.py`](src/aura_goblin/migrations.py)
  ports the pinned `Modernize.lua` steps 79 to 90 and the Cooldown Manager alias
  migration. It works on a copy and never changes names or UIDs. The Lua harness
  now pins `Modernize.lua` and `CooldownViewerTrigger.lua` by digest outside the
  runtime pack and runs `Private.Modernize` on synthetic displays for every step,
  each feature alone and all together, comparing every field with the Python
  result. Disabling each step or the alias migration in turn makes the Lua check
  fail, except 88, which step 89 repeats. The pinned file has no blocks for 91
  and 92, and its 93 and 94 blocks touch only Modern triggers, which an older
  schema is refused for. Schemas below 78, newer than 94, Modern triggers with
  an older schema and structures that Modernize would fail on are reported as
  unknown. The floor may move once a real WeakAuras sample arrives.
- [x] **A06 conversion findings.** [`conversion.py`](src/aura_goblin/conversion.py)
  gives each display of a group a finding (keep, rebuild, rebuild with losses,
  unsupported or unknown) with plain reasons, the displays it anchors to or
  glows and the members and dependents its omission forces. WeakAuras displays
  are never carried over as is, because their schema numbers overlap the
  ForeverAuras ones: a player buff or target debuff icon with exact spell IDs is
  rebuilt from the tested Modern icon template at the same offset and size.
  Dropped behaviour (player state triggers, conditions, other load options,
  show and hide actions, anchors, non-default anchoring or scale) is listed and
  makes the verdict **Rebuild with losses**; any other aura option, a name match
  or an others-only caster filter makes it unknown. A plain WeakAuras group becomes a plain group. Dynamic
  groups, other displays and older ForeverAuras exports are unknown; displays
  with custom Lua are unsupported. ForeverAuras 1.4.73 displays without code
  are kept and the survivors copied with fresh identities; an icon there on the
  older Aura trigger, which cannot read auras in combat, is offered as a rebuild
  (or keep) by the same rules, keeping its placement. The Lua harness converts a
  synthetic 1.4.73 group that keeps, rebuilds and omits a display in one copy. Conversion runs in
  the isolated import worker, needs the review id of the exact paste and a choice
  for every display, refuses survivors that depend on an omitted display or sit
  in an omitted group, and opens a **Converted copy** session that lists what was
  rebuilt and omitted. `test_conversion.py` covers a synthetic Classic-shaped
  group (custom text, buff active, buff missing, an icon anchored to the text);
  the Lua harness imports the converted group and runs the pinned
  `BlizzardAuraDisplay.Validate` and `Eligible` on each rebuilt icon. Private
  check on 2026-12-19: the WeakAuras 5.22.1 Classic Paladin group converted with
  its custom-code text omitted and both Righteous Fury icons rebuilt and passing
  the pinned validation; the 98-display ForeverAuras group kept 32 displays after
  the code displays and everything anchored to them were omitted; two Classic
  dynamic groups and a 93-display WeakAuras 5.21 group were refused with reasons.
  Browser check on 2026-12-19: reviewed the synthetic group, saw the anchored
  icon forced to omit with its text, and created the converted copy. Game check
  on 2026-12-19: Spencer converted the Classic Righteous Fury group, imported it
  beside the original and saw the active icon with its timer, the missing icon
  shown plainly (its colour and sound conditions are reported as dropped) and the
  same position. Private check on 2026-12-19: Spencer's ForeverAuras 1.4.74
  group (a spell cooldown icon, an older Aura trigger icon and a custom text)
  converted with the cooldown icon kept, the Aura icon rebuilt and passing the
  pinned validation, and the text omitted. Game check on 2026-12-19: Spencer
  reported that the converted copy imported fine, with the second display
  converted to a Modern aura and the third excluded. Rebuilt members still edit
  as size and position only.

- [x] **Model qualification for M2.** The prompt now says that group member
  offsets are relative to their group and when to use `make_copy`. The budgeted
  run (`uv run pytest tests/test_qualification.py --m1-live -s`) adds A04.1
  (resize only the selected Judgement row of the seal tracker) and A05.1 (copy
  the whole group). On 2026-12-19 all 11 turns passed first time with
  DeepSeek V4.1 Flash, prompt 2f231448493d, 29,474 tokens and USD 0.00058.

M2 complete on 2026-12-19. Upgrading Modern triggers in older ForeverAuras
groups (Modernize steps 93 and 94) is left as a candidate.

## M2b • Your own auras

M2b extended creation beyond the original four templates. The player picks
the spell and the engine resolves its IDs. The [model-driven design](#m2b--model-driven-designs)
supersedes the earlier assisted command and prompt behaviour recorded here.

- [x] **Buff and debuff icons for any spell.** Pick a class and spell from the
  pinned `SecretAuraRanks.lua` rank families (or type an exact spell ID), for
  yourself or your target. The icon tracks every listed rank by exact ID, with
  the tested Modern layout and settings. The same check makes rebuilt and
  converted icons fully editable. Verify one ranked and one unranked spell in game.
  Built on 2026-12-19: [`spells.py`](src/aura_goblin/spells.py) loads 522
  families generated by `tools/build_spells.py` from the pinned file (two
  unlabelled families are left out); **New aura → Choose a spell…** creates the
  icon, and `check_icon` now derives the spell layout from the icon's own IDs,
  unit, caster and class after the four recipes, so rebuilt and converted icons
  edit like recipes. Spell names in summaries come from the catalog, never the
  imported name. The Lua harness validates ranked, single-rank and exact-ID icons
  on both units, before and after import. The prompt names spell icons and lets
  them set the caster on either unit; the 2026-12-20 qualification covers it,
  and the chat-built icons below were checked in game.
- [x] **Describe a new aura in chat.** In a new draft the model sees catalog
  spells whose names (or a distinctive word of them) appear in the player's
  words, as key, class and rank count, and proposes `track_spell` with one of
  those keys, the unit and the caster; the server builds the icon from the
  pinned IDs and keeps the other settings. It asks when no spell or several
  match. Edit mode refuses `track_spell`. Qualification adds C01.1 (Blessing of
  Might from any Paladin, from a plain description). Live run on 2026-12-20:
  all 12 turns passed first time with prompt 3537129fa172, 36,833 tokens and
  USD 0.00069. Game check on 2026-12-20: asked to build Blessing of Might and
  Righteous Fury icons in chat, import them and check they show while the buff
  is up, Spencer reported "works".
- [x] **Chat creation and spell selection.** Any new draft (seal and Judgement included) can
  switch to a spell layout, keeping its size and position. Spell IDs of 4 to 10
  digits the player types are offered as `id/<number>` keys for items and
  racials outside the catalog. The model treats word-only matches that are not
  the named spell as no match. A Rejuvenation draft set to any caster becomes a
  spell icon and keeps its caster control. Qualification adds C02 (several
  Fortitude spells, ask then build), C03 (seal draft to own Corruption on the
  target), C04 (typed ID) and C05 (no match, ask). Live qualification remains in priority 6.
- [x] **Build cooldown icons** for your own spells. Built on 2026-12-20:
  [`cooldowns.py`](src/aura_goblin/cooldowns.py) builds a Cooldown Progress
  (Spell) icon whose trigger fields match a cooldown icon Spencer exported from
  the game with ForeverAuras 1.4.74 (it tracks 20421, Seal of Fury, so it shows
  the shape only, not that the cooldown display works); the spell is the lowest ID of its rank
  family without exact matching, so the addon resolves the player's rank by
  name. Show modes: while on cooldown, when ready, always. Only size, position
  and the show mode are editable; timed glow and red text are left out because
  ForeverAuras warns that cooldown time checks can be restricted in combat.
  Created by **Its cooldown** in the spell picker or `track_cooldown` in chat
  (new drafts only); the Lua harness checks import, re-export and the reference
  trigger fields. Qualification adds C06 (Judgement cooldown when ready) and C07
  (a bare spell name gets a question). Live run on 2026-12-20, after four
  failed attempts that led to prompt fixes (re-asking visibility after
  "disappear", and the draft-already-tracks wording): all 19 turns gave the
  expected reply kind and checked results with prompt 3a34dab033b0, about
  70,000 tokens and USD 0.0012 for the final run. In C07 the model read Power Word:
  Shield as a buff and asked about expiry rather than buff or cooldown, so C07
  now accepts either question. Class-less icons accept the empty class choice the
  game adds on export. The chat context marks word-only spell matches as
  partial. Priority 6 covers the remaining live and in-game checks.
- [x] **Build a HUD.** Requested by Spencer on 2026-12-20: describe more than one
  aura and build a HUD up over several sessions. The export is the save file:
  paste the HUD group back in next time. Built on 2026-12-20 in
  [`hud.py`](src/aura_goblin/hud.py): `add_aura` builds a buff, debuff or
  cooldown icon inside a group, right of the rightmost member; in a new draft the
  first one turns the icon into a plain group at the same screen position. Flat
  (1421) and nested (2000) imports keep every existing display; nested ones gain
  the parent link and root member entry. `arrange` lines up the group's direct
  icons as a row, column or grid with a spacing, keeping the first in place,
  and changes positions only. One proposal may switch a new draft's spell, add up
  to five auras and end with one arrangement; in imported groups adding and
  arranging stay separate from member edits. Review text lists edits to existing
  members since the start and each added display. Also: **Add to the current
  aura** in the spell picker and `arrange in a row/column/grid [N px]` locally.
  The Lua harness imports flat, nested and new groups with an added buff
  (passing the Modern validation) and cooldown icon and a row layout, imports a
  grown tracker as an update onto the original (same group UID, one more
  member) and reaches the import dialog for a new HUD beside an existing aura of
  the same name (how the game resolves that name is for the game check).
  Hardening: a copy and additions in either order summarise instead of failing,
  the chat context lists up to 24 displays compactly (the add limit), adding and
  arranging refuse subgroup targets, arranging refuses members with different
  anchor points, and new HUDs never repeat a display name. The prompt tells the
  model to use only `add_aura` once a draft is a group. Qualification adds H01 (a two-icon row from one request) and
  H02 (add a cooldown to the imported seal tracker). Live run on 2026-12-20: all
  21 turns passed first time with prompt 9783006f1cc7, 92,775 tokens and USD 0.0018
  (about 4,400 tokens a turn). Open: an in-game check, removing a member, and a dynamic group option.
  Game check on 2026-12-20: Spencer's 2-icon HUD showed a Judgement icon that
  never appeared. It tracked 20271, the Judgement cast, as a target debuff; the
  debuffs are Judgement of Light, Wisdom and so on. `paladin/Judgement` as an
  aura now builds the tested Judgement tracker (target only), and the prompt
  says so. His request was "add judgement icon next to it"; the model asked
  whose casts count and built a debuff. H03 now requires the aura-or-cooldown
  question first. A Judgement-only prompt sentence passed but would not cover
  other spells, so `inference.clarify` now decides it in code for every spell:
  in a new draft or group, when the player's words name neither aura nor
  cooldown, a proposal or question about a catalog spell becomes the
  aura-or-cooldown question, asked once. Spencer (same day): players say what
  they want rather than "aura" or "cooldown". So everyday phrasing settles it
  (runs out, wears off, refresh, remind me to press, when I can use it), the
  question is in plain words, and it comes with one-click answers ("While my
  Judgement is on the target", "While it is on me", "While it is on my target",
  "When I can cast it again"). An answer runs a local command that builds the
  whole icon (adding to a group when the request was to add), so there is no
  follow-up question about casters and no model call. Typing an answer label
  does the same. Live: 22 turns plus the local answer pass, USD 0.0018.
  Spencer asked to move Holy Strike to the start of his group; the model said it
  could not. `reorder` moves a member to a place in the order (1 is first) and
  members trade screen places with the order, so a row keeps its shape. Flat
  groups only: nested (2000) exports always hold subgroups and are refused.
  Locally: "move it to the start/end/position N" on the selected display. The
  Lua harness imports reordered flat and new groups. H04 is his request: all
  23 live turns passed first time, 108,685 tokens, USD 0.0020.
  Spencer then asked to remove the text label from his seal icon and the local
  fallback did not understand. `set_texts` shows or hides the spell name text
  (%n) and other labels such as "YOU", separately from the countdown; recipe
  matching accepts either state, and the review says "Hid the text label."
  Locally: "hide/remove/show the name/label/text". The Lua harness imports an
  icon with both hidden. T01 is his request: all 24 live turns passed first
  time, 119,469 tokens, USD 0.0022.
  Game check by Spencer on 2026-12-20: the create, import, export, amend, import
  loop worked well, including a HUD amended in game before export, which came
  back into the app fine. Still open from the game: cooldown icons in all three
  show modes, in and out of combat. Live run: 22 turns passed, 97,996
  tokens, USD 0.0017. A03.2 failed twice before that pass (a model proposal
  that differed from the approved edit), unrelated to clarify; watch it.
  Live run: all 22 turns, 98,758 tokens, USD 0.0019; about USD 0.006 today.

### M2b • Model-driven designs

The earlier prompt results above describe the previous implementation. This
section supersedes the language rules, command-based answers and operation
list used by the assisted editor.

- [x] Give the agent one typed result with an explanation, question or design.
  [design.py](src/aura_goblin/design.py) defines the JSON schema. Create
  independently configured aura or cooldown icons together, append members, or
  propose a scoped edit, layout, reorder or separate copy. Keep imported tables
  authoritative. Compile the design to checked engine operations on the server.
- [x] Send the selected settings, supported fields and actions, safe group
  references and catalog candidates. Keep spell resolution and cast-to-effect
  mappings in the engine. Reject keys outside the offered set, including IDs.
- [x] Let the model interpret language and decide when to ask. Each selectable
  answer carries its full design. Validate it before offering the button and
  keep its revision-bound proposal on the server. Clicking it needs no new
  inference call. Free text continues through the agent.
- [x] Isolate the documented offline commands. Remove regular expressions
  from the runtime, browser, pack tools and tests. Check generated data against
  pinned sources and verify the Lua import path.
- [x] Cover typed replies, mixed settings in a grid, atomic rejection, undo,
  reload, choice preservation, text visibility and invented spell references.
  Exercise the same design contract in the scripted qualification suite.
- [x] Check the mixed HUD separately with DeepSeek Flash. H05 passed a
  decoded export check with a 60 px buff, a 36 px debuff, seven- and
  three-second glow thresholds and an 18 px countdown. A blank draft
  also produced a 64 px Corruption tracker with a seven-second glow and
  a 40 px Judgement cooldown in one approved revision.

The earlier evaluation with prompt `7cedd5fca1b7` treated a proposed caster
in A02 and disappearance on expiry in EX.1 as failures. The revised criteria
below check what the player can review and change.

For new features, derive the typed design, validation and available choices
from the same capability pack wherever possible. Put player wording in
evaluation cases. Keep the standing prompt limited to intent, clarification,
preservation and trust.

### M2b • Start with conversation

- [x] Open a blank chat on first visit and **New aura**. Resume saved drafts
  on refresh. Offer editable examples, recipes and the spell picker as shortcuts.
  Keep manual creation available when assisted chat is offline.
- [x] Store a blank initial revision with no template, spell or export.
  Allow discussion before a spell is resolved. Offer creation once there are
  candidates. Build the first requested icon and any siblings in order, with
  one review for the entire design. Keep the existing 24-display ceiling
  including the group root, plus the context and model output budgets.
- [x] Support undo back to empty, redo and a new branch after undo. Check
  creation, reload, discard, export gating and adding to a first icon in
  [the blank workspace tests](tests/test_empty_workspace.py). A 23-icon grid
  built from catalog entries also accepted a follow-up resize. Browser checks
  covered desktop and mobile layouts, saved proposals and manual shortcuts.

### M2b • Describe supported effects and retain HUD layouts

- [x] Project the editor's aura visibility and cooldown options into the
  model input. For a fixed set of effects, read the matching names from the
  trusted template trigger and expose them as one icon's coverage. Withhold
  buttons that compile to the same proposal under different labels.
- [x] Build the review from checked changes. Remove the unused model
  rationale field, which could reject a valid design on length alone.
  Keep the standing prompt unchanged.
- [x] Save approved row, column and grid settings with each draft revision.
  Inherit omitted spacing and grid columns on append. Review changes that
  affect how the next row wraps even when no current icon moves. Preserve
  settings across reload, discard, undo, redo and branching. Moving an
  individual member clears automatic layout. Imported positions remain
  authoritative and carry no workspace layout metadata.
- [x] Cover the contract in [offline tests](tests/test_hud_contract.py).
  Run `uv run pytest tests/test_hud_live.py --hud-live -s` to compare
  one-shot creation and incremental additions from blank sessions. The
  [eight live cases](tests/test_hud_live.py) check positions and compare
  decoded exports against the same reference designs, excluding random UIDs.

With prompt `7cedd5fca1b7` the revised HUD contract passed 7 of 8 cases
and then 8 of 8 on repeat. The first run asked for a tracking type despite
an explicit cooldown request. The repeat used 20 calls, 61,237 tokens and
USD 0.001207. Both runs preserved the 8 px gaps on short follow-ups.
The broader live suite stopped at A02.1 on one run and EX.1 on the next.
The offline suite passed 245 tests.

### M2b • Review defaults and verify the result

- [x] Start assisted creation tests in an empty workspace. Keep fixtures
  for real edits, imports, optional recipe and picker workflows. Expose
  tracking modes as capabilities. Let the model propose reversible defaults
  and preserve unspecified settings on edits.
- [x] Test independent [qualification cases](tests/test_qualification.py).
  Exercise both a direct proposal and a question offline. Check that the
  review shows the actual caster and expiry behaviour, that the draft stays
  unchanged until approval, and that corrections survive export. Keep
  unknown spells and unapproved compromises out of the draft.
- [x] Check an explicit cooldown, a bare spell, a short spell name, a
  follow-up addition and a mixed HUD. Keep single-icon creation separate
  from group layout. Check timing, filters, positions and preserved members
  in decoded exports.

With prompt `48292ffc7adb`, all 19 live qualification cases and 8 live HUD
comparisons passed in one run. The 46 responses used 126,127 tokens and
USD 0.002872. A02 proposed the player's own casts, then switched to all
Paladins on request. EX proposed a draft immediately and paused for the
unsupported timed sound. The offline run passed 272 tests. Repeat with
`uv run pytest tests/test_qualification.py tests/test_hud_live.py --m1-live --hud-live -s`.

## Remaining work

Priorities 1–5 cover product development. Priority 6 verifies the resulting
behaviour. Priority 7 covers the M3 public release.

### 1. Build the schema-driven ForeverAuras builder

Let the model discover and combine native FA components for requests we
haven't anticipated. A new combination of supported parts should need no
new recipe, prompt example, phrase parser or dedicated tool. Keep existing
recipes as shortcuts and preserve the review and approval workflow.

#### Extract a versioned pseudo-schema offline

- [ ] Extend [the source pins](tools/pins.py) and [pack generator](tools/build_pack.py).
  Start with the existing 1.4.73 icon, region, trigger and condition sources.
  Add digest-checked `Prototypes.lua`, `Types.lua`, relevant options and
  restriction definitions from the same commit. Fetch explicitly once,
  then generate deterministically from the verified local cache.
- [ ] Use a Lua syntax tree for literal declarations. Where registrations
  or inherited defaults are computed, capture them with the isolated
  [reference harness](tools/reference.lua) using trusted pinned code and
  documented WoW stubs. Never evaluate imported or model-supplied code.
- [ ] Catalogue regions, subregions, trigger arguments, condition variables,
  operators, effects and load filters. Record stable IDs, types, ranges,
  units, enums, defaults, dependencies and source evidence. Distinguish
  stored fields from option labels, condition setters and UI suggestions.
  For example, `Icon.lua` defines zoom from 0 to 1, but computes valid
  icon and progress sources from the display's triggers.
- [ ] Separate extracted facts from reviewed rules for dynamic choices,
  cross-field constraints, client versions and combat restrictions. Report
  unresolved entries and coverage by component. Keep unsupported entries
  inspectable with reasons. Only expose writes with a known mapping and
  validator. Never infer combat support from the presence of a field.
- [ ] Bundle the catalogue and rules with source hashes, fixtures and a pack
  ID. Check regeneration and review added, changed and removed capabilities
  in CI. Keep sessions bound to their pack. Runtime needs no FA checkout.

#### Make native capabilities discoverable

- [ ] Offer a compact index and bounded read-only lookup by component,
  purpose and current selection. Let the agent search, then request field
  definitions, compatible inputs, valid choices, restrictions and examples
  on demand. Keep lookup available on blank drafts without spell matches.
  Bound calls and returned data within the turn budget. Keep raw source,
  imported code and the full catalogue out of the prompt.
- [ ] Generate scoped JSON Schema for typed component references and values
  from the same pack used by manual controls and server validation. Allow
  compatible triggers, native all/any logic, conditions and effects to be
  combined independently of recipes. Resolve document-specific choices
  against the current revision. Explain missing capabilities and ask
  before substituting or dropping behaviour.
- [ ] Compile validated references into a copy of the document. Use shared
  mappings for ordinary properties and tested adapters for special FA
  semantics, including trigger indices and subregion references. Reject
  arbitrary paths, unknown writes, custom Lua and stale references. Preserve
  unrelated imported data, identities, saved designs, undo and redo.

#### Prove the builder before expanding feature coverage

- [ ] Start with a spell cooldown icon. Ask for 20% zoom and a visible
  cooldown edge together. Discover both settings, review the change, and
  verify `zoom = 0.2` and `cooldownEdge = true` after export and re-import.
  Check that recognition and follow-up edits still work with non-default
  values. Repeat with an unseen combination and no new prompt or handler.
- [ ] Test a trigger-dependent choice and a native condition with a
  compatible effect. Reject invalid combinations, out-of-range values,
  stale lookups and code-bearing fields without changing the draft.
  Confirm existing aura, spell cooldown and HUD fixtures still round-trip.
- [ ] Require reproducible pack output, offline fake-agent tests, pinned
  Lua round trips and live discovery from unseen requests. Record gaps
  separately from verified behaviour. Carry client-dependent cases into
  in-game qualification. Expand coverage incrementally after this first
  working path.

### 2. Build item, consumable and equipment-slot cooldowns

Start with two icons side by side. One follows a specific trinket by item ID.
The other follows the upper trinket slot when the player changes gear. Use
this pair to prove that the two sources survive creation, editing and export.

#### Cooldown sources and controls

- [ ] Use the builder's trigger catalogue to expose a typed
  `source` on `cooldown`. Select exactly one of the following forms. Keep
  existing spell cooldowns, saved proposals and imports working.

  | Source | Identifier | Behaviour |
  |---|---|---|
  | `spell` | Validated spell key | Follow the player's spell and rank |
  | `item` | Exact `item_id` | Follow a specific item regardless of slot |
  | `equipment_slot` | Validated `slot` | Follow the equipped item, including trinket slots 13 and 14 |

- [ ] Verify the extracted trigger definitions against real exports.
  Compile to `Cooldown Progress (Item)` or
  `Cooldown Progress (Equipment Slot)`. Use `Item Count` and `Item Equipped`
  where needed. Keep item IDs distinct from spell and effect IDs.
- [ ] Add a versioned item catalog, exact ID entry and a slot picker. Offer
  validated sources and supported fields in the per-turn schema and manual
  controls. Let the model resolve intent without item-specific phrase rules.
- [ ] Support ready, on-cooldown and always-visible modes, icon size and
  position, swipe, countdown and optional inventory count. Qualify ready
  glow, remaining-time glow, colour changes and alerts independently.
- [ ] Show the source and any restrictions in the summary and review. Cover
  standalone icons, mixed HUDs, scoped edits, layout retention, copy, undo,
  redo and re-import. Preserve unrelated displays and their identities.

#### Availability and active effects

An expired timer alone cannot establish that the player can use an item.

- [ ] Cover on-use trinkets, armour, weapons and engineering items. Check
  equipment requirements, swaps, empty slots, passive items and shared
  lockouts. Avoid showing a ready alert for missing or ineligible gear.
- [ ] Cover healing and mana potions. Test the shared two-minute cooldown
  by using one and observing the other. Read the game's timer and bag counts.
  Check the last dose, zero stock and replenishment.
- [ ] For bandages, check the recipient's **Recently Bandaged** debuff
  separately from stock and item cooldown. Test self and target, interrupted
  channels and variable debuff duration. Use the observed effect when
  available. If the client hides it, explain the limit and avoid claiming
  the recipient can be bandaged.
- [ ] Map on-use items to verified resulting effects. For example, support
  tracking Diamond Flask's cooldown separately from its active buff duration.
  Apply Modern aura restrictions to the buff. Leave hidden internal proc
  cooldowns unsupported unless a reliable source is verified.

#### Combat checks and completion

The [Forever item API](https://github.com/Gethe/wow-ui-source/blob/forever/Interface/AddOns/Blizzard_APIDocumentationGenerated/ContainerDocumentation.lua#L317-L332)
and [ForeverAuras triggers](https://github.com/neroxrw/foreverauras/blob/main/ForeverAuras/Prototypes.lua#L5297-L5542)
make item timers promising. Combat support remains unverified. The
[spell API](https://github.com/Gethe/wow-ui-source/blob/forever/Interface/AddOns/Blizzard_APIDocumentationGenerated/SpellDocumentation.lua#L285-L300)
has separate restrictions.

- [ ] Add fixtures, compiler and rejection tests, decoded export comparisons,
  pinned Lua checks and live chat cases for each source. Include an ambiguous
  request that needs a choice between a fixed item, a slot and an effect.
- [ ] Test each source before, during and after combat on the target build.
  Record display, readable time, ready state, count and conditional alerts
  separately. Verify shared cooldowns and ignore global-cooldown-only changes.
- [ ] Complete this priority when the supported combinations round-trip and
  pass their in-game checks. Document client-dependent limitations. Withhold
  unverified controls and explain unsupported requests before any compromise.

### 3. Expand the object model to bars and standalone text

Existing controls resize some imported bars and toggle labels on icons.
Players still need to create these displays and change their behaviour.

- [ ] Extend the builder catalogue with progress bars, duration and expiry bars, and
  standalone text. Support text formatting and positioning.
- [ ] Extend the compiler, capability descriptions, validation, summaries and
  change review for each type. Keep language interpretation with the model
  and compatibility rules in the engine.
- [ ] Support mixed HUDs of icons, bars and text. Let players add, arrange
  and edit members while preserving unrelated settings and identities.
- [ ] Prove the workflow with a mixed HUD fixture. Create it in one reviewed
  revision, edit a bar and a text display, undo and redo, then compare the
  decoded export with the approved changes.

### 4. Improve model reliability and add validation-driven repair

- [x] Allow reasonable assumptions in A02 and EX. Verify the reviewed caster,
  expiry behaviour and follow-up edits in the exported object model.
- [x] Use the editor's default screen position (0, –120) in the blank
  workspace and the scoped creation schema. Test explicit centre placement,
  parent-relative child positions and preservation on edits. Check the
  exported position in A01, A02, EX and the standalone cooldown case.
- [x] Put the warning under `countdown.red_below` on aura designs. Expose
  the off default and the supported colour target. Show name, label and
  active warning settings on the relevant group member. Test setting and
  clearing the warning, keeping a hidden timer hidden and asking for
  agreement before substituting red digits for an unsupported icon tint.
  Verify the exported colour rule targets the countdown subregion only.
  The standing prompt stayed at `48292ffc7adb`. An initial run exposed an
  unsolicited warning in A02 and a failed group label edit. With the warning
  default and member controls exposed, all 20 qualification cases and 8 HUD
  comparisons passed. The 48 live responses used 132,625 tokens and
  USD 0.002980. Both the sound alternative and direct tint question described
  red countdown digits. The offline suite passed 285 tests.
- [ ] Retain resolved choices, selected scope and outstanding requests across
  longer conversations and reloads. Test follow-ups after earlier messages
  have left the short conversation history.
- [ ] On a correctable validation failure, give the model safe diagnostics
  and allow at most one repair within the turn's time and spending limits.
  Revalidate the entire design. Ask the player about intent or compromises.
- [ ] Test successful repair, repeated failure, stale revisions, timeouts
  and exhausted allowance. Preserve the last valid export and prevent
  duplicate charges or partial commits.

### 5. Expand spell and item knowledge and conversion coverage

- [ ] Extend verified mappings between cast spells, resulting effects,
  rank families and relevant Cooldown Manager entries. Cover cases where
  identical names refer to different IDs.
- [ ] Expand item and effect coverage beyond the first verified set. Assess
  imported item and equipment-slot cooldowns for conversion while preserving
  the distinction between a fixed item and a slot.
- [ ] Extend WeakAura conversion beyond the current supported patterns.
  Evaluate Classic cooldown icons and add fixtures for each supported
  conversion, including dependencies, explicit omissions and unknown cases.
- [ ] Identify client-dependent behaviour in the compatibility report.
  Give specific export warnings and short in-game checks for each dependency.
  Keep known failures blocked.
- [ ] Verify each addition against pinned sources, decoded output and the
  Lua harness. Preserve the original and report every behavioural loss.

### 6. Run comprehensive live and in-game qualification

- [ ] Run [A01–A10](auragoblin-spec.md#acceptance-tests), deterministic
  CI checks and the full budgeted DeepSeek suite after the refactor. Include
  unseen requests alongside the scripted creation, HUD and editing cases.
  Repeat after model, prompt, schema or capability changes.
- [ ] Record completion, unnecessary questions, unsupported promises, token
  use, cost and latency. Require zero silent losses, unsafe exports or budget
  overruns. Keep failed cases visible until verified.
- [ ] Check ranked and unranked spells, buff refresh and expiry, glow
  thresholds, and all three cooldown display modes in and out of combat.
  Verify class restrictions on both Paladin and Druid.
- [ ] Verify the builder's discovered settings and trigger-dependent choices
  in game. Compare the re-export with the approved values and check the
  model explains unavailable features without silently omitting them.
- [ ] Repeat the priority 2 combat checks on the release build. Include
  equipped items, consumables and active effects together in a mixed HUD.
- [ ] Test a large player-described HUD and a mixed-display HUD. Check the
  first and last members, order, layout and load filters. Follow the
  [in-game release gate](auragoblin-spec.md#in-game-release-gate) for initial
  import, update, separate copy, reload, follow-up edit, re-export and
  re-import. Record the build, addon version and observed results.
- [ ] Test create, edit and convert in the browser on desktop and narrow
  screens. Check keyboard access, review, undo, errors and clipboard fallback.
  Fix usability issues and confirm a new player can finish unaided.

### 7. Package and deploy the public demo (M3)

- [ ] Prepare the container, deployment configuration, operator guide and
  self-hosting instructions. Verify a clean installation.
- [ ] Review worker filesystem and network permissions, proxy trust and
  limits across replicas. Verify ownership, expiry, deletion, privacy,
  throttling, visitor and global budgets, the kill switch and provider outages
  in the deployment configuration.
- [ ] Publish the tested compatibility matrix by trigger, display, effect
  and target version. Mark inspection-only cases and client-dependent checks.
- [ ] Complete the licence and distribution review, including upstream
  notices, modifications, dependencies and spell data.
- [ ] After qualification and review, deploy the demo and verify a new
  player can complete a session using only a browser and ForeverAuras.
