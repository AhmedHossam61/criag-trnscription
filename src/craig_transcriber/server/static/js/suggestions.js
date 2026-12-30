"use strict";

/* Suggestions. */

/* ------------------------------------------------------------ suggestions */

const KIND_PLURAL = { character: "Characters", npc: "NPCs", note: "Places and items" };

// #suggestions: the queue for admins and the DM, or what you've sent and the answers.
async function renderSuggestions() {
  pageTitle("Suggestions");
  const box = $("#profile");
  let data;
  try { data = await api("/api/lore/suggestions"); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "suggestions") return;
  const review = data.can_review, all = data.suggestions;
  const pending = all.filter((s) => s.status === "pending" && (review || s.mine));
  const others = review ? [] : all.filter((s) => s.status === "pending" && !s.mine);
  const decided = all.filter((s) => s.status !== "pending");
  const kinds = Object.keys(KIND_PLURAL).filter((k) => pending.some((s) => s.kind === k));
  if (!kinds.includes(state.suggKind)) state.suggKind = "";
  const filter = review && kinds.length > 1 ? el("div", { class: "cat-row" }, ["", ...kinds].map((k) => {
    const n = k ? pending.filter((s) => s.kind === k).length : pending.length;
    return el("button", { class: "cat-chip" + (state.suggKind === k ? " on" : ""), type: "button", "aria-pressed": String(state.suggKind === k),
      onclick: () => { state.suggKind = k; renderSuggestions(); } }, `${k ? KIND_PLURAL[k] : "Everything"} (${n})`);
  })) : null;
  // a player's lot at once: what needs a second look stays
  const authors = new Map();
  for (const s of review ? pending : []) authors.set(s.by, [...(authors.get(s.by) || []), s]);
  const lots = [...authors].filter(([, items]) => items.length > 1 && items.some((s) => !s.look)).map(([by, items]) => {
    const clean = items.filter((s) => !s.look).length;
    return confirmButton(el("button", { class: "btn", type: "button", title: clean < items.length
      ? `${items.length - clean} of them ${items.length - clean === 1 ? "needs" : "need"} a look first (another change to the same thing, a change since, or someone who remembers it differently), so ${items.length - clean === 1 ? "it stays" : "they stay"}`
      : null }, clean < items.length ? `Accept ${clean} of ${by || "their"}'s ${items.length}` : `Accept all ${items.length} from ${by || "them"}`),
    "Accept them", async () => {
      try {
        const r = await api("/api/lore/suggestions/accept-all", jsonBody("POST", { by }));
        state.loreNote = { text: `Accepted ${plural(r.accepted.length, "suggestion")} from ${by}.`
          + (r.skipped.length ? ` ${plural(r.skipped.length, "suggestion")} stayed: ${r.skipped.length === 1 ? "it needs" : "they need"} a look first.` : "")
          + (r.indexed === false ? ` ${r.note}` : "") };
      } catch (e) { state.loreNote = { text: e.message, error: true }; }
      loadParty.reset(); loadNpcs.reset(); loadLore.reset(); loadFocusOptions.reset();
      refreshStatus();
      renderSuggestions();
    });
  });
  const tools = pending.length ? el("div", { class: "queue-tools" }, filter, lots.length ? el("div", { class: "form-actions" }, lots) : null,
    el("p", { class: "keys-hint", text: "Keys: J and K move between suggestions; A accepts, D declines, W changes the wording, C checks it against the sessions." })) : null;
  const section = (title, items, empty, tools = null) => el("section", { class: "sugg-section" },
    el("h3", { class: "section-label" }, title, items.length ? el("span", { class: "label-meta", text: String(items.length) }) : null),
    tools,
    items.length ? el("div", { class: "rule-list" }, items.map((s) => suggestionCard(s, data.fields, review, all)))
      : el("p", { class: "muted note", text: empty }));
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Suggestions" }),
      el("p", { class: "muted", text: review
        ? "What the players want to add or change, next to what is there now. Nothing reaches the archive until you accept it, and then the chats can find it at once. You can change the wording, take only some parts, or merge two that change the same thing."
        : "What you've sent and what an admin or the DM answered, and what the others have waiting. Accepted changes are in the archive, and the chats can find them." })),
    takeLoreNote(),
    section(review ? "Waiting for you" : "Waiting for review", pending.filter((s) => !state.suggKind || s.kind === state.suggKind), review
      ? "Nothing is waiting. When someone suggests a change, it shows here and on Home."
      : "Nothing of yours is waiting.", review ? tools : null),
    review ? null : section("From the others", others,
      "Nobody else has anything waiting. When they do, it shows here: say if you remember it the same way, and whoever reviews it sees that."),
    section(review ? "Decided" : "Answered", decided.slice(0, 60), review
      ? "Nothing decided yet."
      : "No answers yet. When an admin or the DM accepts or declines something you sent, it shows here and on Home."),
    review ? null : el("p", { class: "muted small", text: "To suggest a change, use the pencil beside any part of a character's page, “Suggest a change” on an NPC's page, or the button on a place's or an item's card." })));
  if (!review && decided.some((s) => !s.seen)) api("/api/lore/suggestions/seen", { method: "POST" }).then(refreshStatus, () => {});
}

