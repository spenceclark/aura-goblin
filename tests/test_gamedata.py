"""Synthetic game extracts and real model tool wiring, with no running game or network."""

import asyncio
import gzip
import json
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from aura_goblin import catalogue, gamedata
from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Start, Workspace


@pytest.fixture
def refresh(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools"))
    import refresh_game_data

    return refresh_game_data


def test_build_from_framecraft_csv_keeps_same_name_variants_and_distinct_namespaces(
    refresh, tmp_path
):
    (tmp_path / "ItemSparse.csv").write_text(
        "ID,Display_lang\n22,New Stone\n11,New Stone\n12,New Stone Kit\n14,Test Record\n",
        encoding="utf-8-sig",
    )
    (tmp_path / "SpellName.csv").write_text("ID,Name_lang\n33,New Stone\n44,Make New Stone\n")
    path = tmp_path / "data.gz"
    refresh.build(tmp_path, "fixture 1", path)
    db = gamedata.read(path)
    assert db.build == "fixture 1"
    assert db.items.exact("Use the NEW STONE KIT!") == {"New Stone Kit": 12}
    assert [h.id for h in db.search("both", ["NEW Stone"])] == [11, 33, 22]
    assert [h.id for h in db.search("spell", ["make stone"])] == [44]
    assert db.search("item", ["22"])[0].name == "New Stone"
    assert not db.search("item", ["14", "33", " ", "----"])
    assert len(db.search("both", ["stone"], limit=2)) == 2
    (tmp_path / "SpellMisc.csv").write_text(
        "SpellID,DifficultyID,Attributes[0]\n33,0,67108864\n44,0,0\n"
    )
    refresh.build(tmp_path, db.build, path)
    enhanced = gamedata.read(path)
    assert enhanced.release != db.release
    assert enhanced.spells.ids[33].record()["aura_type"] == "debuff"
    assert "aura_secrecy_flag" not in enhanced.spells.ids[33].record()
    assert "aura_type" not in enhanced.spells.ids[44].record()
    assert "aura_type" not in db.spells.ids[33].record()
    refresh.build(tmp_path, "fixture 2", path)
    assert gamedata.read(path).release != db.release


def test_aura_secrecy_distinguishes_cast_cooldown_debuff_and_unknown(refresh, tmp_path):
    (tmp_path / "ItemSparse.csv").write_text("ID,Display_lang\n1,Stone\n")
    (tmp_path / "SpellName.csv").write_text(
        "ID,Name_lang\n" + "".join(f"{i},Effect\n" for i in range(1, 11))
    )
    (tmp_path / "SpellMisc.csv").write_text(
        "SpellID,DifficultyID,Attributes[0],Attributes[15]\n"
        f"1,0,0,{0x04000000}\n2,0,0,{0x02000000}\n"
        f"3,0,{0x04000000},0\n4,0,0,{0x01000000}\n5,0,0,{-0x80000000}\n"
        f"6,0,0,{0x06000000}\n7,0,0,{0x04000000}\n7,1,0,0\n"
        f"8,1,0,{0x04000000}\n9,0,0,{0x04002000}\n9,2,0,{0x04000000}\n"
    )
    path = tmp_path / "data.gz"
    refresh.build(tmp_path, "fixture", path)
    db = gamedata.read(path)
    assert "aura_secrecy_flag" not in db.items.ids[1].record()
    assert db.spells.ids[1].record()["aura_secrecy_flag"] == "NeverSecret"
    assert db.spells.ids[2].aura_secrecy_flag == "AlwaysSecret"
    assert db.spells.aura_flag((3, 4, 5)) == "unmarked"
    assert db.spells.aura_flag((6, 7, 8, 10)) is None
    assert db.spells.aura_flag((1, 9)) == "NeverSecret"
    for i in (2, 3, 6, 10, 999):
        assert db.spells.aura_info((1, i)) == {"aura_secrecy_flag": "mixed"}


def test_dispel_and_static_flags_need_consistent_evidence(refresh, tmp_path):
    (tmp_path / "ItemSparse.csv").write_text("ID,Display_lang\n1,Stone\n")
    (tmp_path / "SpellName.csv").write_text(
        "ID,Name_lang\n" + "".join(f"{i},Effect\n" for i in range(1, 14))
    )
    (tmp_path / "SpellCategories.csv").write_text(
        "SpellID,DifficultyID,DispelType,Mechanic\n"
        "1,0,1,0\n2,0,2,0\n3,0,3,0\n4,0,4,0\n5,0,9,0\n6,0,0,25\n"
        "7,0,5,0\n8,0,0,15\n9,2,1,0\n10,0,1,0\n10,3,2,0\n"
        "11,0,1,0\n11,3,1,0\n12,0,99,0\n"
    )
    (tmp_path / "SpellMisc.csv").write_text(
        "SpellID,DifficultyID,Attributes[0],Attributes[4],Attributes[8]\n"
        f"1,0,{-0x80000000},64,0\n2,0,0,64,0\n3,0,0,0,0\n"
        f"4,0,{0x04000000},64,{0x40000000}\n"
        f"5,0,{-0x80000000},64,0\n5,2,0,64,0\n"
        f"6,0,0,0,{0x40000000}\n6,2,0,0,0\n7,2,0,64,0\n"
    )
    path = tmp_path / "data.gz"
    refresh.build(tmp_path, "fixture", path)
    db = gamedata.read(path)
    spells = db.spells
    assert db.items.ids[1].record() == {"item_id": 1, "name": "Stone"}
    assert [spells.ids[i].dispel_type for i in range(1, 7)] == [
        "Magic",
        "Curse",
        "Disease",
        "Poison",
        "Enrage",
        "none",
    ]
    assert all(spells.ids[i].dispel_type is None for i in (7, 8, 9, 10, 12, 13))
    (hit,) = db.search("spell", ["1"])
    assert hit.record()["aura_flags"] == {"CANCELABLE": False, "isStealable": False}
    assert hit.record()["dispel_type"] == "Magic"
    assert spells.ids[4].aura_flags == {"isBossAura": True}
    assert spells.ids[5].aura_flags == {"isStealable": False}
    assert all(spells.ids[i].aura_flags is None for i in (3, 6, 7, 13))
    assert spells.aura_info((1, 2)) == {"aura_flags": {"isStealable": False}}
    assert spells.aura_info((1, 11)) == {"dispel_type": "Magic"}
    assert spells.aura_info((1, 999)) == {}


def test_distinct_fixed_durations_never_invent_a_shared_value():
    ids = gamedata.Index(
        "spell", {"name": ("Name", [1, 2, 3, 4])}, durations={1: 2500, 2: 3000, 3: 2500}
    )
    assert ids.duration_info((1, 3)) == {"base_duration_seconds": 2.5}
    assert ids.fixed_seconds((1, 3)) == 2.5
    assert ids.fixed_seconds((1, 2)) is None
    assert ids.fixed_seconds((1, 4)) is None
    assert ids.duration_info((1, 2)) == {"base_duration_seconds_by_id": {1: 2.5, 2: 3}}


def test_patch_tools_use_installed_build_and_hotfixes(refresh, tmp_path, monkeypatch):
    wow = tmp_path / "WoW"
    cache = wow / "_forever_/Cache/ADB/enUS/DBCache.bin"
    cache.parent.mkdir(parents=True)
    cache.touch()
    (wow / ".build.info").write_text(
        "Product!STRING:0|Active!DEC:1|Version!STRING:0|Build Key!HEX:16|CDN Key!HEX:16\n"
        f"wowf|1|1.60.1.71542|{'a' * 32}|{'b' * 32}\n"
    )
    calls = []

    def run(args, **kwargs):
        assert kwargs["cwd"] == tmp_path and kwargs["check"]
        calls.append(args)
        if len(calls) == 1:
            assert args[args.index("-b") + 1] == "a" * 32
            assert args[args.index("-c") + 1] == "b" * 32
            assert (tmp_path / "list.txt").read_text().splitlines() == [
                "1572924;ItemSparse.db2",
                "1990283;SpellName.db2",
                "1003144;SpellMisc.db2",
                "1137828;SpellDuration.db2",
                "1139939;SpellCategories.db2",
            ]
            for name in [
                "ItemSparse",
                "SpellName",
                "SpellMisc",
                "SpellDuration",
                "SpellCategories",
            ]:
                (tmp_path / f"{name}.db2").touch()
        else:
            assert args[-1] == cache
            for name in ("ItemSparse", "SpellName", "SpellDuration", "SpellCategories"):
                (tmp_path / f"{name}.csv").touch()
            (tmp_path / "SpellMisc.csv").write_text(
                "SpellID,DifficultyID,Attributes[0]\n1,0,67108864\n2,0,0\n3,1,67108864\n"
            )

    monkeypatch.setattr(refresh, "tool", lambda name: name)
    monkeypatch.setattr(refresh, "converter", lambda folder: "DBC2CSV")
    monkeypatch.setattr(refresh.subprocess, "run", run)
    assert refresh.extract(wow, tmp_path, "eu", "enUS") == "wowf 1.60.1.71542"
    assert [a[0] for a in calls] == ["TACTTool", "DBC2CSV"]
    assert refresh.debuff_ids(tmp_path / "SpellMisc.csv") == [1]


def test_duration_layout_is_applied_to_a_private_converter_copy(refresh, tmp_path, monkeypatch):
    tool = tmp_path / "tool"
    (tool / "definitions").mkdir(parents=True)
    file = tool / "definitions" / "SpellDuration.dbd"
    file.write_text("old definition")
    exe = tool / "DBC2CSV.exe"
    exe.touch()
    monkeypatch.setattr(refresh, "tool", lambda name: exe)
    copy = refresh.converter(tmp_path)
    assert copy.is_file() and copy != exe and file.read_text() == "old definition"
    assert "LAYOUT 4FDF0951" in (copy.parent / "definitions" / file.name).read_text()


def test_duration_join_preserves_variants_and_units(refresh, tmp_path):
    (tmp_path / "ItemSparse.csv").write_text("ID,Display_lang\n1,Other\n")
    (tmp_path / "SpellName.csv").write_text(
        "ID,Name_lang\n1,Other\n2,Other\n3,Three\n4,Four\n5,Five\n6,Six\n7,Seven\n8,Eight\n"
    )
    (tmp_path / "SpellMisc.csv").write_text(
        "SpellID,DifficultyID,Attributes[0],DurationIndex,PvPDurationIndex,MinDuration\n"
        "1,0,0,30,0,0\n2,0,0,40,0,0\n3,0,0,0,0,0\n4,0,0,50,0,0\n"
        "5,0,0,30,20,0\n6,0,0,30,0,0\n6,1,0,20,0,0\n7,0,0,30,0,0.5\n8,0,0,60,0,0\n"
    )
    (tmp_path / "SpellDuration.csv").write_text(
        "ID,Duration,DurationPerLevel,MaxDuration,DurationPerResource\n"
        "20,15000,0,15000,0\n30,3750,0,3750,0\n40,-1,0,-1,0\n"
        "50,10000,0,20000,1000\n60,5000,20,5000,0\n"
    )
    path = tmp_path / "index.gz"
    refresh.build(tmp_path, "synthetic", path)
    db = gamedata.read(path)
    assert db.items.ids[1].record() == {"item_id": 1, "name": "Other"}
    a, b = db.search("spell", ["Other"])
    assert a.record()["base_duration_seconds"] == 3.75
    assert b.record()["duration_kind"] == "indefinite"
    assert db.spells.duration_info((1, 2)) == {
        "base_duration_seconds_by_id": {1: 3.75, 2: "indefinite"}
    }
    assert db.spells.duration_info((3, 999)) == {}
    assert db.spells.fixed_seconds((1, 2)) == 3.75
    for ids in [(2,), (1, 3), (1, 4), (1, 999)]:
        assert db.spells.fixed_seconds(ids) is None
    for i in (4, 5, 6, 7, 8):
        assert db.spells.ids[i].record()["duration_kind"] == "variable"
        assert "base_duration_seconds" not in db.spells.ids[i].record()
    (tmp_path / "SpellDuration.csv").write_text("ID,Duration,MaxDuration\n1,1000,1000\n")
    with pytest.raises(ValueError, match="Missing SpellDuration"):
        refresh.build(tmp_path, "bad", path)
    assert gamedata.read(path).release == db.release


def test_enrichment_rejects_other_client_build(refresh, tmp_path, monkeypatch):
    source = tmp_path / "framecraft.gz"
    source.write_bytes(
        gzip.compress(
            b'{"format":1,"build":"abc","items":{"a":["a",[1]]},"spells":{"b":["b",[2]]}}'
        )
    )
    active = tmp_path / "active.gz"
    active.write_bytes(b"previous")
    args = SimpleNamespace(
        output=active,
        from_framecraft=source,
        with_attributes=True,
        wow=tmp_path,
        region="eu",
        locale="enUS",
    )
    monkeypatch.setattr(refresh, "extract", lambda *args: "other build")
    with pytest.raises(ValueError, match="builds differ"):
        refresh.refresh(args)
    assert active.read_bytes() == b"previous"
    assert gamedata.read(source).build == "abc"


def test_broken_refresh_keeps_previous_snapshot(refresh, tmp_path):
    path = tmp_path / "active.gz"
    path.write_bytes(b"previous")
    source = tmp_path / "invalid.gz"
    args = SimpleNamespace(output=path, from_framecraft=source, with_attributes=False)
    for raw in [
        b"bad",
        gzip.compress(b'{"format":2}'),
        gzip.compress(
            b'{"format":1,"build":"abc","items":{"a":["a",[1]]},"spells":{"b":["b",[2]]}}'
        ),
    ]:
        source.write_bytes(raw)
        with pytest.raises((OSError, ValueError)):
            refresh.refresh(args)
        assert path.read_bytes() == b"previous"


def test_missing_data_keeps_exact_ids_and_pinned_spells(tmp_path, monkeypatch):
    monkeypatch.setenv("AURAGOBLIN_GAME_DATA", str(tmp_path / "missing"))
    state = Workspace.start(Start(mode="create"))
    data = json.loads(ai.context(state, "Rejuvenation and item 123456"))
    assert data["capabilities"]["items"] == "unavailable"
    assert data["capabilities"]["exact_item_ids"] == [123456]
    assert any(s["key"] == "druid/Rejuvenation" for s in data["spells"])
    agent = ai.DeepSeek("offline")

    def model(messages, info):
        prompt = next(p.content for p in messages[0].parts if isinstance(p, UserPromptPart))
        public = json.loads(prompt)
        assert [entry["key"] for entry in public["spells"]] == ["druid/Rejuvenation"]
        (supplied,) = public["player_supplied_ids"]
        assert supplied["item_id"] == 123456 and supplied["spell"]["key"] == "id/123456"
        if info.function_tools:
            tools = {t.name: t for t in info.function_tools}
            assert tools.keys() == {"get_capabilities", "search_game"}
            props = tools["search_game"].parameters_json_schema["properties"]
            assert "item_variants" not in props
            assert props["queries"]["items"]["properties"]["use"] == {"const": "aura_family"}
            call = ToolCallPart(
                "search_game", dict(queries=[dict(use="aura_family", query="Seals")])
            )
        else:
            defs = info.output_tools[0].parameters_json_schema["$defs"]
            assert "paladin/Seal of Fury" in defs["Aura"]["properties"]["spells"]["items"]["enum"]
            assert defs["ItemId"]["enum"] == [123456]
            call = ToolCallPart(
                info.output_tools[0].name, dict(result=dict(kind="explain", answer="OK"))
            )
        return ModelResponse(parts=[call])

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(json.dumps(data)))
    assert len(result.hits) == 7


