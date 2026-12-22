type ActivationFilter =
  | { type: "item_count"; item_id: number; minimum: number }
  | { type: "item_equipped"; item_id: number; slot: number | null };
type ItemSource = {type: "equipment_slot"; slot: number} | {type: "item"; item_id: number};
type Comparison = "<" | ">=" | ">" | "<=" | "==" | "~=";
type Summary = {
  icon_style: LayerSettings | null;
  glow_styles: Record<string, LayerSettings>;
  conditions: {
    when: string; op: Comparison | null; value: number | null;
    effects: { property: string; value: string | number | boolean }[];
  }[];
  borders: LayerSettings[];
  rank_option: string | null;
  match_by_duration: { operator: "=" | "<=" | ">="; seconds: number } | null;
  aura_type: "buff" | "debuff" | null;
  display: DisplaySettings | null;
  show: "always" | "cooldown" | "ready" | null;
  grey_when: "ready" | "on_cooldown" | "never";
  activation: {mode: "all"; filters: ActivationFilter[]} | null;
  inventory_count: number | null;
  load: Record<string, boolean>;
  source: ItemSource | null;
  properties: Record<string, boolean | number>;
  recipe: "spell" | "rank" | "effect" | "cooldown" | "resource";
  resource?: {kind:string;unit:string;value:string;value_text?:LayerSettings;filters?:{metric:string;op:Comparison;value:number}[]};
  spell: string;
  player_class: string | null;
  visibility: string;
  unit: string;
  caster: string;
  countdown: string;
  time_format: "compact" | "seconds" | null;
  red_below: number | null;
  width: number;
  height: number;
  x: number;
  y: number;
  glow: number | null;
  glow_when_missing: boolean;
  never_load: boolean;
  addon: string;
};
type Member = {
  id: string;
  name: string;
  region: string;
  depth: number;
  parent: string | null;
  width: number | null;
  height: number | null;
  x: number | null;
  y: number | null;
  summary: Summary | null;
};
type Allowance = {
  model: string | null;
  available: boolean;
  remaining: number;
  required_tokens: number;
  credit_limit: "visitor" | "shared" | null;
  resets_at: number | null;
};
type Draft = Allowance & {
  langsmith: boolean;
  langsmith_auto: boolean;
  catalogue_id: string;
  feedback_turn: string | null;
  flagged: boolean;
  id: string;
  pack_id: string;
  revision: number;
  mode: string;
  empty: boolean;
  can_undo: boolean;
  can_redo: boolean;
  summary: Summary | null;
  selected: string;
  root_name: string | null;
  nodes: Member[];
  addon: string | null;
  compatibility_warning: string | null;
  newer_schema: boolean;
  separate: boolean;
  converted: boolean;
  omitted: string[];
  rebuilt: string[];
  messages: { role: string; text: string }[];
  answers: { label: string }[];
  answer_id: string | null;
  pending: { id: string; names: Record<string, string> } | null;
  changes: string[];
  latest: string[];
};
const el = (id: string) => document.getElementById(id)!;
const box = (id: string) => el(id) as HTMLTextAreaElement;
const modal = el("modal") as HTMLDialogElement;
let state: Draft;
let selected = "root";
let busy = false;
let notice = 0;
const key = "auragoblin.session";
const selectionKey = key + ".selection";
const assisted = el("assisted") as HTMLInputElement;
const share = el("share") as HTMLInputElement;
const cloudShare = el("cloudShare") as HTMLInputElement;
const checkCredits = el("checkCredits") as HTMLButtonElement;
let creditTimer = 0;
function showAllowance() {
  const limited = !!state.model && !state.available;
  el("assistant").hidden = !state.model;
  el("allowance").textContent = limited
    ? "Resets at 00:00 UTC"
    : state.remaining.toLocaleString() + " tokens left · resets 00:00 UTC";
  el("creditNotice").hidden = !limited;
  el("creditReason").textContent = !limited ? "" : state.credit_limit === "shared"
    ? "The server’s shared daily budget can’t cover another DeepSeek request."
    : state.required_tokens
      ? "You have " + state.remaining.toLocaleString() + " tokens left. DeepSeek needs " +
        state.required_tokens.toLocaleString() + " available to start a request."
      : "The daily budget can’t cover another DeepSeek request.";
  window.clearTimeout(creditTimer);
  if (state.model && state.resets_at) {
    const untilReset = state.resets_at * 1000 - Date.now();
    const delay = untilReset > 0 ? untilReset + 1000 : 60000;
    creditTimer = window.setTimeout(() => refreshCredits(), delay);
  }
}
async function refreshCredits(manual = false) {
  if (!state?.model || checkCredits.disabled) return;
  const draft = state;
  checkCredits.disabled = true;
  checkCredits.textContent = "Checking…";
  try {
    const allowance = await api<Allowance>("/" + draft.id + "/allowance");
    if (draft !== state) return;
    Object.assign(draft, allowance);
    if (!draft.model) assisted.checked = false;
    showAllowance();
    if (!assisted.disabled) describeMode();
    if (manual && !draft.available && draft.model)
      el("creditReason").textContent += " Balance checked just now.";
  } catch (e) {
    if (manual && draft === state)
      showError(e instanceof Error ? e.message : "Could not check credits.");
  } finally {
    checkCredits.disabled = false;
    checkCredits.textContent = "Check credits";
  }
}
checkCredits.onclick = () => void refreshCredits(true);
window.addEventListener("focus", () => {
  if (state?.model && !state.available) void refreshCredits();
});
function sharing() {
  el("shareInfo").hidden = !share.checked;
  el("cloudInfo").hidden = !assisted.checked || !state.available || !state.langsmith_auto;
  el("cloudRow").hidden = !share.checked || !state.langsmith || state.langsmith_auto;
  if (el("cloudRow").hidden) cloudShare.checked = false;
}
share.onchange = sharing;
const examples = [
  ["One icon", "Show my Judgement cooldown only when it's ready."],
  ["A row of icons", "Make a row with my Judgement cooldown always visible and a Blessing of Might buff on me from any Paladin. Hide the buff when it expires."],
];
function describeMode() {
  const paused = assisted.checked && !state.available;
  const active = assisted.checked && state.available;
  if (!active) share.checked = false;
  el("shareRow").hidden = !active;
  (el("submit") as HTMLButtonElement).disabled = paused;
  el("hint").hidden = state.empty || paused;
  el("suggestions").hidden = (paused || (state.empty && !active)) &&
    !(state.answers.length && (!state.nodes.length || selected === state.selected));
  el("privacy").textContent = paused
    ? state.empty
      ? "DeepSeek is paused. You can still start with a recipe, spell or item."
      : "DeepSeek is paused. Untick it to use local commands or edit with Customize."
    : active
      ? "OpenRouter sends your message, relevant earlier chat in this workspace and display settings to DeepSeek. Imports stay local."
      : "Local mode. Nothing is sent to DeepSeek.";
  sharing();
  if (state.empty) {
    el("intro").textContent = state.pending
      ? "Check the settings below before applying your first design."
      : active
      ? "Describe your first icon or a whole HUD. You can add more as you go."
      : state.available
        ? "Enable DeepSeek to chat, or choose a recipe or spell to start locally."
        : "Start locally with a recipe, spell or item.";
    box("prompt").placeholder = "What should appear on your screen, and when?";
    el("chatInput").hidden = !assisted.checked;
    return;
  }
  el("chatInput").hidden = false;
  const question = state.answers.length && selected !== state.selected
    ? state.nodes.find((m) => m.id === state.selected)
    : undefined;
  el("intro").textContent = question
    ? "Select " + question.name + " to answer the previous question."
    : paused
      ? "You can still customize and export this draft."
    : state.nodes.length > 1
      ? "Select a display in the group, then describe one change."
      : assisted.checked
        ? "Describe what you want your icon to do."
        : "Edit a single icon with local commands.";
  box("prompt").placeholder = assisted.checked
    ? "Try “Make it a little bigger and move it 20 pixels lower”"
    : "Try “size 64 and glow below 4 seconds”";
}
assisted.onchange = () => {
  sessionStorage.setItem("auragoblin.ai", String(assisted.checked));
  describeMode();
  if (assisted.checked && !state.available) void refreshCredits();
};
const node = (name: string, text: string) => {
  const n = document.createElement(name);
  n.textContent = text;
  return n;
};
function dialog(id: string, title: string) {
  el("title").textContent = title;
  el("error").textContent = "";
  modal
    .querySelectorAll<HTMLElement>("section,form")
    .forEach((n) => (n.hidden = n.id !== id));
  if (!modal.open) modal.showModal();
}
function showError(message: string) {
  if (modal.open) {
    el("error").textContent = message;
    return;
  }
  el("alert").textContent = message;
  el("alert").hidden = false;
  clearTimeout(notice);
  notice = window.setTimeout(() => (el("alert").hidden = true), 6500);
}
async function run(fn: () => Promise<void>) {
  if (busy) return;
  busy = true;
  const displays = el("members") as HTMLFieldSetElement;
  displays.disabled = true;
  document.body.setAttribute("aria-busy", "true");
  el("alert").hidden = true;
  try {
    await fn();
  } catch (e) {
    showError(e instanceof Error ? e.message : "Please retry.");
  } finally {
    busy = false;
    displays.disabled = false;
    document.body.removeAttribute("aria-busy");
  }
}
class RequestError extends Error {
  constructor(
    message: string,
    readonly inspection?: Inspection,
    readonly retryAfter?: string | null,
  ) {
    super(message);
  }
}
async function api<T>(
  path: string,
  body?: object,
  method = body ? "POST" : "GET",
  root = "/sessions",
): Promise<T> {
  const response = await fetch(root + path, {
    method,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
  });
  if (response.status === 204) return undefined as T;
  const data = await response.json();
  if (!response.ok) {
    if (response.status === 404) {
      const id = path.split("/")[1];
      if (localStorage.getItem(key) === id) localStorage.removeItem(key);
      if (sessionStorage.getItem(key) === id) sessionStorage.removeItem(key);
    }
    throw new RequestError(
      data.detail || "Session unavailable. Please reload.",
      data.inspection,
      response.headers.get("Retry-After"),
    );
  }
  return data;
}
const regionNames: Record<string, string> = {
  group: "Group",
  dynamicgroup: "Dynamic group",
  icon: "Icon",
  aurabar: "Bar",
  text: "Text",
  texture: "Texture",
  progresstexture: "Progress texture",
};
function members(d: Draft) {
  const list = el("members");
  list.hidden = d.nodes.length < 2;
  list.replaceChildren(
    node("legend", "Displays in this group"),
    ...d.nodes.map((m, index) => {
      const label = document.createElement("label"),
        radio = document.createElement("input");
      radio.type = "radio";
      radio.name = "member";
      radio.value = m.id;
      radio.checked = m.id === selected;
      radio.disabled = !!d.pending;
      radio.onchange = () => display(d, m.id);
      label.style.paddingLeft = 0.5 + m.depth * 1.1 + "rem";
      label.title = m.summary?.source ? m.name + " · " + m.summary.spell : m.name;
      label.append(
        radio,
        node("span", index + 1 + ". " + m.name),
        node("small", regionNames[m.region] ?? m.region),
      );
      return label;
    }),
  );
}
// Member IDs are positional. Reuse an unsubmitted selection only in this tab
// on the exact same revision. Decisions and history return the remapped ID.
function restoreSelection(d: Draft) {
  const saved = sessionStorage.getItem(selectionKey);
  const local = d.nodes.find((m) => saved === [d.id, d.revision, m.id].join(":"));
  display(d, local?.id);
}
function display(d: Draft, preferred = d.selected) {
  if (!state || state.id !== d.id) {
    share.checked = false;
    box("prompt").value = "";
  }
  if (d.nodes.length) {
    selected = d.pending ? d.selected : preferred;
    sessionStorage.setItem(selectionKey, [d.id, d.revision, selected].join(":"));
  } else {
    selected = "root";
    sessionStorage.removeItem(selectionKey);
  }
  state = d;
  el("feedback").hidden = !d.feedback_turn;
  el("flag").hidden = d.flagged;
  el("reported").hidden = !d.flagged;
  el("workshop").classList.toggle("empty", d.empty);
  el("inspector").hidden = d.empty;
  el("headline").textContent = d.empty
    ? d.pending ? "Review your design" : "What would you like to build?"
    : "Aura workshop";
  el("hint").hidden = d.empty;
  box("prompt").rows = d.empty ? 4 : 2;
  el("shortcuts").hidden = !!d.pending || (!d.empty && !canAdd());
  el("recipes").hidden = !d.empty;
  el("pickSpell").textContent = d.empty ? "Choose a spell" : "Add a spell";
  el("pickItem").textContent = d.empty ? "Item or equipment slot" : "Add item or slot";
  el("restore").hidden = !d.empty || !d.can_redo;
  members(d);
  const member = d.nodes.find((m) => m.id === selected);
  el("rename").hidden = d.empty || d.newer_schema || !!d.pending;
  displayName.value = member?.name ?? d.root_name ?? "";
  displayName.setCustomValidity("");
  assisted.checked =
    !!d.model && sessionStorage.getItem("auragoblin.ai") !== "false";
  showAllowance();
  describeMode();
  sessionStorage.setItem(key, d.id);
  localStorage.setItem(key, d.id);
  const a = member ? member.summary : d.summary;
  (el("settings") as HTMLButtonElement).disabled = !!d.pending || !a;
  el("revision").textContent = "Revision " + d.revision;
  el("compatibilityWarning").hidden = !d.compatibility_warning;
  el("compatibilityWarning").textContent = d.compatibility_warning ?? "";
  el("version").textContent =
    "ForeverAuras " +
    d.addon +
    " · " +
    (d.converted
      ? "Converted copy"
      : d.separate
        ? "Separate copy"
        : d.mode === "edit"
          ? "Update existing"
          : d.nodes.length ? "New HUD" : "New icon");
  (el("duplicate") as HTMLButtonElement).disabled = !!d.pending || d.empty || d.newer_schema;
  if (!a && member) {
    const m = member;
    el("spell").textContent = m.name;
    el("class").textContent =
      (regionNames[m.region] ?? m.region) +
      (m.depth ? " in this group" : d.nodes.length > 1 ? " · " + (d.nodes.length - 1) + " displays" : "");
    (el("icon") as HTMLImageElement).src = "/goblin.svg";
    const geometry = [
      ["Type", regionNames[m.region] ?? m.region],
      ["Size", m.width === null ? "Automatic" : m.width + " × " + m.height],
      [
        "Position",
        m.x === null
          ? "Unavailable"
          : Math.round(m.x) + ", " + Math.round(m.y!),
      ],
      [
        "Edits",
        m.width === null || m.region.endsWith("group")
          ? m.x === null
            ? "None"
            : "Position only"
          : m.x === null
            ? "Size only"
            : "Size and position only",
      ],
    ];
    el("summary").replaceChildren(
      ...geometry.map(([label, value]) => {
        const n = document.createElement("div");
        n.append(node("dt", label), node("dd", value));
        return n;
      }),
    );
  }
  const missing = a ? a.visibility === "Only when missing" : false;
  if (a) {
    el("spell").textContent = a.spell;
    el("class").textContent =
      title(a.player_class) +
      (a.display ? a.display.type === "text" ? " · Standalone text" : " · Progress bar"
      : a.recipe === "cooldown"
        ? " · Cooldown icon"
        : a.aura_type === "debuff"
          ? " · Debuff icon"
          : " · Buff icon");
    (el("icon") as HTMLImageElement).src = {
      rank: "/seal.svg",
      effect: "/judgement.svg",
      spell: a.aura_type === "debuff" ? "/moon.svg" : "/leaf.svg",
      cooldown: "/seal.svg",
      resource: "/goblin.svg",
    }[a.recipe];
    const rows = [
      ["Unit", a.unit],
      a.resource ? ["Value", a.resource.value === "current_max" ? "Current / maximum" : fieldLabel(a.resource.value)] : a.source ? ["Tracks", a.source.type === "item" ? "Fixed item" : "Equipped slot"] : ["Caster", a.caster],
      ["Visibility", a.visibility],
      ...(a.match_by_duration ? [["Match", "Duration only · other effects can match"]] : []),
      ["Countdown", missing ? "Inactive" : a.countdown +
        (a.time_format && a.countdown !== "Off" ? (a.time_format === "compact" ? " · Compact" : " · Total seconds") : "")],
      [
        "Red warning",
        missing
          ? "Inactive"
          : a.red_below
            ? "Below " + a.red_below + "s"
            : "Off",
      ],
      ["Size", a.width + " × " + a.height],
      ["Position", Math.round(a.x) + ", " + Math.round(a.y)],
      ["Glow", [
        a.glow_when_missing && "When missing",
        !missing && a.glow && "Below " + a.glow + "s",
      ].filter(Boolean).join(" · ") || "Off"],
      ["Sound", "Off"],
      ["Load", a.never_load ? "Disabled (Never load)" : title(a.player_class)],
    ];
    if (a.display) {
      for (const key of ["Countdown", "Glow", "Red warning"])
        rows.splice(rows.findIndex(([label]) => label === key), 1);
      for (const [key,value] of Object.entries(a.display))
        if (key !== "type" && value != null) {
          const text = typeof value === "object" ? value.visible ? value.font + " · " + value.size + " px · " + value.color : "Hidden"
            : typeof value === "boolean" ? value ? "On" : "Off"
            : key.endsWith("opacity") || key === "alpha" || key === "icon_zoom" ? Number((Number(value)*100).toFixed(5)) + "%"
            : String(value);
          rows.push([fieldLabel(key),text]);
        }
    }
    for (const filter of a.resource?.filters ?? []) {
      rows.push(["Active only if", fieldLabel(filter.metric) + " " + filter.op + " " + filter.value + (filter.metric === "percent" ? "%" : "")]);
    }
    for (const rule of a.conditions ?? []) {
      const threshold = rule.op ? " " + rule.op + " " + rule.value + (rule.when.endsWith("_percent") ? "%" : "") : "";
      const effects = rule.effects.map(({ property, value }) => {
        if (a.resource && property === "alpha" && value === 0) return "Invisible · still tracking";
        const text = typeof value === "boolean" ? value ? "On" : "Off"
          : property === "alpha" ? Number((Number(value) * 100).toFixed(4)) + "%" : String(value);
        return fieldLabel(property) + " " + text;
      });
      rows.push([fieldLabel(rule.when) + threshold, effects.join(" · ")]);
    }
    if (a.resource?.value_text) {
      const layer = a.resource.value_text;
      rows.push(["Value label",layer.visible ? layer.anchor + " · " + layer.size + " px · " + layer.color : "Hidden"]);
    }
    if (a.source) rows.push(["Availability", "Timer only · verify in game"]);
    if (a.grey_when === "ready") rows.push(["When ready", "Grey"], ["On cooldown", "In colour"]);
    if (a.grey_when === "on_cooldown") rows.push(["When ready", "In colour"], ["On cooldown", "Grey"]);
    for (const [key, value] of Object.entries(a.load)) {
      const label = key.charAt(0).toUpperCase() + key.slice(1);
      rows.push([label, value ? "Required" : "Excluded"]);
    }
    if (a.inventory_count !== null)
      rows.push(["Bag count", "Item " + a.inventory_count]);
    for (const check of a.activation?.filters ?? []) {
      const condition = check.type === "item_count"
        ? "At least " + check.minimum + " in bags"
        : check.slot ? "Equipped in slot " + check.slot : "Equipped";
      rows.push(["Item " + check.item_id, condition]);
    }
    if (a.icon_style) {
      const style = a.icon_style;
      if (style.alpha !== 1) rows.push(["Opacity", Number((Number(style.alpha)*100).toFixed(4)) + "%"]);
      if (style.color !== "#FFFFFF") rows.push(["Artwork tint", String(style.color)]);
      if (style.displayIcon !== "auto") rows.push(["Texture FileDataID", String(style.displayIcon)]);
      if (style.keepAspectRatio) rows.push(["Proportions", "Preserved"]);
      if (style.inverse !== (a.recipe === "cooldown")) rows.push(["Inverse swipe", style.inverse ? "On" : "Off"]);
      for (const [when, glow] of Object.entries(a.glow_styles))
        rows.push([fieldLabel(when) + " glow", glow.glowType + (glow.color === "default" ? "" : " · " + glow.color)]);
    }
    if (a.properties.zoom) rows.push(["Zoom", Math.round(Number(a.properties.zoom) * 100) + "%"]);
    a.borders.forEach((border, i) => rows.push(["Border " + (i + 1), border.visible
      ? border.size + " px · " + border.color + " · " + border.texture : "Hidden"]));
    if (a.properties.cooldownSwipe === false) rows.push(["Cooldown swipe", "Off"]);
    if (a.properties.cooldownEdge) rows.push(["Cooldown edge", "On"]);
    el("summary").replaceChildren(
      ...rows.map(([label, value]) => {
        const n = document.createElement("div");
        n.append(node("dt", label), node("dd", value));
        return n;
      }),
    );
  }
  el("count").textContent = String(d.changes.length);
  el("changes").replaceChildren(
    ...[
      ["Since start", d.changes],
      ["Latest edit", d.latest],
      ...(d.converted
        ? [
            ["Rebuilt from WeakAuras", d.rebuilt],
            ["Omitted with your approval", d.omitted],
          ]
        : []),
    ].flatMap(([label, values]) => [
      node("b", String(label)),
      ...(values.length ? (values as string[]) : ["No changes"]).map((t) =>
        node("p", t),
      ),
    ]),
  );
  const chat = el("chat");
  chat.hidden = d.empty && !d.messages.length;
  chat.replaceChildren(
    ...d.messages.map((m) => {
      const wrap = document.createElement("div");
      wrap.className = "message " + m.role;
      const text = document.createElement("div");
      if (m.role === "assistant") {
        const image = new Image();
        image.src = "/goblin.svg";
        image.alt = "";
        wrap.append(image);
        text.append(node("b", "AuraGoblin"));
      }
      text.append(node("p", m.text));
      wrap.append(text);
      return wrap;
    }),
  );
  el("pending").hidden = !d.pending;
  const names = Object.entries(d.pending?.names ?? {});
  const review = el("reviewNames");
  review.hidden = !names.length;
  review.replaceChildren(node("legend", "ForeverAuras names"));
  for (const [target, name] of names) {
    const index = target.slice(5);
    const root = names.length > 1 || d.nodes.length > 1 ? "Group" : "Display";
    // The initial review numbers children from 1. Later edits use the group list's IDs.
    const child = d.empty ? "Child " + (Number(index) - 1) : "Display " + index;
    const label = node("label", index === "1" ? root : child);
    const input = document.createElement("input");
    input.name = target;
    input.value = name;
    input.required = true;
    input.autocomplete = "off";
    input.maxLength = 80;
    input.oninput = () => validateName(input);
    label.append(input);
    review.append(label);
  }
  el("composer").hidden = !!d.pending;
  const last = chat.lastElementChild as HTMLElement | null;
  chat.scrollTop = d.empty && d.pending && last
    ? last.getBoundingClientRect().top - chat.getBoundingClientRect().top + chat.scrollTop - 16
    : chat.scrollHeight;
  for (const [id, can] of [
    ["undo", d.can_undo],
    ["redo", d.can_redo],
  ] as const) {
    (el(id) as HTMLButtonElement).disabled = !can || !!d.pending;
  }
  (el("export") as HTMLButtonElement).disabled = !!d.pending || d.empty;
  if (d.empty && !d.answers.length) {
    el("suggestions").replaceChildren(...(d.messages.length ? [] : examples).map(([title, text]) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = title;
      button.onclick = () => {
        box("prompt").value = text;
        box("prompt").focus();
      };
      return button;
    }));
    return;
  }
  const width = a ? a.width : member?.width;
  const answers = !d.nodes.length || selected === d.selected ? d.answers : [];
  el("suggestions").replaceChildren(
    ...(answers.length
      ? answers.map((answer) => answer.label)
      : a?.display ? ["What does it do?"]
      : a && a.recipe === "cooldown"
        ? [
            a.width === 64 ? "Size 48" : "Size 64",
            a.show === "cooldown"
              ? a.source ? "What does it do?" : "When ready"
              : "While on cooldown",
            a.show === "always"
              ? "What does it do?"
              : "Always shown",
          ]
        : a
          ? [
              a.width === 64 ? "Size 48" : "Size 64",
              a.match_by_duration || (a.unit === "Player" && a.aura_type === "debuff")
                ? "What does it do?"
                : missing
                ? "Active only"
                : a.visibility === "While active"
                  ? "Grey when missing"
                  : "Missing only",
              a.caster === "Mine only" ? "Any caster" : "Mine only",
            ]
          : width
            ? [width === 64 ? "Size 48" : "Size 64", "What does it do?"]
            : !d.newer_schema && d.nodes.length > 2 && d.nodes[0].region === "group"
              ? ["Arrange in a row", "Arrange in a column", "What does it do?"]
              : ["What does it do?"]
    ).map((t) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = t;
      button.onclick = () => {
        if (button.isConnected) send(t, answers.length ? d.answer_id : null);
      };
      return button;
    }),
  );
}
async function start(body: object, root = "/sessions") {
  display(await api<Draft>("", body, "POST", root));
  box("source").value = "";
  modal.close();
}
const create = (recipe?: string) => start({ mode: "create", recipe });
async function change(route: string, body: object) {
  display(
    await api<Draft>("/" + state.id + "/" + route, {
      base_revision: state.revision,
      ...body,
    }),
  );
}
function send(text: string, answerId: string | null = null) {
  if (!text.trim()) return;
  if (assisted.checked && !state.available && !answerId) {
    void refreshCredits(true);
    return;
  }
  run(async () => {
    const ai = assisted.checked && !answerId;
    const prompt = box("prompt");
    if (ai) el("privacy").textContent = "DeepSeek is reviewing your request…";
    assisted.disabled = true;
    prompt.readOnly = true;
    const shareThisTurn = ai && share.checked;
    const cloudThisTurn = shareThisTurn && state.langsmith && cloudShare.checked;
    share.checked = false;
    sharing();
    share.disabled = true;
    el("shareInfo").hidden = true;
    try {
      await change("turns", {
        text: text.trim(),
        turn_id: crypto.randomUUID(),
        answer_id: answerId ?? undefined,
        assisted: ai,
        share: shareThisTurn,
        share_langsmith: cloudThisTurn,
        selected_node: selected,
      });
      prompt.value = "";
    } catch (error) {
      if ((ai || answerId) && !(error instanceof RequestError && error.retryAfter))
        restoreSelection(await api<Draft>("/" + state.id));
      throw error;
    } finally {
      assisted.disabled = false;
      share.disabled = false;
      prompt.readOnly = false;
      describeMode();
    }
  });
}
const field = (id: string) => el(id) as HTMLInputElement | HTMLSelectElement;
function timingControls() {
  const missing = field("visibility").value === "Only when missing";
  el("inactive").hidden = !missing;
  el("timing").hidden = missing;
  (el("timing") as HTMLFieldSetElement).disabled = missing;
  for (const id of ["fontSize", "timeFormat", "warning"])
    field(id).disabled = field("timer").value !== "Show";
}
const missingGlow = el("missingGlow") as HTMLInputElement;
el("timer").onchange = timingControls;
el("visibility").onchange = () => {
  if (field("visibility").value === "While active") missingGlow.checked = false;
  timingControls();
};
missingGlow.onchange = () => {
  if (missingGlow.checked && field("visibility").value === "While active")
    field("visibility").value = "Grey when missing";
  timingControls();
};
const chosen = () =>
  (state.nodes.find((m) => m.id === selected)?.summary ?? state.summary)!;
