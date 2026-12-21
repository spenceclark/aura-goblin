# Local game data

AuraGoblin reads FrameCraft's format-1 `gamedata.json.gz`. The default
location is `.local/gamedata.json.gz` relative to the server working
directory. Set `AURAGOBLIN_GAME_DATA` to use a different file. Each server
process keeps one snapshot until restarted. The editor works without a
snapshot for exact IDs, slot timers and pinned ForeverAuras spell families.

## Refresh after a patch

Run the Forever client once so `DBCache.bin` contains the latest hotfixes.
Close the client, then run from the AuraGoblin root on Windows x64 with
the .NET 10 runtime.

```powershell
uv run python tools/refresh_game_data.py
```

The command uses `WOW_ROOT` or `D:\Blizzard\World of Warcraft`. Override
it with `--wow`. The region defaults to `eu` and the locale to `enUS`.
Use the installation root containing `.build.info` and `Data`. A compatible
English build is required for the current name index.

1. The script reads the active `wowf` build and CDN keys. It caches
   [TACTTool](https://github.com/wowdev/TACTSharp/releases/tag/0.3.0-alpha1)
   and [DBC2CSV](https://github.com/Marlamin/DBC2CSV/releases/tag/v1.0.11)
   under `.local/game-tools` after checking the pinned archive digests.
   Use `--install-tools` to perform only this step. Refresh needs network
   access for client and table metadata. Runtime searches are local.
2. TACTTool extracts `ItemSparse.db2` (1572924), `SpellName.db2`
   (1990283), [SpellMisc](https://main.trinitycore.net/d0/d5e/structspellmiscmeta)
   (1003144), [SpellDuration](https://github.com/wowdev/WoWDBDefs/blob/3a665b45bd8176d572743e7d04a2faf6f18ee8f8/definitions/SpellDuration.dbd)
   (1137828) and [SpellCategories](https://main.trinitycore.net/df/db3/dbfilesclientlist_8h_source)
   (1139939). The pinned converter lacks layout `4FDF0951`, so the script
   adds that definition to a temporary copy for the extraction.
   DBC2CSV applies `_forever_\Cache\ADB\enUS\DBCache.bin`.
   The builder groups the English names with their IDs, filters placeholder
   and monster entries, and retains distinct IDs that share a name.
3. The script checks the tables, the build and the staged file before
   replacing the active snapshot. It prints the build, fingerprint and
   ID counts. Failed refreshes preserve the existing file. To compare
   before replacing, use `--output .local/candidate.json.gz`.
4. Restart the editor. Search for a known item and verify its name and ID.
   Point `AURAGOBLIN_GAME_DATA` at the candidate and run `uv run pytest`
   to exercise the full client data. Default offline tests use a small fixture.

## Other inputs

Copy an existing FrameCraft file, or build from exported English CSV tables.
The two commands below are alternatives.

```powershell
uv run python tools/refresh_game_data.py --from-framecraft "E:\Code\FrameCraft\.framecraft\gamedata.json.gz"
uv run python tools/refresh_game_data.py --csv "D:\db2" --build "wowf 1.60.1.71542"
```

Add `--with-attributes` to the FrameCraft command to enrich the local copy
with spell flags and durations from the same installed build. Without
that switch the import reads only the snapshot. CSV imports accept an
optional `SpellMisc.csv` alongside `ItemSparse.csv` and `SpellName.csv`.
Add `SpellDuration.csv` alongside `SpellMisc.csv` for duration lookup.
Add `SpellCategories.csv` for dispel categories.
Keep client files out of Git.

The optional `debuff_ids` list comes from rows with `DifficultyID` zero and
the [SPELL_ATTR0_AURA_IS_DEBUFF bit](https://trinitycore.net/de/d0a/shareddefines_8h)
(`0x04000000`) in `Attributes[0]`. When every ID for a candidate has this
flag, the aura schema permits only `debuff`. Missing flags leave the filter
open. The attribute does not identify a cast's resulting effect.

## Dispel types and aura flags

An aura flag tests one property of the live effect. Set it to `true`
to require it, `false` to exclude it, or omit it to ignore that property.
All specified flags apply to the same aura. Keep `caster: "mine"`
separate when you want only your own casts.

| Flag | Applies to | What a true value requires |
| --- | --- | --- |
| `isFromPlayerOrPlayerPet` | Both | Any player or player pet cast it |
| `canApplyAura` | Both | Your character can apply the effect |
| `RAID` | Both | You can apply the buff or dispel the debuff |
| `RAID_IN_COMBAT` | Both | Blizzard marks it for raid frames in combat |
| `RAID_PLAYER_DISPELLABLE` | Both | A group member can remove it |
| `DISPELLABLE` | Both | It can be dispelled, purged or stolen regardless of group abilities |
| `CROWD_CONTROL` | Debuff | It causes crowd control, such as a stun or fear |
| `isBossAura` | Debuff | Blizzard marks it as a boss effect |
| `isRoleAura` | Debuff | Blizzard marks it as relevant to your role |
| `isBossOrRoleAura` | Debuff | It satisfies either the boss or role check |
| `isPriorityAura` | Debuff | Blizzard classifies it as high priority |
| `CANCELABLE` | Buff | You can cancel it |
| `isStealable` | Buff | It can be stolen |
| `EXTERNAL_DEFENSIVE` | Buff | Blizzard classifies it as an external defensive |
| `BIG_DEFENSIVE` | Buff | Blizzard classifies it as a major defensive |
| `IMPORTANT` | Buff | Blizzard marks it as important |

The pinned `BlizzardAuraDisplay.lua` defines these keys in `nativeFilters`
and `booleanFilters` and their scope in `FilterApplies`. Two additional
flags apply only to nameplates, outside the current player and target
schema. For more on the [client's filter strings](https://elvui.dev/en/guides/aura-filters-modern/),
see the filter reference for Retail and Forever.

Spell searches include `dispel_type` and `aura_flags` when supported by
client data. Treat them as hints when choosing native aura filters. An
effect may use a different ID from its cast. Each hint requires a default
row and agreement across difficulty variants and across all selected IDs.

The optional `spell_dispel_types` map reads `SpellCategories.DispelType`.
On `wowf 1.60.1.71542`, `SpellDispelType` (1137829) and the
[dispel enum](https://github.com/TrinityCore/TrinityCore/blob/master/src/server/game/Miscellaneous/SharedDefines.h)
identify Magic (1), Curse (2), Disease (3), Poison (4) and Enrage
(9, called Frenzy in this build). A zero category appears as `none`,
which is informational only. Missing or unsupported categories stay
unknown. Bleed is a separate spell mechanic (15) on this build. A
zero category with that mechanic leaves the dispel hint unknown until
the in-game aura's dispel name can be checked.

The optional `spell_aura_flags` map uses explicit
[spell attributes](https://github.com/TrinityCore/TrinityCore/blob/master/src/server/game/Miscellaneous/SharedDefines.h)
from `SpellMisc`. Each bit supplies one possible filter value.

| Client attribute | Suggested flag | Applies to |
| --- | --- | --- |
| `Attributes[8] & 0x40000000` | `isBossAura=true` | Debuffs |
| `Attributes[4] & 0x00000040` | `isStealable=false` | Buffs |
| `Attributes[0] & 0x80000000` | `CANCELABLE=false` | Buffs |

Unset bits leave the corresponding flag unknown. The client determines
caster, role, raid context and current dispel ability in game. Don't infer
these flags from a spell's school or category. A duration and matching
flags may still select unrelated auras.

## Aura secrecy

The optional `spell_aura_secrecy` map reads `SpellMisc.Attributes[15]`.
The local `wowf 1.60.1.71542` diagnostic spells identify the two aura
bits. Spell 1283888 has `0x04000000` (NeverSecret) and 1283894 has
`0x02000000` (AlwaysSecret). The cast and cooldown test spells use
different bits. Recheck the diagnostic spells when upgrading clients.

The lookup field `aura_secrecy_flag` is `unmarked` when both bits are
clear. Missing columns, absent default rows, contradictory bits or
conflicting difficulties leave the flag unknown. A family only reports
`NeverSecret` if every ID carries the flag. The game makes the final
decision through [C_Secrets.GetSpellAuraSecrecy](https://warcraft.wiki.gg/wiki/API_C_Secrets.GetSpellAuraSecrecy).
An unmarked spell may still work in game.

For player debuffs without a confirmed exemption, the assistant can
offer a duration filter during creation. Exact IDs remain available.
The two filters are alternatives. ForeverAuras cannot automatically
switch to the duration filter when an ID fails to match.

## Spell durations

The optional `spell_durations_ms` map joins `SpellMisc.DurationIndex`
to `SpellDuration.ID` for each default spell row. A positive fixed value
is stored in milliseconds. An indefinite duration is marked `indefinite`.
Level or resource scaling, differing minimum or maximum duration and
conflicting difficulty or PvP values are marked `variable`. Instant spells
and unavailable durations have no fixed value.

Search results expose `base_duration_seconds` or `duration_kind`. A selected
spell filter can suggest the one fixed duration shared by its timed IDs.
An indefinite variant contributes no timer. Conflicting fixed durations,
unknown values or variable durations suppress the suggestion. A player's
observed duration takes precedence over the base value. The alternative
still needs review because it removes spell matching.

## Competing auras

`compare_auras` is a read-only lookup for possible false positives.
It accepts an exact spell name or numeric ID, the current selection,
or a total duration and aura type. An explicit name compares all IDs
with that name. Use one numeric ID to keep other same-name IDs in the
pool. Conflicting or variable base times need a specific ID or an
observed duration. An explicit number of seconds uses equality.

With no spell argument the lookup uses the selected icon, including its
dispel and flag filters. Without an ID, a duration icon may count its
intended effect. The comparison follows the pinned FA duration gates.
Equality allows half a second each way, `>=` starts half a second
early and `<=` allows 0.05 seconds above the threshold. Only indexed
fixed base durations are compared. Actual durations can differ.

Debuff counts use explicit harmful flags. The buff pool consists of
unclassified spells and can include other effects. Counts refer to
spell IDs. A spell contributes to one dispel category and can have
several flags. Known conflicts with selected filters are removed once,
and unknown values remain possible. Missing flags and zero dispel
categories cannot justify an exclusion. Examples are illustrative and
grant no additional spell keys. The lookup does not evaluate combat,
caster, difficulty or encounter availability.

## What the model sees

The model initially sees exact item names and whole spell names from FA's
rank list that occur in the request. Individual words like “track” and
“health” do not suggest unrelated spells. The model sees a player-supplied
numeric ID as a possible item or spell. Either can be tracked directly
even if the local client index has no record for that ID.
Once per turn the model may request FA metadata, compare auras, or use `search_game` with
`use` specifying the source for each query. A mixed batch accepts up to
six names, fragments or numeric IDs. The model receives at most 12 hits and 2,048
bytes. An item hit carries `item_id` and a spell hit carries `spell` with
an `id/<number>` key. A named spell lookup also returns matching verified
FA rank families ahead of individual ranks. A numeric lookup stays exact.
The current display can supply a family option when its ID identifies one
verified family. A shared name alone never creates a new rank relationship.
An `aura_family` query searches the pinned FA rank
list for shared words and returns family keys such as `druid/Regrowth`.
This query works without the optional client index. A search only authorizes
the hits returned in that turn. The model never receives the entire database.

The browser queries `/catalogue/game?kind=item&q=Healthstone` for up to
24 matches. In **Customize**, choose an item for the timer or its count.
Each selection displays its own ID. Search checks IDs and exact names first.
It offers close spellings and partial matches. For items it also recognises
simple plurals and one changed word ending in a phrase with another matching
word. For example, “major health potion” can suggest Major Healing Potion.
These suggestions are available only through search. By default the model
gets the lowest item ID per matching name, with no rank or quality inference.
It can request `item_variants=true` or search by ID. The picker shows the
variants directly. Spells keep their separate IDs even with identical names.

## Improved Healthstones

The picker shows the base ID and matching variants. A stone made with the
Improved Healthstone talent has the same English name and a different ID.
Use the exact item ID for the creator's talent rank. The links point to
ClassicDB except for 19006, which uses Keldurn's Classic 1.12 record.

| Item | [Rank 1](https://classicdb.ch/?spell=18692) | [Rank 2](https://classicdb.ch/?spell=18693) |
|---|---:|---:|
| Minor Healthstone | [19004](https://classicdb.ch/?item=19004) | [19005](https://classicdb.ch/?item=19005) |
| Lesser Healthstone | [19006](https://keldurn.com/en/classic/db/item/19006-lesser-healthstone) | [19007](https://classicdb.ch/?item=19007) |
| Healthstone | [19008](https://classicdb.ch/?item=19008) | [19009](https://classicdb.ch/?item=19009) |
| Greater Healthstone | [19010](https://classicdb.ch/?item=19010) | [19011](https://classicdb.ch/?item=19011) |
| Major Healthstone | [19012](https://classicdb.ch/?item=19012) | [19013](https://classicdb.ch/?item=19013) |

## Scope and maintenance

These references establish identity only. Verify each item's availability and
timer behaviour on the target Forever client. A cooldown display alone cannot
confirm stock, charges, equipment requirements, an active effect, or whether
a recipient can be bandaged.

Refresh after a patch to pick up new names. Treat every client spell
record as an individual ID. Only the pinned FA data groups known ranks.
Shared names alone cannot establish proc, use-effect or cooldown links.