// --- before and after, word by word

// Words and marks, each with the space after it, so spaces never decide what lines up.
const WORD = /[\p{L}\p{M}\p{N}_'’-]+\s*|[^\s\p{L}\p{M}\p{N}_'’-]\s*|\s+/gu;
const wordTokens = (text) => (text || "").match(WORD) || [];

// [op, token] pairs: "=" kept (as [op, a's, b's], which differ at most in the
// space after), "-" taken out of a, "+" put into b. What both start and end with
// is set aside first, so an edit to one sentence of a long backstory compares only the middle.
const sameWord = (x, y) => x === y || x.trimEnd() === y.trimEnd();
function diffTokens(a, b) {
  let lo = 0, endA = a.length, endB = b.length;
  while (lo < endA && lo < endB && sameWord(a[lo], b[lo])) lo++;
  while (endA > lo && endB > lo && sameWord(a[endA - 1], b[endB - 1])) { endA--; endB--; }
  const n = endA - lo, m = endB - lo, middle = [];
  if (n * m > 2_000_000) {        // too long to compare word by word: the middle all changed
    for (let i = lo; i < endA; i++) middle.push(["-", a[i]]);
    for (let j = lo; j < endB; j++) middle.push(["+", b[j]]);
  } else {
    const w = m + 1, common = new Uint32Array((n + 1) * w);
    for (let i = n - 1; i >= 0; i--) for (let j = m - 1; j >= 0; j--) {
      common[i * w + j] = sameWord(a[lo + i], b[lo + j]) ? common[(i + 1) * w + j + 1] + 1 : Math.max(common[(i + 1) * w + j], common[i * w + j + 1]);
    }
    let i = 0, j = 0;
    while (i < n && j < m) {
      if (sameWord(a[lo + i], b[lo + j])) { middle.push(["=", a[lo + i], b[lo + j]]); i++; j++; }
      else if (common[(i + 1) * w + j] >= common[i * w + j + 1]) middle.push(["-", a[lo + i++]]);
      else middle.push(["+", b[lo + j++]]);
    }
    while (i < n) middle.push(["-", a[lo + i++]]);
    while (j < m) middle.push(["+", b[lo + j++]]);
  }
  const kept = (from, to, at) => a.slice(from, to).map((t, n) => ["=", t, b[at + n]]);
  return [...kept(0, lo, 0), ...middle, ...kept(endA, a.length, endB)];
}

// Runs of kept, taken-out and put-in text. A lone space between two changes counts
// as changed, so "the red cloak" -> "a blue hood" reads as one change, not three.
function diffRuns(before, after) {
  const ops = diffTokens(wordTokens(before), wordTokens(after)), runs = [];
  const push = (op, text, was = text) => {
    const last = runs[runs.length - 1], prev = runs[runs.length - 2];
    if (last && last.op === op) { last.text += text; last.was += was; }
    else if (op === "-" && last && last.op === "+" && prev && prev.op === "-") prev.text += text;
    else runs.push({ op, text, was });
  };
  ops.forEach(([op, t, b], i) => {
    if (op === "=" && !t.trim() && i && ops[i - 1][0] !== "=" && ops[i + 1] && ops[i + 1][0] !== "=") { push("-", t); push("+", b); }
    else if (op === "=") push(op, b, t);
    else push(op, t);
  });
  return runs;   // "=" runs: `was` as it read before, `text` as it reads after
}