el("flag").onclick = () => {
  if (busy || !state.feedback_turn) return;
  field("reason").value = "";
  dialog("reportTurn", "Report a problem");
};
el("reportTurn").onsubmit = (event) => {
  event.preventDefault();
  run(async () => {
    restoreSelection(
      await api<Draft>("/" + state.id + "/feedback", {
        turn_id: state.feedback_turn,
        reason: field("reason").value,
      }),
    );
    modal.close();
  });
};
type PropertySpec = {
  title: string;
  type: "boolean" | "number";
  description?: string;
  minimum: number;
  maximum: number;
  multipleOf: number;
};
type DisplaySettings = {type: string; [key: string]: string | number | boolean | LayerSettings | null};
type FieldSpec = {type?:string; enum?:string[]; minimum?:number; maximum?:number; maxLength?:number; source?:string};
type DisplaySpec = {
  label: string;
  fields: Record<string, FieldSpec & {default: string | number | boolean | LayerSettings; fields?:Record<string, FieldSpec>}>;
};
type LayerSettings = Record<string, string | number | boolean>;
type IconCatalogue = {
  border: LayerSettings;
  glow_types: Record<string, string[]>;
  glow_fields: Record<string, {anyOf: {type: string; minimum?: number; maximum?: number}[]}>;
  id: string;
  displays: Record<string, DisplaySpec>;
  resource: {kind:string[]; unit:string[]; value:string[]; value_text:LayerSettings};
  load: { properties: Record<string, {title: string; enum: (boolean | string)[]}> };
  schema: { properties: Record<string, PropertySpec> };
  game_build: string;
  slots: Record<string, string>;
};
let iconCatalogue: IconCatalogue | undefined;
function fieldLabel(key: string) {
  return key.slice(0, 1).toUpperCase() + key.slice(1).replaceAll("_", " ");
}
function appearance(prefix: string, meta: IconCatalogue, type: string, current?: Summary) {
  const container = el(prefix + "Appearance") as HTMLFieldSetElement;
  container.replaceChildren();
  const spec = meta.displays[type];
  container.hidden = !spec;
  if (!spec) return;
  container.classList.add("appearance");
  container.append(node("legend", spec.label));
  const sections = new Map<string, HTMLElement>();
  const titles: Record<string, string> = {
    icon: "Attached icon", gradient: "Gradient", spark: "Spark", shadow: "Text shadow",
    value_text: "Value label", name_text: "Name label", time_text: "Remaining time label", fill: "Fill and background"
  };
  function section(key: string) {
    if (!key) return container;
    let group = sections.get(key);
    if (!group) {
      group = document.createElement("details");
      group.append(node("summary", titles[key]));
      container.append(group);
      sections.set(key, group);
    }
    return group;
  }
  const names: Record<string,string> = {
    kind: "Resource", unit: "Unit", value: "Number to show",
    alpha: "Whole display opacity", color: type === "bar" ? "Fill colour" : "Text colour",
    opacity: type === "bar" ? "Fill opacity" : "Text opacity", icon: "Show icon",
    texture: "Bar texture", gradient: "Use gradient", gradient_color: "Second colour",
    spark: "Show spark", spark_hidden: "Hide spark at", wrap: "Overflow",
    icon_side: "Icon position", time_format: "Time units", visible: "Show label",
    shadow_x: "Shadow X (px)", shadow_y: "Shadow Y (px)", font_size: "Font size (px)",
    size: "Font size (px)", x: "X offset (px)", y: "Y offset (px)"
  };
  function control(group: string, key: string, info: FieldSpec, initial: string | number | boolean, layer = "") {
    const percent = key.endsWith("opacity") || key === "alpha" || key === "icon_zoom";
    const title = layer && ["color","opacity"].includes(key) ? fieldLabel(key) : names[key] ?? fieldLabel(key);
    const label = node("label", title + (percent ? " (%)" : ""));
    const input = info.enum ? document.createElement("select") : document.createElement("input");
    if (input instanceof HTMLSelectElement) {
      for (const v of info.enum ?? []) input.append(new Option(v === "current_max" ? "Current / maximum" : v === "primary" ? "Primary power" : v === "Elide" ? "Ellipsis" : v === "WordWrap" ? "Wrap" : fieldLabel(v), v));
    } else {
      input.type = key.endsWith("color") ? "color" : info.type === "boolean" ? "checkbox"
        : info.type === "string" ? "text" : "number";
      if (input.type === "number") {
        const scale = percent ? 100 : 1;
        input.dataset.scale = String(scale);
        if (info.minimum !== undefined) input.min = String(info.minimum * scale);
        if (info.maximum !== undefined) input.max = String(info.maximum * scale);
        input.step = percent ? "any" : "1";
      }
      if (info.maxLength) input.maxLength = info.maxLength;
      input.required = input.type !== "checkbox";
    }
    input.name = layer ? layer + "." + key : key;
    input.dataset.group = group;
    if (info.source) input.dataset.source = info.source;
    if (input instanceof HTMLInputElement && input.type === "checkbox") input.checked = !!initial;
    else input.value = percent ? String(Number((Number(initial) * 100).toFixed(6))) : String(initial);
    input.dataset.initial = input.type === "checkbox" ? String((input as HTMLInputElement).checked) : input.value;
    label.append(input);
    section(group).append(label);
  }
  const resource = prefix === "resource" || !!current?.resource;
  if (resource) {
    for (const key of ["kind","unit","value"] as const)
      control("",key,{enum:meta.resource[key]},current?.resource?.[key] ?? meta.resource[key][0]);
    if (type === "bar") {
      const layer = current?.resource?.value_text ?? meta.resource.value_text;
      for (const [key, rule] of Object.entries(spec.fields.time_text.fields!))
        control("value_text",key,rule,layer[key],"value_text");
    }
  }
  for (const [name, info] of Object.entries(spec.fields)) {
    if (resource && (name.startsWith("icon") || info.type==="layer" || ["format","progress","time_format"].includes(name))) continue;
    const data = current?.display?.[name] ?? info.default;
    if (info.type === "layer") {
      const layer = data as LayerSettings;
      for (const [key, rule] of Object.entries(info.fields!)) {
        const value = key === "visible" && !current?.display?.[name] ? false : layer[key];
        control(name, key, rule, value, name);
      }
      continue;
    }
    const part = name.split("_")[0];
    const group = ["spark","gradient","icon","shadow"].includes(part) ? part :
      type === "bar" && ["opacity","texture","background_color","background_opacity"].includes(name) ? "fill" : "";
    control(group, name, info, data as string | number | boolean);
  }
  if (current) for (const key of ["width", "height"] as const)
    control("", key, {type:"integer",minimum:1,maximum:1024},current[key]);
  if (type === "text")
    container.append(node("p", "Height sets layout spacing. ForeverAuras measures the rendered text."));
  const controls = Array.from(container.querySelectorAll<HTMLInputElement | HTMLSelectElement>("input,select"));
  const named = (name: string) => controls.find(c => c.name === name);
  let lastAxis = "";
  function refresh() {
    const source = (resource || (current ? current.recipe === "cooldown" : prefix === "item" || field("spellUnit").value === "cooldown")) ? "cooldown" : "aura";
    const side = named("icon_side") as HTMLSelectElement | undefined;
    const axis = named("direction")?.value.startsWith("vertical") ? "vertical" : "horizontal";
    if (side && axis !== lastAxis) {
      const sides = axis === "horizontal" ? ["left","right"] : source === "cooldown" ? ["top","bottom"] : ["bottom","top"];
      const index = lastAxis ? side.selectedIndex : current?.display?.icon_side ? sides.indexOf(side.value) : 1;
      side.replaceChildren(...sides.map(s => new Option(fieldLabel(s),s)));
      side.selectedIndex = index;
      if (!lastAxis) side.dataset.initial = side.value;
      lastAxis = axis;
    }
    for (const [key,group] of sections) group.hidden = source === "aura" && (key === "spark" || key === "gradient");
    for (const input of controls) {
      const group = input.dataset.group!;
      const toggle = named(group.endsWith("_text") ? group + ".visible" : group);
      const inactive = toggle instanceof HTMLInputElement && toggle !== input && !toggle.checked;
      input.disabled = input.parentElement!.hidden = inactive || (!!input.dataset.source && input.dataset.source !== source)
        || (input.name === "time_format" && named("format")?.value !== "remaining");
    }
  }
  container.onchange = refresh;
  refresh();
}
function displayPicker(prefix: "spell" | "item", meta: IconCatalogue) {
  const choice = field(prefix + "Display");
  choice.replaceChildren(new Option("Icon", "icon"),
    ...Object.entries(meta.displays).map(([key, spec]) => new Option(spec.label, key)));
  const refresh = () => {
    appearance(prefix, meta, choice.value);
    if (prefix === "item") itemControls();
  };
  choice.onchange = refresh;
  refresh();
}
function readDisplay(prefix: string, current?: Summary) {
  const type = current?.display?.type ?? field(prefix + "Display").value;
  if (type === "icon") return undefined;
  const display: DisplaySettings = {type};
  for (const input of el(prefix + "Appearance").querySelectorAll<HTMLInputElement | HTMLSelectElement>("input, select")) {
    if (input.disabled || input.name === "width" || input.name === "height") continue;
    const raw = input.type === "checkbox" ? String((input as HTMLInputElement).checked) : input.value;
    if (input.dataset.initial === raw && !(prefix === "resource" && input.name === "kind")) continue;
    const value = input.type === "number" ? Number(raw) / Number(input.dataset.scale)
      : input.type === "color" ? raw.toUpperCase() : input.type === "checkbox" ? raw === "true" : raw;
    const [name, key] = input.name.split(".");
    if (key) {
      const layer = (display[name] ??= {}) as LayerSettings;
      layer[key] = value;
    } else display[name] = value;
  }
  return current && Object.keys(display).length === 1 ? undefined : display;
}
function splitResource(display: DisplaySettings) {
  const resource: Record<string,unknown> = {};
  for (const key of ["kind","unit","value","value_text"]) {
    if (key in display) resource[key]=display[key];
    delete display[key];
  }
  return resource;
}
el("pickResource").onclick = () => run(async () => {
  const meta=await getCatalogue();
  const choice=field("resourceDisplay");
  const refresh=()=>appearance("resource",meta,choice.value);
  choice.onchange=refresh;
  refresh();
  dialog("resourceForm","Health or power");
});
el("resourceForm").onsubmit = event => {
  event.preventDefault();
  const display=readDisplay("resource")!;
  const resource=splitResource(display);
  run(async () => {
    await change("customize", {
      catalogue_id:state.catalogue_id, selected_node:selected,
      design:{type:state.empty ? "create":"extend", icons:[{type:"resource",resource,display}]}
    });
    modal.close();
    el("pending").scrollIntoView({block:"nearest"});
  });
};
async function getCatalogue() {
  if (iconCatalogue?.id !== state.catalogue_id)
    iconCatalogue = await api<IconCatalogue>(
      "",
      undefined,
      "GET",
      "/catalogue/icon",
    );
  if (iconCatalogue.id !== state.catalogue_id)
    throw new Error("Reload to see current settings.");
  return iconCatalogue;
}
function artControls(icon: Summary, catalogue: IconCatalogue) {
  const art = icon.icon_style;
  el("artControls").hidden = (el("artFields") as HTMLFieldSetElement).disabled = !art;
  if (art) for (const input of el("artFields").querySelectorAll("input")) {
    const value = art[input.name];
    if (typeof value === "boolean") input.checked = value;
    else if (input.name === "alpha") input.value = String(Number((Number(value) * 100).toFixed(6)));
    else input.value = value === "auto" ? "" : String(value);
    input.defaultValue = input.value;
    input.defaultChecked = input.checked;
  }
  const target = el("glowTarget") as HTMLSelectElement;
  target.replaceChildren();
  for (const name of Object.keys(icon.glow_styles))
    target.add(new Option(name === "expiry" ? "Near expiry" : "When missing", name));
  el("glowControls").hidden = (el("glowFields") as HTMLFieldSetElement).disabled = !target.value;
  const values = el("glowValues");
  values.replaceChildren();
  if (!target.value) return;
  const kind = field("glowKind");
  const custom = el("glowCustom") as HTMLInputElement;
  const tint = field("glowTint");
  const names: Record<string,string> = {
    glowFrequency: "Frequency", glowDuration: "Loop time (s)", glowLines: "Lines or particles",
    glowThickness: "Thickness (px)", glowLength: "Length (px)", glowScale: "Scale",
    glowBorder: "Dark backing", glowXOffset: "Horizontal offset (px)", glowYOffset: "Vertical offset (px)"
  };
  function showApplicable() {
    for (const input of values.querySelectorAll("input")) {
      const types = catalogue.glow_types[input.name];
      input.disabled = input.parentElement!.hidden = !!types && !types.includes(kind.value);
    }
    tint.disabled = tint.parentElement!.hidden = !custom.checked;
  }
  function showGlow() {
    const style = icon.glow_styles[target.value];
    kind.value = String(style.glowType);
    custom.checked = style.color !== "default";
    tint.value = custom.checked ? String(style.color) : "#ffffff";
    values.replaceChildren();
    for (const [key, name] of Object.entries(names)) {
      const spec = catalogue.glow_fields[key].anyOf[0];
      const label = node("label", name);
      const input = document.createElement("input");
      input.name = key;
      if (spec.type === "boolean") {
        input.type = "checkbox";
        input.defaultChecked = input.checked = !!style[key];
      } else {
        input.type = "number";
        input.max = String(spec.maximum);
        input.min = String(spec.minimum);
        input.step = spec.type === "integer" ? "1" : "any";
        input.placeholder = "Default";
        input.required = style[key] != null;
        input.defaultValue = input.value = String(style[key] ?? "");
      }
      label.append(input);
      values.append(label);
    }
    showApplicable();
  }
  target.onchange = showGlow;
  kind.onchange = custom.onchange = showApplicable;
  showGlow();
}

