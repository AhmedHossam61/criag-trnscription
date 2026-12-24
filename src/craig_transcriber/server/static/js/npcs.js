"use strict";

/* NPCs. */

/* ------------------------------------------------------------------- npcs */

// #npcs: everyone the party has met. Stars are each account's own; "important"
// is one mark for everyone, set by an admin or the DM.
const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.4l2.6 5.4 5.9.8-4.3 4.1 1.1 5.9L12 16.8l-5.3 2.8 1.1-5.9-4.3-4.1 5.9-.8z"/></svg>';
const NPC_FILTERS = [["all", "Everyone"], ["starred", "Your stars"], ["important", "Important"], ["rank", "Bosses"]];
const NPC_RANKS = [["", "NPC"], ["mini boss", "Mini boss"], ["boss", "Boss"]];
const rankName = (rank) => (NPC_RANKS.find(([v]) => v === rank) || NPC_RANKS[0])[1];
const rankClass = (rank) => (rank === "boss" ? " boss" : rank ? " mini" : "");
const rankBadge = (n) => (n.rank ? el("span", { class: "rank-badge" + rankClass(n.rank), text: rankName(n.rank) }) : null);

// A boss, a mini boss or a plain NPC: a choice for those who mark the bosses, a badge for the rest.
function rankPick(n, redraw) {
  if (!n.can_rank) return rankBadge(n);
  const pick = el("select", { class: "rank-pick" + rankClass(n.rank), "aria-label": `What ${n.name} is` },
    NPC_RANKS.map(([value, label]) => el("option", { value, selected: (n.rank || "") === value }, label)));
  pick.addEventListener("change", async () => {
    pick.disabled = true;
    try {
      await api(`/api/npcs/${encodeURIComponent(n.id)}/rank`, jsonBody("PUT", { rank: pick.value }));
      n.rank = pick.value;
      state.loreNote = { text: pick.value ? `${n.name} is marked a ${pick.value}.` : `${n.name} is a plain NPC again.` };
      loadNpcs.reset();
    } catch (e) { state.loreNote = { text: e.message, error: true }; }
    redraw();
  });
  return pick;
}
const NPC_SORTS = [["mentioned", "Last mentioned"], ["updated", "Last updated"], ["name", "Name"], ["most", "Most mentioned"], ["described", "Most described"]];
const NPC_UPDATED = [["", "Any time"], ["today", "Today"], ["week", "In the past week"], ["month", "In the past month"], ["older", "Over a month ago"]];
const byName = (a, b) => a.name.localeCompare(b.name);
const NPC_ORDER = {
  mentioned: (a, b) => b.last_n - a.last_n || byName(a, b),
  updated: (a, b) => (b.updated || "").localeCompare(a.updated || "") || b.last_n - a.last_n || byName(a, b),
  name: byName,
  most: (a, b) => b.moments - a.moments || b.sessions - a.sessions || byName(a, b),
  described: (a, b) => byDetail(a, b) || byName(a, b),
};
// The more the DM takes time over someone or somewhere, the more it matters (lore.py, DETAILED)
const DETAILED = 3;
const byDetail = (a, b) => (b.detail || 0) - (a.detail || 0) || (b.described || 0) - (a.described || 0);
const detailBadge = (x) => (x.detail >= DETAILED ? el("span", { class: "detail-badge", title: "The DM has described this in detail", text: "Described in detail" }) : null);

// When a moment was: its time in the transcript, or the session's notes (they have no time).
// "unsure": nothing in the AI's answer pointed to a line, so all that's known is the part of the session it's in.
const momentWhen = (m) => (m.unsure ? "after " : "") + (m.clock || "notes");
const momentSource = (m) => `${m.session_title}, ${m.unsure ? "after " : ""}${m.clock || "the notes"}`;
function momentLink(m, title, npc = null) {
  return m.notes
    ? el("a", { class: "link-btn", href: `#sessions/${encodeURIComponent(m.session)}`, title: m.notes }, "Read the notes")
    : el("button", { class: "link-btn", type: "button", onclick: () => showMoment({ session: m.session, at: m.at, title, npc }, null) }, "Show the moment");
}

