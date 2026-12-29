"use strict";

/* Plans. */

/* ------------------------------------------------------------------ plans */
// The guild's plans: every player sees them, the DM never does. Each player's own
// plans are theirs, seen by whom they choose (the DM too, if they like). An admin
// accepts changes to guild plans. The chats never read any of it.

const loadPlans = once(async () => (state.plans = await api("/api/plans")));
const PLAN_STATUS = { idea: "Idea", underway: "Underway", done: "Done", dropped: "Dropped" };
const PLAN_FILTERS = [["active", "Ideas and underway"], ["done", "Done"], ["dropped", "Dropped"]];
const planOpen = () => Boolean(state.status && state.status.plans && state.status.plans.open);
const sameName = (a, b) => (a || "").toLowerCase() === (b || "").toLowerCase();
const planActive = (p) => p.status === "idea" || p.status === "underway";
const stepsText = (steps) => (steps || []).map((st) => `- ${st.text}${st.who ? ` (${st.who})` : ""}`).join("\n");

// What a plan is about, whoever sees it ("" is unsorted).
const categoryLabel = (data, k) => (k ? (data.categories || {})[k] || k : "Unsorted");
const inCategory = (p, k) => !k || k === "all" || (k === "none" ? !p.category : p.category === k);

// A plan just saved stays in sight: on its tab, open on the board, and a category chip that would hide it lets go.
// Saving never opens the Guild tab (the DM may be looking at the screen): only its tab or a link to a guild plan does.
function revealPlan(p, linked = false) {
  if (!inCategory(p, state.planCategory)) state.planCategory = "all";
  const tab = planTabOf(p);
  if (tab !== "guild" || linked) state.planTab = tab;
  state.planFocus = p.id;
}

function planProgress(p) {
  const done = p.steps.filter((st) => st.done).length;
  return p.steps.length ? `${done} of ${plural(p.steps.length, "step")} done` : "";
}

// "Rica (DM)", and "you" for whoever is looking.
function personLabel(name, data) {
  if (sameName(name, data.me)) return "you";
  const p = data.people.find((x) => sameName(x.name, name));
  return p && p.dm ? `${p.name} (DM)` : name;
}

function seenBy(p, data) {
  if (p.guild) return "Every player sees it, never the DM";
  if (!p.share.length) return "Only you see it";
  return `Seen by ${listOf([p.by, ...p.share].map((n) => personLabel(n, data)))}`;
}

// The page in tabs: the guild's plans, yours, those shared with you, and the AI's ideas. What waits
// for an admin stays above them, the deleted and the answered below. On a computer, the guild's
// plans and yours can be a board: a column for each status, a plan moved by dragging it.
const PLAN_TABS = [["mine", "Mine"], ["guild", "Guild"], ["shared", "Shared"], ["ideas", "AI ideas"]];
const BOARD_COLUMNS = ["idea", "underway", "done"];
const boardFits = window.matchMedia("(min-width: 900px)");
boardFits.addEventListener("change", () => { if (state.view && state.view.kind === "plans" && planView() === "board") renderPlans(); });

function planView() {
  if (state.planView) return state.planView;
  try { state.planView = localStorage.getItem("plans-view") === "board" ? "board" : "list"; } catch { state.planView = "list"; }
  return state.planView;
}

function setPlanView(v) {
  state.planView = v;
  try { localStorage.setItem("plans-view", v); } catch { /* kept for this visit only */ }
}

// (what saving a plan answers doesn't say it's `mine`: whose it is does)
const planTabOf = (p) => (p.guild ? "guild" : p.mine || (state.plans && sameName(p.by, state.plans.me)) ? "mine" : "shared");