function changedFields(id: string) {
  const changes: LayerSettings = {};
  for (const input of el(id).querySelectorAll("input")) {
    if (input.disabled) continue;
    if (input.type === "checkbox") {
      if (input.checked !== input.defaultChecked) changes[input.name] = input.checked;
    } else if (input.value !== input.defaultValue) {
      const percent = ["alpha", "opacity", "layer_alpha"].includes(input.name);
      changes[input.name] = input.name === "displayIcon" && !input.value ? "auto"
        : input.type === "number" ? input.valueAsNumber / (percent ? 100 : 1) : input.value;
    }
  }
  return changes;
}

function styleEdits(icon: Summary, edits: Record<string, unknown>) {
  if (!icon.icon_style) return;
  const art = changedFields("artFields");
  if (Object.keys(art).length) edits.icon_style = art;
  const target = field("glowTarget").value;
  if (!target) return;
  const style = icon.glow_styles[target];
  const changes = changedFields("glowValues");
  const kind = field("glowKind").value;
  if (style.glowType !== kind) changes.glowType = kind;
  const color = (el("glowCustom") as HTMLInputElement).checked ? field("glowTint").value.toUpperCase() : "default";
  if (style.color !== color) changes.color = color;
  if (Object.keys(changes).length) edits.glow_style = {target, ...changes};
}