// How someone or somewhere looks, as described in each moment: the fullest first.
function looksList(seen, more = true) {
  const looks = seen.filter((m) => m.looks).sort((a, b) => (b.detail || 0) - (a.detail || 0));
  if (!looks.length) return null;
  const row = (m) => el("li", {}, el("span", { dir: "auto", text: m.looks }), el("span", { class: "muted small", text: ` ${momentSource(m)}` }));
  const list = el("ul", { class: "looks-list" }, (more ? looks : looks.slice(0, 1)).map(row));
  if (!more && looks.length > 1) {
    const all = el("button", { class: "link-btn", type: "button", onclick: () => { list.replaceChildren(...looks.map(row)); all.remove(); } },
      `${plural(looks.length - 1, "more description")}`);
    return el("div", { class: "looks" }, list, all);
  }
  return el("div", { class: "looks" }, list);
}

// A labelled choice in a list's tools: [value, label] pairs, or [a group's label, pairs].
// The first is the "nothing chosen" one; the box stands out when something else is.
function toolPick(label, options, value, onPick) {
  const opt = ([v, text]) => el("option", { value: v, selected: v === value }, text);
  const select = el("select", {}, options.map((o) => (Array.isArray(o[1]) ? el("optgroup", { label: o[0] }, o[1].map(opt)) : opt(o))));
  const box = el("label", { class: "tool-pick" }, el("span", { text: label }), select);
  const mark = () => box.classList.toggle("on", select.value !== options[0][0]);
  select.addEventListener("change", () => { mark(); onPick(select.value); });
  mark();
  return box;
}

const keepSort = (list, value) => storage.set(SORTS_KEY, { ...storage.get(SORTS_KEY, {}), [list]: value });
// "2026-11-29" or "2026-11-29 23:14", in this computer's time
const stampDate = (s) => new Date(s.length <= 10 ? `${s}T00:00` : s.replace(" ", "T"));
const localDay = (d = new Date()) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
// "today", "yesterday", "5 days ago", or the date
function ago(stamp) {
  const days = Math.round((stampDate(localDay()) - stampDate(stamp.slice(0, 10))) / 864e5);
  return days <= 0 ? "today" : days === 1 ? "yesterday" : days < 30 ? `${days} days ago` : stamp.slice(0, 10);
}

// When an NPC last came up, from the sessions NPCs come up in (newest first): the choices, and the test.
function npcSeenChoices(data) {
  const met = data.session_list.filter((s) => data.npcs.some((n) => n.session_ids.includes(s.id)));
  const latest = met[0], third = met[Math.min(2, met.length - 1)];
  const choices = [["", "Any time"]];
  if (latest) choices.push(["latest", `In the latest session (${latest.title})`]);
  if (met.length > 3) choices.push(["recent", "In the last 3 sessions"], ["quiet", "Not in the last 3 sessions"]);
  choices.push(["never", "Never: added by hand"]);
  if (met.length > 1) choices.push(["In one session", met.map((s) => [`s:${s.id}`, s.title])]);
  const test = (v, n) => (!v ? true
    : v === "latest" ? Boolean(latest) && n.session_ids.includes(latest.id)
    : v === "recent" ? n.sessions > 0 && n.last_n >= third.n
    : v === "quiet" ? n.sessions > 0 && n.last_n < third.n
    : v === "never" ? !n.sessions
    : n.session_ids.includes(v.slice(2)));
  const values = choices.flatMap((o) => (Array.isArray(o[1]) ? o[1] : [o])).map(([v]) => v);
  return { choices, test, values };
}

function npcUpdatedTest(v, n) {
  if (!v) return true;
  if (!n.updated) return v === "older";
  const days = (Date.now() - stampDate(n.updated)) / 864e5;
  return v === "today" ? n.updated.slice(0, 10) === localDay() : v === "week" ? days <= 7 : v === "month" ? days <= 30 : days > 30;
}