def test_exact_client_item_does_not_offer_unrelated_spells():
    state = Workspace.start(Start(mode="create"))
    data = json.loads(ai.context(state, "Show my Shadowfang Blade proc"))
    assert data["exact_item_matches"] == {"Shadowfang": 1482}
    assert not data["spells"]


@pytest.mark.parametrize(
    "query,expected",
    [
        ("health potion", 929),
        ("health potions", 929),
        ("major health potion", 13446),
        ("minor health potion", 118),
        ("superior health potion", 3928),
        ("greater health potion", 1710),
        ("mana potions", 3827),
        ("heavy mageweave bandages", 8545),
    ],
)
def test_item_discovery_matches_colloquial_names_only_on_search(monkeypatch, query, expected):
    items = gamedata.Index(
        "item",
        {
            "a": ("Healing Potion", [929]),
            "b": ("Major Healing Potion", [13446]),
            "c": ("Minor Healing Potion", [118]),
            "d": ("Superior Healing Potion", [3928, 288896]),
            "e": ("Greater Healing Potion", [1710]),
            "f": ("Mana Potion", [3827]),
            "g": ("Heavy Mageweave Bandage", [8545]),
            "h": ("Waylaid Supplies: Heavy Mageweave Bandages", [220921]),
            "i": ("Manual: Major Healing Potion", [255729]),
        },
    )
    db = gamedata.GameData("example", "local", items, gamedata.Index("spell", {}))
    monkeypatch.setattr(gamedata, "current", lambda: db)
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, f"Track my {query}")
    data = json.loads(prompt)
    assert not data["spells"]  # No Health Funnel or Hunter tracking spells.
    assert not data["capabilities"]["exact_item_ids"]
    assert "exact_item_matches" not in data
    ctx = SimpleNamespace(deps=ai.TurnScope(prompt), run_step=1)
    result = ai.search_game(ctx, [ai.ItemQuery(use="item_cooldown", query=query)])
    assert result["matches"][0] == items.ids[expected].record()
    assert 288896 not in [hit.id for hit in ctx.deps.hits]