function borderControls(icon: Summary, catalogue: IconCatalogue) {
  const section = el("borderControls") as HTMLDetailsElement;
  const layer = el("borderLayer") as HTMLSelectElement;
  const fields = el("borderFields") as HTMLFieldSetElement;
  section.hidden = !!icon.display;
  section.open = false;
  layer.replaceChildren();
  if (!icon.borders.length) layer.add(new Option("No border", ""));
  icon.borders.forEach((b, i) => layer.add(new Option(
    "Border " + (i + 1) + (b.visible ? "" : " (hidden)"), String(i + 1))));
  layer.add(new Option("Add a border", "new"));
  function showLayer() {
    fields.disabled = fields.hidden = !layer.value || section.hidden;
    const style = icon.borders[Number(layer.value) - 1] ?? catalogue.border;
    for (const input of fields.querySelectorAll("input")) {
      const value = style[input.name];
      if (typeof value === "boolean") input.checked = value;
      else if (input.name === "opacity" || input.name === "layer_alpha")
        input.value = String(Number((Number(value) * 100).toFixed(6)));
      else input.value = String(value);
      input.defaultValue = input.value;
      input.defaultChecked = input.checked;
    }
  }
  layer.onchange = showLayer;
  showLayer();
}
function borderEdit() {
  const layer = field("borderLayer").value;
  if (!layer || el("borderControls").hidden) return;
  const changes = changedFields("borderFields");
  if (layer === "new") return { layer, visible: true, ...changes };
  if (Object.keys(changes).length) return { layer: Number(layer), ...changes };
}
function nativeControls(icon: Summary, catalogue: IconCatalogue) {
  const container = el("native");
  container.replaceChildren();
  for (const [name, spec] of Object.entries(catalogue.schema.properties)) {
    const value = icon.properties[name];
    if (value === undefined) continue;
    const percent = spec.description === "fraction";
    const label = node("label", spec.title + (percent ? " (%)" : ""));
    const input = document.createElement("input");
    input.name = name;
    if (typeof value === "boolean") {
      input.type = "checkbox";
      input.checked = value;
    } else {
      const scale = percent ? 100 : 1;
      input.type = "number";
      input.dataset.scale = String(scale);
      input.min = String(spec.minimum * scale);
      input.max = String(spec.maximum * scale);
      input.step = String(spec.multipleOf * scale);
      input.required = true;
      input.value = String(Number((value * scale).toFixed(6)));
    }
    label.append(input);
    container.append(label);
  }
}
function title(c: string | null) {
  return c ? c[0] + c.slice(1).toLowerCase() : "Any class";
}
function loadControls(icon: Summary, catalogue: IconCatalogue) {
  const controls = el("loadFilters");
  controls.replaceChildren();
  (el("loadDetails") as HTMLDetailsElement).open = !!icon.player_class || !!Object.keys(icon.load).length;
  for (const [key, spec] of Object.entries(catalogue.load.properties)) {
    const label = node("label", spec.title);
    const select = document.createElement("select");
    select.name = key;
    select.append(new Option(key === "class" ? "Any class" : "Either", "clear"));
    for (const value of spec.enum) {
      if (value === "clear") continue;
      const name = typeof value === "boolean" ? (value ? "Yes" : "No") : title(value);
      select.append(new Option(name, String(value)));
    }
    select.value = String((key === "class" ? icon.player_class : icon.load[key]) ?? "clear");
    label.append(select);
    controls.append(label);
  }
}
function itemSearch(catalogue: IconCatalogue, queryId: string, selectId: string) {
  const input = el(queryId) as HTMLInputElement;
  const select = el(selectId) as HTMLSelectElement;
  input.value = "";
  input.disabled = !catalogue.game_build;
  input.placeholder = input.disabled ? "No local data. Use an exact ID." : "Name or item ID";
  const group = document.createElement("optgroup");
  group.label = "Search results";
  select.append(group);
  let request = 0;
  let delay: number | undefined;
  input.onkeydown = event => {
    if (event.key === "Enter") event.preventDefault();
  };
  input.oninput = () => {
    const current = ++request;
    const query = input.value.trim();
    window.clearTimeout(delay);
    // Keep an explicit selection while searching for a replacement.
    const selected = select.selectedOptions[0];
    if (selected?.parentElement === group) select.insertBefore(selected, group);
    group.replaceChildren();
    group.label = query ? "Searching…" : "Search results";
    if (!query) return;
    delay = window.setTimeout(async () => {
      if (!group.isConnected) return;
      try {
        const data = await api<{matches: {item_id: number; name: string}[]}>(
          "?kind=item&q=" + encodeURIComponent(query), undefined, "GET", "/catalogue/game",
        );
        if (request !== current || !group.isConnected) return;
        const existing = new Set(Array.from(select.options, o => o.value));
        for (const hit of data.matches) {
          const id = String(hit.item_id);
          if (!existing.has(id)) group.append(new Option(hit.name + " (" + id + ")", id));
        }
        group.label = data.matches.length ? "Search results" : "No matching items";
      } catch {
        if (request === current) group.label = "Search unavailable. Use an exact ID.";
      }
    }, 180);
  };
}
function editedSource(): ItemSource {
  const value = field("sourceChoice").value;
  if (value.startsWith("slot:"))
    return { type: "equipment_slot", slot: Number(value.slice(5)) };
  return { type: "item", item_id: Number(value === "exact" ? field("sourceExact").value : value) };
}
function followsItem(icon: Summary) {
  return icon.source?.type === "item" && icon.inventory_count === icon.source.item_id;
}
function defaultCount(icon: Summary, source: ItemSource | null) {
  return source?.type === "item" && followsItem(icon) ? source.item_id : icon.inventory_count;
}
function sourceControls(icon: Summary, catalogue: IconCatalogue) {
  const controls = el("editSource") as HTMLFieldSetElement;
  controls.hidden = controls.disabled = !icon.source;
  el("stock").oninput = null;
  if (!icon.source) return;
  const choice = field("sourceChoice");
  const exact = field("sourceExact");
  const items = document.createElement("optgroup");
  items.label = "Specific items";
  if (icon.source.type === "item")
    items.append(new Option(icon.spell, String(icon.source.item_id)));
  items.append(new Option("Another item ID…", "exact"));
  const slots = document.createElement("optgroup");
  slots.label = "Equipment slots";
  for (const [id, name] of Object.entries(catalogue.slots))
    slots.append(new Option(name, "slot:" + id));
  choice.replaceChildren(items, slots);
  itemSearch(catalogue, "sourceQuery", "sourceChoice");
  if (icon.source.type === "item") {
    const id = String(icon.source.item_id);
    choice.value = id;
    exact.value = "";
  } else {
    choice.value = "slot:" + icon.source.slot;
    exact.value = "";
  }
  let countEdited = false;
  const refresh = () => {
    el("sourceExactRow").hidden = exact.disabled = choice.value !== "exact";
    const source = editedSource();
    el("sourceHint").textContent = [
      source.type === "equipment_slot"
        ? "This timer follows whatever you equip in this slot."
        : "This timer follows the item even if you move it to another slot.",
      source.type === "item" && followsItem(icon) && !countEdited
        ? "The bag count follows this item unless you choose another count below." : "",
      icon.activation ? "Item requirements stay unchanged unless you edit them." : "",
    ].filter(Boolean).join(" ");
    if (!countEdited && followsItem(icon)) {
      const id = defaultCount(icon, source);
      if (id) setStockChoice(id);
    }
  };
  el("stock").oninput = event => {
    if (event.target === el("stockQuery")) return;
    countEdited = true;
    refresh();
  };
  choice.onchange = exact.oninput = refresh;
  refresh();
}
function setStockChoice(count: number | null) {
  const choice = field("stockItem");
  choice.value = String(count ?? "");
  if (count && !choice.value) choice.value = "exact";
  field("stockExact").value = choice.value === "exact" ? String(count) : "";
  showStockFields();
}
function showStockFields() {
  const value = field("stockItem").value;
  el("stockExactRow").hidden = field("stockExact").disabled = value !== "exact";
  el("stockHelp").hidden = !value;
}
function stockControls(icon: Summary, catalogue: IconCatalogue) {
  const stock = el("stock") as HTMLFieldSetElement;
  stock.hidden = stock.disabled = icon.recipe !== "cooldown" || !!icon.display;
  if (stock.hidden) return;
  const choice = field("stockItem");
  const options: HTMLOptionElement[] = [];
  const source = icon.source;
  if (source?.type === "item")
    options.push(new Option(icon.spell, String(source.item_id)));
  choice.replaceChildren(
    new Option("Off", ""),
    ...options,
    new Option("Another item ID…", "exact"),
  );
  choice.onchange = showStockFields;
  itemSearch(catalogue, "stockQuery", "stockItem");
  setStockChoice(icon.inventory_count);
}
function activationControls(icon: Summary, catalogue: IconCatalogue) {
  const details = el("activation") as HTMLDetailsElement;
  const rows = el("requirements");
  rows.replaceChildren();
  details.hidden = icon.recipe !== "cooldown";
  details.open = !!icon.activation;
  if (details.hidden) return;
  for (let n = 0; n < 2; n++) {
    const current = icon.activation?.filters[n];
    const row = document.createElement("fieldset");
    const control = (
      title: string,
      input: HTMLSelectElement | HTMLInputElement,
    ) => {
      const label = node("label", title);
      label.append(input);
      row.append(label);
      return label;
    };
    const kind = document.createElement("select");
    kind.append(
      new Option("None", ""),
      new Option("In bags", "item_count"),
      new Option("Equipped", "item_equipped"),
    );
    kind.value = current?.type ?? "";
    control("Requirement " + (n + 1), kind);
    const item = document.createElement("input");
    item.type = "number";
    item.required = true;
    item.min = "1";
    item.max = "2147483647";
    item.value = String(
      current?.item_id ??
        (icon.source?.type === "item" ? icon.source.item_id : ""),
    );
    const idRow = control("Item ID", item);
    const minimum = document.createElement("input");
    minimum.type = "number";
    minimum.required = true;
    minimum.min = "1";
    minimum.value = String(
      current?.type === "item_count" ? current.minimum : 1,
    );
    const countRow = control("Minimum in bags", minimum);
    const slot = document.createElement("select");
    slot.append(
      new Option("Any slot", ""),
      ...Object.entries(catalogue.slots).map(
        ([id, name]) => new Option(name, id),
      ),
    );
    slot.value =
      current?.type === "item_equipped" && current.slot
        ? String(current.slot)
        : "";
    const slotRow = control("Slot", slot);
    const refresh = () => {
      idRow.hidden = item.disabled = !kind.value;
      countRow.hidden = minimum.disabled = kind.value !== "item_count";
      slotRow.hidden = slot.disabled = kind.value !== "item_equipped";
    };
    kind.onchange = () => {
      if (kind.value && item.disabled && !current && icon.source) {
        const source = editedSource();
        item.value = source.type === "item" ? String(source.item_id) : "";
      }
      refresh();
    };
    refresh();
    rows.append(row);
  }
}
function requirements(): ActivationFilter[] {
  const filters: ActivationFilter[] = [];
  for (const row of el("requirements").querySelectorAll("fieldset")) {
    const [kind, slot] = row.querySelectorAll("select");
    const [item, count] = row.querySelectorAll("input");
    if (kind.value === "item_count")
      filters.push({
        type: "item_count",
        item_id: item.valueAsNumber,
        minimum: count.valueAsNumber,
      });
    if (kind.value === "item_equipped")
      filters.push({
        type: "item_equipped",
        item_id: item.valueAsNumber,
        slot: Number(slot.value) || null,
      });
  }
  return filters;
}
function auraSourceControls(a: Summary) {
  const panel = el("editAura") as HTMLFieldSetElement;
  panel.hidden = panel.disabled = a.recipe === "cooldown" || !!a.resource || state.newer_schema;
  if (panel.hidden) return;
  const list = field("auraSource") as HTMLSelectElement;
  list.replaceChildren(new Option("Keep " + a.spell, ""));
  const groups = new Map<string, HTMLOptGroupElement>();
  for (const s of spellOptions ?? []) {
    const scope = packCache?.effects[s.key];
    if (scope && (scope.unit !== a.unit.toLowerCase() ||
      (scope.filter === "HELPFUL" ? "buff" : "debuff") !== a.aura_type)) continue;
    if (s.key === a.rank_option) {
      list.append(new Option(s.label + " · All " + s.ranks + " ranks", s.key));
      continue;
    }
    if (!groups.has(s.player_class)) {
      const group = document.createElement("optgroup");
      group.label = title(s.player_class);
      groups.set(s.player_class, group);
    }
    groups.get(s.player_class)!.append(new Option(
      s.label + (s.ranks > 1 ? " · " + s.ranks + " ranks" : ""), s.key,
    ));
  }
  list.append(new Option("Exact spell ID", "exact"), ...groups.values());
  field("auraId").value = "";
  const refresh = () => {
    el("auraIdRow").hidden = field("auraId").disabled = list.value !== "exact";
    const effects = spellOptions?.find(s => s.key === list.value)?.effects ?? [];
    el("auraEffectRow").hidden = !effects.length;
    el("auraEffect").replaceChildren(new Option("Any listed effect", ""),
      ...effects.map(name => new Option(name, name)));
    el("auraHint").textContent = list.value
      ? "Keeps the unit, aura type, appearance and load settings. Check the caster below."
      : a.rank_option ? "This display tracks one rank. Select all ranks to include upgrades." : "";
    el("auraHint").hidden = !el("auraHint").textContent;
  };
  list.onchange = refresh;
  refresh();
}
el("settings").onclick = () =>
  run(async () => {
    const target = selected;
    const catalogue = await getCatalogue();
    if (!chosen()?.resource && chosen()?.recipe !== "cooldown" && !state.newer_schema) await loadSpells();
    if (target !== selected) return;
    const a = chosen();
    appearance("edit", catalogue, a.display?.type ?? "icon", a);
    el("native").hidden = !!a.display;
    nativeControls(a, catalogue);
    artControls(a, catalogue);
    borderControls(a, catalogue);
    loadControls(a, catalogue);
    stockControls(a, catalogue);
    sourceControls(a, catalogue);
    auraSourceControls(a);
    activationControls(a, catalogue);
    el("casterRow").hidden = a.recipe === "cooldown" || !!a.resource;
    field("caster").value = a.caster;
    field("visibility").value = a.visibility;
    el("defaultTimer").hidden = a.countdown !== "Client default";
    field("timer").value = a.countdown.endsWith("px") ? "Show" : a.countdown;
    field("fontSize").value = String(parseInt(a.countdown) || 16);
    field("timeFormat").value = a.time_format ?? "compact";
    field("warning").value = String(a.red_below || 0);
    timingControls();
    const cooldown = a.recipe === "cooldown";
    el("cooldownRow").hidden = !cooldown;
    el("visibilityRow").hidden = cooldown || !!a.display || !!a.match_by_duration ||
      (a.unit === "Player" && a.aura_type === "debuff");
    el("missingGlowRow").hidden = el("visibilityRow").hidden;
    missingGlow.checked = a.glow_when_missing;
    field("cooldownShow").value = a.grey_when === "never" ? a.show ?? "" : "grey_" + a.grey_when;
    for (const option of document.querySelectorAll<HTMLOptionElement>("#cooldownShow option[value^=grey_]"))
      option.disabled = option.hidden = !!a.display;
    const ready = (el("cooldownShow") as HTMLSelectElement).options[1];
    ready.disabled = ready.hidden = !!a.source || (!!a.display && a.display.format !== "name");
    if (cooldown || a.display) {
      el("inactive").hidden = el("timing").hidden = true;
      (el("timing") as HTMLFieldSetElement).disabled = true;
    }
    dialog("options", "Customize " + (a.display?.type ?? "icon"));
  });
