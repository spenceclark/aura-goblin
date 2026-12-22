# AuraGoblin implementation plan

The [product spec](auragoblin-spec.md) defines acceptance. Keep the engine usable without
a web server, a model account or a game installation.

**In-game testing uses Paladin and Druid only.** Use Paladin for seals, target
Judgements and groups. Use Druid for self-cast Rejuvenation and target Moonfire.
Use each class to check that the other class's auras stay unloaded.

## Current position

The 20 December 2026 review estimated **80–85% of the core product** and
**65–70% of the public release** complete. These are engineering estimates.
These estimates predate the builder and item work. **Session memory, LangSmith
threads and multi-turn regressions are implemented.** See the [verification
notes](#conversation-memory-and-threaded-evaluation) and [remaining work](#remaining-work).
The schema-driven ForeverAuras builder
now covers icons, bars, standalone text, health, power, three cooldown sources, bag quantities,
Player Class and player-state load filters. Conversation continuity and one bounded validation
repair are now in the editor. **Phase 5 is underway.** The builder now
separates Judgement's cast from seven selectable effect names. The converter
can rebuild Classic spell timers. Next, verify the mappings against client
behaviour and extend coverage only where the relationship is established.
The game database work continues separately. Use LangSmith to track regressions.

### Next builder priorities

Keep language interpretation with the model. Use the same validated settings
for high-level requests and native field names.

1. **Appearance**
   - [x] Support static opacity, tint, aspect ratio, Inverse and a texture
     FileDataID on individual icons and flat icon groups. Preserve tracking.
   - [x] Style expiry and missing glows independently. Validate which fields
     each type consumes. Cover re-import, undo, discovery and live requests
     in [the appearance tests](tests/test_icon_style.py). Exercise all four
     types with the pinned Modern aura renderer and simulated frames.
   - [ ] Check rectangular and skinned icons, both swipe directions, custom
     artwork and the transition between missing and expiry glows in game.
   - [x] Add SharedMedia textures, fill and background colour and opacity,
     whole-display alpha and the tracked icon with tint, zoom and physical
     side. Map vertical positions separately for AuraBar and Modern auras.
   - [x] Expose the second colour, gradient axis and moving spark only for
     cooldown and resource bars. Modern aura bars use a different renderer. Reject
     unsupported effects before the draft changes.
   - [x] Bind independent source-name and remaining-time layers to the bar.
     Preserve hidden labels, formatter settings and layer order. Support
     standalone fonts, outlines, alignment, wrapping, shadows and aura
     time units. Use the same typed patch for the editor and model.
   - [x] Cover creation, partial edits, unsupported combinations, undo and
     re-import in [display style tests](tests/test_display_style.py).
     Exercise styled imports with [pinned Lua checks](tools/display_cases.py).
     Live model cases cover plain-language labels, native spark and gradient
     names, font changes with compact timers and an unsupported aura spark.
   - [ ] In game, check installed media fallback, vertical icon placement
     on both renderers, label clipping, spark endpoints and the transition
     between minutes and seconds. Repeat in combat, then re-export.
2. **Reusable conditions and effects**
   - [x] Catalogue typed [checks and effects](src/aura_goblin/conditions.py)
     by trigger and renderer. Support present and missing Modern auras,
     ready and cooling down timers, remaining and elapsed seconds or
     percentages, and total seconds. Keep unknown checks read-only.
   - [x] Compile ordered independent rules with multiple changes. Bind
     effects to the final layer positions, preserve greying, glow and red
     timer shortcuts, and reject conflicts. Support review, group edits,
     removal, undo and re-import in [rule tests](tests/test_conditions.py).
   - [x] Exercise overlapping thresholds and restoration of base colour
     with the pinned FA duration curve and simulated client APIs. Live
     model cases cover percentage warnings, ready and cooldown bar colours,
     and refusal to substitute another effect for timed whole-icon tint.
   - [ ] Verify live refresh, expiry and state resets in game. Check
     countdown visibility at thresholds, missing borders and alpha, and
     spell, item and slot cooldown transitions in and out of combat. Check
     that re-export preserves independent rules and references.
   - [ ] Qualify additional checks separately, including stack count,
     pandemic indicators and compound checks. Keep custom Lua out of scope.
   - [x] Explain the one-source limit for aura timers. A Modern aura cannot
     fall back to another Modern aura (pinned `SecretAuraSingle.lua`,
     `Followable`). A duration choice alone does not approve separate bars.
     Cover both turns in [the regression](tests/test_aura_bar_handoff.py),
     check the [two-bar alternative](examples/shield-and-15s-debuff-bars.txt)
     in pinned FA and record validation questions as questions in traces.

3. **Health and power**
   - [x] Add [native unit sources](src/aura_goblin/resources.py) for player
     and target health, primary power, mana, rage, focus and energy. Use
     the player trigger for combo points on the current target. Keep the
     active power choice separate from fixed mana, whose FA type ID is zero.
   - [x] Add resource bars with centred values and standalone numeric text
     to the builder, manual picker, Customize and mixed HUDs. Support
     current, maximum, current / maximum and percentage readouts. Preserve
     style, layout, load settings and UID on edits. Reject timer controls
     and unrecognised trigger data.
   - [x] Cover blue mana, target health percentage, form swaps and
     unsupported trigger filters in [live and offline cases](tests/test_resources.py).
     Verify 56 exports and 112 simulated readings through FA's pinned
     trigger compiler, import and text renderer in [the Lua harness](tools/resource_cases.py).
   - [ ] In game, check a Paladin spending and recovering mana, then compare
     fixed mana with primary power on a Druid in caster, bear and cat forms.
     Test target changes, absent targets, zero values and changing maximums
     out of combat and in combat. Re-export and check the numeric bindings.
   - [x] Add ordered [resource conditions](src/aura_goblin/conditions.py)
     for current value, percentage and deficit. Allow fill colour,
     standalone text colour and whole-display opacity. Require explicit
     out-of-combat loading for absolute target thresholds. Preserve rules
     on rebind, mixed HUD changes, undo and re-import.
   - [x] Distinguish visual hiding from trigger activation in discovery,
     proposals and review. Support actual player maximum filters and
     combo point filters with up to two comparisons per metric.
   - [x] Exercise overlapping rules, exact boundaries, base restoration
     and trigger ranges in pinned FA with synthetic values. Test low
     health, hidden mana, target text and combo point activation live.
     Check that a second turn adds full-mana hiding without changing
     either existing colour threshold. Verify the desktop and mobile
     review after importing and switching the source.
   - [x] Keep resource fields explicit, trim redundant schema metadata and allow for both model calls
     within the existing daily limits.
   - [ ] In game, cross thresholds in both directions while entering and
     leaving combat. Check target swaps, primary power form changes,
     maximum changes and alpha zero versus a failed trigger filter.
     Re-import the edited FA export and compare active rules.
   - [ ] Use reviewed LangSmith reports to prioritise further additions,
     including dynamic groups, stacks, load filters and native alerts.

### Group styling and timer units

- [x] Expose native icon border layers in creation, editing, group styling,
  review and Customize. Support visibility, thickness, signed offset, colour,
  opacity, SharedMedia texture, pixel scaling and layer alpha. Keep existing
  layer order, timer and glow bindings on edits and undo.
- [x] Give the model the actual frame count and ordered border settings.
  Describe artwork cropping, skin-controlled frames and the cooldown swipe
  separately in the schema. Test requests by visual intent and by native
  field name, with no new chat parser. Check the pinned border defaults,
  options and eight-piece renderer for both aura and cooldown icons.
- [ ] In game, compare a cropped icon, a native frame and a Masque skin.
  Verify stacked borders, physical pixel scaling, offsets and opacity before
  and after re-export, with and without an active glow.
- [x] Allow `style_all.native` on editable flat icon groups. Reuse the single
  icon catalogue and validate each edit before presenting one review.
- [x] Keep the existing time format on font changes. Use compact minutes and
  hours when creating an aura countdown. Support switching older counters
  between compact time and total seconds. Verify the pinned formatter rules,
  20% zoom crop, mixed HUD round trip and undo.
- [ ] Verify 20% zoom and compact timers in game with a long buff, through
  the one-minute boundary, with the installed font and icon skin.

| Area | Estimated completion | Remaining work |
|---|---:|---|
| Import/export codec | 100% | Maintain compatibility as the addon changes |
| Document model, validation and history | 95% | Cover additional edge cases |
| Conversational AI and typed designs | Continuity and repair verified | Monitor unnecessary questions and failed repairs |
| Schema-driven FA builder | First path working | Expand validated combinations and client-dependent choices |
| Buff and debuff icons | 95% | Finish in-game verification |
| Spell resolution | 80% | Expand cast-to-effect mappings |
| Spell cooldown icons | 85% | Verify ranks and behaviour in combat |
| Item, consumable and equipment-slot cooldowns | Offline and Lua checks | Verify swaps, shared timers, stock, lockouts and combat behaviour in game |
| Groups and HUD creation | 90% | Check larger HUDs and make group editing more flexible |
| WeakAura conversion | 80% | Support more conversion patterns |
| Bars and standalone text | Offline, Lua and live model checks | Verify layout and timers in game |
| Monitoring and evaluations | Approve in LangSmith. The local worker runs ten live evaluations per approval and promotes on 10/10. Eleven regressions feed offline CI. | Set retention for public use and review real reports |
| Browser workspace | 85% | Polish the interface and test usability |
| Budget, privacy and isolation | 85% | Harden the production deployment |
| Deployment and distribution | 25% | Package, document and review licensing |

The milestone notes below preserve earlier test results and design decisions.
The current checklist takes precedence where the implementation has changed.

### Conditional greying for cooldown icons

- [x] Expose `grey_when` in the cooldown icon schema, condition catalogue
  and Customize. Choose `on_cooldown` for colour when ready, `ready` for
  the reverse or `never` to remove greying. Support spells, items and
  equipment slots and preserve existing ready-grey exports.
- [x] Export ForeverAuras' native `onCooldown` check on trigger 1 with
  numeric value `1` during cooldown or `0` when ready and a single
  `desaturate` change. Preserve activation,
  stock labels, cooldown text, load filters and identity. Reject unrelated
  conditions. Remove the rule when changing to a single-state visibility.
- [x] Support greying and grid alignment together. Reject conflicting manual
  positions that a group layout would silently overwrite in the same edit.
- [x] Test creation, group edits, reimport, undo, explicit removal and
  the pinned Lua condition functions, including the global cooldown.
  Replay the Priest follow-up and verify that only the three top-row
  conditions change, leaving the two buffs and all other settings intact.
- [x] Support `glow_when_missing` on eligible aura icons in creation, edits,
  discovery, review and the editor. Use the native absent state and a separate
  glow layer when an expiry threshold is also requested. Check both samples
  in pinned Lua and replay the mixed Priest HUD with DeepSeek.
- [x] Require assisted proposals to declare any unmet behaviour. Ask for
  agreement before a compromise and keep unsupported combinations out of
  review. Exercise the unsupported sound case and conflicting visibility.
- [ ] In game, check absent → applied → refreshed → expired, with and without
  an expiry glow. Check missing-only visibility, reload and combat transitions.
- [ ] Check ready → cooling down → ready in game, including restricted
  combat states, empty slots and out-of-stock items. Verify both colour
  directions and confirm that other overlays remain intact.

### Rank coverage and mixed-size grids

- [x] Offer verified FA families in named game searches. Prefer a family
  for all ranks and keep a supplied exact rank available. Default new buffs
  to any caster and respect explicit own-cast requests.
- [x] Retarget recognised auras through `Edit`, `Revise` or Customize without
  rebuilding the display. Preserve existing caster and class load settings
  unless the user changes them. Surface the family of a single known rank
  when troubleshooting. Keep the player-debuff diagnostic path.
- [x] Use actual member sizes for grid gaps. Centre narrower rows with
  `alignment="center"`. Three 48 px icons and two 36 px icons at zero
  spacing give second-row centres of (30, −42) and (66, −42) relative
  to the first icon. Validate grid-only settings and keep alignment in history.
- [x] Route assisted row alignment through `arrange.layout` or
  `revise.layout` on flat fixed groups. Keep manual placement available
  as a single-display edit. Check both layout-only and combined requests
  against the exported centres and the saved grid settings.
- [ ] Evaluate opt-in dynamic groups for players who want visible members
  to reflow in game. Check partial rows, different sizes and disappearing
  buffs against pinned FA before offering a dynamic export.
- [x] Resolve a missing display ID separator only in model output against
  the current group's offered IDs. Continue rejecting unknown targets.
- [x] Verify the six-rank any-caster export in pinned Lua. Check the manual
  replacement and reverse edit in Chrome at desktop and mobile widths.
  Publish two synthetic cases to the LangSmith draft split for first-turn
  discovery with a layout follow-up and in-place replacement of one rank.
- [ ] Review both drafts in LangSmith. Moving each to capability starts
  its ten-run promotion check. Verify mixed-size grid geometry in game.

### Spell selection and catalogue cleanup

- [x] Keep Rejuvenation and Moonfire as starter data. Build them with the
  ordinary spell, unit, caster and polarity settings.
- [x] Match whole names in conversation. Let the model request rank families
  or search the game index. Prefer exact item hits, then offer close spellings,
  simple plurals and shared word stems for requests such as “major health
  potion”. Never grant a source just because it resembles the request.
- [x] Support one display matching any of several rank families or any subset
  of a cast's listed effects. Scope choices to the current turn and validate
  the whole selection on create, append, revision and re-import.
- [x] Move the seven Seal families, the alternate rank seed, Judgement's
  seven named effects and starter layouts to [preset data](tools/aura_presets.json).
  Verify the mappings against pinned FA data when building the pack.
- [x] Recognise editable displays from trigger settings and layout. Preserve
  the old CLI shortcuts and score older LangSmith cases against the actual
  filters. Omit redundant null choices from the model schema to keep group
  requests within the existing token reservation.

The offline suite passed 944 checks with 18 opt-in skips. The live run
passed 53 checks across qualification, reviewed regressions and follow-ups.
Chrome passed at 375 and 1280 px. The native Name(s) filter can expand a
rank seed to additional IDs with the same name. The pinned Lua import
and export checks include these IDs.

Existing drafts from the preceding pack and its read-only Player Class
catalogue upgrade on load. Outstanding reviews and choices stay pinned to
their original rules. Verified all 11 active local sessions without writing
to the database, then ran 126 focused checks including migration coverage.

- [ ] In game, compare a combined Rejuvenation and Regrowth icon with
  separate icons. Test switching and simultaneous matches. Check a subset
  of Judgements against a selected and an excluded effect on target change.

### ForeverAuras display names

- [x] Require a concise `group_name` when the model forms a new HUD, including
  from a standalone display. Require `display_name` on each new icon, bar and
  text display, including additions in a revision. Validate proposals and
  choices. Keep local defaults available without AI and omit AuraGoblin branding.
- [x] Remember which names follow their sources by UID in each draft revision.
  Refresh automatic names on spell, item and equipment slot changes and show
  the results in review. Keep model-supplied group titles stable. Preserve names
  chosen by the player in chat (`player_named`), review or the inspector,
  along with names from imports and older sessions. Keep this information local
  through reorder, reload, undo, redo and branching. Export only native FA data.
- [x] Offer editable names before applying a proposal and a Rename field for
  the selected group or display. Assisted chat uses the same checked edit.
  Keep spell label visibility independent and imported names out of model context.
- [x] Disambiguate generated names within the export, validate manual names and
  preserve UIDs. Rewrite parent, child, hybrid sort, anchor and glow references
  together. Support undo and redo. Keep newer-schema identity restrictions.
- [x] Check the review and inspector at desktop and phone widths. Verify that
  a group and its children reach the pinned Lua update dialog with the new
  names, original UIDs and correct parent and child links.
- [x] Compare model names against decoded exports in the eight live Paladin HUD
  cases. All eight passed. In separate live conversations, the item swap refreshed
  all three automatic names in Consumables, and the player-chosen Panic Button
  name stayed fixed when both timer and bag count changed to item 3928.
- [ ] In game, import a named Paladin group, rename the group and a child, then
  reimport as an update. Check the listing, UID matching, anchors and reload.
  Confirm how ForeverAuras handles collisions with unrelated installed names.

### Live model regression checks

- [x] Make `search_game` queries describe their intended use. Item cooldowns,
  inventory counts and equipment checks search items. Auras, spell cooldowns
  and spell durations search spells. Keep one bounded batch and only offer
  IDs returned to that turn. Verify Forbearance alone and beside a Dark Rune
  item timer, including the spell and item name collision.
- [x] Share one set of eligible item IDs between the current tool schema and
  validation. Keep the initial ID list out of model messages. Refresh item
  examples after discovery and remove a stale single-item default. Check the
  Superior Healing Potion swap and count against item 3928 in the export.
- [x] Expose `effect: "any"` as the default for a reviewed cast with several
  effects. Verify that one Judgement display matches all seven effects with
  the requested caster filter. Replay the clarification directly as well as
  the full conversation. Reject repeated identical model entries and allow
  intentionally distinct displays with the same settings.
- [x] Run the original 18 live cases plus the forced Judgement clarification.
  All three original regressions passed. The run passed 18 of 19 overall.
  A six-case recheck passed all six, including the mixed item and spell lookup,
  both Judgement paths and the failed incremental HUD case.
- [ ] Monitor malformed model output in the incremental HUD case. DeepSeek
  returned a nested `result` wrapper once. Validation rejected it before any
  draft change. The same case passed on retry with the schema unchanged.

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
| [Druid Rejuvenation](examples/rejuvenation.txt) re-export | The single icon uses transmission 1421. The UID, legacy class field, 11 exact ranks, player unit, own-cast filter and five-second glow condition matched the original example. The actions stayed empty. The later class audit found that the legacy field was inactive. |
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

**Credit recovery.** Show **Out of credits** next to DeepSeek Flash when
the visitor balance or shared budget cannot cover another reservation.
Keep the user's choice and unsent text. Recheck the balance on demand,
on return to a paused tab and at midnight UTC without extending draft
expiry or sending a turn. Cover a positive but insufficient balance,
shared reservations, daily rollover and offline mode in regression tests.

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

The harness, generated templates and catalogue use ForeverAuras **1.4.73**
(`226154c38d9f`) as the reference. We have also checked 1.4.74 game exports.
When updating the reference, review the Lua diff, regenerate the pack and
catalogue, then repeat the affected game checks. Compatible FA 1.x releases
can be edited without changing these pins.

### Schema-driven import compatibility

- [x] Recognise numeric FA 1.x releases across minor and patch upgrades.
  For example, 1.5 and 1.5.0 use the same admission checks as 1.4.73.
  FA and WA share a prefix and overlapping schema numbers. Keep ambiguous
  exports inspection-only and route recognised WA groups through reviewed
  conversion.
- [x] Use the supported transmission, envelope, graph and **each** display's
  schema for admission. Apply the existing UID, custom-code and capability
  checks on every release. Older or missing schemas block direct edits.
  Only compatible members can survive an approved partial conversion.
  Report metadata only for an unsupported transmission.
- [x] **Newer FA schemas.** Use the known transmission and graph checks, then
  validate the fields used by the requested edit. A matching layout retains
  its recipe controls. Preserve extra display fields, the exporter version
  and each original schema. If nested settings such as triggers no longer
  match, check fixed dimensions and offsets independently. Reject a whole
  proposal when any requested change is unsupported.
- [x] Warn that structural compatibility is unverified in game. Keep unknown
  data out of the model context. For an export containing newer schemas,
  allow edits to existing displays only. Leave creation, copying, conversion,
  reordering and bulk layout changes on the verified schema path.
- [x] [Newer schema tests](tests/test_newer_schema.py) exercise synthetic
  schema 95 icons, cooldowns, mixed nested groups, blocked code, incompatible
  field types, review, round-trip preservation, export and undo.
- [x] Show the exporter version separately from the reference pack. Warn on
  unverified releases during inspection and in the editor. Retain the original
  FA version when editing or carrying displays into a separate FA copy.
- [x] [Regression coverage](tests/test_import_compatibility.py) includes a
  synthetic five-display 1421 import, earlier and later 1.x minor releases,
  nested 2000 groups, mixed schemas, malformed versions, unknown major
  versions, code review, conversion, preservation of unrelated fields and undo.
- [ ] On the next real unverified release, record the exporter and client build,
  edit a group, check its behaviour in game and compare the re-export before
  recording the release as tested.

## M2 • Groups and conversion

Implement scoped group edits, reference-safe copies, tested schema migrations and
per-child conversion findings. Require approval for each omission. Run A04–A06
and verify the surviving children of a mixed group in game.

Bars, text and cooldown recipes from the spec's M2 row are deferred. Custom
spells, in-combat load and flash when missing remain candidates only.

- [x] **A04 scoped group edits.** The [group editor](README.md#edit-a-group)
  opens flat and nested FA groups in the browser, API and CLI. Each edit
  targets one display. `test_groups.py` resizes one child carrying an unknown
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
  schema is refused for. The migration harness rejects schemas below 78 or
  above 94, Modern triggers with an older schema and malformed structures.
  In-place edits to compatible newer FA displays never run migrations.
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

## Conversation memory and threaded evaluation

- [x] Retain assisted exchanges across revisions, selection changes and reloads.
  Keep current settings, open clarifications and approval checks authoritative.
  Fit recent dialogue and an extractive summary of older exchanges into a
  bounded prompt. Exclude imported text and local-only actions.
- [x] Group root, model and tool runs by an anonymous workspace thread.
  Preserve per-turn sharing consent. Never upload unshared history.
- [x] Reconstruct reviewable, synthetic conversations from a flag and earlier
  eligible turns in its thread. Replay each turn in order in one isolated
  workspace. Check intermediate decisions and the final decoded export.
  Keep approvals, promotion and offline CI tied to the entire case.

The [six-turn live check](tests/test_followup_live.py) recalled a 57 px
preference after creating a 42 px icon and answering three other questions.
The decoded export measured 57 × 57 px. In a separate synthetic test,
LangSmith grouped two turns and their model calls. Flagging the second
produced a private two-turn draft with a recall check.
See the [review workflow](docs/langsmith.md).

Follow-up coverage from a consumables thread

- [x] Search item categories separately from related aura names. Check
  distinct catalogue examples in both the question and its choice buttons.
- [x] Retain duration filter options through clarification and reload. Check
  the exported total duration and absence of a spell filter.
- [x] Expose countdown font sizes on mixed groups. Ask for a target when
  the client controls the current size. Check all five timers after review.
- [x] Support `style_all` on flat groups of icons. Expand the common size
  or text settings into a single validated revision. Exclude inventory
  styling unless every icon has a quantity.

Each synthetic case passed ten consecutive local live attempts. The
[combined conversation](tests/test_followup_live.py) verified the four
item IDs, the separate duration matcher and the change from 16 to 15 px
on all five countdowns. After review, the worker promoted all three cases.
The hosted experiments for
[item discovery](https://eu.smith.langchain.com/o/e3ee601a-2c54-466b-984d-01f2caef9983/datasets/4fc05892-58de-4f53-a89e-a2c5bca43a87/compare?selectedSessions=1b50730f-1b58-4a00-9a8c-7020949f3aa3),
[duration choice](https://eu.smith.langchain.com/o/e3ee601a-2c54-466b-984d-01f2caef9983/datasets/4fc05892-58de-4f53-a89e-a2c5bca43a87/compare?selectedSessions=18b829a1-3680-48d6-a6e3-c1ce520d6a02)
and [countdown fonts](https://eu.smith.langchain.com/o/e3ee601a-2c54-466b-984d-01f2caef9983/datasets/4fc05892-58de-4f53-a89e-a2c5bca43a87/compare?selectedSessions=c21d6ed8-ba00-4b21-ab2e-04662b44fd58)
each recorded ten distinct passes. The CI snapshot matches all eleven hosted regressions.

## Remaining work

Priorities 1–5 cover product development. Priority 6 verifies the resulting
behaviour. Priority 7 covers the M3 public release.

### 1. Build the schema-driven ForeverAuras builder

Let the model discover and combine native FA components for requests we
haven't anticipated. A new combination of supported parts should need no
new recipe, prompt example, phrase parser or dedicated tool. Keep existing
recipes as shortcuts and preserve the review and approval workflow.

#### Extract a versioned pseudo-schema offline

- [x] Extend [the source pins](tools/pins.py) with a separate
  [catalogue generator](tools/build_catalogue.py) alongside the M1 pack.
  Start with the existing 1.4.73 icon, region, trigger and condition sources.
  Add digest-checked `Prototypes.lua`, `Types.lua`, relevant options and
  restriction definitions from the same commit. Fetch explicitly once,
  then generate deterministically from the verified local cache.
- [x] Parse literal declarations with Tree-sitter. Run three inherited
  property helpers in isolated Lua 5.1 with empty globals. Verify relevant
  registrations in the [reference checks](tools/reference.py). Imported and
  model-supplied code never enters this build step.
- [x] Extract 57 trigger declarations, 52 load arguments, 35 literal choice
  sets, three regions and two subregions. Track source hashes and locations.
  Partial choice sets and computed values require separate verification.
- [ ] Catalogue regions, subregions, trigger arguments, condition variables,
  operators, effects and load filters. Record stable IDs, types, ranges,
  units, enums, defaults, dependencies and source evidence. Distinguish
  stored fields from option labels, condition setters and UI suggestions.
  For example, `Icon.lua` defines zoom from 0 to 1, but computes valid
  icon and progress sources from the display's triggers.
- [x] Separate extracted facts from reviewed rules for dynamic choices,
  cross-field constraints, client versions and combat restrictions. Report
  unresolved entries and coverage by component. Keep unsupported entries
  inspectable with reasons. Only expose writes with a known mapping and
  validator. Never infer combat support from the presence of a field.
- [x] Bundle the catalogue and rules with source hashes, fixtures and a pack
  ID. Check regeneration and review added, changed and removed capabilities
  in CI. Keep sessions bound to their pack. Runtime needs no FA checkout.

#### Make native capabilities discoverable

- [x] Expose a read-only `get_capabilities` lookup for icons, triggers and
  conditions, including on blank drafts. Limit results to 2,048 bytes and
  allow one additional budgeted model request within the 45-second turn.
  Keep raw source, imported code and the full catalogue out of the prompt.
- [x] Extend discovery to subregions and load conditions. Show the selected
  item's ID in a count example. Distinguish the count label from minimum
  stock. Keep free text, direct subregion paths and unreviewed flags closed.
- [ ] Extend discovery to more component types, dynamic choices and examples
  derived from verified fixtures.
- [x] Generate scoped JSON Schema for typed component references and values
  from the same pack used by manual controls and server validation. The
  initial writable icon properties are zoom, cooldown edge and swipe.
- [x] Combine a spell, item or slot timer with up to two native item
  requirements. Keep the cooldown as trigger 1 and progress source.
  The [pinned activation checks](tools/activation_cases.py) cover 60
  synthetic cases. They also demonstrate why `any` is unsafe for these
  filters. An equipped item alone could display an inactive timer.
- [x] Generate controls for combat, alive and mounted from the pinned load
  prototype. Apply all specified restrictions per icon. Preserve omitted
  settings, Player Class and Never load. All 27 combinations of required,
  excluded and unrestricted passed across eight simulated player states
  in FA's compiler. Its options pass ignores these optional filters, so
  close FA options before in-game checks.
- [x] Expose one Player Class or `clear` through `load.class` in the design
  schema, discovery and editor. Apply the restriction to each requested HUD
  member. FA 1.4.73 enables `class_and_spec` and hides the old `class`
  selector. For the [class map](src/aura_goblin/class_load.py), join
  `ChrClasses.ID` to `ChrSpecialization.ClassID` on wowf 1.60.1.71542.
  Each playable class has one starter ID. Recheck that mapping on client
  updates. Talent trees and multiple classes remain outside AuraGoblin's
  editable subset.
- [x] Audit all 14 maintained FA examples. Correct the 19 legacy settings
  across 10 exports while preserving UIDs, triggers, layout and other fields.
  The four unrestricted examples, three codec fixtures and Classic WeakAuras
  input remain unchanged. Preserve inactive legacy settings on import and
  unrelated edits. Explain how to replace them through a reviewed class edit.
- [x] Describe missing mappings as AuraGoblin limits. Require explicit evidence
  before attributing a restriction to FA or the game. Cover a potion swap
  plus Paladin-only loading in [one revision](tests/test_revise.py).
  The [pinned compiler](tools/activation_cases.py) checks nine class choices
  against nine simulated player classes, both alive and dead, for 162 cases.
- [ ] In game, import the revised potion HUD on Paladin and Druid. Close FA
  options, check visibility on both characters, clear the class restriction
  and verify the result after reload and re-export.
- [ ] Expand the set of compatible triggers, conditions and effects that can be
  combined independently of recipes. Resolve document-specific choices
  against the current revision. Qualify `any` separately where the primary
  source can be inactive. Explain missing capabilities and ask
  before substituting or dropping behaviour.
- [x] Compile validated references into a copy of the document. Use shared
  mappings for ordinary properties and tested adapters for special FA
  semantics, including trigger indices and subregion references. Reject
  arbitrary paths, unknown writes, custom Lua and stale references. Preserve
  unrelated imported data, identities, saved designs, undo and redo.

#### Prove the builder before expanding feature coverage

- [x] Start with a spell cooldown icon. Ask for 20% zoom and a visible
  cooldown edge together. Discover both settings, review the change, and
  verify `zoom = 0.2` and `cooldownEdge = true` after export and re-import.
  Check that recognition and follow-up edits still work with non-default
  values. Repeat with an unseen combination and no new prompt or handler.
- [x] Test a trigger-dependent choice and a native condition with a
  compatible effect. Reject invalid combinations, out-of-range values,
  stale lookups and code-bearing fields without changing the draft.
  Confirm existing aura, spell cooldown and HUD fixtures still round-trip.
- [x] Require reproducible pack output, offline fake-agent tests, pinned
  Lua round trips and live discovery from unseen requests. Record gaps
  separately from verified behaviour. Carry client-dependent cases into
  in-game qualification. Expand coverage incrementally after this first
  working path.

The current catalogue is `fa-1.4.73-catalogue-108a7dad6d49`. Earlier
live runs surfaced an invalid reply to a sound request, an unwanted
five-second text warning and a fixed item misidentified as a spell.
Cooldowns now require an explicit source type in the model schema.
The blank draft leaves the entire countdown unset and the general
instructions tell the model to omit unrequested optional settings.
With prompt `35dd1772f765`, all 48 tests in the live-enabled run passed,
including 20 qualification scenarios, eight HUD comparisons, four new
item scenarios and two existing reviewed cases. The qualification portion
used 117,361 tokens and USD 0.002576660. Five additional Judgement probes
omitted the unrequested warning. These results measure the tested requests.
They do not establish reliability for arbitrary player input.

### 2. Build item, consumable and equipment-slot cooldowns

Start with two icons side by side. One follows a specific trinket by item ID.
The other follows the upper trinket slot when the player changes gear. Use
this pair to prove that the two sources survive creation, editing and export.

#### Cooldown sources and controls

- [x] Use the builder's trigger catalogue to expose a typed
  `source` on `cooldown`. Select exactly one of the following forms. Keep
  existing spell cooldowns, saved proposals and imports working.

  | Source | Identifier | Behaviour |
  |---|---|---|
  | `spell` | Validated spell key | Follow the player's spell and rank |
  | `item` | Exact `item_id` | Follow a specific item regardless of slot |
  | `equipment_slot` | Validated `slot` | Follow the equipped item, including trinket slots 13 and 14 |

- [x] Compile to `Cooldown Progress (Item)` or
  `Cooldown Progress (Equipment Slot)`. Use `Item Count` and `Item Equipped`
  as optional visibility filters. Keep item IDs distinct from spell and
  effect IDs. Verify native subscriptions and synthetic round trips in Lua.
- [ ] Compare these triggers and combinations with real player exports.
- [x] Use the [local client index](docs/items.md) for item search,
  exact ID entry and a picker for the 18 supported slots. Offer
  validated sources and supported fields in the per-turn schema and manual
  controls. Let the model resolve intent without item-specific phrase rules.
- [x] Support on-cooldown and always-visible modes, icon size and
  position, swipe, edge, zoom and the client countdown.
- [x] Add an optional visible bag quantity to any cooldown. Resolve the
  subtext reference to the correct trigger after edits and reuse a matching
  minimum-stock requirement. Pinned Lua checks cover positions 2–4, zero
  stock and threshold crossing. The [stock and load import](examples/m2-stock.txt)
  passed Python and Lua round trips. Follow the [client checks](README.md#items-and-load-conditions)
  in the item section before qualifying actual rendering.
- [x] Share a typed icon text style across `countdown` (aura and cooldown
  timers) and `count_text` (inventory quantities). Support independent font,
  size, colour, opacity, outline, shadow, anchor, offsets, alignment,
  rotation and visibility. Keep the native tokens and formatters under
  editor control and limit `red_below` to aura countdowns.
- [x] Expose these styles in discovery, scoped design schemas and review.
  Apply per-member edits together through `Revise`. Cover the four-icon
  consumables case at 10 px, mixed groups, partial updates, count rebinding,
  undo, redo and decoded re-imports in `tests/test_text_styles.py`.
- [x] Give `style_all.text` a shared style for timers and existing quantities.
  Keep explicit `countdown` and `count_text` overrides independent. Two live
  DeepSeek runs of “change the text size on each icon to be 10” produced
  all eight 10 px font sizes. Replay with
  `pytest tests/test_text_styles.py -k each_icons --m1-live -s`.
- [x] Replay the [two-turn font and colour regression](tests/test_text_styles.py)
  on the same four-icon, 10 px HUD. First apply Arial Narrow and gold to all
  eight text layers. Then change only the four countdowns to cyan. Check
  the second turn sees the approved styles, compare both decoded exports
  field by field and verify re-import, undo and redo. Run
  `pytest tests/test_text_styles.py -k group_font_then_countdown_colour`
  offline or add `--m1-live -s` to run both turns through DeepSeek.
- [x] Verify both styled layers survive pinned ForeverAuras Lua import and
  re-export on item and equipment slot icons. Include both styles in
  automatically drafted regression checks.
- [ ] In the client, verify both text layers with installed SharedMedia
  fonts, zero stock, active and expired cooldowns and combat transitions.
  Check that the custom timer replaces the default digits without duplication.
- [ ] Verify readiness independently of stock and eligibility before
  exposing item-ready mode. Qualify ready
  glow, remaining-time glow, colour changes and alerts independently.
- [x] Show the source and any restrictions in the summary and review. Cover
  standalone icons, mixed HUDs, scoped edits, layout retention, copy, undo,
  redo and re-import. Preserve unrelated displays and their identities.
- [x] Change an item or slot timer in place with `Edit.source`. On item
  swaps, rebind a matching bag count and preserve independent counts and
  activation filters. Keep exact item matches independent of spell lookups.
- [x] Combine member edits and additions with `Revise`. Check each target
  before committing a single reviewed revision. `test_revise.py` covers the
  [four new items](examples/m2-consumables.txt) and
  [append-only alternative](examples/m2-major-consumables.txt), including
  the distinction between Healthstone and Create Healthstone. Verify all
  four inventory quantities and shared cooldown behaviour in the client.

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

- [x] Add fixtures, compiler and rejection tests, decoded export comparisons,
  pinned Lua checks and live chat cases for each source. In a separate
  two-turn live check, the model asked for clarification on “a timer for
  my trinket”, then exported slot 13 after the player chose the upper slot.
  The [five-icon import](examples/m2-items.txt) passed Python and Lua
  round trips. It shows Diamond Flask, the upper trinket slot with 20% zoom
  and a cooldown edge, Major Healing Potion, Major Mana Potion and Heavy
  Runecloth Bandage. Swap trinkets to compare the first two icons. Use a
  potion to compare the next two. The last tracks only the item timer.
- [ ] Test each source before, during and after combat on the target build.
  Record display, readable time, ready state, count and conditional alerts
  separately. Verify shared cooldowns and ignore global-cooldown-only changes.
- [ ] Complete this priority when the supported combinations round-trip and
  pass their in-game checks. Document client-dependent limitations. Withhold
  unverified controls and explain unsupported requests before any compromise.

### 3. Expand the object model to bars and standalone text

- [x] Extend the builder catalogue with native progress bars showing remaining
  or elapsed time, four directions and colour. Let standalone text show
  remaining time or the source name with size, colour and positioning.
  Share the typed settings across active auras, spell, item and slot timers.
- [x] Extend the compiler, capability descriptions, validation, summaries and
  change review for each type. Keep language interpretation with the model
  and compatibility rules in the engine.
- [x] Support mixed HUDs of icons, bars and text. Let players add, arrange
  and edit members while preserving unrelated settings and identities.
- [x] Prove the workflow with a [mixed HUD fixture](examples/m2-mixed.txt). Create it in one reviewed
  revision, edit a bar and a text display, undo and redo, then compare the
  decoded export with the approved changes.
- [x] Keep edge gaps on rows and columns of unequal sizes and on reorder
  with a remembered layout. Use compact grid rows. Keep expiry glow off
  on new designs unless requested. Keep existing recipe and imported effects.
  The [mixed case](tests/reviewed/mixed-displays.json) passed 10/10 fresh
  live turns with the stricter checks. All 74 tests in the live-enabled
  discovery, qualification, HUD and reviewed-case run passed. Browser
  checks covered creation, edits and reload at 375 and 1280 px.
- [ ] In game, verify text bounds, refresh, expiry and direction with
  readable and combat-restricted timers. Check the Druid example and
  Paladin spell and item timers. Compare any re-export with the source.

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
  agreement before substituting red digits for an unsupported conditional icon tint.
  Verify the exported colour rule targets the countdown subregion only.
  The standing prompt stayed at `48292ffc7adb`. An initial run exposed an
  unsolicited warning in A02 and a failed group label edit. With the warning
  default and member controls exposed, all 20 qualification cases and 8 HUD
  comparisons passed. The 48 live responses used 132,625 tokens and
  USD 0.002980. Both the sound alternative and direct tint question described
  red countdown digits. The offline suite passed 285 tests.
- [x] Keep clarification open-ended on a blank draft with only partial
  spell matches. C05 previously offered Blade Flurry or unrelated trinket
  buttons for an unknown proc. Keep all reviewed design options available
  for a proposal. A model validation error now records an invalid outcome
  separately from a provider outage. Allow an explanation of up to 1,200
  characters. Eight live sound probes passed, including two explanations
  above the former 550-character limit.
- [x] Explicitly identify unsupported features in turn metadata and the
  proposal schema. During qualification the model occasionally offered
  just the glow in A03, or returned an unchanged edit in EX without
  discussing the sound. Both scenarios asked for agreement in 10/10
  additional live attempts each after the schema update. Keep both in
  qualification. The standing instructions stayed at `35dd1772f765`.
- [x] Retain resolved choices, selected scope and outstanding requests across
  longer conversations and reloads. Test follow-ups after earlier messages
  have left the short conversation history. Keep one open request, its
  first and five newest clarification pairs and its current question,
  bounded by the context limit. Keep previous review text out of the
  model window. Scope answer buttons by question, revision and member.
  Expire discarded edit permissions and track selected display identity through
  reorder, undo and redo. See [continuity tests](tests/test_continuity.py).
- [x] On a correctable validation failure, give the model safe diagnostics
  and allow at most one repair within the turn's time and spending limits.
  Revalidate the entire design. Ask the player about intent or compromises.
  Discovery and repair share a single optional follow-up and the 45-second
  deadline. Restrict correction proposals to the original action and target.
  Keep clarification open-ended during repair and flag attempts in telemetry.
- [x] Test successful repair, repeated failure, stale revisions, timeouts
  and exhausted allowance. Preserve the last valid export and prevent
  duplicate charges or partial commits. [Repair tests](tests/test_repair.py)
  exercise a rejected model response and an incompatible typed design.
  Settle known usage together and keep uncertain usage reserved.

Live qualification exposed an accidental switch from Rejuvenation to a
slot timer during a position edit. Identify a populated draft as an edit
and describe creation on that draft as a replacement. An early repair
also attributed the model's incompatible visibility choice to the player.
Separate the rejected typed design from the request and expose the
visibility rules in the tool schema. The general instructions stayed at
`35dd1772f765`. The full offline run passed 530 tests with eight live-only
skips. All 77 tests in the live-enabled run passed. The expiry follow-up
and [three scripted follow-ups](tests/test_followup_live.py) passed three
more live runs each. All six LangSmith cases passed without a repair.

Repeat the paid suite with the configured provider key.

```sh
uv run pytest tests/test_discovery.py tests/test_qualification.py tests/test_hud_live.py tests/test_reviewed_cases.py tests/test_followup_live.py --m1-live --hud-live
```

### 5. Expand spell and item knowledge and conversion coverage

- [x] Replace the hand-maintained item list with FrameCraft format 1.
  The local `wowf 1.60.1.71542` snapshot contains 24,589 item IDs and
  32,104 spell IDs. Keep same-name variants separate. Preserve FA's
  verified rank families and exact ID entry when the index is absent.
- [x] Offer `search_game` for up to six terms per turn, sharing the
  existing discovery allowance. Scope new item and spell keys to the
  results actually returned. Test a mixed item and aura proposal with
  overlapping names through review and decoded export. Use a small
  synthetic client snapshot in CI and exclude real client data from Git.
- [x] Provide a [patch refresh command](tools/refresh_game_data.py) using
  pinned TACTTool and DBC2CSV releases. Check the installed build and
  hotfix cache, validate a staged index and replace the snapshot atomically.
  Re-extracted both tables on build 71542 and compared shared ID labels.
- [x] Run the suite with the full FrameCraft snapshot. All 626 offline tests
  passed and eight opt-in tests skipped. Shadowfang (item 1482) now has
  explicit coverage against accidental partial spell matches.
  Checked item creation, source editing and separate stock counts in
  headless Chrome at 375 and 1280 pixels.
- [x] Give each `search_game` query an item or spell type. Interleave the
  results in a single bounded call. Rank close spellings before partial
  names and suggest the lowest item ID per name by default. Let the model
  request variants and preserve exact IDs. Keep the existing spell ID in
  cooldown edit context and offer verified rank families as single keys.
- [x] Separate `aura_type` (buff or debuff) from `unit` (player or target)
  in the schema, picker, review and exported FA trigger. Preserve both
  through re-import and follow-up edits. Limit player debuffs by ID to
  active visibility, block combat-only loads and explain client matching limits.
  Verified the picker in headless Chrome at 375 and 1280 pixels.
- [x] Extract `SpellMisc` on patch refresh. The local build marks 1,125
  indexed spells as debuffs. Constrain flagged IDs in the model schema
  and compiler. Keep both choices for unmarked spells. Support plain
  FrameCraft snapshots and optional same-build enrichment.
- [x] Qualify live searches against the hosted provider. Check returned
  hits and decoded exports for Whipper Root Tuber, Mighty Rage, Forbearance
  and a mixed Dark Rune and Forbearance HUD. Replay the four-consumable
  revision with bag counts, including a spelling variation and the default
  Healthstone. Cover unknown effects and explicit variants separately.
  The offline run passed 691 tests with 12 opt-in skips. The combined
  `--m1-live --hud-live` selection passed 109 tests. The four new live
  cases verify that the model called `search_game` and used returned IDs.
  The spell picker also passed structured append checks at both widths.
- [x] Reproduce the five-icon Recently Bandaged troubleshooting case.
  Project both exact IDs, actual load filters and caster. Distinguish
  identity filtering from visibility and loading. Discard answer buttons
  whose proposed operations would produce no reviewable change.
  In `wowf 1.60.1.71542`, `Blizzard_AuraContainerUtil.lua` (8187494)
  checks `CanApplyIdentityCandidateFilters` for harmful auras on friendly
  units regardless of combat. `DoesAuraPassCandidateFilters` rejects
  an include list when the check fails. `NeverSecret` spells are exempt.
  Match this against `BlizzardAuraDisplay.lua` (`RawCandidateFilters`)
  and `SecretAuraSingle.lua` (`ValidateSingle`) on client or FA updates.
- [x] Compare three player debuff filters side by side in game for
  Recently Bandaged. The tester saw the unfiltered icon and the icon
  filtered by 60 seconds total duration. The exact ID icon (11196 or
  1305047) stayed hidden. This result establishes which filters displayed
  in this test. It does not establish either spell's secrecy classification.
- [x] Expose the native Total Duration filter as `duration_aura` for
  creation and `match_by_duration` for edits. Support positive seconds
  with `=`, `<=` and `>=` on active buffs and debuffs. Keep remaining-time
  effects independent. Surface the loss of identity and risk of unrelated
  matches during review. Verify re-import, follow-up edits, undo and redo.
  Live synthetic checks covered a 27-second buff and the five-icon
  workaround. The model can discover the alternative without a spell lookup.
- [x] Join client spell IDs to total durations during refresh and same-build
  enrichment. Supply seconds to game search and the model's selected aura.
  Offer one unambiguous timed value, keep indefinite variants separate
  and leave unresolved or varying times to observation. Verify a proposal
  from a synthetic HUD without the player supplying any seconds.
- [x] Extract aura secrecy flags separately from cast and cooldown flags.
  Supply them to spell search, exact IDs, rank families and the selected
  aura. Offer a known duration alongside exact matching for player debuffs
  without a unanimous `NeverSecret` flag. Preserve the user's choice.
  In `wowf 1.60.1.71542` only diagnostic spells carry explicit aura bits.
  Both Recently Bandaged IDs are unmarked.
- [x] Expose the six native dispel types and 16 aura flags supported on
  player and target units. Allow inclusion, exclusion, unrestricted flags
  and clearing the property filters. Keep own casts separate. Combine
  properties with exact spell or duration matching on creation and edits.
  Check buff and debuff applicability and protect unrelated HUD members.
- [x] Enrich spell search and duration suggestions with shared client
  hints from `SpellCategories` and `SpellMisc`. In `wowf 1.60.1.71542`
  2,747 searchable spell IDs have a known dispel type and 410 have flag hints.
  Both Recently Bandaged IDs lack extra filter evidence. Leave missing
  properties unrestricted. Keep the live Toxic Contagion case for
  60-second Disease matching.
- [x] Verify combined filters through the pinned Lua harness, including
  Enrage's empty key, false flag values, native caster preservation
  and the exact-ID marker normalized during FA migration.
- [x] Add the read-only [competing aura lookup](docs/items.md#competing-auras)
  within the existing one-lookup and 2,048-byte limits. Compare indexed
  fixed durations using FA tolerances. Count other IDs by dispel type
  and known flags, keep unknowns, and require confirmation of uncertain
  properties before exclusion. Keep examples out of the spell allowlist.
  On `wowf 1.60.1.71542` Recently Bandaged has 55 other explicitly
  marked debuff IDs in range. Excluding 17 Curse and two Disease IDs
  is conditional on checking the intended debuff in game.
- [ ] Verify the [dispel and flag hints](docs/items.md#dispel-types-and-aura-flags)
  against live auras, including typed and untyped effects, Bleed and
  Enrage. Check a boss debuff and non-cancelable and non-stealable buffs.
  Compare same-duration effects with and without the extra filters.
- [ ] Compare the [aura secrecy flags](docs/items.md#aura-secrecy) with live
  `C_Secrets.GetSpellAuraSecrecy` results on the supported client.
  Recheck the two diagnostic bits when updating the client.
- [ ] Verify simultaneous effects, unrelated matching debuffs, variable
  durations, comparison boundaries and expiry in game. Check the actual
  rendered icon, bar and text on the supported client.
- [ ] Verify player debuff display and expiry in game before, during and
  after combat. Check a friendly target buff and both caster settings.
  Keep unmarked spells and item-to-effect links subject to verification.
- [ ] On game patches, refresh the snapshot, compare ID and name changes
  and repeat item, spell and in-game checks. Evaluate additional client
  tables for item use effects, proc links and shared cooldown categories.
  Verify the relationships before exposing them as model choices.
- [x] Separate Judgement cast ID 20271 from its seven named target effects.
  `Aura.effect` and the picker can narrow the single icon to one pinned
  effect, or leave the full set in place. Verify all 14 effect and caster
  combinations against the pinned Lua name tables. Keep explicit IDs exact.
  The [Wisdom example](examples/m2-judgement-wisdom.txt) passed import,
  resize and separate-copy checks. Check lasting effects in game.
- [ ] Extend verified cast mappings beyond Judgement. Confirm learned ranks
  and ambiguous IDs on the target build. Cooldown Manager supplies linked
  spells, displayed state, categories and overrides at runtime. Verify
  specific entries on the client before exposing them as static choices.
- [ ] Expand item and effect coverage beyond the first verified set. Assess
  imported item and equipment-slot cooldowns for conversion while preserving
  the distinction between a fixed item and a slot.
- [x] Convert supported WeakAuras 5.x player spell timers, standalone or
  grouped, with explicit rebuild approval. Preserve the numeric spell ID,
  automatic tracking, three show modes, dimensions, offsets and supported
  load flags. Check [synthetic input](examples/wa-classic-spell-timers.txt)
  and [converted group](examples/m2-spell-timers.txt). Cover mixed groups,
  dependent omissions, losses, missing IDs and unsupported trigger options.
- [x] Include client checks in inspection and export for spell cooldowns,
  the older Aura trigger, Judgement effects and Cooldown Manager entries.
  Verify the converted copy through the worker and pinned Lua harness.
  Desktop and narrow browser checks at 1280 and 375 px covered a single
  conversion and a group conversion with one explicit omission.
- [ ] Import the converted timers on Paladin. Check the learned rank,
  global cooldown, ready state and visibility in and out of combat.
  Confirm which named Judgements apply lasting target debuffs, and
  compare own-only and any-caster behaviour on target swaps.

The spell conversion checks use [WeakAuras 5.22.1 Prototypes.lua](https://github.com/WeakAuras/WeakAuras2/blob/5.22.1/WeakAuras/Prototypes.lua#L5293)
(SHA-256 `96848395bf7b846d5110802218aeaa21ff95ede97afe07bc3f60458301e620d8`)
and [pinned ForeverAuras Prototypes.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/Prototypes.lua#L4565).
Each uses automatic tracking by default. ForeverAuras also handles restricted
timer data and can show spell identity without an active countdown.

### 6. Run comprehensive live and in-game qualification

#### Turn real traffic into reviewed regressions

- [x] Retain “superior health potion” verbatim in the synthetic
  [consumable edit](tests/reviewed/consumable-revision.json). Expect
  Superior Healing Potion ID 3928 and its own count. Keep the strict
  immediate proposal check even when a provider asks for clarification.
- [x] Promote the [Judgement effect and cast case](tests/reviewed/judgement-effect-and-cast.json)
  after ten correct live exports. In the eight-case LangSmith run
  `AuraGoblin-regression-1a9ab640` both the Judgement and consumable cases
  passed. The trinket load case asked for clarification, giving 7/8.
  The offline run passed 681 tests with eight live-only skips. The pinned
  Lua harness, TypeScript build, Ruff and strict Pyright passed.

- [x] Implement [the review workflow](docs/traces.md) based on
  [From production traffic to regression tests](https://spencerclark.dev/blog/real-traffic-to-regression-tests/).
  Link turn metadata and optional issue reports. Export OTLP spans only
  when configured. Keep text out of OTLP. Collect one message for
  local review only with explicit consent. Expire the local copy with the draft.
  Count reports from all active sessions with `uv run python -m aura_goblin.traces stats`,
  including reports from players who kept their messages private.
- [x] Prioritise reported and failed examples alongside random controls.
  Collect an anonymised request and expected outcome before revealing the
  result. Require human review and explicit checks on the approved export.
- [x] Promote a capability after ten successful live attempts. Rejuvenation
  and the zoom/edge example both passed 10/10 on the initial builder.
  The [item versus spell case](tests/reviewed/item-versus-spell.json)
  reproduced a failure from the live tests. Its two-member export passed
  ten live attempts with the explicit source types and joined the suite.
  Replay reviewed cases offline in CI and on demand against the live model.
- [x] Check stock, visibility and load filters independently in decoded
  exports. [Potion counts](tests/reviewed/potion-stock.json) passed 10/10.
  The [slot and load case](tests/reviewed/trinket-load.json) initially
  passed 8/10. The model twice added an unwanted minimum of one. Expose
  the zero-inclusive display field before the optional visibility filter
  and show both defaults in the blank workspace. The case passed 10/10
  after the change. Both are synthetic regression cases.
- [x] Trace assisted turns by default in the loopback development launcher
  when a LangSmith key is present. Include model prompts, scoped tool schemas,
  tool calls, responses, repairs and usage. Keep the shared server opt-in
  per turn, including metadata and reports. Exclude earlier chat from shared
  prompt copies and clear queued payloads after delivery.
- [x] Use [LangSmith EU](docs/langsmith.md) for native runs, feedback,
  datasets, splits and experiments. Browser verification confirmed automatic delivery
  and a linked `player_report`. Separate verification traffic from live runs.
  Allow reviewed cloud cases to be edited and evaluated independently
  of the local files. Six synthetic examples passed 6/6 in the hosted experiment.
  The full offline run passed 499 tests with eight live-only skips. Pinned
  Lua checks, catalogue regeneration, type checks and browser builds passed.
- [x] Support follow-up evaluations from a synthetic `starter` design. Bind
  approval to the request and the starter, build the initial draft locally,
  and score the decoded export after one assisted revision. The
  [consumable case](tests/reviewed/consumable-revision.json) initially
  reached 9/10 twice. An exact name now supplies the default item rank.
  The case passed 10/10 and joined the LangSmith regression split. All
  seven hosted cases passed without repair in `AuraGoblin-regression-8f22139b`.
- [x] Describe how item cooldown visibility combines with activation filters
  after a live mana potion case lost off-cooldown visibility. The stock
  case passed 10/10 on retest. The consumable revision produced nine correct
  drafts and one clarification in another ten runs. Keep the immediate
  proposal assertion to detect that variation. All seven cases passed in
  `AuraGoblin-regression-93817236`.
- [x] Remove unreachable tool definitions after scoping each turn. Supply
  typed examples from exact item names and a default source for a single
  match. All seven hosted cases passed in `AuraGoblin-regression-b0c4fe16`.
  A separate ten-run edit check still returned one question. Retain the
  strict test and monitor how often users need a second turn.
- [x] Mark time-threshold icon tint unsupported alongside sound and custom code.
  A live qualification run proposed red countdown digits without agreement
  to the substitution. The existing test checks that agreement comes first.
- [x] Count an initial response and its validation repair as one billed turn
  in qualification. Retain the two-request limit and compare the token sum
  and rounded combined cost to the stored charge. A synthetic two-response
  test checks that rounding occurs once. The hosted regression experiment
  `AuraGoblin-regression-d88083eb` passed 7/7 without a repair.
- [x] Make [AuraGoblin reviewed](docs/langsmith.md) the sole source of
  approved cases. Keep synthetic replies and lookup terms in example
  metadata. Migrated eight existing regressions after checking the inputs,
  reference outputs and offline replays. Generate a one-way snapshot for
  offline CI. Validate the digest and reject stale or unapproved examples.
- [x] Scan LangSmith for `player_report` feedback in batches or with a
  bounded watcher. Draft a synthetic request, starting design and scripted
  response independently of the reported answer. Derive editable assertions
  from isolated decoded exports. Write validated drafts directly to the
  private LangSmith dataset under `draft`. Preserve edits across repeat scans.
- [x] Move the item discovery, duration choice and countdown font cases to
  LangSmith. Verify the three hosted replays and regenerate CI after promotion.
- [x] Let reviewers save edits in `draft` and approve by moving to `capability`
  in the UI. Check the previous version and replay the approved case before
  evaluation. Block later edits, mixed splits and direct promotion to
  `regression`. Keep the operator CLI as an alternative.
- [x] Bind approval to the entire case. Run ten fresh attempts in a hosted
  experiment before promoting the same example. Reject missing or duplicate
  results, failed checks and edits during the experiment. Reviewed edits
  return to capability. The live consumable revision passed in
  `AuraGoblin-regression-acbfc88a`.
- [x] [Automate promotion](docs/langsmith.md#promote-and-refresh-ci) in a separate
  local worker. Poll the pinned dataset every minute. Reserve one named
  experiment per approved version before spending. Recheck the version after
  ten live conversations and promote on 10/10. Leave failed or interrupted
  attempts in `capability` for fresh review. Reconcile the offline snapshot
  even after a restart. Test duplicate workers, stale approvals, retries and
  local edits. Keep Git review and commits manual.
- [ ] Set project access and retention before public traffic. Review
  real examples before adding anonymised scenarios to the synthetic suite.
  Establish a repeated live baseline before setting release thresholds.

#### Release checks

After the inventory and load changes, the offline run passed 427 tests
and skipped eight opt-in HUD cases. The live-enabled run passed 73 tests,
including 21 qualification scenarios, eight HUD comparisons and all five
promoted cases. The 29 qualification turns used 127,695 tokens and
USD 0.002615724. Desktop and mobile browser checks covered creating,
reloading and clearing a count and individual load conditions. These
checks do not cover in-game rendering.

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
