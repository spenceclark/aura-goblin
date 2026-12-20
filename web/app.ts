type Summary = {
  recipe: "druid" | "seal" | "moonfire" | "judgement" | "spell" | "cooldown";
  spell: string;
  player_class: string | null;
  visibility: string;
  unit: string;
  caster: string;
  countdown: string;
  red_below: number | null;
  width: number;
  height: number;
  x: number;
  y: number;
  glow: number | null;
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
type Draft = {
  model: string | null;
  available: boolean;
  remaining: number;
  id: string;
  pack_id: string;
  revision: number;
  mode: string;
  empty: boolean;
  can_undo: boolean;
  can_redo: boolean;
  summary: Summary | null;
  selected: string;
  nodes: Member[];
  addon: string | null;
  separate: boolean;
  converted: boolean;
  omitted: string[];
  rebuilt: string[];
  messages: { role: string; text: string }[];
  answers: { label: string }[];
  pending: { id: string } | null;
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
const assisted = el("assisted") as HTMLInputElement;
const examples = [
  ["One icon", "Show my Judgement cooldown only when it's ready."],
  ["A row of icons", "Make a row with my Judgement cooldown always visible and a Blessing of Might buff on me from any Paladin. Hide the buff when it expires."],
];
function describeMode() {
  if (state.empty) {
    el("intro").textContent = state.pending
      ? "Check the settings below before applying your first design."
      : assisted.checked
      ? "Describe your first icon or a whole HUD. You can add more as you go."
      : state.available
        ? "Enable DeepSeek to chat, or choose a recipe or spell to start locally."
        : "Free chat is offline. Start locally with a recipe or a spell.";
    box("prompt").placeholder = "What should appear on your screen, and when?";
    el("privacy").textContent = assisted.checked
      ? "Your messages go to DeepSeek through OpenRouter. Review the design before applying it."
      : state.available ? "Local mode. Nothing is sent to DeepSeek." : "Your allowance resets at 00:00 UTC.";
    el("chatInput").hidden = !assisted.checked;
    el("suggestions").hidden = !assisted.checked && !state.answers.length;
    return;
  }
  el("chatInput").hidden = el("suggestions").hidden = false;
  el("intro").textContent = state.nodes.length
    ? "Select a display in the group, then describe one change."
    : assisted.checked
      ? "Describe what you want your icon to do."
      : "Edit a single icon with local commands.";
  el("privacy").textContent = assisted.checked
    ? "OpenRouter sends your chat and icon settings to DeepSeek. Imports stay local."
    : state.available
      ? "Local commands only. Nothing is sent to DeepSeek."
      : "Insufficient allowance for another request. Local commands still work.";
  box("prompt").placeholder = assisted.checked
    ? "Try “Make it a little bigger and move it 20 pixels lower”"
    : "Try “size 64 and glow below 4 seconds”";
}
assisted.onchange = () => {
  sessionStorage.setItem("auragoblin.ai", String(assisted.checked));
  describeMode();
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
  document.body.setAttribute("aria-busy", "true");
  el("alert").hidden = true;
  try {
    await fn();
  } catch (e) {
    showError(e instanceof Error ? e.message : "Please retry.");
  } finally {
    busy = false;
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
  list.hidden = !d.nodes.length;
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
      radio.onchange = () => {
        selected = m.id;
        display(state);
      };
      label.style.paddingLeft = 0.5 + m.depth * 1.1 + "rem";
      label.append(
        radio,
        node("span", index + 1 + ". " + m.name),
        node("small", regionNames[m.region] ?? m.region),
      );
      return label;
    }),
  );
}
function display(d: Draft) {
  if (!state || state.id !== d.id || !d.nodes.some((m) => m.id === selected))
    selected = d.nodes.length ? d.selected : "root";
  state = d;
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
  el("restore").hidden = !d.empty || !d.can_redo;
  members(d);
  const member = d.nodes.find((m) => m.id === selected);
  el("assistant").hidden = !d.model;
  assisted.disabled = !d.available;
  assisted.checked =
    d.available && sessionStorage.getItem("auragoblin.ai") !== "false";
  el("allowance").textContent =
    d.remaining.toLocaleString() + " tokens left · resets 00:00 UTC";
  describeMode();
  sessionStorage.setItem(key, d.id);
  localStorage.setItem(key, d.id);
  const a = member ? member.summary : d.summary;
  (el("settings") as HTMLButtonElement).disabled = !!d.pending || !a;
  el("revision").textContent = "Revision " + d.revision;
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
  (el("duplicate") as HTMLButtonElement).disabled = !!d.pending || d.empty;
  if (!a && member) {
    const m = member;
    el("spell").textContent = m.name;
    el("class").textContent =
      (regionNames[m.region] ?? m.region) +
      (m.depth ? " in this group" : " · " + (d.nodes.length - 1) + " displays");
    (el("icon") as HTMLImageElement).src = "/goblin.svg";
    const geometry = [
      ["Type", regionNames[m.region] ?? m.region],
      ["Size", m.width === null ? "Automatic" : m.width + " × " + m.height],
      [
        "Position",
        m.x === null
          ? "Set by group"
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
  const title = (c: string | null) =>
    c ? c[0] + c.slice(1).toLowerCase() : "Any class";
  const missing = a ? a.visibility === "Only when missing" : false;
  if (a) {
    el("spell").textContent = a.spell;
    el("class").textContent =
      title(a.player_class) +
      (a.recipe === "cooldown"
        ? " · Cooldown icon"
        : a.unit === "Target"
          ? " · Debuff icon"
          : " · Buff icon");
    (el("icon") as HTMLImageElement).src = {
      druid: "/leaf.svg",
      seal: "/seal.svg",
      moonfire: "/moon.svg",
      judgement: "/judgement.svg",
      spell: a.unit === "Target" ? "/moon.svg" : "/leaf.svg",
      cooldown: "/seal.svg",
    }[a.recipe];
    const rows = [
      ["Unit", a.unit],
      ["Caster", a.caster],
      ["Visibility", a.visibility],
      ["Countdown", missing ? "Inactive" : a.countdown],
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
      ["Glow", missing ? "Inactive" : a.glow ? "Below " + a.glow + "s" : "Off"],
      ["Sound", "Off"],
      ["Load", a.never_load ? "Disabled (Never load)" : title(a.player_class)],
    ];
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
  el("suggestions").replaceChildren(
    ...(d.answers.length
      ? d.answers.map((answer) => answer.label)
      : a && a.recipe === "cooldown"
        ? [
            a.width === 64 ? "Size 48" : "Size 64",
            a.visibility === "While on cooldown"
              ? "When ready"
              : "While on cooldown",
            a.visibility === "Always shown"
              ? "What does it do?"
              : "Always shown",
          ]
        : a
          ? [
              a.width === 64 ? "Size 48" : "Size 64",
              missing
                ? "Active only"
                : a.visibility === "While active"
                  ? "Grey when missing"
                  : "Missing only",
              a.unit === "Target" || a.recipe === "spell"
                ? a.caster === "Mine only"
                  ? "Any caster"
                  : "Mine only"
                : missing
                  ? "Grey when missing"
                  : "Red below 2s",
            ]
          : width
            ? [width === 64 ? "Size 48" : "Size 64", "What does it do?"]
            : d.nodes.length > 2 && d.nodes[0].region === "group"
              ? ["Arrange in a row", "Arrange in a column", "What does it do?"]
              : ["What does it do?"]
    ).map((t) => {
      const button = document.createElement("button");
      button.type = "button";
      button.textContent = t;
      button.onclick = () => send(t);
      return button;
    }),
  );
}
async function start(body: object, root = "/sessions") {
  display(await api<Draft>("", body, "POST", root));
  box("source").value = box("prompt").value = "";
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
function send(text: string) {
  if (!text.trim()) return;
  run(async () => {
    const ai = assisted.checked;
    const prompt = box("prompt");
    if (ai) el("privacy").textContent = "DeepSeek is reviewing your request…";
    assisted.disabled = true;
    prompt.readOnly = true;
    try {
      await change("turns", {
        text: text.trim(),
        turn_id: crypto.randomUUID(),
        assisted: ai,
        selected_node: selected,
      });
      prompt.value = "";
    } catch (error) {
      if (ai && !(error instanceof RequestError && error.retryAfter))
        display(await api<Draft>("/" + state.id));
      throw error;
    } finally {
      assisted.disabled = !state.available;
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
  for (const id of ["fontSize", "warning"])
    field(id).disabled = field("timer").value !== "Show";
}
el("visibility").onchange = el("timer").onchange = timingControls;
const chosen = () =>
  (state.nodes.find((m) => m.id === selected)?.summary ?? state.summary)!;
el("settings").onclick = () => {
  if (busy) return;
  const a = chosen();
  el("casterRow").hidden = a.unit !== "Target" && a.recipe !== "spell";
  field("caster").value = a.caster;
  field("visibility").value = a.visibility;
  el("defaultTimer").hidden = a.countdown !== "Client default";
  field("timer").value = a.countdown.endsWith("px") ? "Show" : a.countdown;
  field("fontSize").value = String(parseInt(a.countdown) || 16);
  field("warning").value = String(a.red_below || 0);
  timingControls();
  const cooldown = a.recipe === "cooldown";
  el("cooldownRow").hidden = !cooldown;
  el("visibilityRow").hidden = cooldown;
  field("cooldownShow").value = a.visibility;
  if (cooldown) {
    el("casterRow").hidden = el("inactive").hidden = el("timing").hidden = true;
    (el("timing") as HTMLFieldSetElement).disabled = true;
  }
  dialog("options", "Customize icon");
};
el("options").onsubmit = (e) => {
  e.preventDefault();
  const a = chosen(),
    edits: string[] = [];
  if (a.recipe === "cooldown") {
    if (field("cooldownShow").value !== a.visibility)
      edits.push(field("cooldownShow").value);
  }
  const visibility =
    a.recipe === "cooldown" ? a.visibility : field("visibility").value;
  if (visibility !== a.visibility) edits.push(visibility);
  if (
    (a.unit === "Target" || a.recipe === "spell") &&
    field("caster").value !== a.caster
  )
    edits.push(field("caster").value);
  if (a.recipe !== "cooldown" && visibility !== "Only when missing") {
    const timer = field("timer").value,
      size = Number(field("fontSize").value),
      red = Number(field("warning").value);
    if (timer === "Off" && a.countdown !== "Off") edits.push("Countdown off");
    if (timer === "Show") {
      if (a.countdown !== size + " px") edits.push("Countdown " + size);
      if (red !== (a.red_below || 0))
        edits.push(red ? "Red below " + red + "s" : "Red off");
    }
  }
  if (!edits.length) {
    modal.close();
    return;
  }
  run(async () => {
    await change("turns", {
      text: edits.join(" and "),
      turn_id: crypto.randomUUID(),
      assisted: false,
      selected_node: selected,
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
for (const id of ["undo", "redo"])
  el(id).onclick = () => run(() => change("history", { direction: id }));
for (const id of ["accept", "decline"])
  el(id).onclick = () =>
    run(() =>
      change("decisions", {
        proposal_id: state.pending?.id,
        accept: id === "accept",
      }),
    );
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
el("recipes").onclick = () => dialog("picker", "Choose a recipe");
el("restore").onclick = () => run(() => change("history", { direction: "redo" }));
el("import").onclick = () => dialog("paste", "Import ForeverAura");
el("help").onclick = () => dialog("guide", "Command guide");
el("reset").onclick = () => dialog("confirm", "Start over");
el("delete").onclick = () =>
  run(async () => {
    await api("/" + state.id, undefined, "DELETE");
    sessionStorage.removeItem(key);
    if (localStorage.getItem(key) === state.id) localStorage.removeItem(key);
    location.reload();
  });
modal.querySelector<HTMLButtonElement>(".close")!.onclick = () => modal.close();
modal
  .querySelectorAll<HTMLButtonElement>("[data-recipe]")
  .forEach((b) => (b.onclick = () => run(() => create(b.dataset.recipe!))));
type SpellOption = {
  key: string;
  label: string;
  player_class: string;
  ranks: number;
};
let spellOptions: SpellOption[] | null = null;
// The optional local picker uses the same pinned catalog as chat.
async function loadSpells() {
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
}
field("spellUnit").onchange = () => {
  el("spellCasterRow").hidden = field("spellUnit").value === "cooldown";
};
const canAdd = () =>
  !!state &&
  !state.empty &&
  !state.pending &&
  (state.mode === "create" || state.nodes.length > 0);
el("pickSpell").onclick = el("anySpell").onclick = () =>
  run(async () => {
    await loadSpells();
    el("spellAddRow").hidden = !canAdd();
    (el("spellAdd") as HTMLInputElement).checked = canAdd();
    dialog("spellForm", "Any spell");
  });
el("spellForm").onsubmit = (e) => {
  e.preventDefault();
  const byId = !field("spellClass").value;
  if (canAdd() && (el("spellAdd") as HTMLInputElement).checked) {
    const key = byId
      ? "id/" + field("spellId").value
      : field("spellName").value;
    const unit = field("spellUnit").value;
    const text =
      "add " +
      key +
      " as " +
      (unit === "cooldown"
        ? "cooldown always"
        : (unit === "target" ? "debuff" : "buff") +
          " from " +
          field("spellCaster").value);
    run(async () => {
      await change("turns", {
        text,
        turn_id: crypto.randomUUID(),
        assisted: false,
        selected_node: selected,
      });
      modal.close();
    });
    return;
  }
  run(() =>
    start({
      mode: "create",
      recipe: "spell",
      ...(field("spellUnit").value === "cooldown"
        ? { track: "cooldown" }
        : {
            unit: field("spellUnit").value,
            caster: field("spellCaster").value,
          }),
      ...(byId
        ? { spell_id: Number(field("spellId").value) }
        : { spell: field("spellName").value }),
    }),
  );
};
type Inspection = {
  pack_id: string;
  highest_schema: number;
  transmission: number;
  displays: number;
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
  rebuild: Summary["recipe"] | null;
  review_id: string | null;
  conversion: Conversion | null;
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
    if (f.node !== c.findings[0].node) {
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
type Pack = {
  id: string;
  addon: string;
  interface: number;
  spell_build: number;
  schema: number;
  commit: string;
  rules: Record<string, { guidance: string }>;
  templates: Record<string, { name: string }>;
};
el("pack").onclick = () =>
  run(async () => {
    const pack = await api<Pack>("", undefined, "GET", "/compatibility");
    el("packInfo").textContent =
      "ForeverAuras " +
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
          box("source").value = box("prompt").value = "";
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
    el("reportMeta").textContent =
      report.pack_id +
      " · " +
      report.displays +
      " display(s) · Schema " +
      report.highest_schema +
      " · Transmission " +
      report.transmission;
    el("caution").textContent = report.disclaimer;
    el("copyNote").hidden = !report.rebuild && !choices;
    if (choices)
      el("copyNote").textContent =
        "Creates a separate converted group with new names and UIDs. Omitted displays are left out. The original stays untouched.";
    if (report.rebuild)
      el("copyNote").textContent =
        "Start a separate " +
        {
          druid: "Rejuvenation",
          seal: "Seal",
          moonfire: "Moonfire",
          judgement: "Judgement",
          spell: "spell",
          cooldown: "cooldown",
        }[report.rebuild] +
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
      display(await api<Draft>("/" + id));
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