// Kept text, shortened when long: a dozen words either side of a change, and a
// button for the rest (it opens the rest everywhere in `box`).
const LONG_SAME = 40, KEEP = 12;
function sameText(text, first, last, box) {
  const bits = text.split(/(\s+)/);
  const head = first ? 0 : KEEP * 2, tail = last ? bits.length : bits.length - KEEP * 2;
  if (bits.length / 2 <= LONG_SAME || tail - head < 12) return () => [text];
  const middle = bits.slice(head, tail).join(""), hidden = middle.split(/\s+/).filter(Boolean).length;
  return () => [bits.slice(0, head).join(""),
    el("button", { class: "diff-gap", type: "button", title: "Show the whole text", onclick: () => box.classList.add("full") }, `… ${plural(hidden, "word")} the same …`),
    el("span", { class: "diff-same", text: middle }), bits.slice(tail).join("")];
}

const countWords = (text) => (text.match(/[\p{L}\p{N}]+/gu) || []).length;

// One part of a suggestion: Before and After side by side (one above the other
// when narrow); what went out struck through, what came in marked.
function diffView(before, after, key) {
  const box = el("div", { class: "diff" });
  const beforeText = el("div", { class: "diff-text", dir: "auto" }), afterText = el("div", { class: "diff-text", dir: "auto" });
  let put = 0, out = 0;
  if (!before) { beforeText.append(el("em", { class: "diff-none", text: "Nothing written yet" })); afterText.append(after); put = countWords(after); }
  else if (!after) { beforeText.append(before); afterText.append(el("em", { class: "diff-none", text: "Taken out" })); out = countWords(before); }
  else {
    const runs = diffRuns(before, after);
    runs.forEach((r, i) => {
      if (r.op === "-") { beforeText.append(el("del", { text: r.text })); out += countWords(r.text); }
      else if (r.op === "+") { afterText.append(el("ins", { text: r.text })); put += countWords(r.text); }
      else {
        beforeText.append(...sameText(r.was, i === 0, i === runs.length - 1, box)());
        afterText.append(...sameText(r.text, i === 0, i === runs.length - 1, box)());
      }
    });
  }
  box.append(el("div", { class: "diff-side diff-before" }, el("span", { class: "diff-tag", text: "Before" }), beforeText),
    el("div", { class: "diff-side diff-after", "data-key": key }, el("span", { class: "diff-tag", text: "After" }), afterText));
  box.size = [put && `${plural(put, "word")} in`, out && `${plural(out, "word")} out`].filter(Boolean).join(", ");
  return box;
}

// The same in one column, for comparing versions while merging.
function inlineDiff(before, after, box) {
  const text = el("div", { class: "diff-text", dir: "auto" });
  if (before === after) { text.append(el("em", { class: "diff-none", text: "No change" })); return text; }
  const runs = diffRuns(before, after);
  runs.forEach((r, i) => text.append(...(r.op === "-" ? [el("del", { text: r.text })] : r.op === "+" ? [el("ins", { text: r.text })]
    : sameText(r.text, i === 0, i === runs.length - 1, box)())));
  return text;
}

// Two changes to the same text put together, when they change different words;
// null when they change the same ones and someone has to choose.
function merge3(base, a, b) {
  const words = wordTokens(base);
  const changes = (text) => {
    const found = [];
    let at = 0, cur = null;
    for (const [op, t, b] of diffTokens(words, wordTokens(text))) {
      if (op === "=" && b === t) { if (cur) found.push(cur); cur = null; at++; continue; }
      if (!cur) cur = { start: at, end: at, text: "" };
      if (op === "=") { cur.end = ++at; cur.text += b; }      // the same word, with its space changed
      else if (op === "-") cur.end = ++at;
      else cur.text += t;
    }
    if (cur) found.push(cur);
    return found;
  };
  const all = [...changes(a), ...changes(b)].sort((x, y) => x.start - y.start || x.end - y.end);
  let out = "", at = 0, prev = null;
  for (const c of all) {
    if (prev && c.start === prev.start && c.end === prev.end && c.text === prev.text) continue;   // both made the same change
    if (c.start < at || (prev && c.start === prev.start)) return null;
    out += words.slice(at, c.start).join("") + c.text;
    at = c.end;
    prev = c;
  }
  return out + words.slice(at).join("");
}

// What accepting it changes, and what to check first.
function effectsBox(effects) {
  const group = (title, items, warn) => items.length ? el("div", { class: "effects-group" + (warn ? " warn" : "") },
    el("h4", { text: title }), el("ul", {}, items.map((e) => el("li", { dir: "auto", text: e.text })))) : null;
  return el("div", { class: "effects" },
    group("This will affect", effects.filter((e) => !e.warn), false),
    group("Check first", effects.filter((e) => e.warn), true));
}