function starButton(n, redraw) {
  const b = el("button", { class: "star-btn" + (n.starred ? " on" : ""), type: "button", html: STAR,
    "aria-pressed": String(n.starred), "aria-label": `Star ${n.name} for yourself`,
    title: n.starred ? "Starred by you. Click to take your star away." : "Star for yourself: only you see your stars" });
  b.addEventListener("click", async (e) => {
    e.preventDefault(); e.stopPropagation();
    b.disabled = true;
    try {
      await api(`/api/npcs/${encodeURIComponent(n.id)}/star`, jsonBody("PUT", { on: !n.starred }));
      n.starred = !n.starred;
      loadNpcs.reset();
      redraw();
    } catch (err) { b.title = err.message; b.disabled = false; }
  });
  return b;
}

function importantButton(n, redraw) {
  if (!state.npcs || !state.npcs.can_mark) return n.important ? el("span", { class: "imp-badge", text: "Important" }) : null;
  const b = el("button", { class: "imp-btn" + (n.important ? " on" : ""), type: "button", "aria-pressed": String(n.important),
    title: n.important ? "Marked important for everyone. Click to take the mark away." : "Mark important for everyone" },
  n.important ? "Important" : "Mark important");
  b.addEventListener("click", async () => {
    b.disabled = true;
    try {
      await api(`/api/npcs/${encodeURIComponent(n.id)}/important`, jsonBody("PUT", { on: !n.important }));
      n.important = !n.important;
      loadNpcs.reset();
      redraw();
    } catch (err) { b.title = err.message; b.disabled = false; }
  });
  return b;
}

// dated: say when the page last changed, for a list sorted or narrowed by that
function npcCard(n, redraw, dated = false) {
  const seen = !n.sessions ? "Added by hand" : n.sessions === 1 ? `In ${n.first}` : `In ${plural(n.sessions, "session")}, last ${n.last}`;
  const where = dated && n.updated ? `${seen} · updated ${ago(n.updated)}${n.updated_by ? ` by ${n.updated_by}` : ""}` : seen;
  // the star in the corner; a boss and a full description in a row of their own, clear of the summary
  // (an important one carries the seal along the top instead)
  const tags = [rankBadge(n), detailBadge(n)].filter(Boolean);
  return el("article", { class: "npc-card" + (n.important ? " important" : "") },
    el("a", { class: "npc-link", href: `#npcs/${n.id}` },
      el("h4", { class: "npc-name", dir: "auto", text: n.name }),
      n.aliases.length ? el("div", { class: "npc-aliases" }, ...n.aliases.flatMap((a, i) => [i ? ", " : "", el("bdi", { text: a })])) : null,
      el("p", { class: "npc-summary" + (n.summary ? "" : " muted"), dir: "auto", text: n.summary || "Nobody has said who they are yet." }),
      tags.length ? el("div", { class: "npc-tags" }, tags) : null,
      el("span", { class: "npc-meta", text: where })),
    el("div", { class: "npc-marks" }, starButton(n, redraw)));
}

