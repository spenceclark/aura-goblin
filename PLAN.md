# AuraGoblin implementation plan

The [product spec](auragoblin-spec.md) defines acceptance. Keep the engine usable without
a web server, a model account or a game installation.

**In-game testing uses Paladin and Druid only.** Use Paladin for seals, target
Judgements and groups. Use Druid for the self-cast Rejuvenation timer and glow.
Use each class to check that the other class's auras stay unloaded.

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

- Use Druid Rejuvenation for the creation conversation and a Paladin Seal icon
  for the single-icon edit. Add verified recipes to a versioned compatibility pack.
  Add typed operations,
  idempotent glow selection, code detection, scoped diffs and export checks.
- Add isolated import workers and owned SQLite sessions with atomic revision checks,
  undo/redo, pending choices and retry deduplication.
- Build the FastAPI and TypeScript workspace. Exercise the conversation with a fake
  agent first. Reserve usage and spend before enabling any paid turns.
- Qualify one explicit DeepSeek model through OpenRouter. Run A01–A03, A07–A10
  and verify browser creation and editing with in-game re-exports.

## M2 • Groups and conversion

Implement scoped group edits, reference-safe copies, tested schema migrations and
per-child conversion findings. Require approval for each omission. Run A04–A06
and verify the surviving children of a mixed group in game.

## M3 • Public demo

Check expiry, deletion, privacy, throttling, spend limits and provider outages.
Publish the tested compatibility matrix, operator guide and container after
the full acceptance suite, game checks, budgeted model evaluation and licence review.