function suggestionCard(s, fields, review, all) {
  const labels = fields[s.kind] || {};
  const pending = s.status === "pending";
  const link = s.kind === "character" ? `#${s.target}` : s.kind === "npc" ? (s.target ? `#npcs/${s.target}` : "#npcs")
    : isItem(s.fields) || itemNote(s.target) ? "#items" : "#places";
  const name = s.target ? s.target_name : `New ${(s.fields.topic || KIND_NAME[s.kind]).toLowerCase()}: ${s.target_name}`;
  const final = s.accepted_fields || null;          // what went in, when it isn't what was sent
  const keys = Object.keys(labels).filter((k) => k in s.fields || (final && k in final));
  const changes = el("div", { class: "changes" }, keys.map((k) => {
    const sent = k in s.fields, left = Boolean(final) && !(k in final);
    const after = final && k in final ? final[k] : s.fields[k];
    // waiting, it is compared with what is there now: that is what accepting replaces
    const before = pending ? (s.now || {})[k] || "" : s.before[k] || "";
    const tags = [];
    if (left) tags.push("Left out");
    else if (!sent) tags.push(`From ${(s.merged_with && s.merged_with.by) || "the other"}'s suggestion`);
    else if (final && after !== s.fields[k]) tags.push(s.merged_with ? "Merged" : "Reworded when accepted");
    if (pending && (s.stale || []).includes(k)) tags.push("Changed since it was sent");
    const diff = diffView(before, left ? s.fields[k] : after, k);
    return el("section", { class: "change" + (left ? " left-out" : ""), "data-key": k },
      el("div", { class: "change-head" },
        el("h4", { class: "change-label", text: labels[k] || k }),
        tags.map((t) => el("span", { class: "change-tag" + (t.startsWith("Changed") ? " warn" : ""), text: t })),
        diff.size ? el("span", { class: "change-size", text: diff.size }) : null),
      diff);
  }));
  const status = { pending: "Waiting", accepted: "Accepted", declined: "Declined" }[s.status];
  const fresh = !review && !pending && !s.seen;
  const card = el("article", { class: `rule-card sugg ${s.status}` + (fresh ? " fresh" : "") },
    el("div", { class: "rule-head" },
      el("span", { class: `rule-kind ${s.kind === "character" ? "ruling" : "house"}`, text: KIND_NAME[s.kind] }),
      el("a", { class: "sugg-target", href: link, dir: "auto", text: name }),
      el("span", { class: `sugg-status ${s.status}`, text: status })),
    el("div", { class: "rule-meta", text: `${s.by ? `From ${s.by}` : "From this computer"}, ${s.created}${s.revised ? ` (changed ${s.revised})` : ""}` }),
    s.source ? el("p", { class: "sugg-why", dir: "auto" }, el("span", { class: "sugg-why-label", text: "Why: " }), s.source) : null,
    pending ? changes : el("details", { class: "sugg-more", open: fresh }, el("summary", {}, `See the change (${plural(keys.length, "part")})`), changes),
    pending && s.effects && s.effects.length ? effectsBox(s.effects) : null,
    pending ? reactionsLine(s) : null,
    pending ? null : el("p", { class: "sugg-reply", dir: "auto", text: `${status} by ${s.decided_by || "a reviewer"} on ${s.decided.slice(0, 10)}`
      + `${s.merged_with ? `, merged with ${s.merged_with.by || "another"}'s suggestion` : ""}${s.reply ? `: “${s.reply}”` : "."}`
      + `${s.undone ? ` Undone by ${s.undone.by} on ${s.undone.when.slice(0, 10)}.` : ""}` }));
  if (pending) card.append(review ? reviewActions(s, card, labels, all) : s.mine ? yourActions(s, card) : reactionBar(s));
  else if (review && s.status === "accepted" && s.change && !s.undone && !s.new) card.append(undoRow(s));
  return card;
}