el("options").onsubmit = (e) => {
  e.preventDefault();
  const a = chosen();
  const edits: Record<string, unknown> = {};
  if (!el("editAura").hidden && field("auraSource").value) {
    const key = field("auraSource").value;
    edits.spell = key === "exact" ? "id/" + Number(field("auraId").value) : key;
    if (field("auraEffect").value) edits.effect = field("auraEffect").value;
  }
  if (a.display) {
    const display = readDisplay("edit", a);
    if (display && a.resource) {
      const resource=splitResource(display);
      if (Object.keys(resource).length) edits.resource=resource;
    }
    if (display && Object.keys(display).length > 1) edits.display = display;
    const size = (name: string) => Number(el("editAppearance").querySelector<HTMLInputElement>("input[name=" + name + "]")!.value);
    const width = size("width"), height = size("height");
    if (a.width !== width || a.height !== height) edits.size = {width, height};
  }
  const native: Record<string, boolean | number> = {};
  for (const input of el("native").querySelectorAll("input")) {
    const value =
      input.type === "checkbox"
        ? input.checked
        : input.valueAsNumber / Number(input.dataset.scale);
    if (a.properties[input.name] !== value) native[input.name] = value;
  }
  if (Object.keys(native).length) edits.native = native;
  styleEdits(a, edits);
  const border = borderEdit();
  if (border) edits.border = border;
  const load: Record<string, boolean | string> = {};
  for (const select of el("loadFilters").querySelectorAll("select")) {
    const previous = select.name === "class" ? a.player_class : a.load[select.name];
    if (select.value !== String(previous ?? "clear")) {
      load[select.name] = select.value === "true" || select.value === "false"
        ? select.value === "true" : select.value;
    }
  }
  if (Object.keys(load).length) edits.load = load;
  if (a.recipe === "cooldown") {
    const source = a.source ? editedSource() : null;
    if (source && (source.type === "item"
      ? a.source?.type !== "item" || a.source.item_id !== source.item_id
      : a.source?.type !== "equipment_slot" || a.source.slot !== source.slot))
      edits.source = source;
    const stock = field("stockItem").value;
    const count = Number(stock === "exact" ? field("stockExact").value : stock) || null;
    if (!a.display && count !== defaultCount(a, source)) edits.inventory_count = count ?? "clear";
    const filters = requirements();
    if (JSON.stringify(filters) !== JSON.stringify(a.activation?.filters ?? []))
      edits.activation = filters.length ? { mode: "all", filters } : "clear";
    const mode = field("cooldownShow").value;
    const grey = mode.startsWith("grey_") ? mode.slice(5) : "never";
    const show = grey !== "never" ? "always" : mode;
    if (show !== a.show) edits.show = show;
    if (grey !== a.grey_when) edits.grey_when = grey;
  }
  const visibility =
    a.recipe === "cooldown" || a.resource ? a.visibility : field("visibility").value;
  if (!el("missingGlowRow").hidden && missingGlow.checked !== a.glow_when_missing)
    edits.glow_when_missing = missingGlow.checked;
  if (visibility !== a.visibility)
    edits.visibility = ["active", "missing", "always"][
      (el("visibility") as HTMLSelectElement).selectedIndex
    ];
  if (
    !a.resource && a.recipe !== "cooldown" &&
    field("caster").value !== a.caster
  )
    edits.caster = field("caster").value === "Mine only" ? "mine" : "any";
  if (!a.display && a.recipe !== "cooldown" && visibility !== "Only when missing") {
    const timer = field("timer").value,
      size = Number(field("fontSize").value),
      red = Number(field("warning").value);
    if (timer === "Off" && a.countdown !== "Off")
      edits.countdown = { visible: false };
    if (timer === "Show") {
      const timeFormat = field("timeFormat").value;
      const formatChanged = timeFormat !== (a.time_format ?? "compact");
      if (a.countdown !== size + " px" || red !== (a.red_below || 0) || formatChanged)
        edits.countdown = {
          visible: true,
          size,
          ...(formatChanged ? { time_format: timeFormat } : {}),
          ...(red !== (a.red_below || 0) ? { red_below: red } : {}),
        };
    }
  }
  if (!Object.keys(edits).length) {
    modal.close();
    return;
  }
  run(async () => {
    await change("customize", {
      catalogue_id: state.catalogue_id,
      design: { type: "edit", target: selected, ...edits },
    });
    modal.close();
    el("pending").scrollIntoView({ block: "nearest" });
  });
};
el("composer").onsubmit = (e) => {
  e.preventDefault();
  send(box("prompt").value);
};
box("prompt").onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    send(box("prompt").value);
  }
};
function navigate(direction: "undo" | "redo") {
  return run(() => change("history", { direction, selected_node: selected }));
}
el("undo").onclick = () => navigate("undo");
el("redo").onclick = () => navigate("redo");
function validateName(input: HTMLInputElement) {
  input.setCustomValidity(!input.value.trim() || input.value.includes("|")
    ? "Enter a name without WoW markup or | characters." : "");
}
const displayName = el("displayName") as HTMLInputElement;
displayName.oninput = () => validateName(displayName);
el("rename").onsubmit = (event) => {
  event.preventDefault();
  run(() => change("customize", {
    catalogue_id: state.catalogue_id,
    design: { type: "edit", target: selected, display_name: displayName.value.trim() },
  }));
};
el("pending").onsubmit = (event) => {
  event.preventDefault();
  const names: Record<string, string> = {};
  el("reviewNames").querySelectorAll("input").forEach((input) => {
    if (input.value !== state.pending?.names[input.name]) names[input.name] = input.value.trim();
  });
  run(() => change("decisions", { proposal_id: state.pending?.id, accept: true, names }));
};
el("decline").onclick = () =>
  run(() => change("decisions", { proposal_id: state.pending?.id, accept: false }));