async function renderNpcs() {
  pageTitle("NPCs");
  const box = $("#profile");
  let data;
  try { data = await loadNpcs(); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "npcs") return;
  renderPartyList();
  const list = el("div", { class: "npc-sections" }), slot = el("div");
  const seen = npcSeenChoices(data);
  if (!seen.values.includes(state.npcSeen)) state.npcSeen = "";       // a session that's gone
  const redraw = () => fill();
  const clear = el("button", { class: "link-btn", type: "button", onclick: () => {
    Object.assign(state, { npcQuery: "", npcFilter: "all", npcSeen: "", npcUpdated: "" });
    renderNpcs();
  } }, "Clear the filters");
  const fill = () => {
    const words = state.npcQuery.toLowerCase().split(/\s+/).filter(Boolean);
    const match = (n) => words.every((w) => `${n.name} ${n.aliases.join(" ")} ${n.summary}`.toLowerCase().includes(w));
    const narrowed = Boolean(words.length || state.npcSeen || state.npcUpdated);
    clear.hidden = !narrowed && state.npcFilter === "all";
    const picked = data.npcs.filter((n) => match(n) && (state.npcFilter === "all" || n[state.npcFilter])
      && seen.test(state.npcSeen, n) && npcUpdatedTest(state.npcUpdated, n));
    const order = NPC_ORDER[state.npcSort] || NPC_ORDER.mentioned;
    const dated = state.npcSort === "updated" || Boolean(state.npcUpdated);
    // the important ones lead the plain list; sorted another way or narrowed down, it's one list
    const top = state.npcFilter === "all" && !narrowed && state.npcSort === "mentioned" ? picked.filter((n) => n.important).sort(order) : [];
    const rest = picked.filter((n) => !top.includes(n)).sort(order);
    const group = (title, items) => el("section", { class: "npc-section" },
      el("h3", { class: "section-label" }, title, el("span", { class: "label-meta", text: plural(items.length, "NPC") })),
      el("div", { class: "npc-grid" }, items.map((n) => npcCard(n, redraw, dated))));
    const empty = !data.npcs.length
      ? `No NPCs yet. ${data.can_mark ? "Find them in the sessions below, or add one by hand." : "Add the first one, or ask the DM to find them in the sessions."}`
      : narrowed ? "No NPC matches that."
      : state.npcFilter === "starred" ? "You haven't starred anyone yet. Star the NPCs you care about and they gather here, and on your Home."
      : state.npcFilter === "rank" ? `No NPC is marked a boss or a mini boss yet. ${data.can_rank ? "Open one and choose Boss or Mini boss beside its name." : "The DM or an editor marks them."}`
      : `No NPC is marked important yet. ${data.can_mark ? "Open one and mark it." : "The DM or an admin marks them."}`;
    list.replaceChildren(...[top.length ? group("Important", top) : null,
      rest.length ? group(top.length ? "Everyone else" : NPC_FILTERS.find(([v]) => v === state.npcFilter)[1], rest) : null,
      picked.length ? null : el("p", { class: "muted note", text: empty })].filter(Boolean));
  };
  const search = el("input", { type: "search", class: "rule-search-input", value: state.npcQuery, dir: "auto",
    "aria-label": "Find an NPC", placeholder: "Find an NPC by name or by who they are…" });
  search.addEventListener("input", () => { state.npcQuery = search.value; fill(); });
  const filters = el("fieldset", { class: "segmented", "aria-label": "Which NPCs" }, NPC_FILTERS.map(([value, label]) =>
    el("label", {}, el("input", { type: "radio", name: "npc-filter", value, checked: state.npcFilter === value,
      onchange: () => { state.npcFilter = value; fill(); } }), el("span", { text: label }))));
  const add = el("button", { class: "btn", type: "button", onclick: async () => {
    if (slot.firstChild) return;
    slot.append(await suggestForm({ kind: "npc", title: reviewer() ? "Add an NPC" : "Suggest an NPC to add",
      onCancel: () => slot.replaceChildren(),
      onDone: (note) => { state.loreNote = note; renderNpcs(); } }));
  } }, "Add an NPC");
  fill();
  // the sort and the date filters fold away, open while one of them is in use
  const tuned = () => [state.npcSort !== "mentioned", state.npcSeen, state.npcUpdated].filter(Boolean).length;
  const more = el("summary", {}, "Sort and filters");
  const retitle = () => { more.textContent = tuned() ? `Sort and filters (${tuned()} on)` : "Sort and filters"; };
  const tools = data.npcs.length ? el("details", { class: "more-tools", open: tuned() > 0 }, more,
    el("div", { class: "list-tools" },
      toolPick("Sort", NPC_SORTS, state.npcSort, (v) => { state.npcSort = v; keepSort("npcs", v); retitle(); fill(); }),
      toolPick("Mentioned", seen.choices, state.npcSeen, (v) => { state.npcSeen = v; retitle(); fill(); }),
      toolPick("Updated", NPC_UPDATED, state.npcUpdated, (v) => { state.npcUpdated = v; retitle(); fill(); }),
      clear)) : null;
  retitle();
  box.replaceChildren(el("div", { class: "profile-inner wide" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "NPCs" }),
      el("p", { class: "muted", text: "Everyone the party has met. Your stars are yours alone; the important ones are marked for everyone." })),
    takeLoreNote(),
    el("div", { class: "rule-tools" }, el("div", { class: "rule-search" }, search), filters, add),
    tools,
    slot,
    list,
    // finding new ones is the DM's and admins' job, and comes after the list everyone came for
    data.can_mark ? npcFindBox(data) : null,
    data.can_mark ? removedNamesBox("npcs", renderNpcs) : null));
}