def test_item_ending_suggestions_need_a_matching_word_and_respect_exact_names():
    items = gamedata.Index("item", {"a": ("Frosted Pearl", [101]), "b": ("Frosting Pearl", [102])})
    assert [hit.id for hit in items.search("Frosted Pearl", 5)] == [101]
    assert {hit.id for hit in items.search("Frosty Pearls", 5)} == {101, 102}
    assert not items.search("Frosty", 5)
    assert not items.search("Frosty Pearly", 5)
    assert not items.search("Frosty Blue Pearls", 5)
    assert not items.search("Frox Pearl", 5)


def test_category_and_related_aura_lookup_keep_both_namespaces(monkeypatch):
    items = gamedata.Index(
        "item",
        {
            "a": ("Amber Elixir", [484]),
            "b": ("Blue Elixir", [485]),
            "c": ("Box of Elixirs", [486]),
        },
    )
    db = gamedata.GameData(
        "example",
        "local",
        items,
        gamedata.Index("spell", {"e": ("Elixir Effect", [487])}, frozenset({487}), {487: 27500}),
    )
    monkeypatch.setattr(gamedata, "current", lambda: db)
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Elixirs with a separate Elixir Effect indicator")
    ctx = SimpleNamespace(deps=ai.TurnScope(prompt), run_step=1)
    result = ai.search_game(
        ctx,
        [
            ai.ItemQuery(use="item_cooldown", query="elixirs"),
            ai.SpellQuery(use="aura", query="Elixir Effect"),
        ],
    )
    assert {row["item_id"] for row in result["matches"] if "item_id" in row} == {484, 485, 486}
    assert any(row.get("spell") == "id/487" for row in result["matches"])
    assert not items.exact("Elixirs")
    assert [h.id for h in items.search("Blue Elixir", 4)] == [485]