async function renderPlans(first = false) {
  pageTitle("Plans");
  const box = $("#profile");
  loadPlans.reset();
  let data;
  try { data = await loadPlans(); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "plans") return;
  const target = first && state.view.id ? data.plans.find((p) => p.id === state.view.id) : null;
  if (first) {
    // what's new since the last visit stays marked while they're here
    state.planNew = new Set(data.plans.filter((p) => p.new).map((p) => p.id));
    if (target && target.guild) state.planFilter = planActive(target) ? "active" : target.status;
    // opened on one's own plans every time, wherever they were before: someone else may see the screen
    state.planTab = "mine";
    if (target) revealPlan(target, true);
    api("/api/plans/seen", { method: "POST" }).then(refreshStatus).catch(() => {});
  }
  const fresh = state.planNew || new Set();
  const redraw = () => renderPlans();
  const guild = data.plans.filter((p) => p.guild), mine = data.plans.filter((p) => !p.guild && p.mine);
  const shared = data.plans.filter((p) => !p.guild && !p.mine);
  const waiting = data.admin ? guild.flatMap((p) => p.waiting.map((c) => ({ c, p }))) : [];
  const lists = { guild, mine, shared };

  // which tab: the DM (no player) has only what's shared with them; Shared shows once something is
  const tabs = data.player ? PLAN_TABS.filter(([k]) => k !== "shared" || shared.length) : [];
  let tab = state.planTab || "mine";
  if (!tabs.some(([k]) => k === tab)) tab = state.planTab = "mine";
  const listed = data.player ? lists[tab] || [] : shared;
  const board = data.player && (tab === "guild" || tab === "mine") && planView() === "board" && boardFits.matches;

  const filter = state.planFilter || "active";
  const shows = (p, k) => (k === "active" ? planActive(p) : p.status === k);
  // what plans are about: chips over the tab's plans
  const cat = state.planCategory || "all";
  const inCat = (p) => inCategory(p, cat);
  const catChip = (k, label) => el("button", { class: "cat-chip" + (cat === k ? " on" : ""), type: "button", "aria-pressed": String(cat === k),
    onclick: () => { state.planCategory = k; redraw(); } }, `${label} (${listed.filter((p) => inCategory(p, k)).length})`);
  const catRow = listed.length ? el("div", { class: "cat-row plan-cats", role: "group", "aria-label": "Show the plans about" },
    el("span", { class: "plan-cats-label", text: "Show" }), catChip("all", "All"),
    ...Object.entries(data.categories || {}).map(([k, label]) => catChip(k, label)),
    listed.some((p) => !p.category) ? catChip("none", "Unsorted") : null) : null;
  const inWhat = cat === "all" ? "" : ` in ${categoryLabel(data, cat === "none" ? "" : cat)}`;
  const chips = !board && tab === "guild" && guild.length ? el("div", { class: "cat-row" }, PLAN_FILTERS.map(([k, label]) =>
    el("button", { class: "cat-chip" + (filter === k ? " on" : ""), type: "button", "aria-pressed": String(filter === k),
      onclick: () => { state.planFilter = k; redraw(); } }, `${label} (${guild.filter((p) => inCat(p) && shows(p, k)).length})`))) : null;
  // a list, or (on a computer) a board
  const viewPick = (tab === "guild" || tab === "mine") && listed.length ? el("div", { class: "segmented plan-view", role: "group", "aria-label": "Show them as" },
    [["list", "List"], ["board", "Board"]].map(([v, label]) => el("button", { type: "button", class: "seg-btn" + (planView() === v ? " on" : ""),
      "aria-pressed": String(planView() === v), onclick: () => { setPlanView(v); redraw(); } }, label))) : null;

  // who a new plan is for is the first thing chosen: the guild's, or one's own
  const slot = el("div");
  const write = (audience) => {
    if (slot.firstChild && slot.firstChild.dataset.audience === audience) { slot.scrollIntoView({ block: "nearest" }); return; }
    slot.replaceChildren(planForm({ data, audience, onCancel: () => slot.replaceChildren(), onDone: redraw }));
    slot.scrollIntoView({ block: "nearest" });
  };
  const card = (p) => planCard(p, data, fresh.has(p.id), redraw);
  const startButton = (audience, primary = false) => el("button", { class: primary ? "btn btn-primary" : "btn", type: "button",
    onclick: () => write(audience) }, audience === "guild" ? "New guild plan" : "New personal plan");
  const section = (title, who, items, empty, tools = null) => el("section", { class: "sugg-section" },
    title ? el("h3", { class: "section-label" }, title, items.length ? el("span", { class: "label-meta", text: String(items.length) }) : null,
      who ? el("span", { class: "plan-who", text: who }) : null) : null,
    tools,
    items.length ? el("div", { class: "rule-list" }, items) : typeof empty === "string" ? el("p", { class: "cards-empty", text: empty }) : empty);
  const emptyWith = (text, audience) => el("div", { class: "plan-empty" }, el("p", { class: "cards-empty", text }), startButton(audience));
  const tools = (...xs) => (xs.some(Boolean) ? el("div", { class: "plan-tools" }, ...xs) : null);

  let panel;
  if (tab === "ideas") {
    panel = el("div", { class: "ideas-slot" });
  } else if (!data.player) {
    panel = section("Shared with you", "", shared.filter(inCat).map(card),
      shared.length ? `Nothing shared with you${inWhat}.` : "Nothing has been shared with you yet.", catRow);
  } else if (board) {
    panel = el("div", { class: "plan-panel" }, el("p", { class: "plan-who tab-who", text: tab === "guild" ? "Every player, never the DM" : "Only you, or the people you choose" }),
      tools(catRow, viewPick), planBoard(listed.filter(inCat), data, fresh, redraw));
  } else if (tab === "guild") {
    panel = section("", "", guild.filter((p) => inCat(p) && shows(p, filter)).map(card), guild.length
      ? `No ${filter === "active" ? "ideas or plans underway" : `${filter} plans`}${inWhat} right now.`
      : emptyWith("No guild plans yet.", "guild"),
    el("div", {}, el("p", { class: "plan-who tab-who", text: "Every player, never the DM" }), tools(catRow, viewPick), chips));
  } else if (tab === "mine") {
    panel = section("", "", mine.filter(inCat).map(card), mine.length ? `None of your plans${inWhat}.` : emptyWith("No plans of your own yet.", "me"),
      el("div", {}, el("p", { class: "plan-who tab-who", text: "Only you, or the people you choose" }), tools(catRow, viewPick)));
  } else {
    panel = section("", "", shared.filter(inCat).map(card), `Nothing shared with you${inWhat}.`,
      el("div", {}, el("p", { class: "plan-who tab-who", text: "Plans other players chose to show you" }), tools(catRow)));
  }

  // the tabs, each with how many it holds and a mark when something in it is new
  const tabBar = tabs.length ? el("div", { class: "plan-tabs", role: "tablist", "aria-label": "Plans" }, tabs.map(([k, label]) => {
    const here = lists[k] || [];
    const news = here.some((p) => fresh.has(p.id));
    return el("button", { class: "plan-tab" + (k === tab ? " on" : ""), type: "button", role: "tab", id: `plan-tab-${k}`,
      "aria-selected": String(k === tab), "aria-controls": "plan-panel", tabindex: k === tab ? "0" : "-1",
      onclick: () => { state.planTab = k; redraw(); },
      onkeydown: (e) => {
        const i = tabs.findIndex(([x]) => x === tab);
        const to = e.key === "ArrowRight" ? i + 1 : e.key === "ArrowLeft" ? i - 1 : e.key === "Home" ? 0 : e.key === "End" ? tabs.length - 1 : null;
        if (to === null) return;
        e.preventDefault();
        state.planTab = tabs[(to + tabs.length) % tabs.length][0];
        redraw().then(() => { const t = $(`#plan-tab-${state.planTab}`); if (t) t.focus(); });
      } },
    el("span", { text: label }), k !== "ideas" ? el("span", { class: "plan-tab-n", text: String(here.length) }) : null,
    news ? el("span", { class: "plan-tab-new", title: "Something new for you", "aria-label": "something new" }) : null);
  })) : null;

  box.replaceChildren(el("div", { class: "profile-inner" + (board ? " plans-board" : "") },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Plans" }),
      el("p", { class: "muted", text: data.player ? "The chats never read plans." : "Plans the players chose to share with you." })),
    takeLoreNote(),
    data.player ? el("div", { class: "plan-new" }, el("div", { class: "form-actions" }, startButton("guild", true), startButton("me")), slot) : null,
    // what waits is about guild plans: in full on the Guild tab alone, elsewhere only how many
    !waiting.length ? null : tab === "guild"
      ? section("Changes waiting for you", "", waiting.map(({ c, p }) => changeCard(c, p, data, redraw, true)), "")
      : el("p", { class: "note waiting plans-waiting" }, `${plural(waiting.length, "change")} waiting for you. `,
        el("button", { class: "inline-btn", type: "button", onclick: () => { state.planTab = "guild"; redraw(); } }, "Open the Guild tab")),
    el("div", { class: "plan-tabbed" }, tabBar,
      el("div", { id: "plan-panel", role: tabs.length ? "tabpanel" : null, "aria-labelledby": tabs.length ? `plan-tab-${tab}` : null }, panel)),
    data.deleted.length ? el("details", { class: "sugg-more plans-deleted" },
      el("summary", {}, `Deleted plans (${data.deleted.length})`),
      el("div", { class: "rule-list" }, data.deleted.map((p) => deletedCard(p, data, redraw)))) : null,
    data.answered.length ? el("details", { class: "sugg-more plans-answered" },
      el("summary", {}, data.admin ? `Decided changes (${data.answered.length})` : `Your changes, answered (${data.answered.length})`),
      el("div", { class: "rule-list" }, data.answered.map((c) => answeredCard(c, data)))) : null));
  if (tab === "ideas") fillIdeas(panel, data, redraw);
  const at = target && document.getElementById(`plan-${target.id}`);
  if (at) { at.classList.add("current"); at.scrollIntoView({ block: "start" }); }
}