// What the others said: they remember it the same way, or differently.
function reactionsLine(s) {
  const all = Object.values(s.reactions || {});
  if (!all.length) return null;
  // said before the sender changed it: it may not hold for what it says now
  const earlier = (r) => (s.revised && r.when < s.revised ? " (before it was changed)" : "");
  const same = all.filter((r) => r.agree), differ = all.filter((r) => !r.agree);
  return el("div", { class: "reactions" },
    same.length ? el("p", { class: "agree", text: `${listOf(same.map((r) => r.by + earlier(r)))} ${same.length === 1 ? "remembers" : "remember"} it the same way.` }) : null,
    differ.map((r) => el("p", { class: "differ", dir: "auto", text: `${r.by} remembers it differently${earlier(r)}${r.note ? `: “${r.note}”` : "."}` })));
}

// Someone else's, still waiting: say whether you remember it the same way.
function reactionBar(s) {
  const mine = s.your_reaction;
  const note = el("span", { class: "form-note", role: "status" });
  const send = async (agree, text = "") => {
    try {
      await api(`/api/lore/suggestions/${encodeURIComponent(s.id)}/react`, jsonBody("PUT", { agree, note: text }));
      renderSuggestions();
    } catch (e) { note.textContent = e.message; note.classList.add("error"); }
  };
  const why = el("input", { class: "reply-input", dir: "auto", maxlength: 300, value: mine && !mine.agree ? mine.note : "",
    placeholder: "What do you remember? Which session? (optional)", "aria-label": "What you remember" });
  const differ = el("div", { class: "form-actions differ-row", hidden: !(mine && !mine.agree) }, why,
    el("button", { class: "btn btn-primary", type: "button", onclick: () => send(false, why.value) }, mine && !mine.agree ? "Save" : "Tell them"));
  const toggle = (agree, label) => el("button", { class: "btn" + (mine && mine.agree === agree ? " on" : ""), type: "button",
    "aria-pressed": String(Boolean(mine && mine.agree === agree)), onclick: () => {
      if (mine && mine.agree === agree) send(null);
      else if (agree) send(true);
      else { differ.hidden = false; why.focus(); }
    } }, label);
  return el("div", { class: "sugg-actions" },
    el("div", { class: "form-actions" }, toggle(true, "I remember it too"), toggle(false, "I remember it differently"), note), differ);
}

function undoRow(s) {
  const note = el("span", { class: "form-note", role: "status" });
  return el("div", { class: "form-actions" }, confirmButton(el("button", { class: "btn", type: "button" }, "Undo"), "Undo it", async () => {
    try {
      const r = await api(`/api/lore/history/${encodeURIComponent(s.change)}/undo`, { method: "POST" });
      state.loreNote = { text: r.indexed === false ? r.note : "Undone: what it replaced is back, and the chats read it now." };
      loadParty.reset(); loadNpcs.reset(); loadLore.reset(); loadFocusOptions.reset();
      renderSuggestions();
    } catch (e) { note.textContent = e.message; note.classList.add("error"); }
  }), note);
}

const VERDICT = { supported: "Matches", contradicted: "Contradicted", "not found": "Not in the sessions" };

// What the session transcripts say about it, claim by claim (the language model reads them).
function checkBox(s) {
  const box = el("div", { class: "check" });
  const draw = (c) => {
    const changed = JSON.stringify(c.fields) !== JSON.stringify(s.fields);
    box.replaceChildren(...[
      el("div", { class: "check-head" }, el("h4", { text: "What the sessions say" }),
        el("span", { class: "rule-meta", text: [c.model && `by ${c.model}`, c.when].filter(Boolean).join(", ") }),
        el("button", { class: "inline-btn", type: "button", onclick: run }, "Check again")),
      changed ? el("p", { class: "change-tag warn", text: "It changed after this check" }) : null,
      c.summary ? el("p", { class: "check-summary", dir: "auto", text: c.summary }) : null,
      c.claims.length ? el("ul", { class: "claims" }, c.claims.map((cl) => el("li", { class: `claim ${cl.verdict.replace(" ", "-")}` },
        el("span", { class: "verdict", text: VERDICT[cl.verdict] || cl.verdict }),
        el("div", {},
          el("p", { dir: "auto", text: cl.claim }),
          cl.why ? el("p", { class: "muted small", dir: "auto", text: cl.why }) : null,
          cl.moment ? el("button", { class: "link-btn", type: "button", onclick: () => showMoment({ session: cl.moment.session, at: cl.moment.at, title: s.target_name }, null) },
            `Show the moment: ${cl.moment.where}`) : null)))) : null].filter(Boolean));
  };
  async function run() {
    box.replaceChildren(el("p", { class: "muted small", role: "status", text: "Reading the sessions…" }));
    try { s.check = await api(`/api/lore/suggestions/${encodeURIComponent(s.id)}/check`, { method: "POST" }); draw(s.check); }
    catch (e) {
      box.replaceChildren(el("p", { class: "note error", text: e.message }),
        el("button", { class: "btn", type: "button", onclick: run }, "Try again"));
    }
  }
  if (s.check) draw(s.check);
  else box.append(el("button", { class: "btn", type: "button", title: state.status && state.status.llm ? `Asks ${state.status.llm}` : null, onclick: run }, "Check against the sessions"));
  return box;
}