def test_duration_choice_survives_reload_without_granting_old_spell_ids():
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Show my debuff, let me choose the filter")
    hits = (
        gamedata.Hit("spell", "Example", 94876, True, 27500, "unmarked"),
        gamedata.Hit("spell", "Example", 94877, True, "indefinite"),
        gamedata.Hit("spell", "Another", 94878, True, 45000, "NeverSecret"),
    )
    ai.handle_reply(state, prompt, ai.Ask(question="Spell ID or 27.5 seconds?"), hits)
    state = Workspace.model_validate_json(state.model_dump_json())
    prompt = ai.context(state, "The 27.5 second one")
    (offer,) = json.loads(prompt)["open_request"]["duration_options"]
    assert offer == {
        "type": "duration_aura",
        "match_by_duration": {"operator": "=", "seconds": 27.5},
    }
    assert "94876" not in prompt
    icon = dict(offer, unit="player", aura_type="debuff", caster="any")
    reply = ai.Propose.model_validate(
        dict(base_revision=0, design=dict(type="create", icons=[icon]))
    )
    ai.handle_reply(state, prompt, reply)
    state.decide(Decision(proposal_id=state.pending.id, base_revision=0, accept=True))
    trigger = decode(state.export_paste())["d"]["triggers"][1]["trigger"]
    assert trigger["secretUseTotal"] and trigger["secretTotal"] == "27.5"
    assert not trigger.get("auraspellids")
    assert "duration_options" not in ai.context(state, "Next")