// The board: a column for each status but Dropped (folded away below), each plan small; the one
// picked opens in full under it. Dragging one to another column changes its status, as Change it
// would: directly, or (a guild plan, not an admin) as a change an admin accepts.
function planBoard(plans, data, fresh, redraw) {
  const focus = plans.find((p) => p.id === state.planFocus);
  const move = async (p, status) => {
    if (p.status === status) return;
    try {
      const r = await api(`/api/plans/${p.id}`, jsonBody("PUT", { status, why: "" }));
      state.loreNote = { text: r.change ? `Sent: moving “${p.title}” to ${PLAN_STATUS[status]} waits for an admin.`
        : status === "done" ? `“${p.title}” is done. Write what came of it under Change it.` : `Moved to ${PLAN_STATUS[status]}.` };
      refreshStatus();
    } catch (e) { state.loreNote = { text: e.message, error: true }; }
    redraw();
  };
  const small = (p) => {
    const movable = p.can_edit || p.can_suggest;
    const votes = Object.values(p.votes || {});
    const bits = [planProgress(p), votes.length ? `${votes.filter((v) => v.in).length} in, ${votes.filter((v) => !v.in).length} against` : "",
      p.comments.length ? plural(p.comments.length, "comment") : "", p.waiting.length ? "a change waiting" : ""].filter(Boolean);
    const c = el("article", { class: `board-card ${p.status}` + (fresh.has(p.id) ? " fresh" : "") + (focus === p ? " on" : ""),
      id: `board-${p.id}`, draggable: movable ? "true" : null },
      el("div", { class: "board-card-head" },
        p.category ? el("span", { class: "plan-cat", text: categoryLabel(data, p.category) }) : null,
        fresh.has(p.id) ? el("span", { class: "change-tag", text: "New" }) : null),
      el("button", { class: "board-open", type: "button", dir: "auto", "aria-expanded": String(focus === p),
        onclick: () => { state.planFocus = focus === p ? null : p.id; redraw(); } }, p.title),
      bits.length ? el("p", { class: "board-meta", text: bits.join(" · ") }) : null);
    if (movable) {
      c.addEventListener("dragstart", (e) => { e.dataTransfer.setData("text/plain", p.id); e.dataTransfer.effectAllowed = "move"; c.classList.add("dragging"); });
      c.addEventListener("dragend", () => c.classList.remove("dragging"));
    }
    return c;
  };
  const column = (status) => {
    const here = plans.filter((p) => p.status === status);
    const col = el("section", { class: `board-col ${status}`, "aria-label": PLAN_STATUS[status] },
      el("h3", { class: "board-col-head" }, el("span", { class: `plan-status ${status}`, text: PLAN_STATUS[status] }),
        el("span", { class: "label-meta", text: String(here.length) })),
      here.length ? el("div", { class: "board-list" }, here.map(small)) : el("p", { class: "board-empty", text: "Nothing here." }));
    col.addEventListener("dragover", (e) => { e.preventDefault(); col.classList.add("over"); });
    col.addEventListener("dragleave", (e) => { if (!col.contains(e.relatedTarget)) col.classList.remove("over"); });
    col.addEventListener("drop", (e) => {
      e.preventDefault();
      col.classList.remove("over");
      const p = plans.find((x) => x.id === e.dataTransfer.getData("text/plain"));
      if (p) move(p, status);
    });
    return col;
  };
  const dropped = plans.filter((p) => p.status === "dropped");
  return el("div", { class: "plan-board-wrap" },
    el("p", { class: "form-hint", text: "Drag a plan to another column to change its status, or open it to change anything else." }),
    el("div", { class: "plan-board" }, BOARD_COLUMNS.map(column)),
    dropped.length ? el("details", { class: "sugg-more board-dropped", open: Boolean(focus && focus.status === "dropped") },
      el("summary", {}, `Dropped (${dropped.length})`), el("div", { class: "board-list" }, dropped.map(small))) : null,
    focus ? el("div", { class: "board-focus" }, planCard(focus, data, fresh.has(focus.id), redraw)) : null);
}