el("duplicate").onclick = () =>
  run(() =>
    change("turns", {
      text: "make a copy",
      turn_id: crypto.randomUUID(),
      assisted: false,
      selected_node: selected,
    }),
  );
el("new").onclick = () => run(async () => {
  await create();
  if (assisted.checked) box("prompt").focus();
});
el("recipes").onclick = () => run(async () => {
  const {templates, effects} = await getPack();
  const list = el("presets");
  list.replaceChildren();
  const headings = new Map<string, HTMLElement>();
  for (const [key, preset] of Object.entries(templates)) {
    const heading = (preset.unit === "player" ? "Player" : "Target") +
      (preset.filter === "HELPFUL" ? " buffs" : " debuffs");
    if (!headings.has(heading)) {
      const group = document.createElement("div");
      group.append(node("p", heading));
      headings.set(heading, group);
      list.append(group);
    }
    const button = document.createElement("button");
    button.dataset.recipe = key;
    const image = document.createElement("img");
    image.alt = "";
    image.src = preset.families.length ? "/seal.svg"
      : preset.spell && effects[preset.spell] ? "/judgement.svg"
      : preset.filter === "HELPFUL" ? "/leaf.svg" : "/moon.svg";
    const c = preset.player_class;
    button.append(image, (c ? c[0] + c.slice(1).toLowerCase() + " · " : "") + preset.name);
    button.onclick = () => run(() => create(key));
    headings.get(heading)!.append(button);
  }
  dialog("picker", "Choose a recipe");
});
el("restore").onclick = () => navigate("redo");
el("import").onclick = () => dialog("paste", "Import ForeverAura");
el("help").onclick = () => dialog("guide", "Command guide");
el("reset").onclick = () => dialog("confirm", "Start over");
el("delete").onclick = () =>
  run(async () => {
    await api("/" + state.id, undefined, "DELETE");
    sessionStorage.removeItem(key);
    sessionStorage.removeItem(selectionKey);
    if (localStorage.getItem(key) === state.id) localStorage.removeItem(key);
    location.reload();
  });