@pytest.mark.parametrize(
    "flag,use,offer",
    [
        ("NeverSecret", "aura", False),
        ("AlwaysSecret", "aura", True),
        (None, "aura", True),
        ("unmarked", "spell_cooldown", False),
    ],
)
def test_player_debuff_alternative_depends_on_aura_flag_and_lookup(monkeypatch, flag, use, offer):
    db = gamedata.current()
    hit = gamedata.Hit("spell", "Synthetic", 123, True, 27500, flag)
    monkeypatch.setitem(db.spells.ids, hit.id, hit)
    prompt = ai.context(Workspace.start(Start(mode="create")), "Track a spell")
    ctx = SimpleNamespace(deps=ai.TurnScope(prompt), run_step=1)
    result = ai.search_game(ctx, [ai.SpellQuery(use=use, query="123")])
    (row,) = result["matches"]
    assert row.get("aura_secrecy_flag") == flag
    assert ("player_debuff_alternative" in row) is offer
    if offer:
        assert row["player_debuff_alternative"]["match_by_duration"]["seconds"] == 27.5


def test_typed_game_queries_only_grant_spell_ids_after_lookup():
    state = Workspace.start(Start(mode="create"))
    agent = ai.DeepSeek("offline")
    prompt = ai.context(
        state, "Show an icon while I have the Forbearance debuff, whoever applied it."
    )
    aura = dict(
        type="aura",
        spell="id/25771",
        caster="any",
        unit="player",
        aura_type="debuff",
        display_name="Forbearance",
    )
    proposal = dict(
        kind="propose",
        unmet_request=None,
        base_revision=0,
        design=dict(type="create", icons=[aura]),
    )

    def model(messages, info):
        (tool,) = info.output_tools
        if info.function_tools:
            search = next(t for t in info.function_tools if t.name == "search_game")
            schema = search.parameters_json_schema
            variants = schema["properties"]["queries"]["items"]["discriminator"]
            assert variants["propertyName"] == "use"
            mapping = variants["mapping"]
            assert (
                mapping["inventory_count"] == mapping["item_cooldown"] == mapping["item_equipped"]
            )
            assert mapping["aura"] == mapping["spell_cooldown"] != mapping["inventory_count"]
            assert "25771" not in json.dumps(tool.parameters_json_schema)
            call = ToolCallPart(search.name, dict(queries=[dict(use="aura", query="Forbearance")]))
        else:
            props = tool.parameters_json_schema["$defs"]["Aura"]["properties"]
            choices = tool.parameters_json_schema["$defs"]["Ask"]["properties"]["choices"]
            assert "duration_aura" in choices["description"]
            assert "id/25771" in props["spell"]["enum"]
            assert props["aura_type"] == {"const": "debuff"}
            call = ToolCallPart(tool.name, dict(result=proposal))
        return ModelResponse(parts=[call])

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(prompt))
    with pytest.raises(AuraError):
        ai.handle_reply(state, prompt, result.reply)
    assert state.empty and not state.pending
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert state.pending


