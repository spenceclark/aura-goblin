-- Offline stubs for the printable v2 route only. No events or timers run.
local libraries = ...
local function noop() end
libraries["AceComm-3.0"] = { RegisterComm = noop }
libraries.Chomp = { RegisterAddonPrefix = noop }
libraries["LibSharedMedia-3.0"] = {}
LibStub = setmetatable({ GetLibrary = function(_, key) return libraries[key] end },
    { __call = function(_, key) return libraries[key] end })
ChatFrame_AddMessageEventFilter = noop
StaticPopupDialogs = {}
EventRegistry = { RegisterCallback = noop }
bit = {}
time = os.time
max = math.max
function InCombatLockdown() return false end
function CopyTable(value)
    if type(value) ~= "table" then return value end
    local copy = {}
    for k, v in pairs(value) do copy[k] = CopyTable(v) end
    return copy
end

local db = {}
WeakAuras = {
    IsLibsOK = function() return true end,
    GetData = function(name) return db[name] end,
    InternalVersion = function() return 94 end,
    IsOptionsOpen = function() return true end,
    versionString = "1.4.73", BuildInfo = 16001,
    L = setmetatable({}, { __index = function(_, key) return key end }),
}
ForeverAuras = WeakAuras

local function frame()
    return { RegisterEvent = noop, SetScript = noop, GetScript = noop, Hide = noop }
end
local function descendants(root, groupsOnly)
    local function walk(node)
        for _, name in ipairs(node.controlledChildren or {}) do
            local child = db[name]
            if not groupsOnly or child.controlledChildren then coroutine.yield(child) end
            walk(child)
        end
    end
    return coroutine.wrap(function() walk(root) end)
end
CreateFrame = frame
local private = {
    subRegionTypes = { subtext = { default = {} } },
    callbacks = EventRegistry,
    frames = {},
    TimedAPI = function() return frame, noop, noop, {} end,
    ProfiledEvent = noop,
    LoadOptions = function() return true end,
    GetDataByUID = function(uid)
        for _, row in pairs(db) do
            if row.uid == uid then return row end
        end
    end,
    TraverseAllChildren = function(root) return descendants(root, false) end,
    TraverseSubGroups = function(root) return descendants(root, true) end,
    non_transmissable_fields = { parent = true, controlledChildren = true },
    non_transmissable_fields_v2000 = {},
    ExecEnv = {},
}

local function export(shape)
    local function add(name, parent, children)
        db[name] = {
            id = name, uid = "testUID000" .. name, internalVersion = 94,
            parent = parent, controlledChildren = children,
            regionType = children and "group" or "icon",
            width = 48, height = 48,
            triggers = { { trigger = {type = "secretAura", unit = "player",
                debuffType = "HELPFUL", auraspellids = {"774"} }, untrigger = {} } },
            payload = { true, false, [7] = "Flamme 火", ["7"] = -12.5, x = 2^40,
                y = 1e-7, z = -9000, binaryFloat = math.pi },
        }
    end
    if shape == "icon" then
        add("A")
    else
        local nested = shape == "nested"
        add("A", nil, {"B", "C"})
        add("B", "A", nested and {"D"} or nil)
        if nested then add("D", "B") end
        add("C", "A")
    end
    return private.DisplayToString("A", true)
end

local function compareValues(a, b)
    assert(type(a) == type(b), "type mismatch")
    if type(a) ~= "table" then
        assert(a == b, "value mismatch")
        return
    end
    for k, v in pairs(a) do compareValues(v, b[k]) end
    for k in pairs(b) do assert(a[k] ~= nil, "unexpected key") end
end
local function compare(before, after)
    local original = private.StringToTable(before, true)
    assert(type(original) == "table")
    compareValues(original, private.StringToTable(after, true))
end
-- Exercise the pinned Import path up to the UI boundary on our own fixtures.
-- Only the Modern display migration portion of PreAdd is represented here.
local function prepare(paste, target)
    local captured
    local display = private.BlizzardAuraDisplay
    display.FlowLimit, display.FlowGrowth, display.FlowProblem = noop, noop, noop
    display.PrepareGroupImport = function(row, parent)
        assert(row.parent == (parent and parent.id))
    end
    WeakAuras.PreAdd = function(row) display.Migrate(row) end
    private.OpenUpdate = function(root, children, existing)
        assert(existing == target)
        captured = {d = root, c = children}
    end
    local _, problem = WeakAuras.Import(paste, target)
    assert(captured, problem or "import did not reach the review dialog")
    return captured
