"use strict";
/* The page holds only the scenario (setup + steps). Every change replays it on the
   server's real engine and redraws from the answer. */

const BASE = window.KARAK_BASE_URL || "";
const MEDIA = `${window.KARAK_STATIC_URL || "/static"}/media`;
const FACES = ["", "⚀", "⚁", "⚂", "⚃", "⚄", "⚅"];
const SPOT_LABEL = { came_from: "came from", side_a: "side A", side_b: "side B", ahead: "ahead" };
const BOARD = [ // x, y, column, row
  [0, 1, 1, 1], [2, 1, 3, 1],
  [0, 0, 1, 2], [1, 0, 2, 2], [2, 0, 3, 2], [3, 0, 4, 2], [4, 0, 5, 2],
  [2, -1, 3, 3],
];

let catalog = null;
let setup = null;        // the form
let played = null;       // the scenario now on the engine
let result = null;       // what the engine answered
let batchRows = [];

const $ = (id) => document.getElementById(id);
const el = (tag, props = {}, ...children) => {
  const node = Object.assign(document.createElement(tag), props);
  node.append(...children.filter((c) => c !== null && c !== undefined && c !== false));
  return node;
};
const clone = (value) => JSON.parse(JSON.stringify(value));
const hero = (profession) => catalog.heroes.find((h) => h.profession === profession);