@pytest.mark.parametrize("query", ["Superior Healing Potion", "Superior Health Potion"])
def test_item_schema_expands_after_search_without_a_stale_default(query):
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Track Healthstone and superior health potion with their counts.")
    agent = ai.DeepSeek("offline")
    assert json.loads(prompt)["capabilities"]["exact_item_ids"] == [5509]

    def model(messages, info):
        (tool,) = info.output_tools
        defs = tool.parameters_json_schema["$defs"]
        public = next(p.content for p in messages[0].parts if isinstance(p, UserPromptPart))
        assert "exact_item_ids" not in json.loads(public)["capabilities"]
        if info.function_tools:
            assert defs["ItemId"]["enum"] == [5509]
            assert defs["Item"]["default"]["item_id"] == 5509
            call = ToolCallPart(
                "search_game",
                dict(queries=[dict(use="item_cooldown", query=query)]),
            )
        else:
            assert defs["ItemId"]["enum"] == [3928, 5509]
            assert "default" not in defs["Item"]
            assert {row["item_id"] for row in defs["Item"]["examples"]} == {3928, 5509}
            icons = [
                dict(
                    type="cooldown",
                    display_name=str(n),
                    source=dict(type="item", item_id=n),
                    inventory_count=n,
                    show="always",
                )
                for n in (5509, 3928)
            ]
            design = dict(type="create", group_name="Recovery", icons=icons)
            call = ToolCallPart(
                tool.name,
                dict(
                    result=dict(kind="propose", unmet_request=None, base_revision=0, design=design)
                ),
            )
        return ModelResponse(parts=[call])

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(prompt))
    with pytest.raises(AuraError, match="offered item"):
        ai.handle_reply(state, prompt, result.reply)
    ai.handle_reply(state, prompt, result.reply, result.hits)
    state.decide(Decision(proposal_id=state.pending.id, base_revision=0, accept=True))
    assert state.summary("node_3").source.item_id == state.summary("node_3").inventory_count == 3928


