"""Exercise the pinned unit trigger compiler and numeric text renderer on synthetic states."""

from typing import Any

from activation_cases import _function
from build_catalogue import declarations, fields, parse
from lupa.lua51 import LuaRuntime
from pins import source
from tree_sitter import Node

from aura_goblin.editing import Proposal, SetConditions, TrackResource, as_table, verify_reexport
from aura_goblin.history import History, create_document
from aura_goblin.regions import Bar, Text
from aura_goblin.resources import ResourceFilter, ResourceSettings, triggers
from aura_goblin.serialization import equal


def verify_resources(harness: Any, core: Node, events: dict, fetch: bool) -> None:
    generic = parse(source("GenericTrigger", fetch))
    types = declarations(parse(source("Types", fetch)))
    lua = LuaRuntime(register_eval=False, register_builtins=False, max_memory=4 * 1024 * 1024)
    execute = lua.eval(b"""
      (function()
        local function noop() end
        local function yes() return true end
        local function no() return false end
        local env={table=table,string=string,type=type,math=math,select=select,tonumber=tonumber,
            next=next,pairs=pairs,ipairs=ipairs,tostring=tostring,tinsert=table.insert,tconcat=table.concat,
            Round=function(x) return math.floor(x+0.5) end,floor=math.floor,ceil=math.ceil,issecretvalue=no,hasanysecretvalues=no,
            Private={ExecEnv={UnitIsUnit=no,ParseNameCheck=noop,ParseStringCheck=noop},dynamic_texts={},format_types={}},
            WeakAuras={newFeatureString="",UnitNameWithRealm=noop,UnitExistsFixed=yes,
                SpecForUnit=noop,UnitRaidRole=noop,GetPlayerReaction=noop,IsOptionsOpen=no},
            L=setmetatable({},{__index=function(_,k) return k end}),
            unitHelperFunctions={SpecificUnitCheck=function() return "local specificUnitCheck=true;" end},
            constants={},CurveConstants={ScaleTo100=1},UnitGUID=noop,strsplit=noop,UnitClass=noop,UnitGroupRolesAssigned=noop,
            UnitIsDeadOrGhost=no,UnitIsConnected=yes,UnitHealth=function() return 735 end,
            UnitHealthMax=function() return 1000 end,UnitHealthMissing=function() return 265 end,
            UnitHealthPercent=function() return 73.5 end,GetUnitChargedPowerPoints=function() return {} end,
            GetComboPoints=function() return 2 end}
        env.UnitPowerType=function() return env.active end
        env.UnitPower=function(_,p) return (p or env.active)==0 and 735 or 35 end
        env.UnitPowerMax=function(_,p) return (p or env.active)==0 and 1000 or 100 end
        return function(s) return setfenv(assert(loadstring(s)),env)() end
      end)()
    """)
    routines = [
        _function(generic, k)
        for k in ("TestForToggle", "singleTest", "ConstructTest", "ConstructFunction")
    ]
    prototypes = parse(source("Prototypes", fetch))
    routines.extend(
        _function(prototypes, k) for k in ("Private.PowerFilterable", "Private.PlayerUnitTrigger")
    )
    routines.extend(
        _function(core, k)
        for k in (
            "ReplaceValuePlaceHolders",
            "nextState",
            "HiddenText",
            "FormatStateValue",
            "ValueForSymbol",
            "Private.ReplacePlaceHolders",
            "Private.ParseTextStr",
            "Private.CreateFormatters",
        )
    )
    routines.extend(
        [
            b"local simpleFormatters = " + types["simpleFormatters"].text,
            b"Private.format_types.Number = "
            + fields(types["Private.format_types"])["Number"].text,
            b"""
        local function render(test,power,unit,fields,key)
            active=power
            local state={show=true}
            if not test(state,"UNIT_DISPLAYPOWER",unit) then return "inactive" end
            local function getter(name,default)
                local v=fields[key .. "_format_" .. name]
                if v==nil then return default end
                return v
            end
            local token=fields[key]
            local formats=Private.CreateFormatters(token,getter,false,{})
            local text=Private.ReplacePlaceHolders(token,{state=state},nil,false,formats)
            return state.progressType,state.value,state.total,text
        end
        return ConstructFunction,render
        """,
        ]
    )
    compile_trigger, render = execute(b"\n".join(routines))
    for kind, code in (
        ("health", None),
        ("primary", None),
        ("mana", 0),
        ("rage", 1),
        ("focus", 2),
        ("energy", 3),
        ("combo_points", 4),
    ):
        unit = "target" if kind == "health" else "player"
        event = "Health" if kind == "health" else "Power"
        # Only fixed test inputs and verified FA code reach the compiler.
        expected = dict(type="unit", event=event, unit=unit, use_unit=True)
        if code is not None:
            expected.update(use_powertype=True, powertype=code)
        prototype = execute(b"return " + events[event].text)
        src = compile_trigger(prototype, lua.table_from(expected))
        test = execute(src)
        for fmt in ("current", "maximum", "current_max", "percent"):
            for display in (Bar(type="bar", color="#0000FF"), Text(type="text")):
                op = TrackResource(
                    op="track_resource",
                    resource=ResourceSettings(kind=kind, unit=unit, value=fmt),
                    display=display,
                )
                doc = create_document(Proposal(base_revision=0, operations=(op,)))
                saved = History.start(harness.check_import(doc.paste)).current
                verify_reexport(doc, saved)
                row = as_table(saved.original["d"])
                assert equal(as_table(as_table(row["triggers"])[1])["trigger"], expected)
                layer = as_table(as_table(row["subRegions"])[3]) if display.type == "bar" else row
                field = "text_text" if display.type == "bar" else "displayText"
                for active in (0, 3):
                    high = kind in ("health", "mana") or (kind == "primary" and active == 0)
                    current = 735 if high else 2 if kind == "combo_points" else 35
                    maximum = 1000 if high else 100
                    value = {
                        "current": str(current),
                        "maximum": str(maximum),
                        "current_max": f"{current} / {maximum}",
                        "percent": f"{74 if high else current}%",
                    }[fmt]
                    result = render(test, active, unit, lua.table_from(dict(layer)), field)
                    assert result == ("static", current, maximum, value), (kind, fmt, result)
    verify_filters(lua, execute, compile_trigger, events)
    verify_curves(harness, lua, execute, fetch)