function planCard(p, data, fresh, redraw) {
  const card = el("article", { class: `rule-card plan-card ${p.status}` + (fresh ? " fresh" : ""), id: `plan-${p.id}` });
  const note = el("span", { class: "form-note", role: "status" });
  const call = async (url, opts) => {
    try { await api(url, opts); redraw(); }
    catch (e) { note.textContent = e.message; note.classList.add("error"); }
  };
  const editSlot = el("div", { class: "plan-slot" });
  const progress = planProgress(p);
  const meta = [`${p.guild ? "Posted" : "Written"} by ${p.mine ? "you" : p.by}, ${p.created.slice(0, 10)}`];
  if (p.edited_by) {
    meta.push(`changed by ${sameName(p.edited_by, data.me) ? "you" : p.edited_by}`
      + (p.accepted_by && !sameName(p.accepted_by, p.edited_by) ? `, accepted by ${p.accepted_by}` : ""));
  }

  const steps = p.steps.length ? el("ol", { class: "plan-steps" }, p.steps.map((st) => el("li", { class: st.done ? "done" : null },
    el("label", { title: st.done && st.done_by ? `Ticked by ${st.done_by}` : null },
      el("input", { type: "checkbox", checked: st.done,
        onchange: (e) => call(`/api/plans/${p.id}/steps/${st.id}`, jsonBody("PUT", { done: e.target.checked })) }),
      el("span", { class: "step-text", dir: "auto", text: st.text })),
    st.who ? el("span", { class: "step-who", dir: "auto", text: st.who }) : null))) : null;

  const votes = Object.values(p.votes || {});
  const backers = votes.filter((v) => v.in), against = votes.filter((v) => !v.in);
  const vote = (backing, label, n) => {
    const on = Boolean(p.your_vote && p.your_vote.in === backing);
    return el("button", { class: "btn vote-btn", type: "button", "aria-pressed": String(on),
      onclick: () => call(`/api/plans/${p.id}/vote`, jsonBody("PUT", { backing: on ? null : backing })) },
    label, n ? el("span", { class: "vote-n", text: String(n) }) : null);
  };
  const names = (vs) => listOf(vs.map((v) => personLabel(v.by, data)));
  const sides = [backers.length ? `In: ${names(backers)}` : "", against.length ? `Against: ${names(against)}` : ""].filter(Boolean).join(" · ");

  const yours = p.waiting.find((c) => !c.remove && sameName(c.by, data.me));
  const asked = p.waiting.some((c) => c.remove && sameName(c.by, data.me));
  const openEdit = () => {
    if (editSlot.firstChild) { editSlot.replaceChildren(); return; }
    editSlot.append(planForm({ data, plan: p, onCancel: () => editSlot.replaceChildren(), onDone: redraw }));
  };
  const openShare = () => {
    if (editSlot.firstChild) { editSlot.replaceChildren(); return; }
    const chooser = shareChooser(data, { guild: false, share: p.share }, true);
    const said = el("span", { class: "form-note", role: "status" });
    const save = async () => {
      const v = chooser.value();
      try {
        await api(`/api/plans/${p.id}/share`, jsonBody("PUT", v));
        state.loreNote = { text: v.guild ? `“${p.title}” is the guild's now: every player sees it.`
          : v.share.length ? `Saved: you and ${listOf(v.share.map((n) => personLabel(n, data)))} see it.` : "Saved: only you see it." };
        redraw();
      } catch (e) { said.textContent = e.message; said.classList.add("error"); }
    };
    editSlot.append(el("div", { class: "rule-form plan-share" }, chooser.node,
      el("div", { class: "form-actions" }, el("button", { class: "btn btn-primary", type: "button", onclick: save }, "Save"),
        el("button", { class: "btn", type: "button", onclick: () => editSlot.replaceChildren() }, "Cancel"), said)));
  };
  // A guild plan is every player's: its author asks, and an admin deletes it once they accept.
  const openRemoval = () => {
    if (editSlot.firstChild) { editSlot.replaceChildren(); return; }
    const why = el("input", { name: "why", dir: "auto", maxlength: 300, placeholder: "So the admin knows why" });
    const said = el("span", { class: "form-note", role: "status" });
    const send = async () => {
      try {
        await api(`/api/plans/${p.id}`, jsonBody("DELETE", { why: why.value }));
        state.loreNote = { text: "Sent: it's deleted once an admin accepts. Until then every player sees your request under the plan." };
        refreshStatus();
        redraw();
      } catch (e) { said.textContent = e.message; said.classList.add("error"); }
    };
    editSlot.append(el("div", { class: "rule-form plan-share" },
      el("h3", { text: `Ask to delete “${p.title}”` }),
      el("p", { class: "form-hint", text: "It's the guild's, so an admin deletes it for every player once they accept. Until then you can take it back, and an admin can restore it later." }),
      el("label", { class: "field" }, el("span", { text: "Why (optional)" }), why),
      el("div", { class: "form-actions" }, el("button", { class: "btn btn-primary", type: "button", onclick: send }, "Send to an admin"),
        el("button", { class: "btn", type: "button", onclick: () => editSlot.replaceChildren() }, "Cancel"), said)));
    requestAnimationFrame(() => why.focus());
  };
  const actions = [];
  if (p.can_edit || p.can_suggest) {
    actions.push(el("button", { type: "button", onclick: openEdit }, p.can_edit ? "Change it" : yours ? "Change your suggestion" : "Suggest a change"));
  }
  if (p.can_share) actions.push(el("button", { type: "button", onclick: openShare }, "Who sees it"));
  if (p.can_edit) {
    actions.push(confirmButton(el("button", { type: "button", text: "Delete" }), "Delete it", async () => {
      try { await api(`/api/plans/${p.id}`, { method: "DELETE" }); state.loreNote = { text: `“${p.title}” is deleted. ${RESTORE_HINT}` }; }
      catch (e) { state.loreNote = { text: e.message, error: true }; }
      refreshStatus();
      redraw();
    }));
  }
  if (p.can_ask_removal && !asked) actions.push(el("button", { type: "button", onclick: openRemoval }, "Ask to delete it"));

  const drop = (c) => sameName(c.by, data.me) || (p.guild ? data.admin : p.mine);
  const said = el("textarea", { rows: 2, dir: "auto", maxlength: 2000, placeholder: "Say something about it…", "aria-label": "Your comment" });
  const talk = el("details", { class: "plan-talk", open: p.comments.length > 0 && p.comments.length <= 3 },
    el("summary", {}, p.comments.length ? `Comments (${p.comments.length})` : "Comment"),
    p.comments.length ? el("ul", { class: "plan-comments" }, p.comments.map((c) => el("li", {},
      el("div", { class: "rule-meta" }, `${sameName(c.by, data.me) ? "You" : personLabel(c.by, data)}, ${c.when.slice(0, 16)}`,
        drop(c) ? el("button", { class: "inline-btn", type: "button", onclick: () => call(`/api/plans/${p.id}/comments/${c.id}`, { method: "DELETE" }) }, "Delete") : null),
      el("p", { dir: "auto", text: c.text })))) : null,
    el("div", { class: "plan-say" }, said,
      el("button", { class: "btn", type: "button", onclick: () => {
        if (!said.value.trim()) { said.focus(); return; }
        call(`/api/plans/${p.id}/comments`, jsonBody("POST", { text: said.value }));
      } }, "Comment")));

  card.append(...[
    el("div", { class: "rule-head" },
      el("span", { class: `plan-status ${p.status}`, text: PLAN_STATUS[p.status] }),
      p.category ? el("span", { class: "plan-cat", text: categoryLabel(data, p.category) }) : null,
      el("span", { class: "plan-for" + (p.guild ? " guild" : ""), text: seenBy(p, data) }),
      fresh ? el("span", { class: "change-tag", text: "New for you" }) : null,
      progress ? el("span", { class: "plan-progress", text: progress }) : null),
    el("h3", { class: "plan-title", dir: "auto", text: p.title }),
    p.text ? el("p", { class: "rule-text", dir: "auto", text: p.text }) : null,
    steps,
    p.status === "done" && p.outcome ? el("p", { class: "plan-outcome", dir: "auto" },
      el("span", { class: "plan-outcome-label", text: "What came of it: " }), p.outcome) : null,
    el("div", { class: "plan-votes" }, vote(true, "I'm in", backers.length), vote(false, "I'm against", against.length),
      sides ? el("span", { class: "plan-sides", text: sides }) : null),
    p.waiting.length ? el("div", { class: "plan-waiting" }, p.waiting.map((c) => data.admin
      ? el("p", { class: "note waiting", text: c.remove ? `${c.by} asks to delete it: that's waiting for you, above the tabs.`
        : `${c.by}'s change to this is waiting for you, at the top of the page.` })
      : changeCard(c, p, data, redraw, false))) : null,
    el("div", { class: "rule-foot" }, el("span", { class: "rule-meta", text: `${meta.join(", ")}.` }),
      el("span", { class: "rule-actions" }, actions), note),
    editSlot,
    talk].filter(Boolean));
  return card;
}

