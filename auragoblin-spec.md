# AuraGoblin

**Product and implementation specification · Draft 0.1 · 19 December 2026**

AuraGoblin is an independent, open-source web app for World of Warcraft Forever. Players describe what they want in plain English to create, edit or convert auras for ForeverAuras. The first compatibility target is [ForeverAuras 1.4.73](https://github.com/neroxrw/foreverauras/tree/226154c38d9f4e5452b743520041548a2255e620), interface 16001, internal aura version 94.

## 1. The product

A player opens a website, describes what they want to see in WoW, answers any questions that matter and copies a string into ForeverAuras. The same conversation can start with an existing ForeverAuras export or an old WeakAura that no longer behaves as expected.

The player needs ForeverAuras in game. The public demo requires no account, AI subscription, API key, coding agent, connector, local file access or additional addon. The app offers a small, operator-funded allowance. A self-hosted installation uses the operator’s model configuration.

**First useful outcome.** A Druid asks for a Rejuvenation reminder. The app helps them decide what should happen when the buff expires, produces an importable icon, and lets them revise it without starting again. The player can understand what changed before importing.

**Scope boundaries.** No visual preview, drag-and-drop editor, code editor, direct installation, live game connection, Wago scraping, rotation automation or custom Lua generation. Positioning can be finished in game. The application uses a conventional web interface and has no OpenUI or FrameCraft runtime dependency.

## 2. One workspace, three entry points

| Entry point | First interaction | First useful result |
|---|---|---|
| **Create** | Describe the reminder, tracker or group in ordinary language. | A concrete draft or a question that resolves a meaningful ambiguity. |
| **Edit ForeverAura** | Paste an export from ForeverAuras. Optionally include the requested change. | A plain-English summary of the original, followed by a focused change list. |
| **Convert WeakAura** | Paste an old WeakAuras export. Optionally describe what used to work. | A compatibility report showing what can be kept, rebuilt or lost, before any replacement is produced. |

These are starting intentions. Once a document exists, all three use the same conversation, validation and export path. A player can convert an aura, change its behaviour and undo that change within one session.

### Workspace

- **Conversation.** A text box, a dedicated paste area for long strings, optional example prompts and short selectable answers. Free text always works. Show progress while checking a string or applying a change.
- **Current aura.** A persistent summary derived from the actual document. Show the display, tracked unit and spell, visibility, load restrictions, position, effects, warnings and target version. Groups show named children and a selected scope. On narrow screens, collapse this to a summary above the input.
- **Review.** Show the differences from the imported original and the latest edit separately. Include any dropped behaviour. The controls are **Undo**, **Redo**, **Copy import string** and **Start over**. Keep the last valid revision available when a request fails.
- **Handoff.** Once a revision is ready, put the encoded string on the clipboard. Supply a selectable text fallback and short instructions to open `/fa` out of combat, choose Import, paste and review the in-game dialogue. For updates, remind the player to keep a backup export.

Use plain language first. Spell IDs, field names and rule identifiers belong in expandable details. Show errors in text as well as colour. Keep every action accessible by keyboard.

### Conversation rules

1. Propose a useful design when reasonable, reversible defaults cover unspecified details. Make those choices visible in review. Ask a short question when the spell or target cannot be identified or the request needs a decision before a useful draft is possible.
2. Default an unspecified standalone icon to 48 × 48, anchored to screen centre at (0, –120), with no sound and no extra load filters. Show these defaults. Preserve explicit instructions and imported settings.
3. Keep previous decisions across turns. “Make that bigger” refers to the selected aura. If “that” could mean several children, ask which one.
4. Explain a limitation in terms of what the player will see or hear. Offer only alternatives supported by the current compatibility rules. Never silently substitute a different event, target or timing.
5. Answer questions without changing the document. A proposed alternative takes effect only once chosen. Every accepted turn creates at most one undoable revision.

### Example session

> **Player** — On my Druid, show Rejuvenation when I cast it on myself. Make it glow below five seconds.
>
> **AuraGoblin** — The proposed icon tracks your own Rejuvenation on yourself, glows below five seconds and disappears on expiry.
>
> **Player** — Keep it that way. Play a sound at two seconds as well.
>
> **AuraGoblin** — The Modern timer can’t play a sound at two seconds. Would you like red countdown text at two seconds or just the glow?
>
> **Player** — Just the glow. Put it 80 below centre.

The resulting summary shows a Druid-only icon for the player's own Rejuvenation on themselves, visible while active, with a glow below five seconds, no sound and a vertical offset of –80. The rejected sound must be absent from the actual export.

## 3. What each workflow must preserve

### Create

Resolve spell names against Forever client data and the addon’s rank information. Distinguish the cast spell, the resulting aura and a Cooldown Manager entry. Prefer the player’s intent over a literal name match. Ask about rank, caster or unit only where alternate interpretations change the result.

For example, the client index lists 774 and 8070 among the IDs named Rejuvenation. Only 774 belongs to the pinned Druid rank family of those two. Use the 11 listed ranks as candidates and verify the actual buff in game. Never assume all matching names represent player ranks.

Choose `unit` (player or target) independently of `aura_type` (buff or debuff). When all selected IDs have the client's explicit debuff flag, constrain the schema and compiler to harmful auras. Absence of the flag leaves both filters available. Preserve the filter on edits. Limit player debuffs tracked by ID to active visibility and block combat-only loads.

Check the client’s aura secrecy flags for every selected ID. Unless all carry `NeverSecret`, warn that the client can reject a player debuff filter even outside combat. Offer a known total duration up front as a reviewable alternative. Explain that unrelated effects may match. Keep absent or mixed flags distinct from confirmed secrecy and preserve explicit filter choices.

Search by name, approximate spelling or exact ID. Suggest the lowest item ID for each identical name by default. Expose variants on request and in the picker. Keep spell IDs separate and show the selected source for review.

Allow dispel type lists and tri-state aura flags alongside spell or total duration matching. Match any included type and all requested flags on the same aura. Keep own casts independent. Validate each flag against the buff or debuff filter and the native player or target unit. Offer spell property hints only when the relevant client rows agree. Leave unknown properties unrestricted. Require review before switching to an approximate match.

Let the model compare potential matches for a proposed duration in the local client index. Distinguish competing spell IDs from effects actually observed in game. Treat suggested exclusions as conditional when the intended aura's properties are unknown. The comparison grants no new spell keys and changes no display.

### Edit

Retain the exact input string and an immutable decoded original. Apply a narrow change to a working copy. An edit to one icon in a group must preserve sibling order, parent relationships, unrelated conditions, load rules, alignment, media and unrecognised data-only fields. Show any required dependent edits, such as fixing a condition’s reference after inserting a glow.

**Update existing** keeps the relevant UIDs. **Make a copy** creates fresh UIDs and distinct names, then rewrites supported internal references. Use the existing identity for an ordinary edit and a new identity for creation or conversion. Block copying when an unresolved reference could still point to the original. The game makes the final import decision.

### Convert

Start with a deterministic inspection. The import prefix alone cannot tell WeakAuras and ForeverAuras apart. Treat the selected mode as intent, inspect the contents and ask about provenance only if the interpretation matters. Do not assume every old aura needs rewriting. Apply tested schema migrations to a copy before judging behaviour. Keep schema upgrades separate from changes needed because combat data is restricted.

| Finding | Player decision |
|---|---|
| **Keep** | No known change is required for the supported configuration. |
| **Rebuild** | Show the equivalent supported mechanism and include the transformation in the diff. |
| **Choose** | Explain the behavioural difference and request a choice. |
| **Unsupported** | Identify the affected behaviour. Offer explicit omission or leave it unresolved. |
| **Unknown** | Explain the missing evidence, including a newer schema or code that needs manual review. |

For a group, report each child and its dependencies, then summarise the counts. Preserve a full original. A partial conversion is a separate copy with a visible list of omissions and explicit approval. Recheck all references after omissions. If a surviving child depends on omitted behaviour, block export until resolved.

Offer conversion for standalone or grouped WeakAuras 5.x player spell cooldown icons with one numeric ID, automatic tracking and a supported visibility mode. Require a review-bound rebuild decision for standalone displays too. Preserve the selected ID, class and supported player load flags. Reject unknown trigger semantics and disclose presentation and behaviour losses before making a separate copy.

**Example.** A legacy player-buff icon also runs custom logic on a combat-log event. Offer to rebuild the supported buff display. Explain which event-driven effect would disappear. The player can accept a display-only copy or keep the original unchanged. Changing the trigger name alone is insufficient evidence of equivalence.

## 4. Technical design

### Fixed stack

| Area | Requirement |
|---|---|
| Python | CPython 3.14, pinned in `.python-version`. Set `requires-python = ">=3.14,<3.15"` for the first tested release. |
| Environment | Use `uv` for the environment, dependency groups, locking and commands. Commit `pyproject.toml` and `uv.lock`. |
| Agent | One typed Pydantic AI agent. Use Pydantic models for tool arguments, outputs, document projections and edit operations. |
| Inference | **DeepSeek through OpenRouter only** in both hosted and self-hosted deployments. Use [Pydantic AI’s OpenRouter integration](https://pydantic.dev/docs/ai/models/openrouter/) with `OpenRouterModel` and `OpenRouterProvider`. |
| Tooling | Pylance in VS Code, Pyright in CI, Ruff for lint and format, pytest for tests. Target Python 3.14 everywhere. |

The operator sets `OPENROUTER_API_KEY` as a server secret and `OPENROUTER_MODEL` to one approved, explicit `deepseek/…` model ID. Pin the deployed ID and price ceilings after testing tool calls, structured results, latency and cost. Do not use a floating auto-router, a second model for summaries, a direct DeepSeek API key or a fallback to another model family. The browser cannot override routing. On failure keep the working revision and offer a retry within budget.

**Proposed implementation defaults.** A single FastAPI service serves a small HTML, CSS and TypeScript client and a JSON API. Use SQLite for short-lived sessions, revision history and atomic budget reservations on a single host. Use a background cleanup task for expiry. Ship one container with persistent storage for the budget ledger. No vector database, external queue or agent orchestration service is needed for the first release.

### Responsibilities

| Component | Owns |
|---|---|
| Browser | Conversation, paste, review, selected child, usage remaining, undo/redo and clipboard. |
| Session service | Original string, working document, pending question, player decisions, revision boundary and allowance. |
| Pydantic AI agent | Interpret intent, ask questions, request relevant knowledge, propose typed designs and explain verified outcomes. |
| Aura engine | Decode, inspect, resolve spells, build, patch, migrate, validate, diff and encode. Usable without an LLM. |
| Compatibility pack | Pinned release metadata, rules, templates, spell data references, short guidance and tests. |

The original decoded Lua table is authoritative for an edit. A compact typed view exposes supported settings to the agent. New conversations start empty. The engine builds the proposed displays from tested components. Recipes and the spell picker remain optional. Neither the model’s prose nor a regenerated JSON approximation can replace an imported document.

### Turn contract

Send a bounded conversation summary, current revision, selected node, resolved player choices and relevant capability descriptions. Keep the full export string out of the conversation. The agent may call read-only tools such as `search_game`, `compare_auras` and `get_capabilities`. It has no shell, arbitrary filesystem access, web browsing or Lua execution tool.

Preserve assisted exchanges for the lifetime of the workspace across edits, selection changes and reloads. Include recent and relevant earlier excerpts in a bounded model context. Treat historical settings and discarded requests as background only. The current draft controls edits. Tie a clarification to the selected display and revision. Keep up to four recent assisted messages, the original unresolved request, its first and five most recent clarification pairs, and the current question within the context budget. Preserve an applied answer label alongside actual settings. Clear stale intent on discard, selection changes and history navigation. Bind answer buttons to the question that produced them and reject stale clicks before spending tokens. Track member identity through reordering.

The agent returns a discriminated result. **Ask** carries a question and optional choices. Each choice pairs a label with a complete typed design. Choices that compile to identical proposals are withheld. If the source remains unresolved after lookup, ask for clarification. **Explain** describes a finding without mutation. **Propose** carries a base revision and a design. The server compiles designs into typed operations, builds the review from the actual changes and handles approval. Only the service can commit or export.

A creation design contains an ordered list of aura or cooldown icons and optional layout and screen position. An extension appends independently configured members to the current document. An edit specifies just the changed fields on one display. A revision can combine edits to distinct existing group members with appended displays and an optional layout. Validate all changes before offering one review and one undo step. Arrange, reorder and copy are also separate designs. Spell references must be drawn from the candidates supplied for the turn. The engine resolves them to pinned rank families, reviewed effects or exact IDs. Starter presets use these same filters. Derive edit eligibility from the native trigger and display settings.

Existing item and equipment-slot cooldowns can switch source in place. When one item replaces another, its matching inventory count follows unless explicitly overridden. Preserve other counts, activation requirements and display identities. Match whole catalogue names in conversation. Explicit search may return candidate families and approximate item matches. Keep the original request intact and restrict every selected source to the current turn. Item counts refer to one exact ID, including the item's rank and variant.

An aura design uses `spell` for one source or `spells` for 2–64 distinct rank families sharing the unit, caster and aura type. Explain that the native Name(s) filter can also include same-name variants. When a verified cast has named effects, expose its allowed unit, aura type and effects in the design schema and picker. An omitted `effect` retains the full set. Accept a single listed name or a distinct subset. Cooldown tracking keeps the cast ID. Include relevant checks for combat visibility, lasting target effects and live Cooldown Manager entries in inspection and export guidance.

Cooldowns select one spell, fixed item or equipment slot. Scope exact IDs to player input, existing draft sources, exact catalogue matches and the results returned by this turn's game search. Use the local client index for names and individual IDs, and ForeverAuras data for verified rank families. Identical names alone cannot establish an item effect or rank relationship. Named spell lookup returns verified families alongside client IDs. Prefer the family for all ranks and preserve explicit ID selections. New buffs default to any caster. An existing aura's spell selection can change in place without changing its identity, appearance, layout, unit, polarity or unrelated filters. Keep the current caster unless explicitly changed. Keep item readiness separate from timer expiry. A missing consumable, a passive trinket and a bandaged target all need additional eligibility checks.

Keep timer source, visibility requirements, displayed stock and player load conditions independent. An optional inventory count displays the quantity for one exact item ID, including zero, excluding banks and charges. Reuse a matching minimum-count trigger when present. Keep trigger references valid when requirements change. On any supported icon, combat, alive and mounted each accept required, excluded or unrestricted. Preserve unrelated settings, class restrictions and Never load.

Derive native component fields from a versioned offline FA catalogue. Keep declarative facts, reviewed write mappings and in-game evidence distinct. The model can look up relevant settings on demand and combine writable properties without a per-combination recipe. Validate every write against the session catalogue and the current target. Use the same definitions for manual controls. Exclude custom code and unknown writes.

**Display types.** Compose icons, progress bars and standalone text in one reviewed HUD. Active player buffs, target debuffs, spell cooldowns, item timers and equipment slots can supply a bar or text. Use remaining or elapsed time on bars and a name or remaining time on text. Ready-only spells have no running timer and can show name text. Keep icon-specific effects and bag-count overlays off other regions. A new design has no expiry glow unless requested. Preserve existing effects on edits. Rows, columns and grids use edge-to-edge spacing. Measure each grid row from its members and use its tallest display for vertical spacing. Preserve the first display's anchor. Align rows to the first row's left edge or centre, independently of horizontal gaps. Text height reserves layout space.

The object model exposes the supported visibility and cooldown modes. A catalog entry with fixed aura coverage lists the effects matched together by one icon. An extension inherits the draft's approved layout, including spacing, grid columns and row alignment. Moving a member manually clears automatic arrangement. The workspace keeps layout settings with the revision because the exported positions alone cannot distinguish a row from the beginning of a grid.

**Aura timer sources.** Keep a single active aura source per timer bar or standalone text. Matching by total duration filters existing auras. It neither restarts the timer nor makes one aura a fallback for another. Confirm any change from one switching display to separate, independently visible timers. Agreement to a matching method alone does not authorize that change. Identify incompatible settings when a design is rejected.

**Bar styling.** Support SharedMedia textures, fill and background colours and opacity, whole-display alpha and an attached source icon with tint and zoom. Accept physical icon positions and translate vertical placement according to the renderer. Expose gradients and the moving spark on cooldown and resource bars. Reject those requests on Modern aura bars and explain the limitation. Allow one name and one remaining-time label, each with its own visibility, anchoring, offsets, font, outline, colour and shadow. Preserve each binding and layer order during edits.

**Health and power.** Use a native Health or Power unit trigger for a player or target. Primary power follows form changes. Fixed mana, rage, focus and energy keep their selected type. Combo points use the player’s points on the current target. Bars show current progress against the maximum. Centre the current number by default and allow changes to the value label independently of the fill. Standalone text and bar labels can show current, maximum, both or whole percentages. Preserve the selected resource, unit, value and styling across unrelated changes and re-import. Keep timer fields separate.

**Resource thresholds.** Compare the current amount, percentage or deficit (maximum minus current) with a constant using `<`, `<=`, `>`, `>=`, `==` or `~=`. Absolute amounts use whole units. Percentages range from 0 to 100. A target's absolute checks require explicit out-of-combat loading. Allow up to eight ordered conditions affecting bar fill colour, standalone text colour or whole-display alpha. Last matching change wins per property. Restore the base style when no rule applies. A zero alpha hides the display while tracking continues. Explain that distinction in review. Never silently replace trigger deactivation with transparency.

Only player maximum health or power and the player's combo points support trigger filters. Combine all filters with AND and allow two per metric. Keep filters distinct from styling, validate both against the final unit and load settings, preserve omitted lists and clear each independently with an empty list. Rebind native variables when the resource changes. Verify in combat before promising client behaviour.

**Standalone text styling.** For timers, bind to the name or remaining time. Keep the binding independent of the installed font, size, outline, alignment, wrapping, colour, shadows and opacity. Preserve existing time units unless explicitly changed. Offer compact, seconds and client formatting for remaining aura time. The same typed settings drive creation, partial edits, review, export and re-import.

A blank draft exposes the editor's default screen position in the creation schema. The first icon or HUD starts at (0, –120). The first child is at (0, 0) relative to its group. An explicit screen position of (0, 0) places the root at screen centre. Omitting position on an edit preserves the existing offset.

The optional aura field `countdown.red_below` colours only the countdown digits when remaining time falls strictly below the specified seconds. The warning starts off. Zero clears the warning without changing countdown visibility. Whole-icon tint at an aura time threshold is unsupported. The player must agree before a text warning or persistent tint can replace it.

**Ordered conditions.** Each display can carry up to eight independent rules with up to eight changes per rule. Omission preserves the list and an empty list clears it. Keep the existing glow, greying and red-digit shortcuts separate. Compile only recognised targets on the final display. A change to layer order must rebind the target. Reject ambiguous layers, contradictory shortcut ownership, unknown native fields and incompatible checks before approval. Show the ordered rules in review and on the selected display.

Use present or missing for a visible Modern aura state, and ready or on cooldown for an always-shown primary cooldown. Allow changes to opacity, colours and supported layer visibility according to the region. An aura time check can colour the remaining-time text or change a timer layer’s visibility. Use one basis per timer, chosen from remaining or elapsed seconds, remaining or elapsed percent and total seconds. Support strict less-than and inclusive greater-than-or-equal. Later matching changes to the same property take priority. Restore the base value when none match. Keep native paths, linked branches, actions and scripts outside the design schema.

**Icon appearance.** Allow static artwork tint, whole-display opacity, aspect ratio, swipe inversion and a texture FileDataID override on icons. Preserve trigger identity and the default artwork option. Use the same settings on individual icons and across flat icon groups. Keep borders, tint, text and cooldown greying independent.

**Aura glow appearance.** Bind each style to the requested expiry or missing glow. Require an explicit target if both exist. Allow enabling and styling a glow in one revision. Accept the four Modern aura glow types and reject settings ignored by the chosen renderer. Preserve unrelated layers and activation conditions on follow-up edits.

Spell, item and equipment-slot cooldown icons support `grey_when` with `show="always"`. Set `on_cooldown` for colour when ready and grey during cooldown, `ready` for the reverse or `never` for no greying. Omission preserves an existing setting and defaults to no greying on creation. Use the primary timer's native `onCooldown` condition with numeric value 1 for cooling down and 0 for ready. An edit enabling this effect also selects always-visible mode. Clear the rule when explicitly disabled or switched to a single visibility state. Preserve stock, activation and load requirements. Timer state cannot establish usability.

Example of the result tool arguments for an edit to an existing display.

```json
{
  "result": {
    "kind": "propose",
    "base_revision": 3,
    "design": {
      "type": "edit",
      "target": "node_7",
      "glow_below": 5,
      "position": { "x": 0, "y": -80 }
    }
  }
}
```

For the pinned Modern `secretAura` trigger, the engine finds or adds a compatible glow element and discovers its actual subregion index. A five-second glow uses `faAuraRemaining` with `< 5` and sets `sub.N.glow` to true, where `N` is the resolved index. A remaining-time filter on the whole display would hide the icon too early. Repeating the same operation must not add duplicate glows. Reject arbitrary field paths, raw Lua, free-form predicate strings and unknown operations.

An absent-aura reminder uses `glow_when_missing` with `faAuraActive = 0` and its own glow layer. It requires always-visible or missing-only aura icons. An expiry threshold applies only while the aura is active. Keep the two effects independently editable. A model proposal must explicitly report any requested behaviour it would omit or approximate. If anything is unmet, explain the gap and obtain consent before offering a partial design for approval.

**Visual intent and native controls.** Players can describe the appearance they want or name an FA setting. Use the same typed edits for both. Supply the model with the current icon layers and the mapping from FA border fields to editable settings. Distinguish an added frame from an edge in the artwork, a Masque skin and the cooldown swipe. Explain ambiguous sources before proposing a crop. Hiding a frame must preserve the artwork, conditions, layer order and other frames. Expose each frame's visibility, size, offset, colour, opacity, texture, pixel scaling and alpha in review and the editor.

Apply a proposal to a copy. Check types, target capability, graph integrity, unintended changes and round-trip equality. For recoverable field and design errors, allow one correction using bounded schema diagnostics and the original request. Keep any corrected proposal on the same action and target. Ask for clarification if the request requires a compromise. Revalidate before review. A stale base revision, invalid operation, cancelled request or failed check leaves the last committed document intact. A new edit after undo discards the redo branch. Deduplicate retried turn IDs before charging or committing.

### API surface

| Request | Result |
|---|---|
| `POST /sessions` | Start with a mode and optional import. Decode and inspect without inference. |
| `GET /sessions/{id}` | Resume the current revision, summary, pending decision, checks and allowance. |
| `POST /sessions/{id}/turns` | Accept text, turn ID, selected node and base revision. Return a question, explanation, pending change or committed revision. |
| `POST /sessions/{id}/decisions` | Accept or decline a stored proposal by ID and revision. Never accept a client-supplied replacement document. |
| `POST /sessions/{id}/history` | Undo or redo with a revision check. |
| `POST /sessions/{id}/export` | Validate a specific revision and return its import string, update/copy mode, warnings and test steps. |
| `DELETE /sessions/{id}` | Delete the session and its revisions. Retain only the minimal metering record until the allowance resets. |

## 5. Compatibility and import engine

### Source strategy

Pin [neroxrw/foreverauras at 226154c38d](https://github.com/neroxrw/foreverauras/commit/226154c38d9f4e5452b743520041548a2255e620) as a development reference. Generate a versioned compatibility pack. Keep source paths, commit, rule IDs, client build, spell data provenance and confirming fixtures alongside each release. No runtime checkout or full-source prompt.

| Evidence | Use |
|---|---|
| [Transmission.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/Transmission.lua) and [API.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/API.lua) | String format, envelopes, identity handling and import behaviour. |
| [Types.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/Types.lua), [Prototypes.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/Prototypes.lua) and [Icon.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/RegionTypes/Icon.lua) | Default shapes, event arguments and display-specific requirements. |
| [BlizzardAuraDisplay.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/BlizzardAuraDisplay.lua), [SecretAuraConditions.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SecretAuraConditions.lua) and [SecretAuraSingle.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SecretAuraSingle.lua) | Modern trigger eligibility, time checks, permitted changes and display constraints. |
| [TriggerSecretWarnings.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAurasOptions/TriggerSecretWarnings.lua) and [Modernize.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/Modernize.lua) | Client-dependent restrictions and historical migrations. |
| [SecretAuraRanks.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SecretAuraRanks.lua) and [SpellNameData.lua](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras/SpellNameData.lua) | Distinguish rank families from same-name matches. Check data against the target client. |
| [Upstream tests](https://github.com/neroxrw/foreverauras/blob/226154c38d9f4e5452b743520041548a2255e620/tests/README.md) | Real codec fixtures, expected behaviour, missing-library skips and limits of offline tests. |

Extract factual fields and defaults where reliable. Encode cross-field constraints as tested functions. Use short, reviewed Markdown guides for feature selection and alternatives, retrieved by name. Derive examples from tested fixtures. When guidance conflicts with a validator, stop the affected change and flag the discrepancy. On an upstream update, compare affected files, regenerate, review rule changes, run fixtures and publish a new pack only after the in-game checks pass. Keep existing sessions on their original pack.

### Format and integrity

- Initially accept printable `!WA:2!` and `!FA:2!` strings. Trim surrounding whitespace. Return actionable errors for older encodings, malformed data and incompatible edits. For legacy encodings suggest re-exporting through a compatible addon where possible.
- Decode the printable alphabet, inflate and deserialise. Require a display envelope with `m = "d"`, root `d`, optional children `c`, transmission version `v` and version metadata where present. Keep encoding version, transmission version, addon version and internal schema version distinct.
- Match the pinned exporter’s 1421 path for single displays and flat groups and its 2000 path for nested groups. Reconstruct implied parent links only in the working view. Validate references, ordering, uniqueness and cycles. Check the schema of the root and every child. Never force compatibility by rewriting a version number.
- Use the exporter’s major version to distinguish FA from WA. Allow numeric FA 1.x releases across minor and patch upgrades when all format and display checks pass. Show the original exporter version separately from the reference pack and warn about unverified releases. Limit unknown transmissions to metadata inspection.
- For newer FA schemas, warn about unverified in-game behaviour and offer only operations supported by the existing fields. Require a recognised trigger and layout for tracking changes. Validate dimensions and offsets independently for unfamiliar layouts. Preserve unknown data, original schemas, identities and structure. Block rebuilding and structural changes until qualified. Keep custom-code checks in force.
- Preserve numeric and string keys, mixed list/map tables, sparse indices, booleans and unknown data. Support shared references only when the codec preserves them. Reject unsupported structures explicitly. Unchanged, eligible edits can return the original input. Changed documents use LibSerialize-compatible encoding, raw DEFLATE and LibDeflate’s printable format with a `!WA:2!` prefix.
- Decode every generated string again. Compare its typed contents with the expected document and its diff with the approved operation set. Compressed byte equality is unnecessary. A mismatch blocks export.

Use Python 3.14-compatible codec libraries or a tested Lua 5.1 bridge. Qualify the binding and library versions on Windows and Linux first. A pinned offline harness may run trusted addon routines with documented WoW stubs. Imported code never reaches an evaluator. The repository omits bundled codec libraries, so acquire versioned dependencies explicitly and fail the required test job if they are missing.

### Export decisions

| State | Behaviour |
|---|---|
| **Ready to try** | All required offline checks passed. Enable copy and show a short in-game test. |
| **Check in game** | The configuration is supported but depends on client state, such as a tracked Cooldown Manager entry. Name the dependency and how to check it. Allow export with that warning. |
| **Needs a decision** | An unresolved target, substitution or omission remains. Keep the previous revision available. |
| **Blocked** | Invalid structure, unknown safety-critical field, unsupported dependency, active custom code, unresolved reference or failed round trip. Explain the specific cause. |

A warning cannot downgrade a known failure. “Ready to try” never means the app observed the result in combat. For the initial release, inspect custom-code imports without running, rewriting or forwarding their code to the model. Flag the affected paths, including custom triggers, actions, text, conditions and animations. Offer a separately rebuilt declarative copy with explicit approval for every lost behaviour. Do not describe the absence of detected code as a guarantee of safety.

## 6. Running a small public demo

The following are **initial operating defaults** for a hobby deployment. Keep them configurable and tune them from measured DeepSeek runs before sharing the URL.

| Control | Initial setting |
|---|---|
| Visitor allowance | 30,000 total metered input and output tokens per anonymous visitor per UTC day. Show remaining allowance and reset time. |
| Request limits | Current implementation uses at most 2 model requests per turn. Discovery and validation repair share the second request. Cap each completion at 1,500 tokens and each turn at 45 seconds. |
| Shared spend | US$2 per UTC day for the hosted demo, with a separate operator kill switch. Self-hosted operators set their own limits. |
| Import bounds | 256 KiB pasted, 2 MiB inflated, 100 display nodes, bounded table depth and entry count. Enforce limits during decoding. |
| Retention | Expire after 24 hours of inactivity. Support immediate deletion. No public gallery or cross-user history. |

Before every model request, atomically reserve the estimated maximum billable input and output against both the visitor allowance and the shared spend ceiling. Include system prompts, tool results, retries and any separately metered tokens. Use conservative pricing bounds for the approved model and route. Reconcile from reported usage. Keep uncertain charges reserved until resolved. Refuse paid calls if pricing, accounting or available headroom is unknown. Use a dedicated OpenRouter key with an independent spend limit as a backstop.

Set a short-lived anonymous session cookie and enforce ownership on every endpoint. Add request throttling and per-network burst limits. A cookie reset can defeat a visitor limit, so the global cap is essential. Allow one in-flight turn per session. When inference is unavailable, preserve deterministic inspection, existing drafts, undo, redo and validated exports. Explain the reset time without asking the player for an API key.

**Privacy and input handling.** Tell players before the first AI call that their text and relevant aura settings go through OpenRouter to the selected DeepSeek model. Display names, descriptions and embedded strings are untrusted data. Exclude raw exports, custom code and unrelated character identifiers from model context. Escape imported text in the UI. Reject pasted code files and URLs as imports. The paste flow makes no remote fetches. Limit decompression, CPU, memory and elapsed time in an isolated worker. Limit operational logs and OTLP to timings, model and build identifiers, request count, usage, cost, rule IDs, outcome and optional feedback categories. Keep credentials, raw imports, HTTP bodies and provider exception text out of traces.

**Regression review.** Offer opt-in local review of one assisted message at a time. Keep player reports independent of consent to share text. Expire local copies with the session. On a public server, require both sharing permissions and a filtered request before sending anything to LangSmith. Explain that the hosted trace includes current settings, model replies, tool activity and reports, can reflect earlier context and can outlast the draft. Omit previous conversation fields from the shared prompt. Attach reports to existing traces only. The loopback development launcher enables full LangSmith tracing by default with a configured key, including the session excerpts used in the prompt. Group shared turns and their child runs under an anonymous thread scoped to the workspace, destination and tracing mode. Conversation memory must work with tracing off. Display this status in the editor and allow disabling it at launch. An operator can run a bounded draft writer on flagged traces. Use the filtered flagged request, relevant starting settings and up to five earlier eligible shared turns in the same thread. Preserve per-turn consent. Check for sensitive content and verify offline replay before creating a synthetic example in the private LangSmith `draft` split. Preserve existing edits across scans. Let a reviewer verify anonymisation and expected behaviour, save edits in `draft` and approve by moving the example to `capability`. Verify the split change against the previous version and replay the case before evaluation. Any later change requires fresh review. Keep original requests out of the evaluation dataset, source control and CI. [LangSmith](docs/langsmith.md) owns drafts, approved inputs, reference checks, scripted replies and promotion state. Replay each conversation in one isolated workspace and verify intermediate decisions and the final result. An enabled local worker polls the configured dataset each minute. On approval it reserves one hosted experiment per version and runs ten live conversations under the evaluation budget. Promote the unchanged example only if all ten distinct runs pass. Leave failed or interrupted experiments in capability until fresh review. Refresh the generated regression snapshot for offline CI independently of paid runs and protect local edits. See [the review workflow](docs/traces.md).

## 7. Implementation and verification

### Delivery order

| Milestone | Deliverable | Exit condition |
|---|---|---|
| **M0 — Compatibility spike** | Offline codec, original-preserving document model, pinned reference harness and real fixture set. | Round-trip a real FA icon, flat group and nested group. Verify the Druid Rejuvenation icon and five-second glow in WoW Forever. |
| **M1 — First playable demo** | Create and edit individual Modern buff/debuff icons for player or target. Active/missing states, exact IDs or verified rank families, class load, size, position and supported glow/countdown changes. | Complete the example conversation and a single-icon edit in the browser using DeepSeek. Copy, import and re-export both successfully. |
| **M2 — Groups and conversion** | Group inspection and scoped editing, supported bars and text, validated cooldown recipes and assisted WA conversion. | Convert a real mixed group. Demonstrate a preserved child, a rebuilt child and an explicitly omitted unsupported behaviour. Confirm correct in-game behaviour for the surviving set. |
| **M3 — Public release** | All three entry points, anonymous budget controls, self-hosted configuration, deployment guide and compatibility matrix. | Pass the test gates below. A new player completes a session using only a browser and ForeverAuras. |

The first public release supports a documented, tested subset. Publish a matrix by trigger, display, effect and target version. Anything outside that matrix is inspection-only until qualified. Optional later work includes older wire formats, more display types and an MCP interface to the same engine.

### Acceptance tests

| ID | Scenario | Required observation |
|---|---|---|
| A01 | Give a complete icon request, then ask what it does. | One draft, no redundant question and no mutation from the explanation. |
| A02 | Start empty and ask for a Paladin Judgement tracker on the target without specifying the caster. | Show the chosen caster in review or ask first. Verify the target aura, then confirm that requesting all Paladins removes the player filter and preserves the other settings. |
| A03 | Request a five-second glow and two-second timer sound. | Accept the supported glow. Explain the sound constraint and wait for a choice before substituting. Verify the selected result by decoding. |
| A04 | Resize one child of an imported group with an unfamiliar data-only property. | Only the requested dimensions change. Preserve UIDs, sibling order, load settings and the unfamiliar value. Undo restores the original. |
| A05 | Import a string prefixed `!WA:2!` that was exported by FA. | Inspect it without assuming it needs conversion. New-copy mode gives distinct IDs and valid internal references. |
| A06 | Convert a WA group containing an unsupported dependent and custom Lua. | Show per-child findings. No execution, no silent loss and no unresolved dependency in an approved partial copy. |
| A07 | Submit malformed, oversized, excessively nested and newer-version input. | Bounded errors for invalid data. Compatible newer FA displays open with a warning and scoped edits. Inspection costs no inference and leaves the active draft untouched. |
| A08 | Simulate duplicate turns, stale tabs, timeout, invalid tool output and provider failure. | No duplicate charge for a replay, partial commit or lost prior export. |
| A09 | Two sessions compete for the last available budget. | Atomic reservations prevent oversubscription. Inspection and export still work after exhaustion. |
| A10 | Embed instructions in imported text or request another visitor’s session. | Treat text as data, deny cross-session access and keep sensitive content out of telemetry. |

Use synthetic or permissioned exports in tests. Compare decoded semantics and expected tool effects rather than exact assistant phrasing. Run deterministic tests with a fake model in CI. Run an explicitly budgeted DeepSeek evaluation before release and when changing the model, prompt or capability pack. Record task completion, unnecessary questions, unsupported promises, token spend and latency. Require zero silent losses, unsafe exports or budget overruns on the release suite.

### Developer checks

Use a `src/` package layout. Keep the aura engine independent of FastAPI and Pydantic AI. Use strict typed models at boundaries, discriminated unions for operations and explicit return types. Isolate dynamic Lua values behind a small typed adapter. Use a local stub or protocol for untyped dependencies. Avoid global diagnostic suppressions.

Configure Pylance to use the project’s `.venv` and share `[tool.pyright]` settings with CI. Use strict mode for `src`, Python 3.14, Ruff target `py314`, line length 100 and lint selections `E4`, `E7`, `E9`, `F`, `I`, `UP`, `B`, `SIM` and `ASYNC`. Commit all development dependencies in the uv lockfile. A clean checkout must pass the following without model credentials.

```sh
uv sync --locked
uv run ruff format --check .
uv run ruff check .
uv run pyright
uv run pytest
```

### In-game release gate

Use only Paladin and Druid for in-game tests. Exercise seals, target Judgements and groups on Paladin, and self-cast Rejuvenation and its timer glow on Druid. Use the other class for negative load checks.

For each supported recipe, record the client build, addon version, input, expected behaviour, observed behaviour and re-export. Test initial import, an update, a separate copy, UI reload, loading on the intended class, combat entry and exit, and relevant buff application, refresh and expiry. For a timer glow, observe both sides of the threshold and a refresh before expiry. Inspect the exported result for unexpected behaviour changes. Re-run affected recipes when upgrading the compatibility pack.

**M0 complete.** The player confirmed both the Paladin seal tracker and Druid Rejuvenation icon worked in game. The single icon, flat group and nested group exported by ForeverAuras 1.4.74 all passed the Python and pinned Lua codec checks. The [implementation plan](PLAN.md) records the comparisons and remaining release coverage.

**Distribution.** Start in a separate repository. Proposed licence is GPL-2.0 if distributing adapted FA code. Confirm the final licence before publication, retain applicable upstream notices, record modifications and inventory separate library and spell-data terms. Keep local client extracts out of source control. The exact DeepSeek model ID and demo limits remain adjustable.