modal.querySelector<HTMLButtonElement>(".close")!.onclick = () => modal.close();
type SpellOption = {
  key: string;
  label: string;
  player_class: string;
  ranks: number;
  effects: string[];
};
let spellOptions: SpellOption[] | null = null;
// The optional local picker uses the same pinned catalog as chat.
async function loadSpells() {
  await getPack();
  if (!spellOptions)
    spellOptions = await api<SpellOption[]>("", undefined, "GET", "/spells");
  const classes = field("spellClass") as HTMLSelectElement;
  if (classes.options.length > 1) return;
  for (const c of [...new Set(spellOptions.map((s) => s.player_class))])
    classes.append(new Option(c[0] + c.slice(1).toLowerCase(), c));
  classes.onchange = fillSpells;
  fillSpells();
}
function fillSpells() {
  const chosenClass = field("spellClass").value,
    list = field("spellName") as HTMLSelectElement,
    byId = !chosenClass;
  list.replaceChildren(
    ...(spellOptions ?? [])
      .filter((s) => s.player_class === chosenClass)
      .map(
        (s) =>
          new Option(
            s.label + (s.ranks > 1 ? " · " + s.ranks + " ranks" : ""),
            s.key,
          ),
      ),
  );
  el("spellNameRow").hidden = byId;
  el("spellIdRow").hidden = !byId;
  (field("spellId") as HTMLInputElement).required = byId;
  fillSpellEffects();
}
function fillSpellEffects() {
  const choices = spellOptions?.find((option) => option.key === field("spellName").value)?.effects ?? [];
  el("spellEffect").replaceChildren(
    new Option("Any listed effect", ""),
    ...choices.map((name) => new Option(name, name)),
  );
  const unit = field("spellUnit") as HTMLSelectElement;
  const scope = packCache?.effects[field("spellName").value];
  for (const option of Array.from(unit.options))
    option.disabled = !!scope && option.value !== "cooldown" &&
      (option.dataset.unit !== scope.unit ||
        option.dataset.auraType !== (scope.filter === "HELPFUL" ? "buff" : "debuff"));
  if (unit.selectedOptions[0]?.disabled) unit.selectedIndex = Array.from(unit.options).findIndex(o => !o.disabled);
  showSpellFields();
  fillAlternatives();
}
function showSpellFields() {
  el("spellAppearance").dispatchEvent(new Event("change"));
  const cooldown = field("spellUnit").value === "cooldown";
  el("spellCasterRow").hidden = cooldown;
  el("spellEffectRow").hidden = cooldown || el("spellEffect").children.length < 2;
  el("alternatives").hidden = cooldown || !el("alternativeOptions").childElementCount;
  el("spellHelp").textContent = cooldown
    ? "Track the spellbook cooldown. Check it in game."
    : field("spellUnit").value === "playerDebuff"
    ? "Active only. The client can reject player debuffs by spell ID even outside combat. Only spells marked NeverSecret bypass this restriction."
    : field("spellUnit").value === "targetBuff"
    ? "Tracks a beneficial aura on a friendly target. Check it in game."
    : !el("spellEffectRow").hidden
      ? "Match all listed effects or choose one or more. Check that each effect lasts in game."
      : "A listed spell tracks all its listed ranks. An exact ID tracks only that ID. Check the aura in game.";
}
function extraAuras() {
  return Array.from(el("alternativeOptions").querySelectorAll<HTMLInputElement>("input:checked"), box => box.value);
}
function fillAlternatives() {
  const panel = el("alternatives") as HTMLDetailsElement;
  const list = el("alternativeOptions");
  panel.open = false;
  panel.hidden = true;
  list.replaceChildren();
  if (!field("spellClass").value) return;
  const effects = el("spellEffect").children.length > 1;
  const primary = field(effects ? "spellEffect" : "spellName").value;
  if (!primary) return;
  const options = effects
    ? spellOptions?.find(s => s.key === field("spellName").value)?.effects.map(name => ({key: name, label: name}))
    : spellOptions?.filter(s => s.player_class === field("spellClass").value && !s.effects.length);
  for (const option of options ?? []) {
    if (option.key === primary) continue;
    const label = document.createElement("label");
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = option.key;
    label.append(box, option.label);
    list.append(label);
  }
  panel.hidden = field("spellUnit").value === "cooldown" || !list.childElementCount;
  const update = () => {
    const count = extraAuras().length;
    el("alternativeTitle").textContent = (effects ? "Also match other effects" : "Also match other spells") +
      (count ? " (" + count + " selected)" : "");
    list.querySelectorAll<HTMLInputElement>("input").forEach(box => box.disabled = count >= 63 && !box.checked);
  };
  list.onchange = update;
  update();
}
field("spellName").onchange = fillSpellEffects;
field("spellEffect").onchange = fillAlternatives;
field("spellUnit").onchange = showSpellFields;
const canAdd = () =>
  !!state &&
  !state.newer_schema &&
  !state.empty &&
  !state.pending &&
  (state.mode === "create" || state.nodes.length > 0);
function itemControls() {
  const kind = field("itemKind").value;
  el("itemChoiceRow").hidden = field("itemChoice").disabled = kind !== "item";
  el("slotRow").hidden = kind !== "equipment_slot";
  el("itemRequireRow").hidden = kind === "equipment_slot";
  el("itemCountRow").hidden = kind === "equipment_slot" || field("itemDisplay").value !== "icon";
  el("exactRow").hidden = field("exactItem").disabled = kind !== "exact";
  el("itemHelp").textContent =
    kind === "equipment_slot"
      ? "The timer follows whatever you equip in this slot."
      : "The timer follows this item even if you move it to another slot.";
}
field("itemKind").onchange = itemControls;
el("pickItem").onclick = () =>
  run(async () => {
    const catalogue = await getCatalogue();
    displayPicker("item", catalogue);
    el("itemChoice").replaceChildren(new Option("Choose a result…", ""));
    itemSearch(catalogue, "itemQuery", "itemChoice");
    if (!catalogue.game_build) field("itemKind").value = "exact";
    (el("itemCount") as HTMLInputElement).checked = false;
    el("slotChoice").replaceChildren(
      ...Object.entries(catalogue.slots).map(
        ([id, name]) => new Option(name, id),
      ),
    );
    field("slotChoice").value = "13";
    field("itemRequire").value = "";
    itemControls();
    dialog("itemForm", "Item cooldown");
  });
el("itemForm").onsubmit = (event) => {
  event.preventDefault();
  const kind = field("itemKind").value;
  const source =
    kind === "equipment_slot"
      ? { type: kind, slot: Number(field("slotChoice").value) }
      : {
          type: "item",
          item_id: Number(
            field(kind === "exact" ? "exactItem" : "itemChoice").value,
          ),
        };
  const need = field("itemRequire").value;
  const activation =
    source.type === "item" && need
      ? {
          mode: "all",
          filters: [
            {
              type: need,
              item_id: source.item_id,
              ...(need === "item_count" ? { minimum: 1 } : {}),
            },
          ],
        }
      : undefined;
  run(async () => {
    await change("customize", {
      catalogue_id: state.catalogue_id,
      selected_node: selected,
      design: {
        type: state.empty ? "create" : "extend",
        icons: [
          {
            type: "cooldown",
            source,
            display: readDisplay("item"),
            show: field("itemShow").value,
            activation,
            inventory_count:
              source.type === "item" && !el("itemCountRow").hidden && (el("itemCount") as HTMLInputElement).checked
                ? source.item_id : undefined,
          },
        ],
      },
    });
    modal.close();
    el("pending").scrollIntoView({ block: "nearest" });
  });
};
el("pickSpell").onclick = el("anySpell").onclick = () =>
  run(async () => {
    await loadSpells();
    displayPicker("spell", await getCatalogue());
    el("spellAddRow").hidden = !canAdd();
    (el("spellAdd") as HTMLInputElement).checked = canAdd();
    dialog("spellForm", "Any spell");
  });