end

local function check_import(paste)
    db = {}
    local imported = prepare(paste)
    local root = imported.d
    db[root.id] = root
    for _, child in ipairs(imported.c or {}) do db[child.id] = child end
    -- Check the UID update path and reject an unrelated target.
    local updated = prepare(paste, root)
    compareValues(imported, updated)
    db.unrelated = { uid = "unrelated" }
    assert(WeakAuras.Import(paste, "unrelated") == false)
    db.unrelated = nil
    -- Re-export from the prepared database. A second pass must be stable.
    local saved = private.DisplayToString(root.id, true)
    compareValues(imported, prepare(saved))
    local again = private.StringToTable(saved, true)
    local before = private.StringToTable(paste, true)
    assert(again.v == before.v and again.d.uid == before.d.uid)
    assert(#(again.c or {}) == #(before.c or {}))
    for index, row in ipairs(again.c or {}) do
        assert(row.uid == before.c[index].uid and row.id == before.c[index].id)
    end
    return saved
end

local function check_candidate(paste)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    assert(data.subRegions[2].type == "subglow", "migration replaced the glow")
    local problem = display.Validate(data)
    assert(not problem, problem)
    assert(display.Eligible(data))
    local trigger = display.GetTrigger(data)
    assert(display.ShowOn(trigger) == "showOnActive")
    assert(not display.RemainingWindow(trigger))
    assert(data.load.use_class_and_spec and data.load.class_and_spec.single == 1484)
    assert(trigger.unit == "player" and trigger.debuffType == "HELPFUL")
    assert(trigger.nativeFilters.PLAYER == true)
    assert(display.FilterString(trigger) == "HELPFUL|PLAYER")
    compareValues(private.GetAuraSpellRanks(774), display.GetSpellIDs(trigger, true))
    local seconds, element, index, above = display.LateGlowSpec(data, trigger)
    assert(seconds == 5 and not above and element.glow == false)
    assert(data.subRegions[index].type == "subglow")
end

-- Exercise the pinned validator and filter calculations with the required
-- client features present. No UI rendering or combat events are simulated.
local function check_total_duration(paste, operator, seconds, native, candidates)
    local enum, strings, curves, color = Enum, C_StringUtil, C_CurveUtil, CreateColor
    Enum = setmetatable({
        LuaCurveType = { Step = 1 },
        DurationTextBindingProperty = { RemainingDuration = 1, TotalDuration = 2 }
    }, { __index = enum or {} })
    C_StringUtil, C_CurveUtil, CreateColor = { CreateNumericRuleFormatter = noop }, { CreateColorCurve = noop }, noop
    local display = private.BlizzardAuraDisplay
    -- SecretAuraFlow is outside the harness. A standalone icon uses its own anchor.
    local anchor = display.FrameAnchorType
    display.FrameAnchorType = anchor or function(row)
        assert(not row.parent and row.anchorFrameType == "SCREEN")
        return row.anchorFrameType
    end
    local data = prepare(paste).d
    local problem = display.Validate(data)
    assert(not problem, problem)
    local trigger = display.GetTrigger(data)
    assert(display.ShowOn(trigger) == "showOnActive")
    local op, total = display.TotalFilter(trigger)
    assert(op == operator and total == seconds)
    local filters = display.RawCandidateFilters(data)
    assert(not filters.includeSpellIDs and not filters.excludeSpellIDs)
    if candidates then
        assert(display.FilterString(trigger) == native, "unexpected native aura filters")
        candidates.maxDuration = filters.maxDuration -- Checked independently by the gate below.
        compareValues(candidates, filters)
    end
    local lo, hi = display.DurationGate(data, trigger)
    if op == "=" then
        assert(lo <= seconds and hi >= seconds and filters.maxDuration > seconds)
    elseif op == ">=" then
        assert(lo <= seconds and not hi and not filters.maxDuration)
    else
        assert(not lo and not hi and filters.maxDuration > seconds)
    end
    display.FrameAnchorType = anchor
    Enum, C_StringUtil, C_CurveUtil, CreateColor = enum, strings, curves, color
end

-- An any-spell icon validates, tracks exactly the chosen IDs and filters as asked.
local function check_spell(paste, ids, unit, mine, filter)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local problem = display.Validate(data)
    assert(not problem, problem)
    assert(display.Eligible(data), "not a Modern display")
    local trigger = display.GetTrigger(data)
    assert(trigger.unit == unit, "unit")
    assert(trigger.debuffType == filter, "aura type")
    assert(display.FilterString(trigger) == filter .. (mine and "|PLAYER" or ""), "aura filter")
    assert((trigger.nativeFilters and trigger.nativeFilters.PLAYER) == (mine or nil), "caster filter")
    compareValues(ids, display.GetSpellIDs(trigger, false))
    local seconds = display.LateGlowSpec(data, trigger)
    assert(seconds == 5, "expiry glow")
end

-- A separate test import lets a Paladin export both a leaf and a nested tree.
-- Start with a freshly generated tracker so it shares no UIDs with the example.
local function nested_example(paste, subgroupUID)
    local group = private.StringToTable(paste, true)
    local root, seal, target = group.d, group.c[1], group.c[2]
    local branch = CopyTable(root)
    root.id, branch.id = "AuraGoblin M0 - Nested", "AuraGoblin M0 - Debuffs"
    seal.id, target.id = "AuraGoblin M0 - Seal", "AuraGoblin M0 - Judgements"
    branch.uid, branch.xOffset, branch.yOffset = subgroupUID, 0, 0
    root.controlledChildren = {seal.id, branch.id}
    branch.controlledChildren = {target.id}
    seal.parent, branch.parent, target.parent = root.id, root.id, branch.id
    db = { [root.id] = root, [seal.id] = seal, [branch.id] = branch, [target.id] = target }
    return private.DisplayToString(root.id, true)
end

local function check_paladin(paste)
    local group = prepare(paste)
    assert(group.d.regionType == "group")
    local rows = group.c
    if #rows == 3 then
        assert(rows[2].regionType == "group" and rows[3].parent == rows[2].id)
        rows = {rows[1], rows[3]}
    end
    assert(#rows == 2)
    local display = private.BlizzardAuraDisplay
    -- Use build 70374's bundled names in place of the live spell API.
    local names = { [20164] = "Seal of Justice" }
    for name, ids in pairs(private.spellNameData) do
        for _, id in ipairs(ids) do names[id] = name end
    end
    C_Spell = { GetSpellName = function(id) return names[id] end }
    GetBuildInfo = function() return "Forever", private.spellNameDataBuild end
    for i, row in ipairs(rows) do
        assert(display.Eligible(row))
        local problem = display.Validate(row)
        assert(not problem, problem)
        local trigger = display.GetTrigger(row)
        assert(display.ShowOn(trigger) == "showOnActive")
        assert(display.TextKind(row.subRegions[2].text_text, row) == "duration")
        assert(display.TextKind(row.subRegions[4].text_text, row) == "name")
        assert(display.MaxAuras(row) == (i == 1 and 1 or 7))
        assert(display.Growth(row) == "DOWN")
        local ids = display.RawCandidateFilters(row).includeSpellIDs
        local expected = i == 1 and {20920, 1311656, 20164, 20349, 20293, 20357, 20308}
            or {20467, 1311650, 20184, 20346, 20187, 20355, 21183}
        for _, id in ipairs(expected) do assert(ids[id], "missing ID " .. id) end
        assert(not ids[20271] and not ids[i == 1 and 20185 or 20165])
    end
end

-- Each selected Judgement must expand to exactly the IDs of that effect in
-- the pinned client name data. The cast itself is a separate cooldown.
local function check_judgement(paste, name, ids, mine)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local problem = display.Validate(data)
    assert(not problem, problem)
    assert(display.Eligible(data) and display.MaxAuras(data) == 1)
    local trigger = display.GetTrigger(data)
    assert(trigger.unit == "target" and display.UsesRankSpellIDs(trigger))
    assert(not display.UsesSpellIDs(trigger))
    assert(display.FilterString(trigger) == (mine and "HARMFUL|PLAYER" or "HARMFUL"))
    compareValues({name}, trigger.auraRankSpellIDs)
    compareValues(ids, private.spellNameData[name])
    local expected = {}
    for _, id in ipairs(ids) do expected[id] = true end
    assert(not expected[20271])
    compareValues(expected, display.RawCandidateFilters(data).includeSpellIDs)
end
-- Compare the actual expanded union, including after FA imports and re-exports.
local function check_union(paste, unit, filter, ids)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local problem = display.Validate(data)
    assert(not problem, problem)
    local trigger = display.GetTrigger(data)
    assert(display.Eligible(data) and display.MaxAuras(data) == 1)
    assert(display.UsesRankSpellIDs(trigger) and not display.UsesSpellIDs(trigger))
    assert(trigger.unit == unit and display.FilterString(trigger) == filter)
    local expected = {}
    for _, id in ipairs(ids) do
        expected[id] = true
        -- Native Name(s) expands spellbook ranks to all same-name variants.
        local name = C_Spell.GetSpellName(id)
        for _, variant in ipairs(private.spellNameData[name] or {}) do expected[variant] = true end
    end
    compareValues(expected, display.RawCandidateFilters(data).includeSpellIDs)
end
local function check_edit(paste, expectedIndex)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local problem = display.Validate(data)
    assert(not problem, problem)
    assert(data.width == 60 and data.height == 60 and data.xOffset == 0 and data.yOffset == -90)
    local seconds, element, index, above = display.LateGlowSpec(data, display.GetTrigger(data))
    assert(seconds == 4 and not above and not element.glow and index == expectedIndex)
end

-- Run the pinned Private.Modernize on every display of a synthetic export and compare
-- the result with the Python migration of the same export.
local function check_migration(paste, expected)
    local before = private.StringToTable(paste, true)
    local after = private.StringToTable(expected, true)
    local rows, wanted = {before.d, unpack(before.c or {})}, {after.d, unpack(after.c or {})}
    for i, row in ipairs(rows) do
        private.Modernize(row)
        compareValues(row, wanted[i])
    end
end

-- Import a separate copy while the original is installed. Nothing may match an existing
-- UID or name, and every parent link must resolve inside the copy (PrepareGroupImport).
local function check_copy(original, copy)
    db = {}
    local installed = prepare(original)
    db[installed.d.id] = installed.d
    for _, child in ipairs(installed.c or {}) do db[child.id] = child end
    local copied = prepare(copy)
    local inside = { [copied.d.id] = true }
    for _, row in ipairs({copied.d, unpack(copied.c or {})}) do
        assert(not db[row.id] and not private.GetDataByUID(row.uid), "copy matches the original")
        inside[row.id] = true
    end
    for _, row in ipairs(copied.c or {}) do
        assert(row.parent == nil or inside[row.parent], "parent outside the copy")
        local frame = row.anchorFrameFrame
        if row.anchorFrameType == "SELECTFRAME" and frame then
            local target = private.AuraFrameTarget and private.AuraFrameTarget(frame)
                or frame:match("^%a+:(.*)$")
            assert(not db[target], "anchored to the original")
        end
        local glows = {}
        for _, key in ipairs({"start", "finish"}) do
            if row.actions and row.actions[key] then glows[#glows + 1] = row.actions[key] end
        end
        for _, condition in ipairs(row.conditions or {}) do
            for _, change in ipairs(condition.changes or {}) do
                if change.property == "glowexternal" and type(change.value) == "table" then
                    glows[#glows + 1] = change.value
                end
            end
        end
        for _, glow in ipairs(glows) do
            local target = glow.glow_frame_type == "FRAMESELECTOR"
                and type(glow.glow_frame) == "string" and glow.glow_frame:match("^%a+:(.*)$")
            assert(not target or not db[target], "glows the original")
        end
    end
end

-- A converted group imports with its members inside it, and every rebuilt Modern icon passes
-- the pinned display's own validation.
local function check_conversion(paste, only)
    db = {}
    local imported = prepare(paste)
    local rebuilt = 0
    local listed = {}
    if type(only) == "table" then for _, name in ipairs(only) do listed[name] = true end end
    for _, row in ipairs(imported.c or {}) do
        assert(row.parent ~= nil, "member outside the group")
        local trigger = row.triggers and row.triggers[1] and row.triggers[1].trigger
        if trigger and trigger.type == "secretAura" and (only == true or (only and listed[row.id]) or (not only and row.id:find(" %(converted%)$"))) then
            local display = private.BlizzardAuraDisplay
            local problem = display.Validate(row)
            assert(not problem, problem)
            assert(display.Eligible(row), "rebuilt icon is not a Modern display")
            rebuilt = rebuilt + 1
        end
    end
    return rebuilt
end

local function check_region(paste, region, token)
    local row = prepare(paste).d
    assert(row.regionType == region)
    assert(row.subRegions[1].type == "subbackground")
    if region == "text" then
        assert(row.displayText == token and row.automaticWidth == "Fixed")
        assert(row.fixedWidth == row.width and row.fontSize >= 6)
    else
        assert(row.subRegions[2].type == "subforeground")
        assert(row.progressSource[1] == -1 and row.progressSource[2] == "")
    end
    if row.triggers[1].trigger.type == "secretAura" then
        local display = private.BlizzardAuraDisplay
        -- Roster displays are outside the harness. The two supported bar tokens
        -- refer to the single tracked aura, never a roster member.
        local roster = display.GroupRosterTextToken
        display.GroupRosterTextToken = roster or function(token)
            assert(token == "%p" or token == "%n")
            return nil
        end
        local problem = display.Validate(row)
        assert(not problem, problem)
        assert(display.Eligible(row), "not an eligible Modern region")
        display.GroupRosterTextToken = roster
        assert(display.ShowOn(display.GetTrigger(row)) == "showOnActive")
    end
end

-- One scoped edit per revision: the seal row glows below 3 s and the last row is 52 x 40.
local function check_group_edit(paste)
    local group = prepare(paste)
    local rows = group.c
    local display = private.BlizzardAuraDisplay
    local seal, last = rows[1], rows[#rows]
    local problem = display.Validate(seal)
    assert(not problem, problem)
    local seconds, element = display.LateGlowSpec(seal, display.GetTrigger(seal))
    assert(seconds == 3 and element.glow == false)
    assert(last.width == 52 and last.height == 40)
    for i = 2, #rows - 1 do assert(not rows[i].conditions or not rows[i].conditions[1]) end
end

-- Run the Modern aura renderer against simple frame and animation recorders.
local function glowFrame()
    local frame = {}
    function frame:SetSize(w,h) self.w, self.h = w,h end
    function frame:SetVertexColor(r,g,b,a) self.rgba = {r,g,b,a} end
    function frame:SetDuration(s) self.seconds = s end
    frame.CreateAnimationGroup, frame.CreateAnimation = glowFrame, glowFrame
    function frame:CreateTexture()
        local texture = glowFrame()
        texture.GetParent = function() return self end
        return texture
    end
    for _, method in ipairs({"SetPoint","ClearAllPoints","Show","Hide","SetBlendMode","SetAtlas",
        "SetTexture","SetTexCoord","SetLooping","Stop","SetDesaturated","SetFlipBookRows",
        "SetFlipBookColumns","SetFlipBookFrames","SetFlipBookFrameWidth","SetFlipBookFrameHeight",
        "SetClipsChildren","SetRotation","AddAuraShownAnimation","SetTarget","SetOrder",
        "SetStartDelay","SetOffset"}) do frame[method] = noop end
    return frame
end
local glowPrivate = {TimedAPI = function() return glowFrame, noop, noop end, BlizzardAuraDisplay = {}}
local function check_glow_style(paste, kind)
    local data = prepare(paste).d
    local entry, button = {}, glowFrame()
    local part
    for _, layer in ipairs(data.subRegions) do
        if layer.type == "subglow" then part = CopyTable(layer) end
    end
    assert(part and part.glowType == kind and not part.glow)
    part.glow = true -- the active sample, as supplied by the expiry condition
    glowPrivate.BlizzardAuraDisplay.StyleElementGlow(entry, button, button, button, part, 48,48)
    local glow = entry.nativeGlow
    assert(glow.ready and glow.holder.w == 52 and glow.holder.h == 46)
    assert(#glow.textures == ({Pixel=12, Proc=1, ACShine=12, buttonOverlay=2})[kind])
    for _, texture in ipairs(glow.textures) do compareValues(texture.rgba, {1,0,0,1}) end
    if kind == "Proc" then assert(glow.groups[1].faAnimations[1].seconds == 1.5) end
    if kind == "Pixel" then assert(glow.frames[1].w == 3 or glow.frames[1].h == 3) end
end

local borderPrivate = {
    TimedAPI = private.TimedAPI,
    AddUpDownDeleteDuplicate = noop,
    Private = {TraverseLeafsOrAura = function() return noop end},
}
local borderDefaults, borderOptions
function WeakAuras.RegisterSubRegionType(kind, _, supports, _, modify, _, _, defaults)
    assert(kind == "subborder" and supports("icon"))
    borderDefaults = defaults
end
function WeakAuras.RegisterSubRegionOptions(kind, options)
    assert(kind == "subborder")
    borderOptions = options
end
local function check_border(paste, expected)
    local data = prepare(paste).d
    local part = data.subRegions[#data.subRegions]
    assert(part.type == "subborder" and part.border_visible)
    expected.type = nil
    compareValues(expected, borderDefaults("icon"))
    local prev = AceGUIWidgetLSMlists
    AceGUIWidgetLSMlists = {border = {}}
    local options = borderOptions(data, part, #data.subRegions, 1)
    AceGUIWidgetLSMlists = prev
    assert(options.border_size.min == 1 and options.border_color.hasAlpha)
    assert(options.border_offset and options.border_edge and options.border_ppscale and options.border_visible)
    local media = libraries["LibSharedMedia-3.0"]
    local fetch, pixels = media.Fetch, PixelUtil
    media.Fetch = function(_, kind, name)
        assert(kind == "border" and name == "Square Full White")
        return "texture"
    end
    PixelUtil = {GetPixelToUIUnitFactor = function() return 1 end}
    local stub = {__index = function() return noop end}
    local frame = setmetatable({
        SetAlpha = function(_, a) assert(a == 0.75) end,
        SetIgnoreParentScale = function(_, on) assert(on) end,
        SetPoint = function(_, point, _, _, x, y)
            if point == "TOPLEFT" then assert(x == 1 and y == -1)
            else assert(point == "BOTTOMRIGHT" and x == -1 and y == 1) end
        end,
    }, stub)
    local pieces, painted = {}, 0
    for _, name in ipairs({"TOPLEFT","TOPRIGHT","BOTTOMLEFT","BOTTOMRIGHT","LEFT","RIGHT","TOP","BOTTOM"}) do
        pieces[name] = setmetatable({
            SetSize = function(_, x, y) assert(x == 3 and y == 3) end,
            SetVertexColor = function(_, r,g,b,a)
                assert(r == 1 and g == 128/255 and b == 0 and a == .5)
                painted = painted + 1
            end,
        }, stub)
    end
    local entry = {borderPiecesReady=true, border=frame, borderPieces=pieces}
    private.BlizzardAuraDisplay.StyleBorderFrame(entry, {}, {}, 48, 48, part, false)
    media.Fetch, PixelUtil = fetch, pixels
    assert(painted == 8)
end

local function check_zoom_timer(paste, compact)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local problem = display.Validate(data)
    assert(not problem, problem)
    local left, right, top, bottom = display.IconTexCoords(data)
    assert(math.abs(left - 0.05) < 1e-6 and math.abs(right - 0.95) < 1e-6)
    assert(top == left and bottom == right)
    local timer
    for _, part in ipairs(data.subRegions) do
        if part.text_text == "%p" then timer = part end
    end
    assert(timer and timer.text_fontSize == 10)
    local enum, strings = Enum, C_StringUtil
    Enum = {NumericRuleFormatRounding = {Up = 1, Down = 2}}
    C_StringUtil = {CreateNumericRuleFormatter = function()
        return {SetBreakpoints = function(self, rules) self.rules = rules end}
    end}
    -- Same arguments as SecretAuraAppearance.BindText for a duration binding.
    local style = timer.text_text_format_p_time_format
    local formatter = private.GetDurationTextFormatter(99,
        timer.text_text_format_p_time_dynamic_threshold,
        timer.text_text_format_p_time_precision, style == -2, style)
    Enum, C_StringUtil = enum, strings
    local function ruleAt(seconds)
        local selected
        for _, rule in ipairs(formatter.rules) do
            if rule.threshold <= seconds then selected = rule end
        end
        return selected
    end
    if compact then
        local minutes = ruleAt(38 * 60)
        assert(minutes.format == "%dm" and minutes.components[1].div == 60)
        assert(ruleAt(3600).format == "%dh" and ruleAt(10).format == "%ds")
    else
        assert(ruleAt(38 * 60).format == "%d")
    end
end

-- Exercise the real rule compiler with a tiny client curve recorder.
local function check_rules(paste)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local enum, curves, color = Enum, C_CurveUtil, CreateColor
    Enum = setmetatable({
        LuaCurveType = { Step = 1 },
        DurationTextBindingProperty = { RemainingDuration = 1, RemainingPercent = 2 }
    }, { __index = enum or {} })
    local points = {}
    C_CurveUtil = { CreateColorCurve = function()
        return {
            SetType = function(_, kind) assert(kind == 1) end,
            AddPoint = function(_, x, rgba) points[x] = rgba end,
        }
    end }
    CreateColor = function(r,g,b,a)
        return {r,g,b,a, GetRGB = function() return r,g,b end}
    end
    local issue = display.ValidateConditions(data)
    assert(not issue, issue)
    local property = data.conditions[1].changes[1].property
    local result = display.DurationColorCondition(data, {1,1,1,1}, property)
    assert(result.property == 2)
    -- Last matching colour wins. Exactly at each boundary the '<' rule releases.
    assert(points[0][1] == 1 and points[0][2] == 0 and points[0][3] == 0)
    assert(points[0.2][1] == 1 and points[0.2][2] == 1 and points[0.2][3] == 0)
    assert(points[0.5][1] == 1 and points[0.5][2] == 1 and points[0.5][3] == 1)
    assert(points[0][4] == 1 and points[0.5][4] == 1)
    if data.regionType == "aurabar" then assert(points[0.75][4] == 0) end
    Enum, C_CurveUtil, CreateColor = enum, curves, color
end

local function check_missing_glow(paste, combined)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local problem = display.Validate(data)
    assert(not problem, problem)
    local seconds, _, timed = display.LateGlowSpec(data, display.GetTrigger(data))
    assert(seconds == (combined and 4 or nil))
    local index
    for i, part in ipairs(data.subRegions) do
        if part.type == "subglow" and i ~= timed then index = i end
    end
    assert(index and not data.subRegions[index].glow)
    assert(display.PrepareConditionAppearance(data).subRegions[index].glow)
    local alpha = 1
    local glow = {SetAlpha = function(_, value) alpha = value end}
    local button = {
        icon = {SetDesaturated = function() end},
        sharedElements = {[index] = {elementFrames = {glow = glow}}},
    }
    display.ApplyPresentConditions(button, data)
    display.ApplyConditionAppearance(button, {}, data, true)
    assert(alpha == 0)
    button.preview = true
    display.ApplyMissingConditions(button, data)
    assert(alpha == 1)
end

local function check_modes(paste, mode, unit, mine)
    local data = prepare(paste).d
    local display = private.BlizzardAuraDisplay
    local trigger = display.GetTrigger(data)
    local problem = display.Validate(data)
    assert(not problem, problem)
    assert(display.Eligible(data) and display.ShowOn(trigger) == mode)
    assert(trigger.unit == unit and display.MaxAuras(data) == 1)
    local filter = unit == "target" and "HARMFUL" or "HELPFUL"
    assert(display.FilterString(trigger) == filter .. (mine and "|PLAYER" or ""))
    if unit == "target" then
        if data.load.class_and_spec.single == 1484 then
            compareValues(private.GetAuraSpellRanks(8921), display.GetSpellIDs(trigger, true))
        else
            local ids = display.RawCandidateFilters(data).includeSpellIDs
            assert(ids[20355] and ids[20346] and not ids[20271])
        end
    end
    assert(not not display.MissingDesaturated(data) == (mode == "showAlways"))
    if mode == "showOnMissing" then
        assert(display.PreviewShowsMissing(data))
    else
        assert(display.LateGlowSpec(data, trigger) == 4)
        local rule = data.conditions[2]
        assert(rule.check.variable == "faAuraRemaining" and rule.check.value == 2)
        local index = rule.changes[1].property:match("^sub%.(%d+)%.text_color$")
        local timer = data.subRegions[tonumber(index)]
        assert(data.cooldownTextDisabled and timer.text_visible and timer.text_fontSize == 22)
        assert(display.TextKind(timer.text_text, data) == "duration")
    end
end

-- A cooldown icon imports unchanged, stays out of the Modern aura display and keeps
-- the trigger fields of a cooldown icon a player used in game (`reference`).
local function check_cooldown_row(data, reference, spellName, showOn)
    local display = private.BlizzardAuraDisplay
    assert(not display.Eligible(data), "cooldown icon migrated to a Modern display")
    local trigger = data.triggers[1].trigger
    assert(trigger.type == "spell" and trigger.event == "Cooldown Progress (Spell)")
    assert(trigger.spellName == spellName and trigger.genericShowOn == showOn)
    assert(not trigger.use_exact_spellName, "exact spell matching skips the player's rank")
    assert(#data.subRegions == 1 and data.subRegions[1].type == "subbackground")
    local model = reference
    for key, value in pairs(model) do
        if key ~= "spellName" and key ~= "genericShowOn" and key ~= "names" and key ~= "spellIds"
            and key ~= "subeventSuffix" and key ~= "subeventPrefix" then
            assert(trigger[key] == value, "trigger field differs from the reference: " .. key)
        end
    end
    for key in pairs(trigger) do
        assert(model[key] ~= nil, "trigger field not in the reference: " .. key)
    end
end

local function check_cooldown(paste, reference, spellName, showOn)
    db = {}
    check_cooldown_row(prepare(paste).d, reference, spellName, showOn)
    check_import(paste)
end

local function check_converted_cooldowns(source, paste, reference)
    -- Decode the synthetic Classic input only. Only the rebuilt FA rows are imported.
    local original = private.StringToTable(source, true)
    local before = original.c or {original.d}
    local saved = prepare(check_import(paste))
    local after = saved.c or {saved.d}
    assert(#before == #after and (original.c ~= nil) == (saved.c ~= nil))
    for i, row in ipairs(after) do
        local prior = before[i]
        local trigger = prior.triggers[1].trigger
        check_cooldown_row(row, reference, trigger.spellName, trigger.genericShowOn)
        assert(row.id ~= prior.id and row.uid ~= prior.uid)
        assert(row.parent == (saved.c and saved.d.id or nil))
        assert(row.width == prior.width and row.height == prior.height)
        assert(row.xOffset == prior.xOffset and row.yOffset == prior.yOffset)
        assert(prior.load.use_class and prior.load.class.single == "PALADIN")
        assert(row.load.use_class_and_spec and row.load.class_and_spec.single == 1486)
        assert(not row.load.use_class)
        prior.load.class, prior.load.use_class = nil, nil
        prior.load.use_class_and_spec = true
        prior.load.class_and_spec = {single = 1486, multi = {}}
        compareValues(prior.load, row.load)
        compareValues({{trigger = row.triggers[1].trigger, untrigger = {}}, activeTriggerMode = -10}, row.triggers)
        compareValues({init = {}, start = {}, finish = {}}, row.actions)
        compareValues({}, row.conditions)
    end
end

-- A new HUD imports beside an unrelated aura of the same name that the player already has,
-- and a grown group imports as an update onto the original group.
local function check_beside(paste, takenName)
    db = { [takenName] = { id = takenName, uid = "otherAuraUid" } }
    local captured = prepare(paste)
    assert(captured and captured.d, "import with a taken name did not reach the review dialog")
    db = {}
end

local function check_update(original, changed, renamed)
    db = {}
    local first = prepare(original)
    db[first.d.id] = first.d
    for _, child in ipairs(first.c or {}) do db[child.id] = child end
    local updated = prepare(changed, first.d)
    assert(updated.d.uid == first.d.uid, "the group UID changed")
    if renamed then
        assert(updated.d.id ~= first.d.id and #updated.c == #first.c)
        for i, child in ipairs(updated.c) do
            assert(child.uid == first.c[i].uid and child.id ~= first.c[i].id)
            assert(child.parent == updated.d.id and updated.d.controlledChildren[i] == child.id)
        end
    else
        assert(#(updated.c or {}) == #(first.c or {}) + 1, "the update does not carry the new member")
    end
    db = {}
end

return { glowPrivate = glowPrivate, check_glow_style = check_glow_style, borderPrivate = borderPrivate, check_border = check_border, check_zoom_timer = check_zoom_timer, check_missing_glow = check_missing_glow, check_beside = check_beside, check_update = check_update, check_cooldown = check_cooldown, check_spell = check_spell, check_conversion = check_conversion, check_migration = check_migration, check_modes = check_modes, check_group_edit = check_group_edit, check_copy = check_copy, private = private, export = export, compare = compare, check_import = check_import, check_edit = check_edit,
    check_rules = check_rules, check_candidate = check_candidate, check_paladin = check_paladin, check_region = check_region,
    check_judgement = check_judgement, check_union = check_union, check_converted_cooldowns = check_converted_cooldowns,
    check_total_duration = check_total_duration, nested_example = nested_example }