def test_turn_bound_game_search_populates_schema_and_validates_export():
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Track the improved stone and a bandaging lockout.")
    agent = ai.DeepSeek("offline")
    schema_steps = []

    def model(messages, info):
        (tool,) = info.output_tools
        defs = tool.parameters_json_schema["$defs"]
        schema_steps.append(defs)
        if len(schema_steps) == 1:
            assert "19008" not in json.dumps(defs) and "11196" not in prompt
            assert {t.name for t in info.function_tools} == {
                "get_capabilities",
                "search_game",
                "compare_auras",
            }
            part = ToolCallPart(
                "search_game",
                {
                    "queries": [
                        {"use": "inventory_count", "query": "Healthstone"},
                        {"use": "aura", "query": "Recently Bandaged"},
                    ],
                    "item_variants": True,
                },
            )
        else:
            assert not info.function_tools
            returned = next(p.content for p in messages[-1].parts if isinstance(p, ToolReturnPart))
            assert len(json.dumps(returned).encode()) <= catalogue.MAX_LOOKUP
            assert {"name": "Healthstone", "item_id": 19008} in returned["matches"]
            assert not any(
                "spell" in record and record["name"] == "Healthstone"
                for record in returned["matches"]
            )
            assert any(
                record.get("spell") == "id/11196"
                and record["name"] == "Recently Bandaged"
                and record.get("base_duration_seconds") == 60
                and record.get("aura_secrecy_flag") == "unmarked"
                and record.get("player_debuff_alternative")
                == {
                    "type": "duration_aura",
                    "match_by_duration": {"operator": "=", "seconds": 60},
                }
                for record in returned["matches"]
            )
            assert all(
                "player_debuff_alternative" not in row
                for row in returned["matches"]
                if row.get("spell") != "id/11196"
            )
            assert 19008 in defs["ItemId"]["enum"] and 11196 not in defs["ItemId"]["enum"]
            assert "id/11196" in defs["Aura"]["properties"]["spell"]["enum"]
            assert "NeverSecret" in defs["Aura"]["description"]
            assert "aura_type" in defs["Aura"]["required"]
            icons = [
                dict(
                    type="cooldown",
                    source=dict(type="item", item_id=19008),
                    display_name="Healthstone",
                    inventory_count=19008,
                    show="always",
                ),
                dict(
                    type="aura",
                    spell="id/11196",
                    unit="player",
                    aura_type="debuff",
                    caster="any",
                    display_name="Recently Bandaged",
                ),
            ]
            part = ToolCallPart(
                tool.name,
                dict(
                    result=dict(
                        kind="propose",
                        unmet_request=None,
                        base_revision=0,
                        design=dict(type="create", icons=icons, group_name="Recovery"),
                    )
                ),
            )
        return ModelResponse(
            parts=[part],
            usage=RequestUsage(input_tokens=90, output_tokens=25, cost=Decimal("0.0001")),
            provider_details={"cost": 0.0001},
        )

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(prompt))
    assert result.requests == len(schema_steps) == 2
    with pytest.raises(AuraError):
        ai.handle_reply(state, prompt, result.reply)
    assert not state.pending
    ai.handle_reply(state, prompt, result.reply, result.hits)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    rows = decode(state.export_paste())["c"]
    assert rows[1]["triggers"][1]["trigger"]["itemName"] == 19008
    assert state.summary("node_2").inventory_count == 19008
    assert state.summary("node_3").spell == "Recently Bandaged (spell 11196)"
    assert rows[2]["triggers"][1]["trigger"]["debuffType"] == "HARMFUL"


def test_manual_search_and_variant_limits(tmp_path):
    with TestClient(create_app(tmp_path / "game.db")) as client:
        assert "items" not in client.get("/catalogue/icon").json()

        def query(kind, q):
            return client.get("/catalogue/game", params={"kind": kind, "q": q})

        assert [r["item_id"] for r in query("item", "Healthstone").json()["matches"]] == [
            5509,
            19008,
            19009,
        ]
        assert all("spell" in r for r in query("spell", "Healthstone").json()["matches"])
        timed, indefinite = query("spell", "Recently Bandaged").json()["matches"]
        assert timed["base_duration_seconds"] == 60
        assert timed["aura_secrecy_flag"] == indefinite["aura_secrecy_flag"] == "unmarked"
        assert indefinite["duration_kind"] == "indefinite"
        assert len(query("both", "a").json()["matches"]) <= 24
        assert query("raw", "x").status_code == query("item", "x" * 81).status_code == 422