def verify_filters(lua, execute, compile_trigger, events):
    for kind, metric, actual in [
        ("health", "maximum", 1000),
        ("mana", "maximum", 1000),
        ("combo_points", "current", 2),
        ("combo_points", "percent", 2),
        ("combo_points", "deficit", 98),
    ]:
        for lower, upper, active in (
            (actual, actual + 1, True),
            (actual + 1, actual + 2, False),
            (actual - 1, actual, False),
        ):
            settings = ResourceSettings(
                kind=kind,
                filters=(
                    ResourceFilter(metric=metric, op=">=", value=lower),
                    ResourceFilter(metric=metric, op="<", value=upper),
                ),
            )
            trigger = as_table(as_table(triggers(settings)[1])["trigger"])
            prototype = execute(b"return " + events[trigger["event"]].text)
            test = execute(compile_trigger(prototype, lua.table_from(trigger, recursive=True)))
            assert bool(test(lua.table(show=True), "UNIT_DISPLAYPOWER", "player")) == active, (
                kind,
                metric,
                lower,
                upper,
            )


def verify_curves(harness, lua, execute, fetch):
    """Compile synthetic exports with FA and sample the step curves Blizzard would evaluate."""
    source_bytes = source("Conditions", fetch)
    root = parse(source_bytes)
    curve = source_bytes[
        source_bytes.index(b"local PowerCurve = {}") : source_bytes.index(
            b"local function CreateTestForCondition("
        )
    ]
    routines = [curve, b"local powerCurveOps = " + declarations(root)["powerCurveOps"].text]
    routines.extend(
        _function(root, name)
        for name in (
            "ParseProperty",
            "ResolveBaseProperty",
            "GetBaseProperty",
            "CurveTriggerKind",
            "IsCurveVariable",
            "PowerCurveExpression",
            "FindCurveTrigger",
            "CurveSetup",
            "PowerCurveCode",
        )
    )
    compile_curve = execute(
        b"\n".join(routines)
        + b"""
        Private.ExecEnv.conditionHelpers={}
        Private.AuraWarnings={UpdateWarning=function() end}
        Private.BlizzardAuraDisplay={Enabled=function() return false end}
        issecretvalue=function(value) return value=="hidden" end
        C_CurveUtil={CreateCurve=function() return {
          SetType=function() end, AddPoint=function(self,x,y) self[#self+1]={x,y} end
        } end}
        Enum={LuaCurveType={Step=1}}
        local function sample(points)
            local result
            for _,point in ipairs(points) do
                if point[1]<=fraction then result=point[2] end
            end
            return result
        end
        UnitHealthPercent=function(_,_,curve) return sample(curve) end
        UnitPowerPercent=function(_,_,_,curve) return sample(curve) end
        return PowerCurveCode
    """
    )
    prototype = source("RegionPrototype", fetch)
    alpha = prototype[
        prototype.index(b'properties["alpha"] = {') : prototype.index(
            b"if defaultsForRegion and defaultsForRegion.progressSource"
        )
    ]
    for kind, region, prop, display in (
        ("health", "AuraBar", "barColor", Bar(type="bar", color="#0000FF")),
        ("mana", "Text", "color", Text(type="text", color="#0000FF")),
    ):
        fields_by_key = fields(declarations(parse(source(region, fetch)))["properties"])
        properties = execute(b"local properties={} do\n" + alpha + b"\nreturn properties")
        for key in (prop, prop + "FromBoolean"):
            properties[key] = execute(b"return " + fields_by_key[key].text)
        color = "bar_color" if region == "AuraBar" else "text_color"
        rules = SetConditions.model_validate(
            dict(
                op="set_conditions",
                conditions=[
                    dict(
                        when="resource_percent",
                        op="<",
                        value=50,
                        effects=[dict(property=color, value="#FFFF00")],
                    ),
                    dict(
                        when="resource_current",
                        op="<=",
                        value=200,
                        effects=[dict(property=color, value="#FF0000")],
                    ),
                    dict(
                        when="resource_deficit",
                        op=">=",
                        value=750,
                        effects=[dict(property="alpha", value=0)],
                    ),
                ],
            )
        )
        track = TrackResource(
            op="track_resource", resource=ResourceSettings(kind=kind), display=display
        )
        doc = create_document(Proposal(base_revision=0, operations=(track, rules)))
        saved = History.start(harness.check_import(doc.paste)).current
        verify_reexport(doc, saved)
        row = as_table(saved.original["d"])
        code = compile_curve(lua.table_from(row, recursive=True), properties, lua.table())
        run = execute(
            """
          local region={}
          return function(uid,value,hidden)
            fraction=value/1000
            local v=hidden and "hidden" or value
            local state={{unit="player",show=true,powertype=0,total=1000,health=v,power=v}}
            local newActiveConditions,propertyChanges={},{}
          """
            + code
            + """
            return propertyChanges
          end"""
        )
        for current in (1000, 500, 499, 251, 250, 201, 200, 0, 800, 100):
            changes = run(row["uid"], current, True)
            rgb = (1, 0, 0) if current <= 200 else (1, 1, 0) if current < 500 else (0, 0, 1)
            assert tuple(changes[prop][i] for i in (1, 2, 3, 4)) == (*rgb, 1), (kind, current)
            assert changes["alpha"] == (0 if current <= 250 else 1)
        restored = run(row["uid"], 900, False)
        assert restored[prop][3] == 1 and restored["alpha"] == 1