async function api(path, body) {
  $("message").textContent = "";
  const response = await karakFetch(`${BASE}/api/provinggrounds${path}`, body === undefined ? {} : {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) {
    $("message").textContent = data.detail || `Request failed (${response.status})`;
    throw new Error($("message").textContent);
  }
  return data;
}

/* ---------------------------------------------------------------- setup form */

const newFighter = (profession) => ({
  profession, hp: 5, weapons: [null, null], scrolls: [null, null, null], treasure: 0,
  cursed: false, poisoned: [],
});

function select(options, value, onChange) {
  const node = el("select");
  for (const [v, label] of options) node.append(el("option", { value: v, textContent: label }));
  node.value = value ?? "";
  node.onchange = () => onChange(node.value || null);
  return node;
}
function number(value, min, max, onChange) {
  return el("input", { type: "number", value, min, max, onchange: (e) => onChange(Number(e.target.value)) });
}
function checkbox(label, value, onChange) {
  return el("label", { className: "check" },
    el("input", { type: "checkbox", checked: !!value, onchange: (e) => onChange(e.target.checked) }), label);
}
const field = (label, control) => el("label", {}, el("span", { textContent: label }), control);

function fighterCard(title, who, onRemove, extra) {
  const items = (type) => Object.entries(catalog.items).filter(([, i]) => i.type === type).map(([id]) => id);
  const weapons = [["", "—"], ...items("weapon").map((i) => [i, i])];
  const scrolls = [["", "—"], ...catalog.combat_scrolls.map((i) => [i, i])];
  if (who.profession === "acrobat") scrolls.push(["dagger", "dagger (acrobat)"]);
  const card = el("div", { className: "card" },
    el("h3", {}, el("span", { textContent: title }),
      onRemove ? el("button", { textContent: "remove", onclick: onRemove }) : null));
  if (extra) card.append(extra);
  card.append(
    field("Hero", select(catalog.heroes.map((h) => [h.profession, `${h.name} – ${h.label}`]), who.profession,
      (v) => { who.profession = v; who.poisoned = []; drawSetup(); })),
    field("HP", number(who.hp, 0, 5, (v) => { who.hp = v; })),
    ...[0, 1].map((i) => field(`Weapon ${i + 1}`, select(weapons, who.weapons[i], (v) => { who.weapons[i] = v; }))),
    ...[0, 1, 2].map((i) => field(`Scroll ${i + 1}`, select(scrolls, who.scrolls[i], (v) => { who.scrolls[i] = v; }))),
    field("Treasure", number(who.treasure, 0, 999, (v) => { who.treasure = v; })),
    checkbox("cursed", who.cursed, (v) => { who.cursed = v; }),
    ...hero(who.profession).skills.map((s) => checkbox(`poisoned: ${s.name}`, who.poisoned.includes(s.id),
      (v) => { who.poisoned = v ? [...who.poisoned, s.id] : who.poisoned.filter((x) => x !== s.id); })),
    el("div", { className: "where", title: hero(who.profession).skills.map((s) => `${s.name}: ${s.text}`).join("\n"),
      textContent: `skills: ${hero(who.profession).skills.map((s) => s.name).join(", ")} ⓘ` }),
  );
  return card;
}

const freeSpot = () => catalog.spots.find((s) =>
  ![...setup.bystanders, ...setup.nearby].some((o) => o.spot === s));
const spotSelect = (who) => field("Stands", select(catalog.spots.map((s) => [s, SPOT_LABEL[s]]), who.spot,
  (v) => { who.spot = v; }));
const monsterSelect = (who) => select(
  catalog.monsters.map((m) => [m.id, `${m.id} (strength ${m.strength}, ${m.hp} HP)`]), who.id,
  (v) => { who.id = v; who.hp = catalog.monsters.find((m) => m.id === v).hp; drawSetup(); });

function drawSetup() {
  const root = $("setup-form");
  root.replaceChildren(
    field("Fight ", select([["monster", "against a monster"], ["arena", "Arena: hero against hero"]], setup.kind,
      (v) => { setup.kind = v; drawSetup(); })),
    fighterCard(setup.kind === "arena" ? "Challenger (initiator)" : "Hero", setup.hero),
  );
  if (setup.kind === "arena") {
    root.append(fighterCard("Summoned (challenged)", setup.opponent));
  } else {
    const max = catalog.monsters.find((m) => m.id === setup.monster.id).hp;
    root.append(el("div", { className: "card" }, el("h3", { textContent: "Monster" }),
      field("Which", monsterSelect(setup.monster)),
      field("HP left", number(setup.monster.hp, 1, max, (v) => { setup.monster.hp = v; }))));
  }
  const s = setup.situation;
  root.append(el("div", { className: "card" }, el("h3", { textContent: "Situation" }),
    field("Actions used before", number(s.actions_used, 0, 4, (v) => { s.actions_used = v; })),
    checkbox("tile was discovered this turn", s.discovered_now, (v) => { s.discovered_now = v; }),
    checkbox("came from a fountain", s.came_from_fountain, (v) => { s.came_from_fountain = v; }),
    checkbox("entrance has collapsed", s.entrance_collapsed, (v) => { s.entrance_collapsed = v; })));

  setup.bystanders.forEach((who, i) => root.append(fighterCard("Bystander", who,
    () => { setup.bystanders.splice(i, 1); drawSetup(); }, spotSelect(who))));
  setup.nearby.forEach((who, i) => root.append(el("div", { className: "card" },
    el("h3", {}, el("span", { textContent: "Monster next to the fight" }),
      el("button", { textContent: "remove", onclick: () => { setup.nearby.splice(i, 1); drawSetup(); } })),
    spotSelect(who), field("Which", monsterSelect(who)))));
  root.append(el("div", { className: "row" },
    el("button", { textContent: "+ bystander", disabled: !freeSpot(), onclick: () => {
      setup.bystanders.push({ ...newFighter("warrior"), spot: freeSpot() }); drawSetup(); } }),
    el("button", { textContent: "+ monster nearby", disabled: !freeSpot(), onclick: () => {
      setup.nearby.push({ id: "GiantRat", hp: 1, spot: freeSpot() }); drawSetup(); } })));
}

/* ---------------------------------------------------------------- playing */

async function play(scenario) {
  const answer = await api("/run", { scenario });
  played = answer.scenario;
  result = answer;
  draw();
}
const step = (more) => play({ ...played, steps: [...played.steps, more] });

function scenarioFromSetup() {
  const scenario = clone(setup);
  if (scenario.kind === "arena") delete scenario.monster; else delete scenario.opponent;
  scenario.steps = [];
  return scenario;
}

function loadScenario(scenario) {
  setup = {
    kind: scenario.kind || "monster",
    hero: { ...newFighter("barbarian"), ...scenario.hero },
    opponent: { ...newFighter("scout"), ...scenario.opponent },
    monster: { id: "GiantRat", hp: 1, ...scenario.monster },
    situation: { actions_used: 0, discovered_now: false, came_from_fountain: false,
      entrance_collapsed: false, ...scenario.situation },
    bystanders: (scenario.bystanders || []).map((b) => ({ ...newFighter("warrior"), ...b })),
    nearby: clone(scenario.nearby || []),
  };
  drawSetup();
  showTab("manual");
  $("sweep").replaceChildren();
  return play(clone(scenario));
}

function dicePicker(initial = 0) {
  const node = el("span", { className: "dicepick" });
  node.value = initial;
  for (let face = 1; face <= 6; face++) {
    node.append(el("button", { textContent: FACES[face], title: String(face), onclick: (e) => {
      node.value = face;
      for (const b of node.children) b.classList.toggle("on", b === e.currentTarget);
      node.onpick?.();
    } }));
  }
  return node;
}

/** Two dice pickers and a button that needs both, plus a random roll. */
function diceEntry(label, send) {
  const a = dicePicker(), b = dicePicker();
  const go = el("button", { className: "primary", textContent: label, disabled: true,
    onclick: () => send([a.value, b.value]) });
  a.onpick = b.onpick = () => { go.disabled = !(a.value && b.value); };
  const d = () => 1 + Math.floor(Math.random() * 6);
  return el("div", { className: "row" }, a, b, go,
    el("button", { textContent: "random", onclick: () => send([d(), d()]) }));
}

function playerName(id) {
  return result.frames.at(-1).state.players.find((p) => p.id === id).name;
}

function drawActions() {
  const root = $("actions");
  root.replaceChildren();
  if (result.error) {
    root.append(el("div", { textContent: `The engine refused "${result.error.op}": ${result.error.message}` }));
    return;
  }
  const options = result.options;
  if (!options) {
    const last = result.frames.at(-1).state;
    const mine = last.players.find((p) => p.role === "hero");
    const next = last.turn.owner !== mine.id ? "the turn has passed on."
      : last.turn.mode === "item_pickup" ? "the hero goes on to pick up loot."
      : "the hero's turn continues.";
    root.append(el("div", { textContent: `Finished: ${next}` }),
      el("button", { textContent: "Play this setup again", onclick: () => play({ ...played, steps: [] }) }));
    return;
  }
  if (options.type === "fight") {
    const role = options.role;
    if (role) {
      const side = result.fight[`${role}_side`];
      root.append(el("div", { className: "where", textContent: `${side.participant.display_name} (${role}) is up` }));
      root.append(diceEntry(options.tossed ? "roll again with these" : "roll these",
        (dice) => step({ op: "toss", role, dice })));
      const buttons = el("div", { className: "row" });
      const rerolls = el("div");
      for (const row of side.rows) {
        for (const b of row.buttons || []) {
          const p = b.payload || {};
          if (b.action === "fight_toggle_skill" || b.action === "fight_toggle_scroll") {
            buttons.append(el("button", { textContent: b.label, disabled: !b.enabled,
              className: b.is_active ? "on" : "",
              onclick: () => step(b.action === "fight_toggle_skill"
                ? { op: "skill", role, id: p.skill_id } : { op: "scroll", role, slot: p.slot_id }) }));
          } else if (b.action === "fight_reroll_die") {
            const value = dicePicker();
            value.onpick = () => step({ op: "reroll_die", role, id: p.skill_id, die: p.die_index, value: value.value });
            rerolls.append(el("div", { className: "row" }, `${b.label} → new value `, value));
          } else if (b.action === "fight_reroll_both") {
            rerolls.append(el("div", { className: "row" }, `${b.label}: `,
              diceEntry("reroll to these", (dice) => step({ op: "reroll_both", role, id: p.skill_id, dice }))));
          }
        }
      }
      root.append(buttons, rerolls);
    }
    const end = el("div", { className: "row" });
    if (options.can_commit) end.append(el("button", { className: "primary", textContent: `Commit ${role}`,
      onclick: () => step({ op: "commit", role }) }));
    if (options.can_resolve) end.append(el("button", { className: "primary", textContent: "Resolve the fight",
      onclick: () => step({ op: "resolve" }) }));
    root.append(end);
    return;
  }

  const row = el("div", { className: "row" });
  const add = (label, more) => row.append(el("button", { textContent: label, onclick: () => step(more) }));
  if (options.type === "fountain") {
    root.append(el("div", { textContent: `${playerName(options.player)} was knocked out: pick a fountain` }));
    options.choices.forEach((c) => add(`fountain (${c.x},${c.y})`, { op: "fountain", x: c.x, y: c.y }));
  } else if (options.type === "curse") {
    root.append(el("div", { textContent: "Who gets the Mummy's curse?" }));
    options.targets.forEach((id) => add(playerName(id), { op: "curse", target: id }));
  } else if (options.type === "poison") {
    root.append(el("div", { textContent: "Which skill gets poisoned?" }));
    options.targets.forEach((t) => t.skills.forEach((s) => {
      const skill = catalog.heroes.flatMap((h) => h.skills).find((k) => k.id === s);
      add(`${playerName(t.id)}: ${skill ? skill.name : s}`, { op: "poison", target: t.id, skill: s });
    }));
  } else if (options.type === "loot") {
    root.append(el("div", { textContent: "The winner may steal" }));
    options.choices.forEach((c) => add(c.label,
      { op: "loot", steal_kind: c.steal_kind, group: c.group ?? null, index: c.index ?? null }));
  } else if (options.type === "heal") {
    root.append(el("div", { textContent: `${playerName(options.player)} chooses the HP to heal to` }));
    options.choices.forEach((hp) => add(`${hp} HP`, { op: "heal", hp }));
  }
  root.append(row);
}

/* ---------------------------------------------------------------- drawing */

function picture(sources, className) {
  const img = el("img", { className, alt: "" });
  let i = 0;
  img.onerror = () => { if (++i < sources.length) img.src = sources[i]; else img.remove(); };
  img.src = sources[0];
  return img;
}
const hearts = (p) => el("span", { className: "hpbar", textContent: "♥".repeat(p.hp) + "♡".repeat(p.max_hp - p.hp) });

function fighterPanel(side, role) {
  const who = side.participant;
  const fight = result.fight;
  const state = result.frames.at(-1).state;
  const panel = el("div", { className: "fighter" });
  if (result.options?.role === role) panel.classList.add("acting");
  if (result.outcome && result.outcome !== "draw")
    panel.classList.add(result.outcome === `${role}_win` ? "won" : "lost");

  if (who.participant_kind === "player") {
    const p = state.players.find((x) => x.id === who.player_id);
    const h = hero(p.profession);
    panel.append(picture([`${MEDIA}/hero-images/${h.name}_fight.png`, `${MEDIA}/hero-boards/${h.name}-large.png`], "portrait"),
      el("div", { className: "name", textContent: p.name }), hearts(p));
    const dice = el("div", { className: "dice" });
    const d = side.dice_state;
    if (d?.has_been_tossed) [d.die_1, d.die_2].forEach((v) => dice.append(el("span", { className: "die", textContent: FACES[v] })));
    panel.append(dice);
  } else {
    const m = catalog.monsters.find((x) => x.id === who.entity_id);
    panel.append(picture([`${MEDIA}/monster-images/${m.id}_fight.png`, `${MEDIA}/tile-content/${m.img}`], "portrait"),
      el("div", { className: "name", textContent: m.id }),
      el("div", { textContent: state.monster.id === m.id ? `${state.monster.hp} HP left` : "dead" }),
      el("div", { className: "dice" }));
  }
  panel.append(el("div", { className: "total", textContent: side.total }));
  const table = el("table");
  for (const row of side.rows) {
    if (row.row_id === "result") continue;
    table.append(el("tr", {}, el("td", { textContent: row.label }), el("td", { textContent: row.text }),
      el("td", { textContent: row.value })));
  }
  panel.append(table);
  return panel;
}

function drawBoard() {
  const state = result.frames.at(-1).state;
  const root = $("board");
  root.replaceChildren();
  for (const [x, y, column, row] of BOARD) {
    const tile = state.tiles.find((t) => t.x === x && t.y === y);
    const fight = x === 2 && y === 0;
    const node = el("div", { className: `tile${fight ? " fight" : ""}${tile.feature === "fountain" ? " fountain" : ""}` });
    node.style.gridColumn = column;
    node.style.gridRow = row;
    const names = { "0,0": "entrance", "0,1": "fountain", "1,0": "came from", "2,0": "fight" };
    node.append(el("div", { className: "where", textContent: names[`${x},${y}`] || "" }));
    if (fight && state.monster.id) node.append(el("div", { textContent: `👹 ${state.monster.id} ${state.monster.hp} HP` }));
    if (fight && state.ground) node.append(el("div", { textContent: `loot: ${state.ground}` }));
    for (const near of state.nearby) if (near.x === x && near.y === y)
      node.append(el("div", { textContent: near.id ? `👹 ${near.id} ${near.hp} HP` : "✝ monster died" }));
    for (const p of state.players.filter((q) => q.x === x && q.y === y)) {
      const items = [...p.weapons, ...p.scrolls, ...p.keys].filter(Boolean).join(", ");
      node.append(el("div", { className: `pawn${p.hp === 0 ? " down" : ""}`,
        title: `${p.name}: ${items || "empty-handed"}${p.cursed ? " (cursed)" : ""}${p.poisoned.length ? " (poisoned)" : ""}` },
        picture([`${MEDIA}/hero-boards/${hero(p.profession).name}-fig.png`], ""),
        el("span", { textContent: `${p.name} ` }), hearts(p)));
    }
    root.append(node);
  }
}

function draw() {
  const fight = result.fight;
  const winner = result.outcome && result.outcome !== "draw"
    ? fight[`${result.outcome.replace("_win", "")}_side`].participant : null;
  const verdict = result.outcome === "draw" ? "draw"
    : winner && `${winner.participant_kind === "player" ? playerName(winner.player_id) : winner.entity_id} wins`;
  const fighters = $("fighters");
  fighters.replaceChildren();
  if (fight) {
    fighters.append(
      fighterPanel(fight.initiator_side, "initiator"),
      el("div", { id: "versus" }, "VS",
        el("div", { className: "verdict", textContent: verdict
          || (fight.prediction.is_resolvable ? "ready to resolve" : "") }),
        ...fight.prediction.outcome_modifiers.filter((m) => m.applied).map((m) =>
          el("div", { className: "where", textContent: m.label }))),
      fighterPanel(fight.challenged_side, "challenged"));
  }
  drawActions();
  drawBoard();
  $("checks").replaceChildren(...(result.checks.length
    ? result.checks.map((c) => el("li", { className: c.status, textContent: c.rule + (c.detail ? ` — ${c.detail}` : "") }))
    : [el("li", { textContent: "checked once the fight starts" })]));
  $("log").replaceChildren(...result.frames.slice(1).map((f) =>
    el("li", {}, f.label, ...f.log.map((line) => el("small", { textContent: line })))));
  $("undo").disabled = !played.steps.length;
  drawSweepButton();
}

/* ---------------------------------------------------------------- all 36 rolls */

function drawSweepButton() {
  if ($("sweep").childElementCount) return;
  const run = (role) => async () => {
    const base = clone(played);
    const data = await api("/sweep", { scenario: base, role });
    drawSweep({ ...data, kind: base.kind });
  };
  $("sweep").append(el("div", { className: "row" },
    el("button", { textContent: "All 36 rolls of the hero / challenged side", onclick: run("challenged") }),
    played.kind === "arena" ? el("button", { textContent: "All 36 rolls of the initiator", onclick: run("initiator") }) : null));
}

function drawSweep(data) {
  const table = el("table", { className: "sweepgrid" });
  table.append(el("tr", {}, el("th", { textContent: "die 1 \\ 2" }),
    ...[1, 2, 3, 4, 5, 6].map((n) => el("th", { textContent: String(n) }))));
  for (let a = 1; a <= 6; a++) {
    const tr = el("tr", {}, el("th", { textContent: String(a) }));
    for (let b = 1; b <= 6; b++) {
      const cell = data.cells[(a - 1) * 6 + (b - 1)];
      const word = { challenged_win: "win", initiator_win: data.role === "initiator" ? "win" : "loss", draw: "draw" };
      if (data.role === "initiator") word.challenged_win = "loss";
      const notes = [cell.monster_died ? "kill" : "", cell.hero_knocked_out ? "KO" : ""].filter(Boolean).join(" ");
      const td = el("td", { className: `o-${cell.outcome}${cell.failed.length ? " flag" : ""}`,
        title: cell.failed.join("\n") || "open this fight", onclick: () => loadScenario(cell.scenario) },
        // the swept side's total first
        el("div", { textContent: `${word[cell.outcome] ?? "stopped"} ${
          (data.kind === "arena" && data.role === "challenged" ? [...cell.totals].reverse() : cell.totals).join(":")}` }),
        el("div", { textContent: notes }));
      tr.append(td);
    }
    table.append(tr);
  }
  $("sweep").replaceChildren(el("h2", { textContent:
    `All 36 rolls (${data.role}), same setup and switches. Outlined: breaks a rule. Click to open.` }), table);
  drawSweepButton();
}

/* ---------------------------------------------------------------- automated */

function drawBatch() {
  const only = $("a-only").checked;
  const head = el("tr", {}, ...["#", "hero", "HP", "against", "used", "totals", "hero", "after", "rules"]
    .map((t) => el("th", { textContent: t })));
  const body = el("tbody");
  for (const r of batchRows) {
    if (only && !r.failed.length) continue;
    const after = [r.monster_died ? "monster died" : "", r.hero_knocked_out ? "hero knocked out" : ""]
      .filter(Boolean).join(", ");
    body.append(el("tr", { className: r.failed.length ? "bad" : "", onclick: () => loadScenario(r.scenario) },
      ...[r.number, r.hero, `${r.hp[0]} → ${r.hp[1]}`, r.against, r.used.join(", "),
        r.totals.join(" : "), r.verdict, after,
        r.failed.join("; ") || "✓"].map((t) => el("td", { textContent: t }))));
  }
  $("a-table").replaceChildren(el("thead", {}, head), body);
}

async function runBatch() {
  $("a-run").disabled = true;
  $("a-totals").textContent = "running…";
  try {
    const locks = {};
    if ($("a-kind").value) locks.kind = $("a-kind").value;
    if ($("a-hero").value) locks.profession = $("a-hero").value;
    if ($("a-monster").value) { locks.monster = $("a-monster").value; locks.kind = "monster"; }
    if ($("a-opponent").value) { locks.opponent = $("a-opponent").value; locks.kind = "arena"; }
    const data = await api("/batch", { count: Number($("a-count").value), seed: Number($("a-seed").value), locks });
    const t = data.totals;
    $("a-totals").textContent = `${t.fights} fights · hero won ${data.outcomes.won || 0} · `
      + `lost ${data.outcomes.lost || 0} · drew ${data.outcomes.draw || 0} · `
      + `${t.monster_died} monsters died · ${t.hero_knocked_out} hero knockouts · ${t.flagged} break a rule`;
    const findings = Object.entries(data.findings).sort((a, b) => b[1] - a[1]);
    $("a-findings").replaceChildren(...findings.map(([name, n]) => el("button",
      { textContent: `✗ ${n} × ${name}`, onclick: () => {
        loadScenario(batchRows.find((r) => r.failed.some((f) => f.endsWith(name))).scenario); } })));
    batchRows = data.rows;
    drawBatch();
  } finally {
    $("a-run").disabled = false;
  }
}

/* ---------------------------------------------------------------- start */

function showTab(name) {
  for (const tab of ["manual", "auto"]) {
    $(tab).hidden = tab !== name;
    $(`tab-${tab}`).classList.toggle("on", tab === name);
  }
}

async function main() {
  if (!karakRequireShmcLogin()) return;
  catalog = await api("/catalog");
  $("a-hero").append(el("option", { value: "", textContent: "any" }),
    ...catalog.heroes.map((h) => el("option", { value: h.profession, textContent: h.name })));
  $("a-opponent").append(el("option", { value: "", textContent: "any" }),
    ...catalog.heroes.map((h) => el("option", { value: h.profession, textContent: h.name })));
  $("a-monster").append(el("option", { value: "", textContent: "any" }),
    ...catalog.monsters.map((m) => el("option", { value: m.id, textContent: m.id })));
  $("tab-manual").onclick = () => showTab("manual");
  $("tab-auto").onclick = () => showTab("auto");
  $("start").onclick = () => { $("sweep").replaceChildren(); play(scenarioFromSetup()); };
  $("undo").onclick = () => play({ ...played, steps: played.steps.slice(0, -1) });
  $("a-run").onclick = runBatch;
  $("a-only").onchange = drawBatch;
  $("copy").onclick = async () => {
    const text = JSON.stringify(played, null, 1);
    $("scenario-box").hidden = false;
    $("scenario-load").hidden = false;
    $("scenario-box").value = text;
    $("scenario-box").select();
    await navigator.clipboard?.writeText(text).catch(() => {});
  };
  $("paste").onclick = () => { $("scenario-box").hidden = false; $("scenario-load").hidden = false; };
  $("scenario-load").onclick = () => {
    let scenario;
    try { scenario = JSON.parse($("scenario-box").value); }
    catch (error) { $("message").textContent = `Not a scenario: ${error.message}`; return; }
    loadScenario(scenario);
  };
  await loadScenario({ kind: "monster", hero: { ...newFighter("warlock"), hp: 1 }, monster: { id: "GiantRat", hp: 1 } });
}
main();