// A change to a guild plan, as Before and After: for an admin to decide, or for
// the players to see waiting (and its sender to take back).
function changeCard(c, p, data, redraw, review) {
  const note = el("span", { class: "form-note", role: "status" });
  const asks = sameName(c.by, data.me) ? "You ask" : `${c.by} asks`;
  const parts = c.remove ? [el("section", { class: "change" },
    el("div", { class: "change-head" }, el("h4", { class: "change-label", text: "Delete it" })),
    el("p", { class: "rule-text", text: `${asks} to delete it for every player. An admin can restore it later, with its steps, votes and comments.` }))]
    : Object.keys(c.fields).map((k) => {
    const before = c.before[k], after = c.fields[k];
    const view = k === "status"
      ? el("p", { class: "status-change" }, el("span", { class: `plan-status ${before}`, text: PLAN_STATUS[before] }), " → ",
        el("span", { class: `plan-status ${after}`, text: PLAN_STATUS[after] }))
      : k === "category"
        ? el("p", { class: "status-change" }, el("span", { class: "plan-cat", text: categoryLabel(data, before) }), " → ",
          el("span", { class: "plan-cat", text: categoryLabel(data, after) }))
        : k === "steps" ? diffView(stepsText(before), stepsText(after), "text") : diffView(before || "", after || "", k);
    return el("section", { class: "change" },
      el("div", { class: "change-head" }, el("h4", { class: "change-label", text: data.fields[k] || k }),
        (c.stale || []).includes(k) ? el("span", { class: "change-tag warn", text: "Changed since this was sent" }) : null,
        view.size ? el("span", { class: "change-size", text: view.size }) : null),
      view);
  });
  const body = [
    el("div", { class: "rule-meta", text: `From ${sameName(c.by, data.me) ? "you" : c.by}, ${c.created.slice(0, 16)}${c.revised ? ` (changed ${c.revised.slice(0, 16)})` : ""}` }),
    c.why ? el("p", { class: "sugg-why", dir: "auto" }, el("span", { class: "sugg-why-label", text: "Why: " }), c.why) : null,
    el("div", { class: "changes" }, parts)];
  if (review) {
    const reply = el("input", { class: "reply-input", dir: "auto", maxlength: 300, placeholder: `A word back to ${c.by} (optional)`, "aria-label": "Your answer" });
    const decide = async (how) => {
      try {
        await api(`/api/plans/changes/${c.id}/${how}`, jsonBody("POST", { reply: reply.value }));
        state.loreNote = { text: how === "accept" ? `Accepted: “${p.title}” is ${c.remove ? `deleted. ${RESTORE_HINT}` : "changed for every player."}`
          : `Declined. ${c.by} sees your answer under Plans.` };
        refreshStatus();
        redraw();
      } catch (e) { note.textContent = e.message; note.classList.add("error"); }
    };
    return el("article", { class: "rule-card sugg pending" },
      el("div", { class: "rule-head" }, el("a", { class: "sugg-target", href: `#plans/${p.id}`, dir: "auto", text: p.title }),
        el("span", { class: "sugg-status pending", text: "Waiting" })),
      ...body,
      (c.stale || []).length ? el("p", { class: "note waiting", text: "The plan changed after this was sent: “Before” is the plan as it is now, so check this doesn't undo that." }) : null,
      el("div", { class: "sugg-actions" }, reply, el("div", { class: "form-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: () => decide("accept") }, "Accept"),
        el("button", { class: "btn", type: "button", onclick: () => decide("decline") }, "Decline"), note)));
  }
  const mine = sameName(c.by, data.me);
  const withdraw = async () => {
    try { await api(`/api/plans/changes/${c.id}`, { method: "DELETE" }); state.loreNote = { text: "Taken back." }; redraw(); }
    catch (e) { note.textContent = e.message; note.classList.add("error"); }
  };
  return el("details", { class: "plan-change", open: mine },
    el("summary", {}, c.remove ? `${asks} to delete it: waiting for an admin` : `${mine ? "Your change" : `${c.by}'s change`} is waiting for an admin`),
    ...body,
    mine ? el("div", { class: "form-actions" }, el("button", { class: "btn", type: "button", onclick: withdraw }, "Take it back"), note) : null);
}

function answeredCard(c, data) {
  const status = c.status === "accepted" ? "Accepted" : "Declined";
  const what = c.remove ? "request to delete it" : `change to ${listOf(Object.keys(c.fields).map((k) => (data.fields[k] || k).toLowerCase()))}`;
  const there = data.plans.some((p) => p.id === c.plan);
  return el("article", { class: `rule-card sugg ${c.status}` },
    el("div", { class: "rule-head" }, there ? el("a", { class: "sugg-target", href: `#plans/${c.plan}`, dir: "auto", text: c.title })
      : el("span", { class: "sugg-target", dir: "auto", text: c.title }),
      el("span", { class: `sugg-status ${c.status}`, text: status })),
    el("div", { class: "rule-meta", text: `${sameName(c.by, data.me) ? "Your" : `${c.by}'s`} ${what}, ${c.created.slice(0, 10)}` }),
    el("p", { class: "sugg-reply", dir: "auto", text: `${status} by ${c.decided_by} on ${c.decided.slice(0, 10)}${c.reply ? `: “${c.reply}”` : "."}`
      + (c.restored ? ` Restored by ${c.restored_by} on ${c.restored.slice(0, 10)}.` : "") }));
}

// A deleted plan, for whoever can bring it back: an admin, the guild's; its author, their own.
const RESTORE_HINT = "You can restore it under Deleted plans, at the bottom.";

function deletedCard(p, data, redraw) {
  const note = el("span", { class: "form-note", role: "status" });
  const restore = async () => {
    try {
      await api(`/api/plans/${p.id}/restore`, jsonBody("POST", {}));
      state.loreNote = { text: `“${p.title}” is back${p.guild ? " for every player" : ""}, as it was.` };
      if (p.guild) state.planFilter = planActive(p) ? "active" : p.status;
      refreshStatus();
      redraw();
    } catch (e) { note.textContent = e.message; note.classList.add("error"); }
  };
  const votes = Object.keys(p.votes || {}).length;
  const kept = [p.steps.length ? plural(p.steps.length, "step") : "", p.comments.length ? plural(p.comments.length, "comment") : "",
    votes ? plural(votes, "vote") : ""].filter(Boolean);
  const who = (n) => (sameName(n, data.me) ? "you" : n);
  const meta = `${p.guild ? "Posted" : "Written"} by ${who(p.by)}. Deleted by ${who(p.deleted_by)} on ${p.deleted.slice(0, 10)}`
    + `${p.deleted_asked_by ? `, as ${who(p.deleted_asked_by)} asked` : ""}.${kept.length ? ` Its ${listOf(kept)} come back with it.` : ""}`;
  return el("article", { class: `rule-card plan-card ${p.status}` },
    el("div", { class: "rule-head" }, el("span", { class: `plan-status ${p.status}`, text: PLAN_STATUS[p.status] }),
      el("span", { class: "change-tag", text: p.guild ? "Guild plan" : "Your plan" })),
    el("h3", { class: "plan-title", dir: "auto", text: p.title }),
    el("div", { class: "rule-foot" }, el("span", { class: "rule-meta", text: meta }),
      el("span", { class: "rule-actions" }, el("button", { type: "button", onclick: restore }, "Restore")), note));
}

// Who sees a plan: the whole guild (never the DM), only its author, or the people they pick (the DM too).
function shareChooser(data, { guild, share }, existing = false) {
  const group = "share-" + Math.random().toString(36).slice(2, 8);
  const chooser = { onchange: null };
  const picked = new Set(share.map((n) => n.toLowerCase()));
  const start = guild ? "guild" : share.length ? "some" : "me";
  const radio = (value, label, hint) => el("label", { class: "share-option" },
    el("input", { type: "radio", name: group, value, checked: start === value, onchange: () => update() }),
    el("span", {}, el("span", { class: "share-name", text: label }), hint ? el("span", { class: "share-hint", text: hint }) : null));
  const boxes = el("div", { class: "share-people" }, data.people.map((x) => el("label", { class: "share-person" },
    el("input", { type: "checkbox", value: x.name, checked: picked.has(x.name.toLowerCase()), onchange: () => update() }),
    el("span", { text: x.dm ? `${x.name} (DM)` : x.name }))));
  const warn = el("p", { class: "form-hint warn" });
  const node = el("fieldset", { class: "share-chooser" }, el("legend", { text: "Who sees it" }),
    radio("guild", "The whole guild", existing
      ? "Every player, never the DM. For good: an admin accepts changes to it, and it can't be private again."
      : "Every player, never the DM. For good: an admin accepts changes to it after it's posted, and it can't be private again."),
    radio("me", "Only me"),
    data.people.length ? radio("some", "Me and people I choose", "The DM too, if you pick them.") : null,
    boxes, warn);
  const mode = () => node.querySelector(`input[name="${group}"]:checked`).value;
  const chosen = () => [...boxes.querySelectorAll("input:checked")].map((b) => b.value);
  function update() {
    boxes.hidden = mode() !== "some";
    const dm = mode() === "some" && chosen().some((n) => data.people.find((x) => x.name === n && x.dm));
    warn.textContent = dm ? "The DM is one of them: they'll see this plan, its steps and its comments." : "";
    warn.hidden = !dm;
    if (chooser.onchange) chooser.onchange();
  }
  chooser.node = node;
  chooser.value = () => ({ guild: mode() === "guild", share: mode() === "some" ? chosen() : [] });
  update();
  return chooser;
}

// A new plan, or a change to one: straight in for its author (private) or an
// admin (guild); from any other player, a change for an admin to accept.
function planForm({ data, plan = null, audience = "guild", idea = null, onCancel, onDone }) {
  const pending = plan && plan.waiting.find((c) => !c.remove && sameName(c.by, data.me));
  const start = plan ? { outcome: "", category: "", ...plan, ...(pending ? pending.fields : {}) }
    : idea ? { title: idea.title, text: idea.why, status: "idea", steps: idea.steps.map((st) => ({ text: st.text, who: "" })), outcome: "",
      category: idea.category || "" }
      : { title: "", text: "", status: "idea", steps: [], outcome: "", category: "" };
  const review = Boolean(plan && plan.can_suggest);
  const note = el("span", { class: "form-note", role: "status" });
  const title = el("input", { name: "title", maxlength: 120, dir: "auto", value: start.title, placeholder: "Raid the cult's temple" });
  const text = el("textarea", { name: "text", rows: 5, dir: "auto", maxlength: 8000,
    placeholder: "What's the plan? Where and when, who does what, and what could go wrong." });
  text.value = start.text;
  const status = el("select", { name: "status" },
    Object.entries(PLAN_STATUS).map(([k, label]) => el("option", { value: k, selected: k === start.status }, label)));
  // once it's done, what came of it: what the AI's ideas build on (rag/plan_ideas.py)
  const outcome = el("textarea", { name: "outcome", rows: 3, dir: "auto", maxlength: 2000,
    placeholder: "What happened because of it: who you met, what you got, what went wrong." });
  outcome.value = start.outcome || "";
  const outcomeField = el("label", { class: "field" }, el("span", { text: "What came of it" }), outcome,
    el("span", { class: "form-hint", text: "Left empty, the AI's ideas read the recap of the next session instead." }));
  const showOutcome = () => { outcomeField.hidden = status.value !== "done"; };
  status.addEventListener("change", showOutcome);
  // what it's about: anyone sorts their own plans; a guild plan, whoever may sort the guild's
  const category = el("select", { name: "category" }, el("option", { value: "", selected: !start.category }, "Unsorted"),
    Object.entries(data.categories || {}).map(([k, label]) => el("option", { value: k, selected: k === start.category }, label)));
  const categoryField = el("label", { class: "field field-short" }, el("span", { text: "Category" }), category);
  const list = "plan-people-" + Math.random().toString(36).slice(2, 8);
  const people = [...data.people.filter((x) => !x.dm).map((x) => x.name), ...(data.me ? [data.me] : [])];
  const rows = el("ol", { class: "step-rows" });
  const addRow = (st = { text: "", who: "" }) => {
    // a line that grows: Shift+Enter starts a new one in the step, Enter alone sends the form, as in the other fields
    const t = el("textarea", { class: "step-input", rows: 1, dir: "auto", maxlength: 300, placeholder: "A step", "aria-label": "Step" });
    t.value = st.text;
    const grow = () => { t.style.height = "auto"; t.style.height = `${t.scrollHeight + 2}px`; };
    t.addEventListener("input", grow);
    t.addEventListener("keydown", (e) => {
      if (e.key !== "Enter" || e.shiftKey || e.isComposing) return;
      e.preventDefault();
      if (!send.disabled) form.requestSubmit();
    });
    requestAnimationFrame(() => { if (t.isConnected) grow(); });
    const li = el("li", { "data-id": st.id || "" }, t,
      el("input", { class: "step-who-input", dir: "auto", maxlength: 40, value: st.who, list, placeholder: "Who", "aria-label": "Who does it" }),
      el("button", { class: "step-remove", type: "button", title: "Remove this step", "aria-label": "Remove this step", onclick: () => li.remove() }, xIcon()));
    rows.append(li);
    return t;
  };
  start.steps.forEach((st) => addRow(st));
  const steps = () => [...rows.children].map((li) => ({ id: li.dataset.id || undefined,
    text: li.querySelector(".step-input").value, who: li.querySelector(".step-who-input").value })).filter((st) => st.text.trim());
  const share = plan || idea ? null : shareChooser(data, { guild: audience === "guild", share: [] });
  const why = review ? el("input", { name: "why", dir: "auto", maxlength: 300, value: pending ? pending.why : "",
    placeholder: "So the admin knows what changed and why" }) : null;
  const send = el("button", { class: "btn btn-primary", type: "submit" },
    idea ? (audience === "guild" ? "Post it to the guild" : "Keep it as my plan")
      : !plan ? "Post it to the guild" : review ? (pending ? "Update your suggestion" : "Send to an admin") : "Save");
  const heading = el("h3", { text: idea ? (audience === "guild" ? "Make it a guild plan" : "Make it your plan")
    : !plan ? "A new guild plan" : review ? `Suggest a change to “${plan.title}”` : `Change “${plan.title}”` });
  // who will see it, said again beside the button that saves it
  const seen = el("span", { class: "plan-for" + ((plan && plan.guild) || (idea && audience === "guild") ? " guild" : ""),
    text: plan ? seenBy(plan, data) : idea ? seenBy({ guild: audience === "guild", share: [], by: data.me }, data) : "" });
  const form = el("form", { class: "rule-form plan-form", onsubmit: async (e) => {
    e.preventDefault();
    if (!title.value.trim()) { title.focus(); note.textContent = "Give it a title."; return; }
    send.disabled = true;
    const body = { title: title.value, text: text.value, status: status.value, steps: steps(), outcome: status.value === "done" ? outcome.value : "",
      ...(categoryField.hidden ? {} : { category: category.value }) };
    try {
      if (idea) {
        const r = await api(`/api/plans/ideas/${idea.id}/post`, jsonBody("POST", { kind: audience === "guild" ? "guild" : "me",
          mode: idea.mode || "suggest", title: body.title, text: body.text, steps: body.steps,
          ...(categoryField.hidden ? {} : { category: body.category }) }));
        state.loreNote = { text: audience === "guild" ? "Posted: every player sees it now, as an idea, under Guild." : "Saved under Your plans: only you see it." };
        if (audience === "guild") state.planFilter = "active";
        revealPlan(r.plan);
      } else if (!plan) {
        const r = await api("/api/plans", jsonBody("POST", { ...body, ...share.value() }));
        state.loreNote = { text: r.plan.guild ? "Posted: every player sees it now, under Guild." : "Saved under Your plans." };
        if (r.plan.guild) state.planFilter = planActive(r.plan) ? "active" : r.plan.status;
        revealPlan(r.plan);
      } else {
        const r = await api(`/api/plans/${plan.id}`, jsonBody("PUT", { ...body, why: why ? why.value : "" }));
        state.loreNote = { text: r.change ? "Sent: it goes in once an admin accepts it. Until then everyone sees it waiting under the plan." : "Saved." };
        if (r.plan) revealPlan(r.plan);
      }
      refreshStatus();
      onDone();
    } catch (err) { note.textContent = err.message; note.classList.add("error"); send.disabled = false; }
  } },
  heading,
  review ? el("p", { class: "form-hint", text: pending
    ? "This replaces the change you already sent. An admin accepts it before it changes for everyone."
    : "An admin accepts it before it changes for everyone. Until then, everyone sees it waiting under the plan." }) : null,
  share ? share.node : null,
  el("label", { class: "field" }, el("span", { text: "Title" }), title),
  el("label", { class: "field" }, el("span", { text: "The plan" }), text),
  el("div", { class: "field" }, el("span", { text: "Steps" }), rows,
    el("button", { class: "btn step-add", type: "button", onclick: () => addRow().focus() }, "Add a step"),
    el("datalist", { id: list }, people.map((n) => el("option", { value: n })))),
  idea ? null : el("label", { class: "field field-short" }, el("span", { text: "Status" }), status),
  categoryField,
  idea ? null : outcomeField,
  why ? el("label", { class: "field" }, el("span", { text: "Why (optional)" }), why) : null,
  el("div", { class: "form-actions" }, send, el("button", { class: "btn", type: "button", onclick: onCancel }, "Cancel"), seen, note));
  form.dataset.audience = audience;
  showOutcome();
  const guildNow = () => (plan ? plan.guild : idea ? audience === "guild" : share.value().guild);
  const showCategory = () => { categoryField.hidden = guildNow() && !data.can_sort; };
  showCategory();
  if (share) {
    share.onchange = () => {
      showCategory();
      const v = share.value();
      send.textContent = v.guild ? "Post it to the guild" : "Save it";
      heading.textContent = v.guild ? "A new guild plan" : "A new plan of your own";
      seen.textContent = seenBy({ guild: v.guild, share: v.share, by: data.me }, data);
      seen.classList.toggle("guild", v.guild);
    };
    share.onchange();
  }
  requestAnimationFrame(() => title.focus());
  return form;
}

/* ------------------------------------------------------------ the AI's ideas */
// Plans the AI suggests, for the guild or for one's own character, from what the campaign left
// open (rag/plan_ideas.py). The asker's alone until they make one a plan; the DM never has them.

const IDEA_KINDS = [["guild", "For the guild"], ["me", "For your character"]];

async function fillIdeas(box, data, redraw) {
  let d;
  try { d = await api("/api/plans/ideas"); }
  catch (e) { box.replaceChildren(el("p", { class: "form-note error", text: e.message })); return; }
  if (!d.enabled || state.view.kind !== "plans") { box.replaceChildren(); return; }
  // kept across redraws, of the page too (a chip pressed, a vote): a draft half-written from an idea
  // (by idea id) and the goal being written, with whom it's for; and, here, an ask the server refused
  const keep = state.ideasKeep || (state.ideasKeep = { slots: new Map(), composer: null });
  Object.assign(d, { slots: keep.slots, errors: {}, composer: keep.composer, keep });
  const views = () => [d.guild, d.me, d.ask.guild, d.ask.me];
  const again = (view, kind, mode = "suggest") => { if (mode === "ask") d.ask[kind] = view; else d[kind] = view; draw(); };
  // the server asks the AI in the background (a minute, at worst): look every few seconds until it's done,
  // redrawing only when something changed
  let polling = false;
  d.poll = async () => {
    if (polling) return;
    polling = true;
    while (box.isConnected && views().some((v) => v.asking)) {
      await new Promise((r) => setTimeout(r, 3000));
      if (!box.isConnected) break;
      let n;
      try { n = await api("/api/plans/ideas"); } catch { continue; }      // a dropped connection: look again
      if (!n.enabled) break;
      const changed = JSON.stringify([n.left, n.guild, n.me, n.ask]) !== JSON.stringify([d.left, ...views().slice(0, 2), d.ask]);
      Object.assign(d, { left: n.left, guild: n.guild, me: n.me, ask: n.ask });
      if (changed) draw();
    }
    polling = false;
    refreshStatus();
  };
  const draw = () => {
    // a goal or a draft being typed keeps its focus, and where the cursor was, through the redraw
    const typing = document.activeElement && box.contains(document.activeElement) ? document.activeElement : null;
    const at = typing && "selectionStart" in typing ? [typing.selectionStart, typing.selectionEnd] : null;
    const asked = IDEA_KINDS.filter(([kind]) => { const v = d.ask[kind]; return v.made || v.asking || v.error || d.errors[`ask:${kind}`]; });
    box.replaceChildren(el("section", { class: "sugg-section ideas" },
      el("p", { class: "plan-who tab-who", text: "Only you see them until you make one a plan" }),
      askBox(d, data, again, draw),
      ...asked.map(([kind]) => ideaKind(kind, kind === "me" ? `You asked, for ${d.ask.me.character || "your character"}` : "You asked, for the guild",
        d, data, again, redraw, "ask")),
      el("h4", { class: "ideas-sub", text: "Or let it suggest, from what's open" }),
      el("p", { class: "form-hint ideas-what", text: "Gemini reads the last sessions' recaps, the facts the DM settled, the plans underway (their steps in order, and which are ticked), the plans you carried out "
        + "and what came of them, and the titles of dropped ones; for your character, where their story meets the campaign. "
        + "Never a plan underway or an idea, or its comments and votes." }),
      ...IDEA_KINDS.filter(([kind]) => kind === "guild" || d.me.ready !== "no_character")
        .map(([kind, label]) => ideaKind(kind, kind === "me" && d.me.character ? `For ${d.me.character}` : label, d, data, again, redraw))));
    if (typing && typing.isConnected) {
      typing.focus();
      if (at) typing.setSelectionRange(...at);
    }
  };
  draw();
  d.poll();                     // still asking from before they left the page
}

function ideaCost(d) {
  return d.left === null ? "One of your questions today (you have no limit)."
    : d.left > 0 ? `Uses 1 of your ${plural(d.left, "question")} left today.` : "You've no questions left today.";
}

// "We need 500 gold in 10 days: how?": a plan asked for, for the guild or for their character
function askBox(d, data, again, draw) {
  if (!d.composer) {
    const text = el("textarea", { class: "goal-input", rows: 2, dir: "auto", maxlength: d.max_goal,
      placeholder: "We need 500 gold in 10 days: how?", "aria-label": "What do you want a plan for?" });
    const count = el("span", { class: "goal-count", "aria-live": "polite" });
    const who = el("select", { class: "goal-who", "aria-label": "Who the plan is for" },
      el("option", { value: "guild" }, "For the guild"),
      d.ask.me.ready !== "no_character" ? el("option", { value: "me" }, `For ${d.ask.me.character || "your character"}`) : null);
    const counted = () => { count.textContent = `${text.value.length} / ${d.max_goal}`; };
    text.addEventListener("input", counted);
    who.addEventListener("change", () => d.keep.composer.redraw());
    counted();
    d.composer = d.keep.composer = { text, who, count };
  }
  d.composer.redraw = draw;                   // this page's, not the one it was made on
  const { text, who, count } = d.composer;
  const kind = who.value, v = d.ask[kind];
  const said = d.errors[`ask:${kind}`];
  const note = el("span", { class: "form-note" + (said ? " error" : ""), role: "status", text: said || "" });
  const go = el("button", { class: "btn btn-primary", type: "button", disabled: v.asking || v.ready !== "ok" || d.left === 0,
    onclick: async () => {
      const goal = text.value.trim();
      if (!goal) { text.focus(); note.textContent = "Write what you want a plan for first."; return; }
      go.disabled = true; go.textContent = "Thinking…"; d.errors[`ask:${kind}`] = "";
      try {
        const view = await api("/api/plans/ideas", jsonBody("POST", { kind, goal }));    // at once: the AI is asked meanwhile
        typedFrom.set(text, text.value);          // asked: nothing unsaved to warn of on leaving
        if (d.left) d.left -= 1;
        again(view, kind, "ask");
        d.poll();
      } catch (e) {
        d.errors[`ask:${kind}`] = e.message;
        try { d.left = (await api("/api/plans/ideas")).left; } catch { /* the count stays as it was */ }
        draw();
      }
      refreshStatus();
    } }, v.asking ? "Thinking…" : "Ask");
  return el("div", { class: "ask-box" },
    el("label", { class: "field" }, el("span", { class: "ask-label", text: "Ask for a plan" }), text),
    el("div", { class: "goal-row" }, who, go, count),
    el("p", { class: "form-hint", text: v.ready === "ok" ? `${ideaCost(d)} Only you see what you ask; Gemini reads it, with the `
      + "recaps, settled facts and NPC, place and item pages about it, and the plan you make may repeat it." : v.why_not }),
    note);
}

function ideaKind(kind, label, d, data, again, redraw, mode = "suggest") {
  const v = mode === "ask" ? d.ask[kind] : d[kind];
  const said = (mode === "ask" ? d.errors[`ask:${kind}`] : d.errors[kind]) || v.error;
  const note = el("span", { class: "form-note" + (said ? " error" : ""), role: "status",
    text: said || (v.asking ? "Gemini is thinking: up to a minute. You can leave the page; they'll be here." : "") });
  const ask = mode === "ask" ? null : el("button", { class: "btn" + (v.ideas.length ? "" : " btn-primary"), type: "button",
    disabled: v.asking || v.ready !== "ok" || d.left === 0,
    onclick: async () => {
      ask.disabled = true; ask.textContent = "Thinking…"; d.errors[kind] = "";
      try {
        const view = await api("/api/plans/ideas", jsonBody("POST", { kind }));     // at once: the AI is asked meanwhile
        if (d.left) d.left -= 1;
        again(view, kind);
        d.poll();
      } catch (e) {
        d.errors[kind] = e.message;
        try { d.left = (await api("/api/plans/ideas")).left; } catch { /* the count stays as it was */ }
        again(v, kind);
      }
      refreshStatus();
    } }, v.asking ? "Thinking…" : v.made ? "Suggest again" : "Suggest plans");
  // what they asked, back in the box above to change and ask again
  const goal = v.asking ? v.asking_goal || v.goal : v.goal;
  const reuse = mode === "ask" && goal && !v.asking && d.composer ? el("button", { class: "inline-btn", type: "button", onclick: () => {
    d.composer.text.value = goal; d.composer.who.value = kind; d.composer.text.dispatchEvent(new Event("input"));
    typedFrom.set(d.composer.text, goal);         // asked already: unsaved once it's changed
    again(v, kind, "ask");
    d.composer.text.focus();
  } }, "Change it and ask again") : null;
  const made = v.made && !v.asking ? `${mode === "ask" ? "Asked" : "Suggested"} ${v.made.slice(0, 16)}` + (v.left_out ? `; ${plural(v.left_out, "more idea")} left out, as `
    + "naming what the campaign doesn't have, or a number it doesn't give." : ".") : "";
  const gone = v.dismissed.length ? el("details", { class: "sugg-more" }, el("summary", {}, `Not for us (${v.dismissed.length})`),
    el("ul", { class: "ideas-gone" }, v.dismissed.map((i) => el("li", {}, el("span", { dir: "auto", text: i.title }),
      el("button", { class: "inline-btn", type: "button", onclick: async () => {
        try { again(await api(`/api/plans/ideas/${i.id}/dismiss`, jsonBody("POST", { kind, mode, undo: true })), kind, mode); }
        catch (e) { note.textContent = e.message; note.classList.add("error"); }
      } }, "Bring it back"))))) : null;
  const empty = mode === "ask" ? "Nothing in the campaign bears out a plan for this yet: try saying it another way, or naming who or where."
    : "Nothing new to suggest from what's open now.";
  return el("div", { class: "idea-kind" + (mode === "ask" ? " asked" : "") },
    el("div", { class: "idea-kind-head" }, el("h4", { text: label }),
      ask ? el("div", { class: "form-actions" }, ask,
        el("span", { class: "form-hint", text: v.ready === "ok" ? ideaCost(d) : v.why_not }), note) : note),
    mode === "ask" && goal ? el("p", { class: "goal-quote", dir: "auto" }, `“${goal}”`, reuse ? " " : null, reuse) : null,
    v.stale && v.made && !v.asking ? el("p", { class: "note waiting", text: mode === "ask"
      ? "The campaign has moved on since you asked: ask again for fresh ones."
      : "The campaign has moved on since these were suggested: suggest again for fresh ones." }) : null,
    made ? el("p", { class: "rule-meta", text: made }) : null,
    v.asking ? null : v.ideas.length ? el("div", { class: "rule-list" }, v.ideas.map((i) => ideaCard(i, kind, d, data, again, redraw, mode)))
      : v.made ? el("p", { class: "cards-empty", text: v.posted ? "Nothing left here: they're plans now." : empty }) : null,
    gone);
}

function ideaCard(i, kind, d, data, again, redraw, mode = "suggest") {
  const note = el("span", { class: "form-note", role: "status" });
  let slot = d.slots.get(i.id);                 // its draft, if one is open, as it was
  if (!slot) d.slots.set(i.id, slot = el("div", { class: "plan-slot" }));
  const audience = kind === "guild" ? "guild" : "me";
  const open = () => {
    if (slot.firstChild) { slot.replaceChildren(); return; }
    slot.append(planForm({ data, audience, idea: { ...i, mode }, onCancel: () => slot.replaceChildren(), onDone: redraw }));
  };
  const dismiss = async () => {
    try { again(await api(`/api/plans/ideas/${i.id}/dismiss`, jsonBody("POST", { kind, mode })), kind, mode); }
    catch (e) { note.textContent = e.message; note.classList.add("error"); }
  };
  const cats = data.categories || {};
  return el("article", { class: "rule-card plan-card idea-card" },
    el("div", { class: "rule-head" }, el("span", { class: "plan-status idea", text: "AI idea" }),
      i.category && cats[i.category] ? el("span", { class: "plan-cat", text: cats[i.category] }) : null,
      el("span", { class: "plan-for" + (kind === "guild" ? " guild" : ""), text: kind === "guild" ? "For the guild" : "For you" })),
    el("h3", { class: "plan-title", dir: "auto", text: i.title }),
    i.why ? el("p", { class: "rule-text", dir: "auto", text: i.why }) : null,
    el("ol", { class: "idea-steps" }, i.steps.map((st) => el("li", { dir: "auto", text: st.text }))),
    i.similar ? el("p", { class: "note waiting" }, "Like a plan you have: ", el("a", { href: `#plans/${i.similar.id}`, dir: "auto", text: i.similar.title })) : null,
    el("details", { class: "idea-sources" }, el("summary", {}, `Where it comes from (${i.sources.length})`),
      el("ul", {}, i.sources.map((src) => el("li", {},
        el("a", { href: src.link, class: "idea-source-label", text: src.label }), el("span", { dir: "auto", text: ` ${src.text}` }))))),
    el("div", { class: "rule-foot" }, el("span", { class: "rule-actions" },
      el("button", { type: "button", onclick: open }, kind === "guild" ? "Make it a guild plan" : "Make it my plan"),
      el("button", { type: "button", onclick: dismiss }, "Not for us")), note),
    slot);
}
