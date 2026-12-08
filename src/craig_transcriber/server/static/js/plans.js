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
    api("/api/plans/seen", { method: "POST" }).then(refreshStatus).catch(() => {});
  }
  const fresh = state.planNew || new Set();
  const redraw = () => renderPlans();
  const guild = data.plans.filter((p) => p.guild), mine = data.plans.filter((p) => !p.guild && p.mine);
  const shared = data.plans.filter((p) => !p.guild && !p.mine);
  const waiting = data.admin ? guild.flatMap((p) => p.waiting.map((c) => ({ c, p }))) : [];
  const filter = state.planFilter || "active";
  const shows = (p, k) => (k === "active" ? planActive(p) : p.status === k);
  const chips = guild.length ? el("div", { class: "cat-row" }, PLAN_FILTERS.map(([k, label]) =>
    el("button", { class: "cat-chip" + (filter === k ? " on" : ""), type: "button", "aria-pressed": String(filter === k),
      onclick: () => { state.planFilter = k; redraw(); } }, `${label} (${guild.filter((p) => shows(p, k)).length})`))) : null;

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
    el("h3", { class: "section-label" }, title, items.length ? el("span", { class: "label-meta", text: String(items.length) }) : null,
      who ? el("span", { class: "plan-who", text: who }) : null),
    tools,
    items.length ? el("div", { class: "rule-list" }, items) : typeof empty === "string" ? el("p", { class: "cards-empty", text: empty }) : empty);
  const emptyWith = (text, audience) => el("div", { class: "plan-empty" }, el("p", { class: "cards-empty", text }), startButton(audience));
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Plans" }),
      el("p", { class: "muted", text: data.player ? "The chats never read plans." : "Plans the players chose to share with you." })),
    takeLoreNote(),
    data.player ? el("div", { class: "plan-new" }, el("div", { class: "form-actions" }, startButton("guild", true), startButton("me")), slot) : null,
    waiting.length ? section("Changes waiting for you", "", waiting.map(({ c, p }) => changeCard(c, p, data, redraw, true)), "") : null,
    data.player ? section("Guild plans", "Every player, never the DM", guild.filter((p) => shows(p, filter)).map(card), guild.length
      ? `No ${filter === "active" ? "ideas or plans underway" : `${filter} plans`} right now.`
      : emptyWith("No guild plans yet.", "guild"), chips) : null,
    data.player ? section("Your plans", "Only you, or the people you choose", mine.map(card),
      emptyWith("No plans of your own yet.", "me")) : null,
    shared.length || !data.player ? section("Shared with you", "", shared.map(card), "Nothing has been shared with you yet.") : null,
    data.deleted.length ? el("details", { class: "sugg-more plans-deleted" },
      el("summary", {}, `Deleted plans (${data.deleted.length})`),
      el("div", { class: "rule-list" }, data.deleted.map((p) => deletedCard(p, data, redraw)))) : null,
    data.answered.length ? el("details", { class: "sugg-more plans-answered" },
      el("summary", {}, data.admin ? `Decided changes (${data.answered.length})` : `Your changes, answered (${data.answered.length})`),
      el("div", { class: "rule-list" }, data.answered.map((c) => answeredCard(c, data)))) : null));
  if (state.newPlan) { const audience = state.newPlan === "me" ? "me" : "guild"; state.newPlan = false; write(audience); }
  const at = target && document.getElementById(`plan-${target.id}`);
  if (at) { at.classList.add("current"); at.scrollIntoView({ block: "start" }); }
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
      el("span", { class: "plan-for" + (p.guild ? " guild" : ""), text: seenBy(p, data) }),
      fresh ? el("span", { class: "change-tag", text: "New for you" }) : null,
      progress ? el("span", { class: "plan-progress", text: progress }) : null),
    el("h3", { class: "plan-title", dir: "auto", text: p.title }),
    p.text ? el("p", { class: "rule-text", dir: "auto", text: p.text }) : null,
    steps,
    el("div", { class: "plan-votes" }, vote(true, "I'm in", backers.length), vote(false, "I'm against", against.length),
      sides ? el("span", { class: "plan-sides", text: sides }) : null),
    p.waiting.length ? el("div", { class: "plan-waiting" }, p.waiting.map((c) => data.admin
      ? el("p", { class: "note waiting", text: c.remove ? `${c.by} asks to delete it: that's waiting for you, at the top of the page.`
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
function planForm({ data, plan = null, audience = "guild", onCancel, onDone }) {
  const pending = plan && plan.waiting.find((c) => !c.remove && sameName(c.by, data.me));
  const start = plan ? { ...plan, ...(pending ? pending.fields : {}) } : { title: "", text: "", status: "idea", steps: [] };
  const review = Boolean(plan && plan.can_suggest);
  const note = el("span", { class: "form-note", role: "status" });
  const title = el("input", { name: "title", maxlength: 120, dir: "auto", value: start.title, placeholder: "Raid the cult's temple" });
  const text = el("textarea", { name: "text", rows: 5, dir: "auto", maxlength: 8000,
    placeholder: "What's the plan? Where and when, who does what, and what could go wrong." });
  text.value = start.text;
  const status = el("select", { name: "status" },
    Object.entries(PLAN_STATUS).map(([k, label]) => el("option", { value: k, selected: k === start.status }, label)));
  const list = "plan-people-" + Math.random().toString(36).slice(2, 8);
  const people = [...data.people.filter((x) => !x.dm).map((x) => x.name), ...(data.me ? [data.me] : [])];
  const rows = el("ol", { class: "step-rows" });
  const addRow = (st = { text: "", who: "" }) => {
    const t = el("input", { class: "step-input", dir: "auto", maxlength: 300, value: st.text, placeholder: "A step", "aria-label": "Step" });
    const li = el("li", { "data-id": st.id || "" }, t,
      el("input", { class: "step-who-input", dir: "auto", maxlength: 40, value: st.who, list, placeholder: "Who", "aria-label": "Who does it" }),
      el("button", { class: "step-remove", type: "button", title: "Remove this step", "aria-label": "Remove this step", onclick: () => li.remove() }, xIcon()));
    rows.append(li);
    return t;
  };
  start.steps.forEach((st) => addRow(st));
  const steps = () => [...rows.children].map((li) => ({ id: li.dataset.id || undefined,
    text: li.querySelector(".step-input").value, who: li.querySelector(".step-who-input").value })).filter((st) => st.text.trim());
  const share = plan ? null : shareChooser(data, { guild: audience === "guild", share: [] });
  const why = review ? el("input", { name: "why", dir: "auto", maxlength: 300, value: pending ? pending.why : "",
    placeholder: "So the admin knows what changed and why" }) : null;
  const send = el("button", { class: "btn btn-primary", type: "submit" },
    !plan ? "Post it to the guild" : review ? (pending ? "Update your suggestion" : "Send to an admin") : "Save");
  const heading = el("h3", { text: !plan ? "A new guild plan" : review ? `Suggest a change to “${plan.title}”` : `Change “${plan.title}”` });
  // who will see it, said again beside the button that saves it
  const seen = el("span", { class: "plan-for" + (plan && plan.guild ? " guild" : ""), text: plan ? seenBy(plan, data) : "" });
  const form = el("form", { class: "rule-form plan-form", onsubmit: async (e) => {
    e.preventDefault();
    if (!title.value.trim()) { title.focus(); note.textContent = "Give it a title."; return; }
    send.disabled = true;
    const body = { title: title.value, text: text.value, status: status.value, steps: steps() };
    try {
      if (!plan) {
        const r = await api("/api/plans", jsonBody("POST", { ...body, ...share.value() }));
        state.loreNote = { text: r.plan.guild ? "Posted: every player sees it now." : "Saved under Your plans." };
        if (r.plan.guild) state.planFilter = planActive(r.plan) ? "active" : r.plan.status;
      } else {
        const r = await api(`/api/plans/${plan.id}`, jsonBody("PUT", { ...body, why: why ? why.value : "" }));
        state.loreNote = { text: r.change ? "Sent: it goes in once an admin accepts it. Until then everyone sees it waiting under the plan." : "Saved." };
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
  el("label", { class: "field field-short" }, el("span", { text: "Status" }), status),
  why ? el("label", { class: "field" }, el("span", { text: "Why (optional)" }), why) : null,
  el("div", { class: "form-actions" }, send, el("button", { class: "btn", type: "button", onclick: onCancel }, "Cancel"), seen, note));
  form.dataset.audience = audience;
  if (share) {
    share.onchange = () => {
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

function plansRoom() {
  const d = state.plans;
  if (!d || !planOpen()) return null;
  const item = (p) => el("li", {}, el("a", { href: `#plans/${p.id}` },
    el("span", { class: "shelf-title", dir: "auto", text: p.title }),
    el("span", { class: "shelf-sub", text: [PLAN_STATUS[p.status], planProgress(p)].filter(Boolean).join(" · ") })));
  if (!d.player) {
    return d.plans.length ? room("Plans shared with you", el("a", { class: "room-link", href: "#plans" }, "Open"),
      el("div", { class: "room-body" }, el("ul", { class: "shelf-list" }, d.plans.slice(0, 4).map(item)))) : null;
  }
  const guild = d.plans.filter((p) => p.guild), active = guild.filter(planActive);
  return room("Guild plans", guild.length ? el("a", { class: "room-link", href: "#plans" }, `All ${guild.length}`) : null,
    el("div", { class: "room-body" },
      active.length ? el("ul", { class: "shelf-list" }, active.slice(0, 4).map(item))
        : el("p", { class: "room-empty", text: "Nothing planned yet. Every player sees the guild's plans; the DM never does." }),
      el("button", { class: "btn", type: "button", onclick: () => { state.newPlan = "guild"; navigate("plans"); } }, "New guild plan")));
}