function npcFindBox(data) {
  const x = data.extraction || {}, unread = data.sessions - data.sessions_read;
  const box = el("div", { class: "extract-box", id: "npc-find" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.new || 0, "new NPC")} so far` }));
    pollNpcFind();
    return box;
  }
  box.append(el("div", { class: "extract-line" }, el("span", { class: "dot" + (unread ? "" : " ok") }),
    unread ? `${plural(unread, "session")} not read for NPCs yet.` : "Every session has been read for NPCs."));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  if (x.missed) box.append(el("p", { class: "note", text: x.missed }));
  else if (!x.error && x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.new || 0, "new NPC")}.` }));
  if (unread) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, "Find the NPCs in them");
    start.addEventListener("click", () => confirmNpcFind(start));
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down everyone the party meets: what they do, how they look, and how fully the DM describes them." }));
  return box;
}

// It spends the day's LLM calls, so say how many first.
async function confirmNpcFind(button) {
  button.disabled = true;
  let plan;
  try { plan = await api("/api/npcs/find", jsonBody("POST", { dry_run: true })); }
  catch (e) { button.disabled = false; button.after(el("p", { class: "note error", text: e.message })); return; }
  const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
  button.parentNode.replaceWith(el("div", { class: "form-actions" }, go,
    el("button", { class: "btn", type: "button", onclick: () => renderNpcs() }, "Cancel"),
    el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` })));
  go.addEventListener("click", async () => {
    go.disabled = true;
    try { await api("/api/npcs/find", jsonBody("POST", {})); }
    catch (e) { state.loreNote = { text: e.message, error: true }; }
    loadNpcs.reset();
    renderNpcs();
  });
}

let npcFindTimer = null;
function pollNpcFind() {
  clearTimeout(npcFindTimer);
  npcFindTimer = setTimeout(async () => {
    let x;
    try { x = await api("/api/npcs/find"); } catch (e) { pollNpcFind(); return; }
    if (state.npcs) state.npcs.extraction = x;
    const here = state.view.kind === "npcs";
    if (x.running) {
      if (here && $("#npc-find")) $("#npc-find").replaceWith(npcFindBox(state.npcs)); else pollNpcFind();
    } else {
      loadNpcs.reset();
      if (here) renderNpcs();
    }
  }, 3000);
}

function npcQuestions(n) {
  return [`Who is ${n.name}?`, `What has ${n.name} done with ${partyName()}?`, `When did we last see ${n.name}, and what happened?`];
}

async function renderNpc(id) {
  const box = $("#profile");
  if (!box.querySelector(".npc-page")) box.replaceChildren(el("div", { class: "profile-inner" }, el("p", { class: "muted", text: "Opening the page…" })));
  $("#appearances").replaceChildren(el("p", { class: "cards-empty", text: "“Show the moment” under any of their moments opens the transcript around it here." }));
  let n;
  try { [n] = await Promise.all([api(`/api/npcs/${encodeURIComponent(id)}`), loadNpcs(), loadParty().catch(() => null), loadOrigins().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "npc" || state.view.id !== id) return;
  pageTitle(n.name);
  renderPartyList();
  const redraw = () => renderNpc(id);
  const facts = [];
  if (n.sessions) facts.push(n.sessions === 1 ? `In ${n.first}` : `In ${plural(n.sessions, "session")}`);
  if (n.sessions > 1) facts.push(`First met in ${n.first}`);
  if (n.edited_by) facts.push(`Last changed by ${n.edited_by}`);
  if (n.detail >= DETAILED) facts.push("Described in detail by the DM");

  const known = el("section", { class: "written" });
  const suggest = async (only = ["details"], draft = null) => {
    let form = known.querySelector(".suggest-form");
    if (form && !draft) form.openParts(only);
    else {
      if (form) form.remove();
      form = await suggestForm({ kind: "npc", target: n.id, now, only, draft,
        title: `${reviewer() ? "Change" : "Suggest a change to"} ${n.name}`,
        onCancel: () => form.remove(),
        onDone: (note) => { state.loreNote = note; renderNpc(id); } });
      known.append(form);
    }
    if (draft) return;
    // The pencils by the name and the summary are far above the form: it comes to them
    form.scrollIntoView({ block: "nearest", behavior: calm() ? "auto" : "smooth" });
    const box = form.querySelector(`[name="${only[0]}"]`);
    if (box) toEnd(box);
  };
  const pencil = (what, only) => el("button", { class: "part-edit head-edit", type: "button", html: PENCIL, title: what,
    "aria-label": what, onclick: () => suggest(only) });
  const edit = reviewer() ? "Change" : "Suggest a change to";
  known.append(el("h3", { class: "section-label" }, "What we know",
    el("button", { class: "btn label-btn", type: "button", onclick: () => suggest() }, reviewer() ? "Change it" : "Suggest a change")));
  const now = { name: n.name, aliases: n.aliases.join(", "), summary: n.summary, details: n.details };
  for (const s of n.your_waiting) known.append(waitingNote(s, known, now, redraw));
  if (n.waiting > n.your_waiting.length) known.append(othersWaiting(n.waiting - n.your_waiting.length, n.name));
  known.append(n.details ? el("p", { class: "written-text", dir: "auto", text: n.details })
    : el("p", { class: "muted note", text: `Nothing is written about ${n.name} beyond what the sessions say. If you remember more, suggest it: where they live, who they serve, what they want.` }),
    historyBox("npc", n.id, redraw));

  const groups = new Map();
  for (const m of n.seen) groups.set(m.session_title, [...(groups.get(m.session_title) || []), m]);
  const looks = looksList(n.seen);
  const moments = el("section", { class: "npc-moments" },
    looks ? el("h3", { class: "section-label" }, "How they look") : null, looks,
    el("h3", { class: "section-label" }, "In the sessions", n.seen.length ? el("span", { class: "label-meta", text: plural(n.seen.length, "moment") }) : null),
    n.seen.length ? [...groups].map(([title, items]) => el("div", { class: "moment-group" }, el("h4", { text: title }),
      el("ol", { class: "moments" }, items.map((m) => el("li", {},
        el("span", { class: "clock" + (m.notes ? " from-notes" : ""), text: momentWhen(m) }),
        el("div", { class: "moment-body" },
          m.what ? el("p", { dir: "auto", text: m.what }) : null,
          m.who && m.who !== n.summary ? el("p", { class: "muted small", dir: "auto", text: m.who }) : null,
          m.quote ? el("blockquote", { class: "rule-quote", dir: "auto", text: m.quote }) : null,
          el("div", { class: "moment-actions" },
            momentLink(m, n.name, n.id),
            el("button", { class: "link-btn", type: "button", onclick: () => suggest(["details"], { append: `${momentSource(m)}: ${[m.what || m.quote, m.looks].filter(Boolean).join(" ")}`, source: momentSource(m) }) },
              "Add to what we know"))))))))
      : el("p", { class: "muted note", text: "Not found in the transcripts: someone added them by hand." }));

  let tools = null;
  if (state.npcs.can_edit) {
    // Another NPC under a second name, or one of the party ("the goliath" was Arnok).
    const party = state.party ? state.party.characters : [];
    const into = el("select", { "aria-label": `Who ${n.name} really is` }, el("option", { value: "" }, "Choose who they really are…"),
      party.length ? el("optgroup", { label: "One of the party" }, party.map((c) => el("option", { value: `party:${c.id}` }, c.name))) : null,
      el("optgroup", { label: "Another NPC" },
        [...n.others].sort((a, b) => a.name.localeCompare(b.name)).map((o) => el("option", { value: o.id }, o.name))));
    const merge = confirmButton(el("button", { class: "btn", type: "button" }, "Merge"), "Merge them", async () => {
      if (!into.value) { into.focus(); return; }
      const who = into.selectedOptions[0].textContent;
      try {
        if (into.value.startsWith("party:")) {
          await api(`/api/npcs/${encodeURIComponent(n.id)}/party`, jsonBody("POST", { character: into.value.slice(6) }));
          state.loreNote = { text: `${n.name} was ${who}. It's off the NPC page, and reading the sessions again won't bring it back. The chats and the search now know the table has called ${who} that, and tell from the context when it means them.` };
          loadNpcs.reset();
          navigate("npcs");
          return;
        }
        const r = await api(`/api/npcs/${encodeURIComponent(n.id)}/merge`, jsonBody("POST", { into: into.value }));
        state.loreNote = { text: `Merged. ${n.name}'s moments, spellings and stars are with ${who} now.` };
        loadNpcs.reset();
        navigate(`npcs/${r.into}`);
      } catch (e) { state.loreNote = { text: e.message, error: true }; redraw(); }
    });
    const del = confirmButton(el("button", { class: "btn", type: "button" }, "Delete"), `Delete ${n.name}`, async () => {
      try { await api(`/api/npcs/${encodeURIComponent(n.id)}`, { method: "DELETE" }); }
      catch (e) { state.loreNote = { text: e.message, error: true }; redraw(); return; }
      state.loreNote = { text: `${n.name} is off the NPC page, and reading the sessions again won't bring them back.` };
      loadNpcs.reset();
      navigate("npcs");
    });
    tools = el("section", { class: "npc-tools" },
      el("h3", { class: "section-label" }, "For the DM and admins"),
      el("p", { class: "muted small", text: "The same NPC found under two names? Merge them into one. One of the party, called by race or looks, like “the goliath” for Arnok? Choose them. Not an NPC at all? Delete it. Either way, reading the sessions again, any of them, won't bring it back." }),
      el("div", { class: "form-actions" }, into, merge, del));
  }

  box.replaceChildren(el("div", { class: "profile-inner npc-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: [n.important ? "Important" : "", n.rank ? rankName(n.rank) : "NPC"].filter(Boolean).join(" ") }),
      el("div", { class: "npc-title" }, el("h2", { dir: "auto", text: n.name }),
        pencil(`${edit} the name and other spellings`, ["name", "aliases"]), starButton(n, redraw), importantButton(n, redraw), rankPick(n, redraw)),
      n.aliases.length ? el("div", { class: "aliases" }, "Also written ", ...n.aliases.flatMap((a, i) => [i ? ", " : "", el("bdi", { text: a })])) : null,
      facts.length ? el("div", { class: "facts" }, facts.map((f) => el("span", { class: "chip", text: f }))) : null),
    takeLoreNote(),
    n.summary
      ? el("div", { class: "summary-row" }, el("p", { class: "summary", dir: "auto", text: n.summary }),
        pencil(`${edit} the summary`, ["summary"]))
      : el("p", { class: "muted note" }, "No summary yet. ",
        el("button", { class: "inline-btn", type: "button", onclick: () => suggest(["summary"]) }, "Say who they are in a sentence or two"), "."),
    originNote(n.name),
    el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
      npcQuestions(n).map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q) }, q))),
    known, moments, linksSection(`npc:${n.id}`, n.name), tools));
  const draft = takeDraft("npc", id);
  if (draft) suggest(draft.only || ["details"], draft);
}