el("spellForm").onsubmit = (e) => {
  e.preventDefault();
  const byId = !field("spellClass").value;
  const display = readDisplay("spell");
  const named = !el("spellEffectRow").hidden;
  const selectedMode = (el("spellUnit") as HTMLSelectElement).selectedOptions[0];
  const append = canAdd() && (el("spellAdd") as HTMLInputElement).checked;
  const filter = {
    unit: selectedMode.dataset.unit,
    aura_type: selectedMode.dataset.auraType,
    caster: field("spellCaster").value,
  };
  const others = el("alternatives").hidden ? [] : extraAuras();
  if (append || display || named || others.length || selectedMode.value === "playerDebuff" || selectedMode.value === "targetBuff") {
    const spell = byId ? "id/" + field("spellId").value : field("spellName").value;
    const effect = named ? field("spellEffect").value || undefined : undefined;
    const selection = others.length && !named
      ? {spells: [spell, ...others]}
      : {spell, effect: effect && others.length ? [effect, ...others] : effect};
    const member = selectedMode.value === "cooldown"
      ? {type: "cooldown", source: {type: "spell", spell}, show: display ? "cooldown" : "always", display}
      : {type: "aura", ...filter, ...selection, visibility: "active", display};
    run(async () => {
      if (!state.empty && !append) await start({mode:"create"});
      await change("customize", {catalogue_id:state.catalogue_id, selected_node:selected,
        design:{type:append ? "extend" : "create", icons:[member]}});
      modal.close();
    });
    return;
  }
  run(() =>
    start({
      mode: "create",
      recipe: "spell",
      ...(selectedMode.value === "cooldown" ? { track: "cooldown" } : filter),
      ...(byId
        ? { spell_id: Number(field("spellId").value) }
        : { spell: field("spellName").value }),
    }),
  );
};
type Inspection = {
  pack_id: string;
  addon_version: string | null;
  highest_schema: number | null;
  transmission: number;
  displays: number | null;
  summary: string;
  editable: boolean;
  truncated: boolean;
  disclaimer: string;
  findings: {
    path: string;
    status: string;
    message: string;
    rule_id: string;
  }[];
  rebuild: string | null;
  review_id: string | null;
  conversion: Conversion | null;
  client_checks: string[];
};
type Choice = "keep" | "rebuild" | "omit";
type Conversion = {
  provenance: string;
  blocked: string | null;
  review_id: string;
  counts: Record<string, number>;
  findings: {
    node: string;
    label: string;
    region: string;
    container: boolean;
    verdict: string;
    reasons: string[];
    depends_on: string[];
    options: Choice[];
    forces: string[];
  }[];
};
const VERDICTS: Record<string, string> = {
  keep: "Keep",
  rebuild: "Rebuild",
  choose: "Rebuild with losses",
  unsupported: "Unsupported",
  unknown: "Unknown",
};
const CHOICES: Record<Choice, string> = {
  keep: "Keep",
  rebuild: "Rebuild",
  omit: "Omit from the copy",
};
// One row per display. Omitting a display also omits what it contains or what depends on it.
function conversionReport(c: Conversion, list: HTMLElement) {
  const labels = new Map(c.findings.map((f) => [f.node, f.label]));
  const pickers = new Map<string, HTMLSelectElement>();
  const sync = () => {
    const forced = new Set<string>();
    for (const f of c.findings)
      if (pickers.get(f.node)?.value === "omit")
        f.forces.forEach((n) => forced.add(n));
    for (const [id, picker] of pickers) {
      if (forced.has(id)) picker.value = "omit";
      picker.disabled = forced.has(id);
    }
  };
  for (const f of c.findings) {
    const row = document.createElement("article");
    row.append(
      node("b", f.label + " · " + f.region + " · " + VERDICTS[f.verdict]),
      ...f.reasons.map((r) => node("p", r)),
    );
    if (f.depends_on.length)
      row.append(
        node(
          "p",
          "Depends on " + f.depends_on.map((n) => labels.get(n)).join(", "),
        ),
      );
    if (f.node !== c.findings[0].node || !f.container) {
      const label = document.createElement("label"),
        picker = document.createElement("select");
      picker.name = f.node;
      for (const option of f.options)
        picker.append(new Option(CHOICES[option], option));
      picker.onchange = sync;
      pickers.set(f.node, picker);
      label.append("Choice ", picker);
      row.append(label);
    }
    list.append(row);
  }
  sync();
  return () =>
    Object.fromEntries(
      Array.from(pickers, ([id, picker]) => [id, picker.value as Choice]),
    );
}
type AuraScope = {unit: "player" | "target"; filter: "HELPFUL" | "HARMFUL"};
type Pack = {
  id: string;
  addon: string;
  interface: number;
  spell_build: number;
  schema: number;
  commit: string;
  rules: Record<string, { guidance: string }>;
  templates: Record<string, AuraScope & { name: string; player_class: string | null; spell: string | null; families: string[] }>;
  effects: Record<string, AuraScope>;
};
let packCache: Pack | undefined;
async function getPack() {
  return packCache ??= await api<Pack>("", undefined, "GET", "/compatibility");
}
el("pack").onclick = () =>
  run(async () => {
    const pack = await getPack();
    el("packInfo").textContent =
      "Reference build · ForeverAuras " +
      pack.addon +
      " · " +
      Object.values(pack.templates)
        .map((t) => t.name)
        .join(", ");
    const rules = el("rules");
    rules.replaceChildren();
    for (const [id, rule] of Object.entries(pack.rules))
      if (id.startsWith("FA.")) rules.append(node("p", rule.guidance));
    el("provenance").textContent =
      pack.id +
      " · Interface " +
      pack.interface +
      " · Schema " +
      pack.schema +
      " · Spell data build " +
      pack.spell_build +
      " · Commit " +
      pack.commit;
    dialog("compatibility", "Compatibility");
  });
function inspectPaste(open: boolean) {
  const source = box("source");
  if (!source.reportValidity()) return;
  const paste = source.value;
  run(async () => {
    let report: Inspection;
    source.readOnly = true;
    el("error").textContent = "";
    el("checking").hidden = false;
    try {
      if (open) {
        const draft = await api<Draft>("", { mode: "edit", paste });
        if (modal.open && !el("paste").hidden) {
          display(draft);
          box("source").value = "";
          modal.close();
        }
        return;
      }
      report = await api<Inspection>("", { paste }, "POST", "/inspect");
    } catch (error) {
      if (!(error instanceof RequestError && error.inspection)) throw error;
      report = error.inspection;
    } finally {
      source.readOnly = false;
      el("checking").hidden = true;
    }
    if (!modal.open || source.value !== paste || el("paste").hidden) return;
    el("verdict").textContent = report.summary;
    const list = el("findings");
    list.replaceChildren();
    const conversion =
      !report.editable && !report.rebuild ? report.conversion : null;
    const choices =
      conversion && !conversion.blocked
        ? conversionReport(conversion, list)
        : null;
    if (conversion?.blocked) list.append(node("p", conversion.blocked));
    for (const check of report.client_checks ?? []) list.append(node("p", check));
    for (const item of choices ? [] : report.findings) {
      const row = document.createElement("article");
      const end = item.path.indexOf("]");
      const child = item.path.startsWith("c[") && end > 2 ? item.path.slice(2, end) : "";
      const scope = child && [...child].every((c) => c >= "0" && c <= "9")
        ? "Child " + child
        : "Root";
      const details = document.createElement("details");
      details.append(
        node("summary", "Field and rule"),
        node("code", item.path + " · " + item.rule_id),
      );
      row.append(
        node(
          "b",
          scope +
            " · " +
            item.rule_id.slice(4).toLowerCase() +
            " · " +
            item.status,
        ),
        node("p", item.message),
        details,
      );
      if (report.rebuild) {
        const label = document.createElement("label"),
          check = document.createElement("input");
        check.type = "checkbox";
        check.required = true;
        check.value = item.path;
        label.append(check, "Omit this behaviour from the copy");
        row.append(label);
      }
      list.append(row);
    }
    if (report.truncated)
      list.append(
        node("p", "More fields were detected. Only the first 64 are shown."),
      );
    el("reportMeta").textContent = [
      "Exporter version " + (report.addon_version ?? "unknown"),
      "Transmission " + report.transmission,
      report.highest_schema === null ? null : "Highest schema " + report.highest_schema,
      report.displays === null ? null : report.displays + " display(s)",
      "Reference pack " + report.pack_id,
    ].filter(Boolean).join(" · ");
    el("caution").textContent = report.disclaimer;
    el("copyNote").hidden = !report.rebuild && !choices;
    if (choices)
      el("copyNote").textContent =
        "Creates a separate copy with fresh names and UIDs. Omitted displays are left out. The original stays untouched.";
    if (report.rebuild)
      el("copyNote").textContent =
        "Start a separate " + (await getPack()).templates[report.rebuild].name +
        " icon with a new name and UID. Only factory settings are used. The original stays untouched.";
    el("proceed").hidden = !(report.editable || report.rebuild || choices);
    el("proceed").textContent = report.editable
      ? "Import icon"
      : choices
        ? "Create converted copy"
        : "Create separate copy";
    el("report").onsubmit = (e) => {
      e.preventDefault();
      if (report.editable) run(() => start({ mode: "edit", paste }));
      else if (choices && conversion)
        run(() =>
          start(
            { paste, review_id: conversion.review_id, choices: choices() },
            "/convert",
          ),
        );
      else if (report.rebuild)
        run(() =>
          start(
            {
              paste,
              review_id: report.review_id,
              approved_paths: Array.from(
                list.querySelectorAll<HTMLInputElement>("input:checked"),
                (n) => n.value,
              ),
            },
            "/rebuild",
          ),
        );
    };
    dialog("report", "Import checks");
    modal.scrollTop = 0;
  });
}
el("back").onclick = () => dialog("paste", "Import ForeverAura");
el("inspect").onclick = () => inspectPaste(false);
el("paste").onsubmit = (e) => {
  e.preventDefault();
  inspectPaste(true);
};
el("select").onclick = () => {
  box("output").focus();
  box("output").select();
};
el("export").onclick = () =>
  run(async () => {
    const data = await api<{
      paste: string;
      warning: string;
      instructions: string;
    }>("/" + state.id + "/export", { base_revision: state.revision });
    let copied = false;
    try {
      await navigator.clipboard.writeText(data.paste);
      copied = true;
    } catch {}
    box("output").value = data.paste;
    el("instructions").textContent = data.warning + " " + data.instructions;
    dialog(
      "handoff",
      copied ? "Import string copied" : "Copy your import string",
    );
    if (!copied) el("select").click();
  });
run(async () => {
  const id = sessionStorage.getItem(key) ?? localStorage.getItem(key);
  if (id) {
    try {
      restoreSelection(await api<Draft>("/" + id));
      return;
    } catch (e) {
      if (
        sessionStorage.getItem(key) === id ||
        localStorage.getItem(key) === id
      )
        throw e;
    }
  }
  await create();
});