// Reviewing from the keyboard: J/K move, A accept, D decline, W wording, C check.
document.addEventListener("keydown", (e) => {
  if (state.view.kind !== "suggestions" || !reviewer() || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.target.closest && e.target.closest("input, textarea, select, [contenteditable]")) return;
  const cards = [...document.querySelectorAll("#profile .sugg.pending")];
  if (!cards.length) return;
  const at = cards.findIndex((c) => c.classList.contains("current"));
  const key = e.key.toLowerCase();
  if (key === "j" || key === "k") {
    e.preventDefault();
    const next = cards[Math.min(cards.length - 1, Math.max(0, at < 0 ? 0 : at + (key === "j" ? 1 : -1)))];
    cards.forEach((c) => c.classList.toggle("current", c === next));
    next.tabIndex = -1;
    next.focus({ preventScroll: true });
    next.scrollIntoView({ block: "start", behavior: matchMedia("(prefers-reduced-motion: reduce)").matches ? "auto" : "smooth" });
    return;
  }
  const card = cards[at];
  const press = (start) => {
    const b = card && [...card.querySelectorAll("button")].find((x) => x.textContent.startsWith(start) && !x.disabled && x.offsetParent);
    if (b) { e.preventDefault(); b.click(); }
  };
  if (key === "a") press("Accept");
  else if (key === "d") press("Decline");
  else if (key === "w") press("Change the wording");
  else if (key === "c") press("Check");
});

