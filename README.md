# AuraGoblin

AuraGoblin will help players create, edit and convert ForeverAuras in plain English.
The offline Python 3.14 engine passed M0 with three in-game exports. See the
[specification](auragoblin-spec.md) and [delivery plan](PLAN.md).

## Try the offline spike

Install uv, then run these commands from the repository root. No game installation,
model credentials or network access to an inference provider is required.

```sh
uv sync --locked
uv run python -m aura_goblin druid
uv run python -m aura_goblin paladin | uv run python -m aura_goblin inspect
```

The Druid command prints a fresh Rejuvenation import string. The pipeline
prints the Paladin group's display metadata. To inspect a fixture in PowerShell, run
`Get-Content -Raw tests/fixtures/nested.txt | uv run python -m aura_goblin inspect`.
Inspection reads standard input locally and treats embedded Lua as data.
It checks structure only. It cannot certify the safety or behaviour of an aura.

The codec accepts printable `!WA:2!` and `!FA:2!` displays with transmission 1421
or 2000 and internal versions up to 94. It keeps a frozen original and infers flat
group links in the display summary. Limits are 256 KiB pasted, 2 MiB inflated,
100 displays, 64 table levels and 100,000 entries. Unsupported values include
shared or cyclic tables, non-UTF-8 strings, non-finite numbers, explicit nil and
keys other than strings or numbers. There is no public upload endpoint.

## Developer checks

```sh
uv sync --locked
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
uv run python tools/reference.py --fetch
```

The last command downloads nine pinned, digest-checked files to the ignored
`.reference/` directory. Run `uv run python tools/reference.py` for subsequent
offline checks. Missing or changed references fail this check. The ordinary
pytest suite uses the checked-in fixtures without fetching anything.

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