function reviewActions(s, card, labels, all) {
  const note = el("span", { class: "form-note", role: "status" });
  const reply = el("input", { class: "reply-input", dir: "auto", maxlength: 500, "aria-label": `A word back to ${s.by || "them"}`,
    placeholder: `A word back to ${s.by || "them"} (optional): why, or what you changed` });
  const changes = card.querySelector(".changes"), parts = [...changes.querySelectorAll(".change")];
  const busy = (yes) => card.querySelectorAll("button, textarea, input:not(.reply-input)").forEach((b) => { b.disabled = yes; });
  let rewording = false;
  const kept = () => parts.filter((p) => !p.classList.contains("left-out"));
  const accept = el("button", { class: "btn btn-primary", type: "button", onclick: () => decide("accept") });
  const relabel = () => {
    const n = kept().length;
    accept.textContent = (rewording ? "Accept this version" : "Accept") + (n < parts.length ? ` (${n} of ${parts.length} parts)` : "");
    accept.disabled = !n;
  };
  // Something already there can be taken in part: the parts left out stay as they are.
  if (s.target && parts.length > 1) for (const p of parts) {
    const leave = el("button", { class: "inline-btn leave-btn", type: "button", "aria-pressed": "false" }, "Leave this out");
    leave.addEventListener("click", () => {
      const out = p.classList.toggle("left-out");
      leave.textContent = out ? "Put it back" : "Leave this out";
      leave.setAttribute("aria-pressed", String(out));
      relabel();
    });
    p.querySelector(".change-head").append(leave);
  }
  // The parts kept, in the reviewer's words where they changed them; null when that's just what was sent.
  const chosen = () => {
    const out = {};
    for (const p of kept()) { const box = p.querySelector("[data-field]"); out[p.dataset.key] = box ? box.value : s.fields[p.dataset.key]; }
    const same = Object.keys(out).length === parts.length && Object.entries(out).every(([k, v]) => v === s.fields[k]);
    return same ? null : out;
  };
  const decide = async (how, fields = how === "accept" ? chosen() : null, merge = "") => {
    busy(true);
    note.textContent = how === "accept" ? "Accepting and indexing…" : "Declining…";
    note.classList.remove("error");
    try {
      const res = await api(`/api/lore/suggestions/${encodeURIComponent(s.id)}/${how}`, jsonBody("POST", { reply: reply.value, fields, merge }));
      const other = merge && all.find((x) => x.id === merge);
      state.loreNote = how === "decline" ? { text: `Declined. ${s.by || "They"} will see your answer on their Home.` }
        : res.indexed === false ? { text: res.note }
        : other ? { text: `Merged and accepted. ${s.by || "One"} and ${other.by || "the other"} both see it on their Home, and the chats can find it now.` }
        : { text: `Accepted. It's on ${s.target_name ? `${s.target_name}'s page` : "its page"}, and the chats can find it now.` };
      loadParty.reset(); loadNpcs.reset(); loadLore.reset(); loadFocusOptions.reset();
      refreshStatus();
      renderSuggestions();
    } catch (err) { note.textContent = err.message; note.classList.add("error"); busy(false); }
  };
  const row = el("div", { class: "form-actions" });
  const plain = () => {
    rewording = false;
    relabel();
    row.replaceChildren(accept,
      el("button", { class: "btn", type: "button", onclick: reword }, "Change the wording first"),
      el("button", { class: "btn", type: "button", onclick: () => decide("decline") }, "Decline"),
      note);
  };
  // After turns into boxes; what's in them when accepted is what goes in.
  function reword() {
    rewording = true;
    for (const p of parts) {
      const k = p.dataset.key, value = s.fields[k];
      p.querySelector(".diff-after").replaceChildren(el("span", { class: "diff-tag", text: "As you accept it" }), LONG_FIELDS.has(k)
        ? el("textarea", { "data-field": k, dir: "auto", rows: Math.min(12, Math.max(3, Math.ceil(value.length / 70))), text: value })
        : el("input", { "data-field": k, dir: "auto", value }));
    }
    relabel();
    row.replaceChildren(accept, el("button", { class: "btn", type: "button", onclick: () => renderSuggestions() }, "Cancel"), note);
    toEnd(card.querySelector("[data-field]"));
  }

  // Two suggestions that change the same thing, or one whose text changed on the
  // site after it was sent: one text that keeps both. The AI drafts it, or you
  // write it, starting from both changes put together where they touch different words.
  const clashes = s.clashes || [], stale = s.stale || [];
  let offer = null;
  if (clashes.length || stale.length) {
    const pick = clashes.length > 1 ? el("select", { class: "merge-pick", "aria-label": "Merge it with" },
      clashes.map((o) => el("option", { value: o.id }, `${o.by || "Someone"}'s, ${o.created.slice(0, 10)}`))) : null;
    const other = () => (clashes.length ? (pick ? pick.value : clashes[0].id) : "");
    const llm = state.status && state.status.llm;
    offer = el("div", { class: "merge-offer" },
      el("p", { text: clashes.length > 1 ? "Merge it with one of the others, so no one's change is lost:"
        : clashes.length ? `Merge it with ${clashes[0].by || "the other"}'s, so neither change is lost:`
        : "Merge it with the change made since, so neither is lost:" }),
      el("div", { class: "form-actions" }, pick,
        el("button", { class: "btn", type: "button", title: llm ? `Asks ${llm}; you check it before accepting` : null, onclick: () => openMerge(other(), true) }, "Merge with AI"),
        el("button", { class: "btn", type: "button", onclick: () => openMerge(other(), false) }, "Merge by hand")));
  }

  async function openMerge(otherId, ai) {
    const o = otherId ? all.find((x) => x.id === otherId) : null;
    if (otherId && !o) return;
    const now = s.now || {};
    const keys = Object.keys(labels).filter((k) => k in s.fields || (o && k in o.fields));
    const status = el("div", { class: "merge-status", role: "status" });
    const editor = el("div", { class: "merge" },
      el("h4", { class: "merge-title", text: o ? `Merging with ${o.by || "the other"}'s suggestion` : "Merging with the change made since" }),
      status);
    for (const k of keys) {
      // each version as a change to what it started from
      const versions = o
        ? [o, s].sort((x, y) => x.created.localeCompare(y.created)).filter((v) => k in v.fields).map((v) => [`${v.by || "Someone"}'s version`, now[k] || "", v.fields[k]])
        : [...(stale.includes(k) ? [["Changed on the site since", s.before[k] || "", now[k] || ""]] : []),
          [s.by ? `${s.by}'s version` : "This suggestion", s.before[k] || "", s.fields[k]]];
      // both wrote it from nothing: both, one after the other, so nothing is lost
      const fresh = versions.length > 1 && LONG_FIELDS.has(k) && !versions[0][1] && !versions[1][1];
      let start = fresh ? `${versions[0][2]}

${versions[1][2]}`
        : versions.length > 1 ? merge3(versions[0][1], versions[0][2], versions[1][2]) : versions[0][2];
      const clean = start !== null;
      if (!clean) start = versions[versions.length - 1][2];
      const part = el("section", { class: "merge-part" }, el("h4", { class: "change-label", text: labels[k] }));
      const box = LONG_FIELDS.has(k)
        ? el("textarea", { "data-merge": k, dir: "auto", rows: Math.min(14, Math.max(3, Math.ceil(start.length / 70))), text: start })
        : el("input", { "data-merge": k, dir: "auto", value: start });
      part.append(el("div", { class: "merge-versions" }, versions.map(([who, from, text]) => el("div", { class: "merge-version" },
          el("span", { class: "diff-tag", text: who }), inlineDiff(from, text, part)))),
        el("label", { class: "merge-result" }, el("span", { class: "diff-tag", text: "Merged" }), box,
          versions.length > 1 ? el("span", { class: "merge-hint" + (clean && !fresh ? "" : " warn"), text: fresh
            ? "Both wrote this where there was nothing, so both are here, one after the other. Take out what repeats."
            : clean ? "Both changes, put together: they touch different words. Check it reads right."
            : "Both changed the same words, so this starts from the later version. Bring in what you want from the other." }) : null));
      editor.append(part);
    }
    const boxes = [...editor.querySelectorAll("[data-merge]")];
    const go = el("button", { class: "btn btn-primary", type: "button", onclick: () => decide("accept",
      Object.fromEntries(boxes.map((x) => [x.dataset.merge, x.value])), o ? o.id : "") }, o ? "Accept the merge" : "Accept the merged text");
    changes.hidden = true;
    offer.hidden = true;
    changes.after(editor);
    row.replaceChildren(go, el("button", { class: "btn", type: "button", onclick: () => {
      editor.remove(); changes.hidden = false; offer.hidden = false; plain();
    } }, "Cancel"), note);
    if (!ai) { toEnd(boxes[0]); return; }
    boxes.forEach((x) => { x.disabled = true; });
    go.disabled = true;
    status.textContent = "Asking the AI to merge them…";
    try {
      const res = await api(`/api/lore/suggestions/${encodeURIComponent(s.id)}/merge`, jsonBody("POST", { other: o ? o.id : "" }));
      for (const x of boxes) if (x.dataset.merge in res.fields) x.value = res.fields[x.dataset.merge];
      editor.querySelectorAll(".merge-hint").forEach((h) => h.remove());
      status.replaceChildren(el("span", { class: "merge-model", text: `Merged by ${res.model}. Check it before accepting.` }),
        res.note ? el("p", { dir: "auto", text: res.note }) : null);
    } catch (err) {
      status.textContent = err.message;
      status.classList.add("error");
    }
    boxes.forEach((x) => { x.disabled = false; });
    go.disabled = false;
    if (editor.isConnected) toEnd(boxes[0]);
  }

  plain();
  return el("div", { class: "sugg-actions" }, checkBox(s), offer, reply, row);
}

// Yours, still waiting: change it, or take it back.
function yourActions(s, card) {
  const changes = card.querySelector(".changes");
  const edit = el("button", { class: "btn", type: "button", onclick: async () => {
    if (card.querySelector(".suggest-form")) return;
    let form = null;
    form = await suggestForm({ kind: s.kind, target: s.target, now: s.now || {}, suggestion: s, title: "Change what you sent",
      look: s.kind !== "note" ? null : isItem(s.fields) || itemNote(s.target) ? AS_ITEM : AS_PLACE,
      onCancel: () => { form.remove(); changes.hidden = false; },
      onDone: (note) => { state.loreNote = note; renderSuggestions(); } });
    changes.hidden = true;
    card.append(form);
  } }, "Edit it");
  return el("div", { class: "form-actions" }, edit, confirmButton(el("button", { class: "btn", type: "button" }, "Take it back"), "Take it back", async () => {
    try { await api(`/api/lore/suggestions/${encodeURIComponent(s.id)}`, { method: "DELETE" }); state.loreNote = { text: "Taken back." }; }
    catch (e) { state.loreNote = { text: e.message, error: true }; }
    refreshStatus();
    renderSuggestions();
  }));
}
