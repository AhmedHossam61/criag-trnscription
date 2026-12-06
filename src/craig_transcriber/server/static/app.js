"use strict";

/* The party's lore: chat over the campaign's documents and session transcripts.
   Conversations live in this browser (localStorage); documents and the index
   live on the server. The server streams each answer as server-sent events:
   route -> plan (one per search round) -> sources -> token... -> done | error.
   Each conversation is with one of two chats: the story (notes, sheets,
   sessions) or the rules (rulebooks, house rules, rulings, and the story). */

const $ = (sel, root = document) => root.querySelector(sel);
const el = (tag, attrs = {}, ...children) => {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k === "text") node.textContent = v;
    else if (k === "html") node.innerHTML = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const child of children.flat()) {
    if (child == null || child === false) continue;
    node.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return node;
};

const examples = (party) => [
  { q: "What does the Ritual Adept feature let me do?", tag: "Sheets" },
  { q: `Who is in ${party}, and what has each of them done so far?`, tag: "Multi-step" },
  { q: "What happened at the altar in session 19?", tag: "Transcripts" },
  { q: "الـ DM قال ايه عن The Nameless Beyond؟", tag: "Arabic" },
];
const rulesExamples = () => [
  { q: "How does grappling work in the 2024 rules?", tag: "Rulebooks" },
  { q: "What house rules and rulings has our DM made about spellcasting?", tag: "House rules" },
  { q: "The monster we fought last session: which creature from the Monster Manual could it be?", tag: "Story + books" },
  { q: "امتى اقدر اعمل opportunity attack؟", tag: "Arabic" },
];
const SCOPE_LABEL = { story: "Story", rules: "Rules" };
const PLACEHOLDER = {
  story: "Ask about the lore or what happened in a session…",
  rules: "Ask about a rule, a monster, or how something works at your table…",
};
const partyName = () => (state.status && state.status.party && state.status.party.name) || "the party";

/* ---------------------------------------------------------------- storage */

const STORE_KEY = "lorekeeper.v1";
const storage = {
  get(key, fallback) {
    try { const raw = localStorage.getItem(key); return raw ? JSON.parse(raw) : fallback; }
    catch (e) { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* private mode or full */ }
  },
};

const SORTS_KEY = "lorekeeper.sorts";   // how each list was last sorted, in this browser

const state = {
  convs: [],          // newest first
  currentId: null,
  selected: null,     // index of the assistant message shown in the catalog
  controller: null,   // AbortController of the running answer
  status: null,
  view: { kind: "home" },   // home | chat | character | companions | comics | comic | rules (page) | book (id, n)
                            // | npcs | npc (id) | lore | suggestions | people; follows location.hash
  comics: null,             // from /api/comics
  party: null,              // /api/party
  partyError: null,
  canEdit: false,     // may upload, delete and re-index (an admin, or no logins at all)
  canNumber: false,   // may number the sessions (an admin or the DM, or no logins at all)
  scope: "story",     // the chat a new conversation goes to
  focus: { story: [], rules: [] },   // what a new conversation searches: [{key, title, ids}], [] is everything
  focusOptions: null, // /api/focus
  rules: null,        // /api/rules
  ruleSessions: null, // /api/rules/sessions
  books: {},          // id -> /api/rules/books/{id}
  ruleQuery: "",      // what the Rules page is filtered by
  ruleCategory: "",
  ruleBooks: [],      // what the Books page's search looks in: book ids, "house" for the house rules; [] is everything
  ruleSession: "",    // the session the rules from the sessions are narrowed to
  nextRuleSession: "",  // ... once the page opens, from a session's "rulings" link
  editing: null,      // the rule open in a form: its id, or "new"
  lore: null,         // /api/lore: the lore notes, and the fields each kind of suggestion has
  npcs: null,         // /api/npcs: every NPC, with your stars and the important ones
  npcFilter: "all",   // all | starred | important
  npcQuery: "",
  npcSort: storage.get(SORTS_KEY, {}).npcs || "mentioned",   // mentioned | updated | name | most
  npcSeen: "",        // when they last came up: "" | latest | recent | quiet | never | "s:" and a session's id
  npcUpdated: "",     // when their page last changed: "" | today | week | month | older
  noteQuery: "",
  placeQuery: "",
  itemQuery: "",
  itemHolder: "",     // the Items page shows what one of them has ("" = everything)
  itemGot: "",        // and the ones bought, or found ("" = both)
  noteTopic: "",
  noteSort: storage.get(SORTS_KEY, {}).notes || "newest",    // newest | updated | title
  loreNote: null,     // a note about the last suggestion, shown once
  openWriting: null,  // a character whose page should open with the writing form (from Home)
  openNote: false,    // open the Lore notes page with a new note's form
  suggKind: "",       // the kind of suggestion the review queue shows ("" = all of them)
  privRole: "",       // the role open on the Privileges page
  draft: null,        // a suggestion to start on the page being opened: {kind, target, only, append, source}
};

function loadState() {
  const saved = storage.get(STORE_KEY, null);
  if (saved && Array.isArray(saved.convs)) {
    state.convs = saved.convs;
    state.currentId = saved.currentId;
  }
  if (saved && saved.focus) state.focus = { story: [], rules: [], ...saved.focus };
  for (const c of state.convs) for (const m of c.messages) m.pending = false;
}
function saveState() {
  storage.set(STORE_KEY, { convs: state.convs.slice(0, 60), currentId: state.currentId, focus: state.focus });
}
const current = () => state.convs.find((c) => c.id === state.currentId) || null;

const scopeOf = (conv) => (conv && conv.scope) || "story";

function newConversation(scope = state.scope) {
  const conv = { id: Date.now().toString(36) + Math.random().toString(36).slice(2, 6),
                 title: "", created: Date.now(), updated: Date.now(), messages: [], scope };
  state.convs.unshift(conv);
  state.currentId = conv.id;
  state.selected = null;
  return conv;
}

/* --------------------------------------------------------------- markdown */

const escapeHtml = (s) => s.replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));

function inline(text, maxCite) {
  const codes = [];
  let s = escapeHtml(text).replace(/`([^`]+)`/g, (_, c) => { codes.push(c); return `\u0000${codes.length - 1}\u0000`; });
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g, '<a href="$2" target="_blank" rel="noopener">$1</a>');
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  s = s.replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>");
  s = s.replace(/\[(\d+(?:\s*[,،]\s*\d+)*)\]/g, (whole, nums) => {
    const parts = nums.split(/\s*[,،]\s*/).map(Number);
    if (!parts.every((n) => n >= 1 && n <= maxCite)) return whole;
    return parts.map((n) => `<button type="button" class="cite" data-n="${n}" aria-label="Source ${n}">${n}</button>`).join("");
  });
  return s.replace(/\u0000(\d+)\u0000/g, (_, i) => `<code>${codes[Number(i)]}</code>`);
}

function markdown(text, maxCite = 0) {
  const lines = text.replace(/\r/g, "").split("\n");
  const out = [];
  let para = [], list = null, quote = [];
  const flushPara = () => { if (para.length) { out.push(`<p dir="auto">${inline(para.join(" "), maxCite)}</p>`); para = []; } };
  const flushList = () => { if (list) { out.push(`<${list.tag} dir="auto">${list.items.map((i) => `<li>${inline(i, maxCite)}</li>`).join("")}</${list.tag}>`); list = null; } };
  const flushQuote = () => { if (quote.length) { out.push(`<blockquote dir="auto">${inline(quote.join(" "), maxCite)}</blockquote>`); quote = []; } };
  const flushAll = () => { flushPara(); flushList(); flushQuote(); };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (/^```/.test(line)) {
      flushAll();
      const code = [];
      while (++i < lines.length && !/^```/.test(lines[i])) code.push(lines[i]);
      out.push(`<pre><code>${escapeHtml(code.join("\n"))}</code></pre>`);
      continue;
    }
    let m;
    if ((m = line.match(/^(#{1,6})\s+(.*)$/))) {
      flushAll();
      const level = m[1].length <= 2 ? 3 : 4;
      out.push(`<h${level} dir="auto">${inline(m[2], maxCite)}</h${level}>`);
    } else if ((m = line.match(/^\s*([-*+]|\d+[.)])\s+(.*)$/))) {
      flushPara(); flushQuote();
      const tag = /\d/.test(m[1]) ? "ol" : "ul";
      if (!list || list.tag !== tag) { flushList(); list = { tag, items: [] }; }
      list.items.push(m[2]);
    } else if ((m = line.match(/^>\s?(.*)$/))) {
      flushPara(); flushList(); quote.push(m[1]);
    } else if (!line.trim()) {
      flushAll();
    } else if (list && /^\s{2,}\S/.test(line)) {
      list.items[list.items.length - 1] += " " + line.trim();
    } else {
      flushList(); flushQuote(); para.push(line.trim());
    }
  }
  flushAll();
  return out.join("");
}

/* -------------------------------------------------------------- rendering */

const fmtDate = (ts) => {
  const d = new Date(ts), now = new Date();
  const time = d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return d.toDateString() === now.toDateString() ? `Today ${time}` : d.toLocaleDateString([], { month: "short", day: "numeric" });
};

function confirmButton(button, label, action) {
  // First click arms the button; a second click within 4 s does it.
  let armed = null;
  button.addEventListener("click", (e) => {
    e.stopPropagation();
    if (armed) { clearTimeout(armed); armed = null; action(); return; }
    const original = { html: button.innerHTML, cls: button.className };
    button.textContent = label;
    button.className = "btn btn-danger confirm";
    armed = setTimeout(() => { button.innerHTML = original.html; button.className = original.cls; armed = null; }, 4000);
  });
  return button;
}

const xIcon = () => el("span", { html: '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M7 7l10 10M17 7L7 17"/></svg>' });

const RECENT_QUESTIONS = 5;   // listed under Questions before "All"

function renderChatList() {
  const list = $("#chat-list");
  const convs = state.convs.filter((c) => c.messages.length);
  if (!convs.length) {
    list.replaceChildren(el("li", { class: "chat-empty", text: "Your questions will be listed here." }));
    return;
  }
  // the newest few, and the one open now wherever it is
  const shown = state.allQuestions ? convs : convs.filter((c, i) => i < RECENT_QUESTIONS || c.id === state.currentId);
  list.replaceChildren(...shown.map((conv) => {
    const del = el("button", { class: "icon-btn del", type: "button", "aria-label": `Delete “${conv.title}”` }, xIcon());
    confirmButton(del, "Delete", () => {
      state.convs = state.convs.filter((c) => c.id !== conv.id);
      if (state.currentId === conv.id) { state.currentId = null; state.selected = null; }
      saveState(); renderAll();
    });
    return el("li", { class: "chat-item", "data-id": conv.id },
      el("button", { class: "open", type: "button", onclick: () => openConversation(conv.id) },
        el("span", { class: "t", dir: "auto", text: conv.title || "Untitled" }),
        el("span", { class: "d" }, `${fmtDate(conv.updated)} · ${Math.ceil(conv.messages.length / 2)} question${conv.messages.length > 2 ? "s" : ""}`,
          scopeOf(conv) === "rules" ? el("span", { class: "scope-tag", text: "Rules" }) : null)),
      del);
  }));
  if (convs.length > RECENT_QUESTIONS) {
    list.append(el("li", {}, el("button", { class: "nav-more", type: "button",
      onclick: () => { state.allQuestions = !state.allQuestions; renderChatList(); } },
      state.allQuestions ? "Fewer" : `All ${convs.length} questions`)));
  }
  markNav();
}

// What it searched stays beside the answer; how (one search or several, and why) is a click away.
function routeChips(msg) {
  const only = (msg.route && msg.route.focus) || [];
  return only.length ? el("span", { class: "route" }, el("span", { class: "chip focus", title: `Searched only: ${only.join(", ")}` },
    only.length === 1 ? `Only ${only[0]}` : `Only ${only.length} picked`)) : null;
}

function howItSearched(msg) {
  if (!msg.route) return null;
  const multi = msg.route.mode === "multi";
  const n = msg.plans.reduce((sum, p) => sum + p.queries.length, 0), searches = `${n} search${n === 1 ? "" : "es"}`;
  return el("details", { class: "how-searched" },
    el("summary", {}, multi ? searches : "One search"),
    el("div", { class: "route" },
      el("span", { class: "chip " + (multi ? "multi" : "single") }, multi ? `Multi-step · ${searches}` : "One-step"),
      msg.route.by !== "you"
        ? el("span", { class: "chip", title: `Decided by the ${msg.route.by}` }, "P(multi) ", el("span", { class: "num", text: msg.route.probability.toFixed(2) }))
        : el("span", { class: "chip", text: "chosen by you" })),
    msg.plans.length ? el("ul", { class: "how-queries" }, msg.plans.flatMap((p) => p.queries.map((q) => el("li", { dir: "auto", text: q })))) : null);
}

function renderTurn(conv, i) {
  const msg = conv.messages[i];
  if (msg.role === "user") {
    return el("section", { class: "turn", id: `m-${i}` },
      el("div", { class: "who", text: "You asked" }),
      el("div", { class: "question-text", dir: "auto", text: msg.content }));
  }
  const nSources = msg.sources ? msg.sources.length : 0;
  let body;
  if (msg.content) {
    body = el("div", { class: "answer" + (state.selected === i ? " selected" : ""),
                       html: markdown(msg.content, nSources) + (msg.pending ? '<span class="caret"></span>' : "") });
  } else if (msg.pending) {
    const step = !msg.route ? "Reading the question…"
      : !msg.sources.length && msg.plans.length ? `Searching: ${msg.plans[msg.plans.length - 1].queries.join(" · ")}`
      : nSources ? `Writing the answer from ${nSources} passages…` : "Searching…";
    body = el("div", { class: "answer pending", dir: "auto", text: step });
  }
  const foot = el("div", { class: "answer-foot" });
  if (msg.content && !msg.pending && mayListen()) foot.append(listenButton(conv, i));
  if (nSources) {
    foot.append(el("button", { type: "button", onclick: () => selectMessage(i, true) },
      `${nSources} source${nSources > 1 ? "s" : ""}`));
  }
  if (!msg.pending) foot.append(howItSearched(msg) || "");
  if (msg.model) foot.append(el("span", { class: "foot-model", text: msg.model }));
  if (msg.timing) foot.append(el("span", { class: "num foot-model", text: `${msg.timing.total_s}s` }));
  if (msg.stopped) foot.append(el("span", { text: "Stopped" }));
  // The latest answer can be asked again: prominently when it failed, quietly when it didn't.
  const last = i === conv.messages.length - 1 && !msg.pending;
  const failed = Boolean(msg.error || msg.stopped);
  if (last && !failed) foot.append(el("button", { type: "button", onclick: () => regenerate(i) }, "Regenerate"));
  let fix = null;
  if (msg.content && !msg.pending && scopeOf(conv) !== "rules" && state.status && state.status.lore) {
    fix = el("div", { class: "fix-slot" });
    foot.append(el("button", { type: "button", onclick: () => somethingWrong(conv, i, fix) }, "Something wrong?"));
  }

  return el("section", { class: "turn", id: `m-${i}` },
    el("div", { class: "who" }, scopeOf(conv) === "rules" ? "Rules" : "Lore", routeChips(msg)),
    body,
    msg.error ? el("div", { class: "error-box", role: "alert", text: msg.error }) : null,
    last && failed ? el("div", { class: "retry-row" },
      el("button", { class: "btn", type: "button", onclick: () => regenerate(i) }, "Try again")) : null,
    foot.childNodes.length ? foot : null,
    fix);
}

// A wrong answer is fixed where it comes from: the page of whoever it is about.
// The chat offers the ones the question and answer name, and the notes it cited.
async function somethingWrong(conv, i, slot) {
  if (slot.firstChild) { slot.replaceChildren(); return; }
  const msg = conv.messages[i], question = (conv.messages[i - 1] || {}).content || "";
  const cited = (folder) => (msg.sources || []).filter((src) => src.kind === "lore")
    .map((src) => (src.doc_id || "").replace(/\\/g, "/").split("/").slice(-2)).filter(([dir]) => dir === folder).map(([, file]) => file.replace(/\.json$/, ""));
  slot.append(await targetPicker({
    text: `${question}\n${msg.content}`, notes: cited("notes"), npcs: cited("npcs"), characters: cited("characters"),
    intro: "Fix it where it comes from: choose who or what the answer got wrong, and say what's right. Whoever reviews it sees the question with it.",
    onPick: (target) => writeUp({ ...target, source: `The chat's answer to “${question.slice(0, 200)}”` }),
    onCancel: () => slot.replaceChildren() }));
}

// Drop the latest question and its answer, then ask it again with the same history.
function regenerate(i) {
  const conv = current();
  if (!conv || state.controller || i !== conv.messages.length - 1) return;
  const question = conv.messages[i - 1] && conv.messages[i - 1].content;
  if (!question) return;
  conv.messages.splice(i - 1);
  ask(question);
}

function renderWelcome() {
  if (state.scope === "rules") return renderRulesWelcome();
  const empty = state.status && state.status.passages === 0;
  const box = el("div", { class: "welcome" },
    state.status && state.status.emblem ? el("img", { class: "crest", src: sizedImage(state.status.emblem, 384), alt: `${partyName()} crest` }) : null,
    el("h2", { text: empty ? `${partyName()}'s lore is empty` : `Ask about ${partyName()}'s lore` }),
    el("p", { text: empty
      ? "Add your lore, campaign notes, character sheets or rulebooks in the Library. Session transcripts in data/transcripts are added when you re-index."
      : "Answers come from your documents and session transcripts, with the passages they cite. The router picks one search for simple questions and several for questions with parts." }));
  if (empty) {
    box.append(el("div", {}, el("button", { class: "btn btn-primary", type: "button", onclick: () => navigate("library") }, "Open the Library")));
  } else {
    box.append(el("div", { class: "examples" }, examples(partyName()).map((ex) =>
      el("button", { class: "example", type: "button", onclick: () => ask(ex.q) },
        el("span", { class: "tag", text: ex.tag }),
        el("span", { class: "q", dir: "auto", text: ex.q })))));
  }
  if (mains().length || companions().length) {
    box.append(el("div", { class: "meet" },
      el("span", { class: "meet-label", text: "The party" }),
      el("div", { class: "meet-row" },
        mains().map((c) => el("a", { href: `#${c.id}` }, avatar(c, "sm"), c.name)),
        companions().length ? el("a", { href: "#companions", class: "comp" },
          el("span", { class: "avatar-stack" }, companions().slice(0, 3).map((c) => avatar(c, "xs"))), "Companions") : null,
        state.comics && state.comics.length ? el("a", { href: "#comics", class: "comp" },
          el("img", { class: "avatar xs cover", src: sizedImage(state.comics[0].pages[0], 96), alt: "", loading: "lazy" }), "Comics") : null)));
  }
  return box;
}

function renderRulesWelcome() {
  const books = state.status ? state.status.rules_passages : null;
  const box = el("div", { class: "welcome" },
    el("div", { class: "eyebrow", text: "The rules chat" }),
    el("h2", { text: "Ask about the rules" }),
    el("p", { text: "Answers come from your rulebooks, your house rules and the DM's rulings, citing each. When a question touches the story, it reads the sessions too, so it can tell you which monster that thing you fought might have been." }),
    books === 0 ? el("p", { class: "note", text: "No rulebooks are indexed yet. Put them in data/Books and re-index." }) : null,
    el("div", { class: "examples" }, rulesExamples().map((ex) =>
      el("button", { class: "example", type: "button", onclick: () => ask(ex.q) },
        el("span", { class: "tag", text: ex.tag }),
        el("span", { class: "q", dir: "auto", text: ex.q })))),
    el("div", { class: "meet" }, el("span", { class: "meet-label", text: "Browse" }),
      el("div", { class: "meet-row" },
        el("a", { href: "#rules", class: "comp" }, "Books & house rules"),
        el("a", { href: "#rules/sessions", class: "comp" }, "Rules from the sessions"))));
  return box;
}

// The composer follows the conversation: its chat, and its placeholder.
// The conversation the question box adds to: the open one in the chat. On Home, or in
// an empty chat, the next question starts a new one.
function going() {
  const conv = current();
  return state.view.kind === "chat" && conv && conv.messages.length ? conv : null;
}

// " (3 questions left today)", once their share of the day's AI calls runs low (usage.py)
function questionsLeft() {
  const q = state.status && state.status.questions;
  if (!q || q.left === null || q.left > 5) return "";
  return q.left ? ` (${plural(q.left, "question")} left today)` : " (no questions left today)";
}

function syncScope() {
  const conv = going();
  if (conv) state.scope = scopeOf(conv);
  for (const input of document.querySelectorAll('#scope input')) input.checked = input.value === state.scope;
  $("#question").placeholder = PLACEHOLDER[state.scope] + questionsLeft();
  syncFocus();
}

function renderThread() {
  const thread = $("#thread");
  const conv = current();
  syncScope();
  if (reading && !reading.key.startsWith(`${conv && conv.id}:`)) stopReading();   // another chat now
  thread.replaceChildren();
  $("#chat-title").textContent = conv && conv.title ? conv.title : "New question";
  if (!conv || !conv.messages.length) { thread.append(renderWelcome()); return; }
  conv.messages.forEach((_, i) => thread.append(renderTurn(conv, i)));
}

function updateTurn(i) {
  const conv = current();
  const node = document.getElementById(`m-${i}`);
  if (!conv || !node) return;
  const thread = $("#thread");
  const atBottom = thread.scrollHeight - thread.scrollTop - thread.clientHeight < 80;
  node.replaceWith(renderTurn(conv, i));
  if (atBottom) thread.scrollTop = thread.scrollHeight;
}

function scoreBits(s) {
  const bits = [];
  if (s.rerank != null) bits.push(el("span", { title: "Reranker relevance (0–1)" }, "rel ",
    el("span", { class: "meter" }, el("i", { style: `width:${Math.round(s.rerank * 100)}%` })), ` ${s.rerank.toFixed(2)}`));
  if (s.dense != null) bits.push(el("span", { title: "Similarity of meaning (cosine)", text: `sim ${s.dense.toFixed(2)}` }));
  if (s.keyword != null) bits.push(el("span", { title: "Keyword match (BM25)", text: `kw ${s.keyword.toFixed(1)}` }));
  return el("span", { class: "scores" }, bits);
}

function renderCard(s) {
  const kindLabel = s.kind === "transcript" ? "Session" : s.kind === "rules" ? "Rule"
    : s.collection === "rules" ? "Book" : s.kind.toUpperCase();
  const where = [kindLabel, s.location, s.heading].filter(Boolean).join(" · ");
  const text = el("div", { class: "card-text", dir: "auto", text: s.text });
  const card = el("li", { class: "card", id: `card-${s.n}` },
    el("div", { class: "card-head" },
      el("span", { class: "callno", text: s.n }),
      el("div", {},
        el("div", { class: "card-title", dir: "auto", text: s.title }),
        el("div", { class: "card-where", dir: "auto", text: where }))),
    text);
  const toggle = el("button", { type: "button", text: "Show all", onclick: () => {
    card.classList.toggle("open");
    toggle.textContent = card.classList.contains("open") ? "Show less" : "Show all";
  } });
  const context = el("button", { type: "button", text: "Show context", onclick: async () => {
    context.disabled = true;
    try {
      const p = await api(`/api/passages/${encodeURIComponent(s.id)}`);
      if (p.before) text.prepend(el("div", { class: "context", text: p.before }), "\n");
      if (p.after) text.append("\n", el("div", { class: "context", text: p.after }));
      card.classList.add("open");
      toggle.textContent = "Show less";
      context.remove();
    } catch (e) { context.textContent = e.message; }
  } });
  card.append(el("div", { class: "card-foot" }, toggle, context, scoreBits(s)));
  return card;
}

function renderCatalog() {
  const conv = current();
  const msg = conv && state.selected != null ? conv.messages[state.selected] : null;
  const trace = $("#trace"), cards = $("#cards");
  trace.replaceChildren(); cards.replaceChildren();
  if (!msg || msg.role !== "assistant") {
    cards.append(el("li", { class: "cards-empty", text: "The passages behind an answer show up here, numbered like the citations." }));
    return;
  }
  msg.plans.forEach((p) => {
    const label = p.hop === 1 ? (msg.route && msg.route.mode === "multi" ? `Searches${p.planner === "rules" ? " (split by rules: no LLM)" : ""}` : "Search")
                              : `Follow-up searches, round ${p.hop}`;
    trace.append(el("div", { class: "hop" },
      el("span", { class: "hop-label", text: label }),
      el("ul", {}, p.queries.map((q) => el("li", { dir: "auto", text: q })))));
  });
  if (!msg.sources.length) {
    cards.append(el("li", { class: "cards-empty", text: msg.pending ? "Searching…" : "Nothing in the lore matched." }));
    return;
  }
  msg.sources.forEach((s) => cards.append(renderCard(s)));
}

function renderAll() {
  renderChatList();
  renderThread();
  renderCatalog();
}

/* ----------------------------------------------------------------- panels */

const app = $("#app");

// The side panel's width and whether it's hidden, remembered per browser. Wide
// screens only: below 1180px it slides over the page instead.
const LAYOUT_KEY = "lorekeeper.layout";
const LAYOUT_DEFAULT = { catalog: 380, catalogHidden: false };
const layout = { ...LAYOUT_DEFAULT, ...storage.get(LAYOUT_KEY, {}) };
const WIDE = "(min-width: 1181px)", NARROW = "(max-width: 760px)";
const DESK_MIN = 360;   // the questions column never gets narrower than this

// Beside the questions a panel shares the width with them; sliding over the page (on
// small screens) it keeps its own, and the CSS fits it to the screen.
function clampWidths() {
  layout.catalog = Math.round(Math.min(Math.max(layout.catalog, 280), matchMedia(WIDE).matches ? innerWidth - DESK_MIN : 900));
}

function applyLayout(save = true) {
  clampWidths();
  app.style.setProperty("--catalog-w", `${layout.catalog}px`);
  app.classList.toggle("catalog-collapsed", layout.catalogHidden);
  const widened = layout.catalog >= Math.round(innerWidth * 0.55) - 1;
  $("#widen-catalog").classList.toggle("on", widened);
  $("#widen-catalog").title = $("#widen-catalog").ariaLabel = widened ? "Narrow this panel" : "Widen this panel";
  if (save) storage.set(LAYOUT_KEY, layout);
}

function makeResizer(handle, side) {
  const widthAt = (x) => innerWidth - x;
  handle.addEventListener("pointerdown", (e) => {
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add("active");
    app.classList.add("resizing");
    const move = (ev) => { layout[side] = widthAt(ev.clientX); applyLayout(false); };
    const up = () => {
      handle.removeEventListener("pointermove", move);
      handle.classList.remove("active");
      app.classList.remove("resizing");
      applyLayout();
    };
    handle.addEventListener("pointermove", move);
    handle.addEventListener("pointerup", up, { once: true });
    handle.addEventListener("pointercancel", up, { once: true });
  });
  handle.addEventListener("dblclick", () => { layout[side] = LAYOUT_DEFAULT[side]; applyLayout(); });
  handle.addEventListener("keydown", (e) => {
    const step = e.shiftKey ? 80 : 24;
    const grow = "ArrowLeft", shrink = "ArrowRight";
    if (e.key !== grow && e.key !== shrink) return;
    e.preventDefault();
    layout[side] += e.key === grow ? step : -step;
    applyLayout();
  });
}

function closePanels() { app.classList.remove("catalog-open"); $("#scrim").hidden = true; closeMenus(); }
// The side panel opens only when asked for: a source, a citation, a moment, a page of a comic.
function openCatalog() {
  if (matchMedia("(max-width: 1180px)").matches) { app.classList.add("catalog-open"); $("#scrim").hidden = false; }
  else if (layout.catalogHidden) { layout.catalogHidden = false; applyLayout(); }
}

/* ------------------------------------------------------------------ menus */
// Every page is in the bar across the top: Home, then menus (Party, Chronicle,
// World, Reference, Questions), Plans and Suggestions; you, Sound and the server
// in the menu at the right. One menu is open at a time; Escape, a click anywhere
// else or going to a page closes it. On a phone the menus sit in a bar along the
// bottom, and Reference, Questions, Plans and Suggestions move under More.

const menus = () => [...document.querySelectorAll("#masthead details.nav-group")];

function closeMenus(except = null) {
  for (const d of menus()) if (d.open && d !== except && !d.contains(except)) d.open = false;
}

function wireMenus() {
  for (const d of menus()) {
    d.addEventListener("toggle", () => { if (d.open) closeMenus(d); });
  }
  document.addEventListener("click", (e) => {
    if (!e.target.isConnected) return;          // a list drawn again under the click
    if (!e.target.closest("#masthead details.nav-group[open]")) closeMenus();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || !$("#sound-panel").hidden) return;
    const open = menus().filter((d) => d.open).pop();      // the innermost
    if (!open) return;
    open.open = false;
    open.querySelector("summary").focus();
  }, true);
  // a phone: the rest of the menus under More, and back on a wider screen
  const narrow = matchMedia(NARROW);
  const place = () => {
    const rest = $("#nav-rest");
    if (narrow.matches) $("#group-more .nav-panel").append(rest);
    else $("#group-more").after(rest);
    closeMenus();
  };
  narrow.addEventListener("change", place);
  place();
}

// On a phone, More shows when Plans or Suggestions have something waiting.
function markMore() {
  $("#group-more").classList.toggle("has-news", !$("#plans-badge").hidden || !$("#suggest-badge").hidden || !$("#tasks-badge").hidden);
}

/* ------------------------------------------------------------- page lists */
// Every page in its menu; the page open now is marked in it, and its menu in the bar.

function navRow(href, name, sub = "") {
  return el("li", {}, el("a", { class: "party-row", href },
    el("span", { class: "who-text" }, el("span", { class: "n", text: name }), sub ? el("span", { class: "s", text: sub }) : null)));
}

// The link for the page open now: a companion's page lights up Companions, an NPC's lights up NPCs.
function navKey(v) {
  if (v.kind === "home") return "#";
  if (v.kind === "character") {
    const c = state.party && state.party.characters.find((x) => x.id === v.id);
    return c && c.role === "companion" ? "#companions" : `#${v.id}`;
  }
  if (v.kind === "art") return v.id === "dm" ? "#" : navKey({ kind: "character", id: v.id });
  if (v.kind === "npc") return "#npcs";
  if (v.kind === "map") return "#maps";
  if (v.kind === "recaps") return "#sessions";
  if (v.kind === "comic") return "#comics";
  if (v.kind === "book") return `#rules/book/${v.id}`;
  if (v.kind === "rules") return v.page === "sessions" ? "#rules/sessions" : "#rules";
  return `#${v.kind}`;
}

function markNav() {
  const key = navKey(state.view);
  let found = false;   // a book not read yet links to #rules too: the shelf's own row comes first
  for (const a of document.querySelectorAll("#nav a.party-row")) {
    const on = !found && a.getAttribute("href") === key;
    found ||= on;
    a.classList.toggle("active", on);
    if (on) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
  }
  for (const item of document.querySelectorAll("#chat-list .chat-item")) {
    item.classList.toggle("active", state.view.kind === "chat" && item.dataset.id === String(state.currentId));
  }
  for (const d of menus()) {
    d.querySelector("summary").classList.toggle("active", Boolean(d.querySelector("a.party-row.active, .chat-item.active")));
  }
}

// Whether the server's details are open stays that way in this browser.
function restoreNav() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("lorekeeper.nav")) || {}; } catch (e) {}
  const keep = () => { try { localStorage.setItem("lorekeeper.nav", JSON.stringify(saved)); } catch (e) {} };
  const toggle = $("#status-toggle"), grid = $("#status-grid");
  const show = (open) => { grid.hidden = !open; toggle.setAttribute("aria-expanded", open); };
  show(Boolean(saved.status));
  toggle.addEventListener("click", () => { saved.status = grid.hidden; show(saved.status); keep(); });
  soundMenu();
}

// Sound, beside Sign out: how loud the site is, how their character greets them
// (greeting.js), and who reads the chat's answers aloud. The server keeps it
// (sound.py), so it follows them to their phone.
let soundInfo = null;           // /api/sound's "listen": their own keys, and their own voice

function soundMenu() {
  const button = $("#sound-toggle"), panel = $("#sound-panel");
  if (!button || !window.sound) return;
  button.addEventListener("click", () => showSound(panel.hidden));
  // it closes the way a menu does too: Escape, or a click anywhere else
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && !panel.hidden) { showSound(false); button.focus(); }
  });
  document.addEventListener("click", (e) => {
    if (!panel.hidden && e.target.isConnected && !panel.contains(e.target) && !button.contains(e.target)) showSound(false);
  });
}

function showSound(open) {
  $("#sound-panel").hidden = !open;
  $("#sound-toggle").setAttribute("aria-expanded", String(open));
  if (open) drawSound();
}

async function saveSound(changes, redraw = false) {
  sound.keep(changes);                       // here at once, then on the server
  try {
    const r = await api("/api/sound", jsonBody("PUT", changes));
    sound.keep(r.settings);
    soundInfo = r.listen;
  } catch (e) {
    soundSaid(`Not kept: ${e.message}`, true);
    await refreshStatus();
    redraw = true;
  }
  if (redraw) drawSound();
  if (("answers" in changes || "mute" in changes) && state.view.kind === "chat") {
    if (sound.level() === 0 || !sound.get().answers) stopReading();
    renderThread();
  }
}

function soundSaid(text, error = false) {
  const line = $("#sound-panel .sound-said");
  if (!line) return;
  line.className = "sound-said" + (error ? " error" : "");
  line.textContent = text;
}

async function drawSound() {
  const panel = $("#sound-panel");
  if (!soundInfo) {
    try { soundInfo = (await api("/api/sound")).listen; } catch (e) { soundInfo = { can: false }; }
  }
  const s = sound.get(), uid = (name) => `sound-${name}`;

  const volume = el("input", { type: "range", id: uid("volume"), min: 0, max: 100, step: 5, value: s.volume });
  const loud = el("span", { class: "num sound-value", text: `${s.volume}%` });
  volume.addEventListener("input", () => { loud.textContent = `${volume.value}%`; });
  volume.addEventListener("change", () => saveSound({ volume: Number(volume.value) }));
  const mute = el("input", { type: "checkbox", checked: s.mute });
  mute.addEventListener("change", () => saveSound({ mute: mute.checked }, true));

  const greetings = [["voice", "Voice only"], ["full", "Picture and voice"], ["off", "Off"]].map(([value, label]) => {
    const radio = el("input", { type: "radio", name: "greeting", value, checked: s.greeting === value });
    radio.addEventListener("change", () => saveSound({ greeting: value }));
    return el("label", {}, radio, ` ${label}`);
  });

  const switchBox = (key, label) => {
    const box = el("input", { type: "checkbox", checked: s[key], disabled: s.mute });
    box.addEventListener("change", () => saveSound({ [key]: box.checked }));
    return el("label", { class: "sound-check" }, box, ` ${label}`);
  };

  const close = el("button", { class: "link-btn", type: "button", text: "Close" });
  close.addEventListener("click", () => { showSound(false); $("#sound-toggle").focus(); });

  panel.replaceChildren(...[
    el("div", { class: "sound-head" }, el("span", { text: "Sound" }), close),
    el("div", { class: "sound-row" }, el("label", { for: uid("volume"), text: "Volume" }), volume, loud),
    el("label", { class: "sound-check" }, mute, " Mute everything"),
    el("fieldset", { disabled: s.mute },
      el("legend", { text: "Your greeting" }), greetings,
      el("p", { text: "When you sign in, and when you come back after a while. A browser may hold the voice back until your first click." })),
    switchBox("recaps", "The recap's play button (Previously on…, in the DM's voice)"),
    switchBox("lines", "Your character speaks when you open a page"),
    answersSound(s),
    el("p", { class: "sound-said", role: "status" }),
  ].filter(Boolean));
}

// Who reads the answers: their character's clone, or a ready-made voice of their ElevenLabs account.
function answersSound(s) {
  const info = soundInfo || {};
  if (!info.can) {
    return can("listen") && state.status && state.status.user
      ? el("p", { class: "sound-hint", text: "Answers can be read aloud with an ElevenLabs key of your own: ask whoever runs the site to add one." })
      : null;
  }
  const on = el("input", { type: "checkbox", checked: s.answers });
  on.addEventListener("change", () => saveSound({ answers: on.checked }, true));
  const pick = el("select", { "aria-label": "Who reads the answers", disabled: !s.answers || s.mute });
  const own = info.own;
  if (own) pick.append(el("option", { value: "own", disabled: !own.made, selected: s.voice === "own" },
    own.made ? `${own.name}'s own voice` : `${own.name}'s own voice (not made yet)`));
  const loading = el("option", { value: s.voice && s.voice !== "own" ? s.voice : "", selected: s.voice !== "own" },
    s.voice_name || "Loading ElevenLabs' voices…");
  pick.append(loading);
  let voices = [];
  const preview = el("button", { class: "link-btn", type: "button", text: "Hear it" });
  preview.addEventListener("click", () => {
    const v = voices.find((x) => x.id === pick.value);
    const src = pick.value === "own" ? own && own.hear : v && v.preview;
    if (!src) return soundSaid(pick.value === "own" ? `${own.name} has no greeting voice to hear yet.` : "That voice has no sample to hear.");
    if (soundLevel() === 0) return soundSaid("Sound is off: turn it up first.");
    const sample = sound.track(new Audio(src));
    sample.volume = soundLevel();
    sample.play().catch(() => soundSaid("The browser didn't let it play."));
  });
  pick.addEventListener("change", () => {
    const v = voices.find((x) => x.id === pick.value);
    saveSound({ voice: pick.value, voice_name: pick.value === "own" ? "" : v ? v.name : "" });
    hint.textContent = voiceHint(pick.value);
  });
  const voiceHint = (value) => (value === "own"
    ? `ElevenLabs first learns ${own.name}'s voice from their samples, with your key: that needs a paid ElevenLabs plan.`
    : `Read with your own key (${info.keys[0]}): an answer costs its length in characters of your allowance, once; heard again, nothing.`);
  const hint = el("p", { text: voiceHint(s.voice) });
  api("/api/sound/voices").then((r) => {
    voices = r.voices;
    const chosen = s.voice && s.voice !== "own" ? s.voice : "";
    loading.remove();
    for (const v of voices) {
      pick.append(el("option", { value: v.id, selected: s.voice !== "own" && (v.id === chosen || (!chosen && v === voices[0])) },
        v.about ? `${v.name} · ${v.about}` : v.name));
    }
  }, (e) => { loading.textContent = s.voice_name || "A ready-made voice"; soundSaid(e.message, true); });
  return el("fieldset", { disabled: s.mute },
    el("legend", { text: "Answers read aloud" }),
    el("label", { class: "sound-check" }, on, " A Listen button under each answer"),
    el("div", { class: "sound-row" }, pick, preview),
    hint);
}

// Every question, in the Questions menu (under More, on a phone).
function revealQuestions() {
  state.allQuestions = true;
  renderChatList();
  if (matchMedia(NARROW).matches) $("#group-more").open = true;
  $("#group-questions").open = true;
  $("#group-questions summary").focus();
}

function selectMessage(i, reveal = false) {
  state.selected = i;
  renderThread();
  renderCatalog();
  if (reveal) openCatalog();
}

function flashSource(i, n) {
  if (state.selected !== i) selectMessage(i);
  openCatalog();
  const card = document.getElementById(`card-${n}`);
  if (!card) return;
  card.scrollIntoView({ block: "nearest", behavior: "smooth" });
  card.classList.remove("flash"); void card.offsetWidth; card.classList.add("flash");
  setTimeout(() => card.classList.remove("flash"), 1600);
}

function openConversation(id) {
  if (state.controller) return;
  state.currentId = id;
  const conv = current();
  const last = conv ? conv.messages.map((m) => m.role).lastIndexOf("assistant") : -1;
  state.selected = last >= 0 ? last : null;
  saveState(); navigate("chat"); closePanels();
  $("#thread").scrollTop = $("#thread").scrollHeight;
}

/* -------------------------------------------------------------------- api */

async function api(path, options = {}) {
  const res = await fetch(path, options);
  if (res.status === 401) { location.assign("/login"); throw new Error("signed out"); }
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try { const body = await res.json(); if (body.detail) detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail); } catch (e) {}
    throw new Error(detail);
  }
  return res.json();
}

async function streamChat(body, onEvent, signal) {
  const res = await fetch("/api/chat", { method: "POST", headers: { "Content-Type": "application/json" },
                                         body: JSON.stringify(body), signal });
  if (res.status === 401) { location.assign("/login"); throw new Error("signed out"); }
  if (!res.ok) {          // a share used up (429) says why
    let detail = "";
    try { detail = (await res.json()).detail; } catch (e) {}
    refreshStatus();
    throw new Error(detail || `The server refused the question (${res.status}).`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const block = buffer.slice(0, cut);
      buffer = buffer.slice(cut + 2);
      for (const line of block.split("\n")) if (line.startsWith("data: ")) onEvent(JSON.parse(line.slice(6)));
    }
  }
}

/* -------------------------------------------------------------------- ask */

function setBusy(busy) {
  const send = $("#send");
  send.textContent = busy ? "Stop" : "Ask";
  send.classList.toggle("btn-primary", !busy);
  $("#new-chat").disabled = busy;
}

async function ask(question) {
  question = question.trim();
  if (!question || state.controller) return;
  closeFocus();
  const conv = current() || newConversation();
  if (!conv.messages.length) { conv.scope = state.scope; conv.focus = [...(state.focus[state.scope] || [])]; }
  if (!conv.title) conv.title = question.length > 70 ? question.slice(0, 68) + "…" : question;
  const history = conv.messages.filter((m) => m.content && !m.error).map((m) => ({ role: m.role, content: m.content }));
  conv.messages.push({ role: "user", content: question });
  const msg = { role: "assistant", content: "", plans: [], sources: [], pending: true };
  conv.messages.push(msg);
  const i = conv.messages.length - 1;
  conv.updated = Date.now();
  state.selected = i;
  saveState(); renderAll();
  $("#thread").scrollTop = $("#thread").scrollHeight;

  const mode = new FormData($("#composer")).get("mode") || "auto";
  state.controller = new AbortController();
  setBusy(true);
  let frame = 0;
  const refresh = () => { if (!frame) frame = requestAnimationFrame(() => { frame = 0; updateTurn(i); }); };

  try {
    const focus = (conv.focus || []).flatMap((f) => f.ids);
    await streamChat({ question, history, mode, scope: scopeOf(conv), focus }, (ev) => {
      if (ev.type === "route") msg.route = ev;
      else if (ev.type === "plan") { msg.plans.push(ev); renderCatalog(); }
      else if (ev.type === "sources") { msg.sources = ev.sources; renderCatalog(); }
      else if (ev.type === "token") msg.content += ev.text;
      else if (ev.type === "restart") msg.content = "";
      else if (ev.type === "done") { msg.content = ev.answer; msg.model = ev.model; msg.timing = ev.timing; }
      else if (ev.type === "error") msg.error = ev.message;
      refresh();
    }, state.controller.signal);
  } catch (e) {
    if (e.name === "AbortError") msg.stopped = true;
    else msg.error = `Lost the connection to the server: ${e.message}. Is scribe serve still running?`;
  } finally {
    msg.pending = false;
    state.controller = null;
    setBusy(false);
    conv.updated = Date.now();
    saveState();
    if (frame) cancelAnimationFrame(frame);
    updateTurn(i); renderChatList(); renderCatalog();
  }
}

/* ------------------------------------------------------------------ focus */

// Search some sessions, documents or books instead of everything. A new
// conversation takes what is picked for its chat; one already going keeps its
// own, and a change here applies to its next questions.
const loadFocusOptions = once(async () => (state.focusOptions = await api("/api/focus")));
const focusKey = (item) => item.ids.join("|");

function focusItems() {
  const conv = going();
  return conv ? (conv.focus || []) : (state.focus[state.scope] || []);
}

function setFocusItems(items) {
  const conv = going();
  if (conv) conv.focus = items;
  else state.focus[state.scope] = items;
  saveState();
  syncFocus();
}

function syncFocus() {
  const items = focusItems(), btn = $("#focus-btn");
  btn.classList.toggle("on", items.length > 0);
  $("#focus-label").textContent = !items.length ? "Everything" : `${items.length} picked`;
  btn.title = items.length ? `Searching only: ${items.map((f) => f.title).join(", ")}`
                           : `Searching everything. Pick ${state.scope === "rules" ? "books" : "sessions or documents"} to narrow it.`;
  // what the next question searches, beside it, each taken off with its ×
  const session = items.length === 1 && items[0].key.endsWith("/transcript.json");
  $("#focus-chips").hidden = !items.length;
  $("#focus-chips").replaceChildren(...(items.length ? [
    el("span", { class: "focus-chips-label", text: session ? "Searching this session" : "Searching only" }),
    ...items.map((f) => el("span", { class: "focus-chip" }, el("span", { dir: "auto", text: f.title }),
      el("button", { type: "button", title: "Search everything again", "aria-label": `Stop searching only ${f.title}`,
        onclick: () => { setFocusItems(focusItems().filter((x) => x.key !== f.key)); $("#question").focus(); } }, xIcon())))] : []));
  if (!$("#focus-pop").hidden) renderFocusPop();
}

// Auto / One-step / Multi-step wait behind "Advanced"; the button says when one is forced.
function syncMode() {
  const mode = new FormData($("#composer")).get("mode") || "auto";
  const btn = $("#advanced-btn");
  btn.textContent = mode === "auto" ? "Advanced" : mode === "single" ? "One-step search" : "Multi-step search";
  btn.classList.toggle("on", mode !== "auto");
}

async function renderFocusPop() {
  const pop = $("#focus-pop");
  let options;
  try { options = await loadFocusOptions(); }
  catch (e) { pop.replaceChildren(el("p", { class: "note error", text: `Could not load the list: ${e.message}` })); return; }
  if (pop.hidden) return;
  const rules = state.scope === "rules";
  const groups = options[state.scope] || [];
  if (renameFocus(options)) return;       // it drew the tray again
  const picked = new Set(focusItems().map((f) => f.key));
  const toggle = (it, on) => {
    const rest = focusItems().filter((f) => f.key !== focusKey(it));
    setFocusItems(on ? [...rest, { key: focusKey(it), title: it.title, ids: it.ids }] : rest);
  };
  pop.replaceChildren(
    el("div", { class: "focus-head" },
      el("strong", { text: rules ? "Search only these books and rules" : "Search only these sessions and documents" }),
      el("button", { class: "btn", type: "button", disabled: !picked.size, onclick: () => setFocusItems([]) }, "Search everything"),
      el("button", { class: "btn btn-primary", type: "button", onclick: () => closeFocus(true) }, "Done")),
    ...(groups.length ? groups.map((g) => el("fieldset", { class: "focus-group" },
      el("legend", { text: g.group }),
      el("div", { class: "focus-items" }, g.items.map((it) => el("label", { class: "focus-item" },
        el("input", { type: "checkbox", checked: picked.has(focusKey(it)), onchange: (e) => toggle(it, e.target.checked) }),
        el("span", { class: "fi-text" },
          el("span", { class: "fi-title", dir: "auto", text: it.title }),
          it.detail ? el("span", { class: "fi-detail", text: it.detail }) : null))))))
      : [el("p", { class: "muted small", text: "Nothing is indexed yet." })]),
    el("p", { class: "muted small", text: rules
      ? "With books picked, the rules chat still reads the sessions, so it can tie a rule to what happened at the table."
      : "The DM numbers the sessions on the Sessions page, so they're found here by number." }));
}

// A session numbered since it was picked shows its new name. True if any changed.
function renameFocus(options) {
  const titles = new Map(Object.values(options).flat().flatMap((g) => g.items.map((it) => [focusKey(it), it.title])));
  const stale = (items) => (items || []).some((f) => titles.has(f.key) && titles.get(f.key) !== f.title);
  const rename = (items) => items.map((f) => ({ ...f, title: titles.get(f.key) || f.title }));
  const convs = state.convs.filter((c) => stale(c.focus));
  if (!convs.length && !stale(state.focus.story) && !stale(state.focus.rules)) return false;
  for (const conv of convs) conv.focus = rename(conv.focus);
  state.focus = { story: rename(state.focus.story), rules: rename(state.focus.rules) };
  saveState();
  syncFocus();
  return true;
}

function openFocus() {
  $("#focus-pop").hidden = false;
  $("#focus-btn").setAttribute("aria-expanded", "true");
  renderFocusPop();
}

function closeFocus(refocus = false) {
  if ($("#focus-pop").hidden) return;
  $("#focus-pop").hidden = true;
  $("#focus-btn").setAttribute("aria-expanded", "false");
  if (refocus) $("#question").focus();
}

/* ------------------------------------------------------------------- home */

// The front page: the party's crest and name, then a room for each part of the
// archive, each shown by what it holds. The question box stays at the bottom.
const loadSessions = once(async () => (state.sessions = (await api("/api/sessions")).sessions));
const recordings = () => (state.sessions || []).filter((d) => d.kind === "recording");

// One entry per session. Recordings with the same number (or, with none, the same day and name)
// are its parts, in the order the server calls them "part 1", "part 2".
function chronicle(all = state.sessions || []) {
  const groups = new Map();
  for (const d of all) {
    const key = d.kind !== "recording" ? `notes ${d.path}` : d.number ? `n ${d.number}` : `d ${d.date || d.session} ${d.name}`;
    groups.set(key, [...(groups.get(key) || []), d]);
  }
  const unique = (list, key) => list.filter((x, i) => list.findIndex((y) => key(y) === key(x)) === i);
  return [...groups.values()].map((parts) => {
    parts.sort((a, b) => partOrder(a).localeCompare(partOrder(b)));
    if (parts.length === 1) return { ...parts[0], parts };
    return { ...parts[0], parts,
      indexed: parts.some((x) => x.indexed),
      length_s: parts.reduce((n, x) => n + x.length_s, 0),
      rulings: parts.reduce((n, x) => n + x.rulings, 0),
      speakers: unique(parts.flatMap((x) => x.speakers), (x) => x),
      talked_about: unique(parts.flatMap((x) => x.talked_about), (x) => x.name).slice(0, 8),
      notes: unique(parts.flatMap((x) => x.notes), (n) => n.path) };
  });
}
// as the server orders them: Craig's own start says which part came first, even past midnight
const partOrder = (d) => `${d.date} ${d.start && d.start.includes("T") ? d.start : d.time} ${d.session}`;
let homeLit = false;   // the crest lights up the first time it is shown, not on every visit

const longDate = (iso) => (iso ? new Date(`${iso}T12:00:00`).toLocaleDateString(undefined,
  { weekday: "short", day: "numeric", month: "long", year: "numeric" }) : "");
const listOf = (parts) => (parts.length < 2 ? parts.join("") : `${parts.slice(0, -1).join(", ")} and ${parts.at(-1)}`);

function renderHome() {
  const s = state.status, crest = s && s.emblem;
  $("#chat-title").textContent = "Home";
  document.title = `${partyName() === "the party" ? "" : partyName() + " "}Lore`.trim();
  const lighting = !homeLit && Boolean(crest || (s && s.banner));
  const seal = el("header", { class: "seal" + (lighting ? " igniting" : "") },
    crest ? el("div", { class: "seal-crest" }, el("img", { src: sizedImage(s.emblem, 384), alt: `${partyName()} crest` })) : null,
    el("div", { class: "seal-text" },
      el("h2", { class: "seal-name", text: s ? s.party.name : "" }),
      s && s.party.tagline ? el("p", { class: "seal-tag", text: s.party.tagline }) : null,
      el("p", { class: "seal-census", id: "census" })));
  if (lighting) homeLit = true;
  $("#profile").replaceChildren(el("div", { class: "home" }, s && s.banner ? partyBanner(s.banner, lighting) : null,
    seal, el("div", { class: "rooms", id: "rooms" })));
  $("#profile").scrollTop = 0;
  fillHome();
  Promise.allSettled([loadParty(), loadComics(), loadRules(), loadSessions(), loadNpcs(), loadLore(), loadLevels(), loadRecaps(), loadNews()]).then(fillHome);
}

function fillHome() {
  const rooms = $("#rooms");
  if (state.view.kind !== "home" || !rooms) return;
  $("#census").textContent = census();
  bannerFigures();
  if (planOpen() && !state.plansAsked) { state.plansAsked = true; loadPlans().then(fillHome, () => {}); }
  rooms.replaceChildren(...[newsRoom(), recapRoom(), partyRoom(), levelsRoom(), youRoom(), plansRoom(), sessionsRoom(), npcRoom(), rulesRoom(), loreRoom(), questionsRoom(),
    comicsRoom(), libraryRoom()].filter(Boolean));
}

// The whole party in one picture. It wakes with the crest the first time Home
// opens, then drifts very slowly; pointing at a portrait in the roster, or at
// someone in the picture, lights that character up where they stand.
function partyBanner(url, lighting) {
  return el("div", { class: "banner" + (lighting ? " igniting" : ""), id: "banner" },
    el("div", { class: "banner-art" },
      el("img", { src: sizedImage(url, 1600), alt: "", sizes: "(max-width: 760px) 100vw, 60rem",
        srcset: `${sizedImage(url, 800)} 800w, ${sizedImage(url, 1600)} 1600w` }),
      el("div", { class: "banner-spot" })),
    el("span", { class: "banner-name", id: "banner-name", "aria-hidden": "true" }),
    el("div", { class: "banner-hits", id: "banner-hits", "aria-hidden": "true" }));
}

// Each character's stretch of the picture, halfway to their neighbours, opens their page.
function bannerFigures() {
  const hits = $("#banner-hits");
  if (!hits || !state.party) return;
  const placed = state.party.characters.filter((c) => c.banner_at).sort((a, b) => a.banner_at[0] - b.banner_at[0]);
  const x = (i) => placed[i].banner_at[0];
  hits.replaceChildren(...placed.map((c, i) => {
    const from = i ? (x(i - 1) + x(i)) / 2 : 0, to = i < placed.length - 1 ? (x(i) + x(i + 1)) / 2 : 100;
    return el("a", { href: `#${c.id}`, tabindex: "-1", style: `left: ${from}%; width: ${to - from}%`,
      onmouseenter: () => spotlight(c), onmouseleave: () => spotlight(null) });
  }));
}

function spotlight(c) {
  const banner = $("#banner");
  if (!banner) return;
  const on = Boolean(c && c.banner_at);
  banner.classList.toggle("spot", on);
  if (!on) return;
  banner.style.setProperty("--sx", `${c.banner_at[0]}%`);
  banner.style.setProperty("--sy", `${c.banner_at[1]}%`);
  $("#banner-name").textContent = c.name;
}

function census() {
  const s = state.status;
  if (!s) return "";
  const parts = [];
  const sessions = state.sessions ? chronicle().length : (s.kinds.transcript || 0);
  const recorded = state.sessions ? recordings().length : sessions;
  // two recordings of one session are one session; notes alone are one too
  if (sessions) parts.push(recorded !== sessions ? `${plural(sessions, "session")} (${plural(recorded, "recording")})` : plural(sessions, "session"));
  if (mains().length) parts.push(plural(mains().length, "character"));
  if (companions().length) parts.push(plural(companions().length, "companion"));
  const books = state.rules ? state.rules.books.filter((b) => !b.house).length : 0;
  if (books) parts.push(plural(books, "rulebook"));
  if (state.comics && state.comics.length) parts.push(plural(state.comics.length, "comic"));
  return parts.length ? `${listOf(parts)}.` : "Nothing is in the archive yet.";
}

function room(title, link, body, extra = "") {
  return el("section", { class: `room ${extra}` },
    el("header", { class: "room-head" }, el("h3", { text: title }), link), body);
}

// A login lasts weeks, so their character also greets them when they come back
// after a while (greeting.js), not only when they sign in. The voice alone (the
// default) speaks on whichever page opens, and says the sign-in greeting too;
// the picture and voice wait for Home.
const GREET_AFTER_MS = 6 * 3600_000;
async function greetOnReturn() {
  if (!window.greet || !(state.status && state.status.user)) return;
  let signedIn = false;
  try {
    signedIn = sessionStorage.getItem("lorekeeper.greet-now") === "1";
    sessionStorage.removeItem("lorekeeper.greet-now");
  } catch (e) {}
  const mode = greeting();
  if (mode === "off" || (mode === "full" && state.view.kind !== "home")) return;
  try {
    if (!signedIn && Date.now() - (Number(localStorage.getItem("lorekeeper.greeted")) || 0) < GREET_AFTER_MS) return;
    localStorage.setItem("lorekeeper.greeted", String(Date.now()));
  } catch (e) { return; }      // nowhere to remember it: rather never than on every page
  let w;
  try { w = (await api("/api/welcome")).welcome; } catch (e) { return; }
  if (!w) return;
  if (mode === "voice") return greetVoice(w);
  if (state.view.kind !== "home") return;
  const back = document.activeElement;
  greet(w, { done: () => { if (back && back.isConnected) back.focus({ preventScroll: true }); } });
}

// The signed-in person's room, under the party (whose portraits stay close to the
// party picture): their character and what is still to write about them, answers
// to what they sent, and the NPCs they starred.
function youRoom() {
  const s = state.status, me = s && s.user;
  if (!me) return null;
  const counts = s.lore || {};
  const c = me.character && state.party ? state.party.characters.find((x) => x.id === me.character) : null;
  let mine;
  if (c) {
    const names = { summary: "who they are", appearance: "looks", personality: "personality", backstory: "backstory",
                    goals: "goals", bonds: "bonds", notes: "anything else" };
    const missing = Object.keys(names).filter((k) => !(k === "summary" ? c.summary : (c.written || []).includes(k)));
    const write = () => { state.openWriting = c.id; navigate(c.id); };
    mine = el("div", { class: "you-char" },
      el("a", { class: "you-portrait", href: `#${c.id}`, "aria-hidden": "true", tabindex: "-1" }, avatar(c, "lg")),
      el("div", { class: "you-text" },
        el("span", { class: "you-label", text: "Your character" }),
        el("a", { class: "you-name", href: `#${c.id}`, text: c.name }),
        el("p", { class: "you-progress", text: missing.length
          ? `${Object.keys(names).length - missing.length} of ${Object.keys(names).length} parts of their page are written. Still to write: ${listOf(missing.map((k) => names[k]))}.`
          : "Every part of their page is written. Keep it up to date as the story moves." }),
        missing.length ? el("p", { class: "you-nudge", text: "Be as detailed as you can: names, places, and why. The chats answer about them from what you write." }) : null,
        el("button", { class: missing.length ? "btn btn-primary" : "btn", type: "button", onclick: write }, `Write about ${c.name}`)));
  } else if (me.role === "dm") {
    mine = dmSeat();
  } else {
    mine = el("div", { class: "you-char none" },
      el("p", { text: me.admin
        ? "Your login isn't linked to a character yet. Link yours, and everyone else's, on the People page; then each player's Home shows their character."
        : "Your login isn't linked to your character yet. Ask an admin to link it; then you can write about them here." }),
      me.admin ? el("button", { class: "btn", type: "button", onclick: () => navigate("people") }, "Open People") : null);
  }
  const alerts = [];
  if (counts.review && counts.pending) alerts.push(el("a", { class: "you-alert", href: "#suggestions" }, `${plural(counts.pending, "suggestion")} waiting for you to review`));
  if (counts.news) alerts.push(el("a", { class: "you-alert", href: "#suggestions" }, `${plural(counts.news, "new answer")} to what you sent`));
  if (counts.mine_pending) alerts.push(el("a", { class: "you-line", href: "#suggestions" }, `${plural(counts.mine_pending, "suggestion")} of yours waiting for review`));
  const stars = state.npcs ? state.npcs.npcs.filter((n) => n.starred) : [];
  const side = el("div", { class: "you-side" },
    alerts.length ? el("div", { class: "you-alerts" }, alerts) : null,
    el("h4", { text: "Your NPCs" }),
    stars.length ? el("ul", { class: "you-stars" }, stars.slice(0, 10).map((n) => el("li", {},
      el("a", { href: `#npcs/${n.id}`, dir: "auto" }, el("span", { class: "star-mark", html: STAR }), n.name))))
      : el("p", { class: "room-empty", text: "Star the NPCs you care about on the NPCs page, and they gather here." }));
  return room(`Welcome back, ${me.name}`, el("a", { class: "room-link", href: "#npcs" }, "All NPCs"),
    el("div", { class: "you" }, mine, side), "wide you-room");
}

const D20 = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 2.5l8.5 4.8v9.4L12 21.5l-8.5-4.8V7.3z"/><path d="M12 7.2l4.6 8H7.4z"/><path d="M12 2.5v4.7M3.5 7.3l8.5-.1 8.5.1M3.5 7.3l3.9 7.9M20.5 7.3l-3.9 7.9M3.5 16.7l3.9-1.5M20.5 16.7l-3.9-1.5M12 21.5l-4.6-6.3M12 21.5l4.6-6.3"/></svg>';

// The DM plays no one: their seat is the world's. It holds what only they look
// after (numbering the sessions, saying which NPCs matter), and doesn't ask them
// to write, since the players read everything on the site.
function dmSeat() {
  const art = state.status.dm;
  const face = art && art.picture_still
    ? el("img", { class: "avatar lg", src: sizedImage(art.picture_still, 192), alt: "" })
    : el("span", { class: "avatar lg mono dm-mark", "aria-hidden": "true", html: D20 });
  const unnumbered = chronicle().filter((d) => d.kind === "recording" && !d.number);
  const npcs = state.npcs ? state.npcs.npcs : [];
  const newest = Math.max(-1, ...npcs.map((n) => n.last_n));
  const lately = newest >= 0 ? npcs.filter((n) => n.last_n === newest) : [];
  const unmarked = lately.filter((n) => !n.important);
  const jobs = [];
  if (unnumbered.length) {
    jobs.push(el("li", {}, el("button", { class: "inline-btn", type: "button", onclick: () => navigate("sessions") },
      `${plural(unnumbered.length, "session")} not numbered yet`),
      ". Number them on the Sessions page, so a question about “session 19” finds the right one."));
  }
  if (lately.length) {
    jobs.push(el("li", {}, `Met in ${lately[0].last}: `,
      ...lately.slice(0, 8).flatMap((n, i) => [i ? ", " : "", el("a", { href: `#npcs/${n.id}`, dir: "auto" }, n.name)]),
      lately.length > 8 ? ` and ${lately.length - 8} more` : "",
      unmarked.length ? ". Mark the ones who matter as important: the chats know important NPCs best." : "."));
  }
  return el("div", { class: "you-char dm-seat" },
    el("span", { class: "you-portrait" }, face),
    el("div", { class: "you-text" },
      el("span", { class: "you-label", text: "You run the world" }),
      el("span", { class: "you-name", text: "Dungeon Master" }),
      jobs.length ? el("ul", { class: "dm-jobs" }, jobs) : el("p", { class: "you-progress", text: "Nothing is waiting on you." }),
      el("p", { class: "you-nudge", text: "The players read everything here, and the chats answer them from it: keep the world's secrets off the site." }),
      el("a", { class: "art-link", href: "#art/dm" }, "Your picture and voice")));
}

function npcRoom() {
  const d = state.npcs;
  if (!d) return null;
  const important = d.npcs.filter((n) => n.important);
  const shown = (important.length ? important : [...d.npcs].sort((a, b) => b.last_n - a.last_n)).slice(0, 6);
  return room("NPCs", d.npcs.length ? el("a", { class: "room-link", href: "#npcs" }, `All ${d.npcs.length}`) : null,
    d.npcs.length ? el("div", { class: "room-body" },
      el("p", { class: "room-sub", text: important.length ? "Marked important for everyone" : "Seen most recently" }),
      el("ul", { class: "shelf-list" }, shown.map((n) => el("li", {}, el("a", { href: `#npcs/${n.id}` },
        el("span", { class: "shelf-title", dir: "auto", text: n.name }), el("span", { class: "shelf-sub", text: n.last || "added by hand" }))))))
      : el("p", { class: "room-empty", text: d.can_mark ? "No NPCs yet. The NPCs page can find them in the sessions." : "No NPCs yet. Add the first one on the NPCs page." }));
}

function loreRoom() {
  const l = state.lore;
  if (!l) return null;
  return room("Lore notes", l.notes.length > 4 ? el("a", { class: "room-link", href: "#lore" }, `All ${l.notes.length}`) : null,
    el("div", { class: "room-body" },
      l.notes.length ? el("ul", { class: "shelf-list" }, l.notes.slice(0, 4).map((n) => el("li", {}, el("a", { href: `#${shelfOf(n)}` },
        el("span", { class: "shelf-title", dir: "auto", text: n.title }), el("span", { class: "shelf-sub", text: n.topic })))))
        : el("p", { class: "room-empty", text: "Places, factions, legends: write down what the party learns, and the chats can answer from it." }),
      el("button", { class: "btn", type: "button", onclick: () => { state.openNote = true; navigate("lore"); } }, "Write a note")));
}

function partyRoom() {
  if (!mains().length && !companions().length) return null;
  const mine = state.status && state.status.user && state.status.user.character;
  return room("The party", null, el("ul", { class: "roster" },
    mains().map((c) => el("li", { class: c.id === mine ? "yours" : null }, el("a", { href: `#${c.id}`,
      onmouseenter: () => spotlight(c), onmouseleave: () => spotlight(null), onfocus: () => spotlight(c), onblur: () => spotlight(null) },
      // back from their page, their portrait flies home into this spot
      c.id === state.cameFrom ? flyTo(avatar(c, "lg")) : avatar(c, "lg"),
      el("span", { class: "roster-name", text: c.name }),
      c.id === mine ? el("span", { class: "roster-player", text: "You" })
        : c.player ? el("span", { class: "roster-player", text: c.player }) : null))),
    companions().length ? el("li", { class: "roster-more" }, el("a", { href: "#companions" },
      el("span", { class: "avatar-stack ring" }, companions().slice(0, 3).map((c) => avatar(c, "sm"))),
      el("span", { class: "roster-name", text: "Companions" }),
      el("span", { class: "roster-player", text: plural(companions().length, "companion") }))) : null), "wide");
}

function sessionsRoom() {
  const all = state.sessions;
  if (!all) return room("Sessions", null, el("p", { class: "room-empty", text: "Opening the sessions…" }));
  if (!all.length) return room("Sessions", null, el("p", { class: "room-empty",
    text: state.canEdit ? "No sessions yet. Transcribe a recording, then re-index in the Library." : "No sessions yet." }));
  const sorted = newestFirst(chronicle(all)), settle = (state.status && state.status.settle) || 0;
  return room("Sessions", el("a", { class: "room-link", href: "#sessions" }, sorted.length > 6 ? `All ${sorted.length} sessions` : "All sessions"),
    settle ? el("p", { class: "room-note" }, el("a", { href: "#sessions" }, `${plural(settle, "point")} from the session notes to settle`)) : null,
    el("ol", { class: "ledger" }, sorted.slice(0, 6).map((d) => el("li", {}, ledgerRow(d)))));
}

// Numbered ones first, highest first; then the rest, latest first.
const newestFirst = (sessions) => [...sessions].sort((a, b) => (b.number ?? -1) - (a.number ?? -1) || whenKey(b).localeCompare(whenKey(a)));
const whenKey = (d) => { const w = sessionWhen(d); return `${w.date} ${w.time}`; };
const sessionKey = (d) => d.session || `notes-${d.number}`;
const isoDay = (t) => `${t.getFullYear()}-${String(t.getMonth() + 1).padStart(2, "0")}-${String(t.getDate()).padStart(2, "0")}`;

// When it was played. Craig writes when it started recording in UTC, so that is shown on this
// computer's clock (a session that ran past midnight is the next day); a date or time set on the
// site is the table's own and shown as it is.
function sessionWhen(d) {
  let date = d.date || "", time = d.time || "";
  if (!time && d.start && d.start.includes("T") && date === d.start.slice(0, 10)) {
    const t = new Date(d.start);
    if (!Number.isNaN(t.getTime())) { date = isoDay(t); time = t.toTimeString().slice(0, 5); }
  }
  return { date, time, text: [longDate(date), time].filter(Boolean).join(", ") };
}

function sessionHeading(d) {
  if (d.number) return d.name ? `Session ${d.number}: ${d.name}` : `Session ${d.number}`;
  return d.name || sessionWhen(d).text || "Undated session";
}

const hoursOf = (s) => {
  const min = Math.max(1, Math.round(s / 60));   // rounded once, so 5 h 59.97 min is 6 h, never "5 h 60 min"
  return min >= 60 ? `${Math.floor(min / 60)} h${min % 60 ? ` ${min % 60} min` : ""}` : `${min} min`;
};

// A session in the ledger: its number, name and date. It opens the session's entry on the Sessions page.
function ledgerRow(d) {
  const when = sessionWhen(d).text;
  return el("a", { class: "ledger-row", href: `#sessions/${encodeURIComponent(sessionKey(d))}` },
    el("span", { class: "ledger-no" + (d.number ? "" : " none"), "aria-hidden": "true", text: d.number ?? "–" }),
    el("span", { class: "ledger-text" },
      el("span", { class: "ledger-date", dir: "auto", text: sessionHeading(d) }),
      el("span", { class: "ledger-sub", text: [d.number || d.name ? when : "Not numbered yet",
        d.parts && d.parts.length > 1 ? plural(d.parts.length, "recording") : ""].filter(Boolean).join(" · ") })));
}

// Set the question box up for one session: the story chat, searching only that session.
function askAboutSession(d) {
  if (state.controller) return;
  state.scope = "story";
  const ids = (d.parts || [d]).map((x) => x.path);
  state.focus.story = [{ key: ids.join("|"), title: d.parts && d.parts.length > 1 ? sessionHeading(d) : d.title, ids }];
  saveState(); syncScope();
  const q = $("#question");
  q.value = d.number ? `What happened in session ${d.number}?` : "What happened in this session?";
  q.dispatchEvent(new Event("input"));
  q.focus(); q.select();
}

function rulesRoom() {
  const r = state.rules;
  if (!r) return room("Rules", null, el("p", { class: "room-empty", text: "Opening the rules…" }));
  const books = sortBooks(r.books.filter((b) => !b.house));
  const house = r.house.length + r.books.filter((b) => b.house).reduce((n, b) => n + b.entries, 0);
  const row = (title, sub, href) => el("li", {}, el("a", { href }, el("span", { class: "shelf-title", text: title }),
    el("span", { class: "shelf-sub", text: sub })));
  return room("Rules", el("a", { class: "room-link", href: "#rules" }, "Books & house rules"),
    el("div", { class: "room-body" },
      el("ul", { class: "shelf-list" },
        row("House rules", house ? plural(house, "rule") : "None yet", "#rules"),
        row("Rulings from the sessions", r.rulings ? plural(r.rulings, "ruling") : "None found yet", "#rules/sessions"),
        books.slice(0, 4).map((b) => row(b.title, b.entries ? plural(b.entries, "section") : "Can't be searched yet",
          b.entries ? `#rules/book/${b.id}` : "#rules"))),
      el("button", { class: "btn", type: "button", onclick: () => $('#scope input[value="rules"]').click() }, "Ask the rules chat")));
}

function questionsRoom() {
  const convs = state.convs.filter((c) => c.messages.length).slice(0, 5);
  return room("Your questions",
    convs.length ? el("button", { class: "room-link", type: "button", onclick: revealQuestions }, "All questions") : null,
    convs.length ? el("ul", { class: "recent" }, convs.map((c) => el("li", {},
      el("button", { type: "button", onclick: () => openConversation(c.id) },
        el("span", { class: "recent-q", dir: "auto", text: c.title || "Untitled" }),
        el("span", { class: "recent-when", text: `${scopeOf(c) === "rules" ? "Rules chat, " : ""}${fmtDate(c.updated)}` })))))
    : el("p", { class: "room-empty", text: "Ask something below. Your questions are kept here, in this browser." }));
}

function comicsRoom() {
  const comics = state.comics || [];
  if (!comics.length) return null;
  return room("Comics", comics.length > 3 ? el("a", { class: "room-link", href: "#comics" }, `All ${comics.length} comics`) : null,
    el("ul", { class: "covers" }, comics.slice(0, 3).map((m) => el("li", {}, el("a", { href: `#comics/${m.id}` },
      el("img", { src: sizedImage(m.pages[0], 320), alt: "", loading: "lazy" }),
      el("span", { class: "cover-title", dir: "auto", text: m.title }))))));
}

function libraryRoom() {
  const s = state.status;
  if (!s) return null;
  return el("section", { class: "room wide library-line" },
    el("p", {}, s.documents
      ? `The Library holds ${plural(s.documents, "file")}: notes, character sheets, rulebooks and session transcripts.`
      : "The Library is empty. Add your notes, character sheets and rulebooks there."),
    el("button", { class: "btn", type: "button", onclick: () => navigate("library") }, state.canEdit ? "Add to the Library" : "Open the Library"));
}

/* ---------------------------------------------------------------- library */

function setNote(text, isError = false) {
  const note = $("#library-note");
  if (!note) return;   // they've gone to another page meanwhile
  note.textContent = text;
  note.classList.toggle("error", isError);
}

function docRow(doc, deletable) {
  const kind = doc.kind === "transcript" ? "Session" : doc.kind === "rules" ? "rules" : doc.kind;
  const row = el("li", { class: "doc" },
    el("span", { class: "kind" + (doc.kind === "transcript" ? " transcript" : ""), text: kind }),
    el("div", { style: "min-width:0" },
      el("div", { class: "name", dir: "auto", title: doc.path, text: doc.title }),
      el("div", { class: "meta", text: `${doc.passages} passages · ${doc.indexed || ""}` })));
  if (deletable) {
    const what = el("button", { class: "link-btn doc-what", type: "button", text: "What is it?", "aria-label": `What ${doc.title} is` });
    what.addEventListener("click", () => {
      const open = row.nextElementSibling;
      if (open && open.classList.contains("doc-kind")) { open.remove(); return; }
      const fields = kindFields(doc.path.split("/").pop(), guessFolder(doc.path));
      const move = el("button", { class: "btn btn-primary", type: "button", text: "Move it" });
      const box = el("li", { class: "doc-kind" }, fields.node,
        el("div", { class: "what-actions" }, move, el("button", { class: "link-btn", type: "button", onclick: () => box.remove() }, "Cancel")));
      move.addEventListener("click", async () => {
        move.disabled = true;
        try {
          const r = await api("/api/documents/kind", jsonBody("POST", { path: doc.path, ...fields.value() }));
          setNote([r.moved === doc.path ? "It's there already." : `Moved to ${r.moved.replace(/\//g, "\\")}.` + (r.summary ? ` Index: ${r.summary}` : ""),
            ...(r.compared || []).map((c) => (c.started ? "Comparing it with its session: see it on the Sessions page." : c.why))].join(" "));
          filesChanged();
        } catch (e) { setNote(`Not moved: ${e.message}`, true); move.disabled = false; }
      });
      row.after(box);
    });
    row.append(what);
    const del = el("button", { class: "icon-btn del", type: "button", "aria-label": `Delete ${doc.title}` }, xIcon());
    confirmButton(del, "Delete", async () => {
      setNote(`Deleting ${doc.title} and re-indexing…`);
      try {
        const r = await api(`/api/documents?path=${encodeURIComponent(doc.path)}`, { method: "DELETE" });
        setNote(`Deleted. It's kept in ${r.kept.replace(/\//g, "\\")}, to bring back by hand. Index: ${r.summary}`);
      } catch (e) { setNote(`Could not delete: ${e.message}`, true); }
      filesChanged();
    });
    row.append(del);
  } else {
    row.append(el("span"));
  }
  return row;
}

// The Library's page: the files the chats read. Admins add and remove them, and re-index, here.
function renderLibrary() {
  pageTitle("Library");
  const input = el("input", { type: "file", id: "file-input", multiple: true, accept: ".pdf,.md,.markdown,.txt,.docx,.html,.htm" });
  const zone = el("label", { class: "dropzone", id: "dropzone", for: "file-input" }, input,
    el("span", { class: "dropzone-title", text: "Add documents" }),
    el("span", { class: "dropzone-hint", text: "Drop PDF, Markdown, Word, text or HTML files here, or click to choose. You'll say what each is: a book, a session, a character's sheet, lore or a rules book." }));
  input.addEventListener("change", () => askWhat(input.files));
  ["dragenter", "dragover"].forEach((t) => zone.addEventListener(t, (e) => { e.preventDefault(); zone.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => zone.addEventListener(t, () => zone.classList.remove("over")));
  zone.addEventListener("drop", (e) => { e.preventDefault(); askWhat(e.dataTransfer.files); });
  $("#profile").replaceChildren(el("div", { class: "profile-inner library-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Reference" }),
      el("h2", { text: "Library" }),
      el("p", { class: "muted", text: "The files the chats read: your lore, campaign notes, character sheets and rulebooks." })),
    zone,
    el("div", { class: "library-actions" },
      el("button", { class: "btn", id: "reindex", type: "button", onclick: reindexLibrary }, "Re-index"),
      el("span", { class: "muted small", id: "docs-dir" })),
    el("p", { class: "library-note", id: "library-note", role: "status" }),
    el("div", { id: "doc-groups" }, el("p", { class: "muted small", text: "Opening the Library…" }))));
  loadDocuments();
}

async function loadDocuments() {
  const groups = $("#doc-groups");
  if (!groups) return;
  try {
    const { documents, documents_dir } = await api("/api/documents");
    if (!groups.isConnected) return;
    $("#docs-dir").textContent = documents_dir ? documents_dir.split(/[\\/]/).slice(-2).join("/") : "";
    const files = documents.filter((d) => d.kind !== "transcript" && d.collection !== "rules");
    const books = documents.filter((d) => d.collection === "rules");
    const sessions = documents.filter((d) => d.kind === "transcript").length;
    groups.replaceChildren(
      el("div", { class: "doc-group" }, el("h3", { text: `Documents · ${files.length}` }),
        files.length ? el("ul", { class: "doc-list" }, files.map((d) => docRow(d, state.canEdit)))
                     : el("p", { class: "muted small", text: state.canEdit ? "None yet. Add files above." : "None yet." })),
      el("div", { class: "doc-group" }, el("h3", { text: `Rulebooks and rules · ${books.length}` }),
        books.length ? el("ul", { class: "doc-list" }, books.map((d) => docRow(d, false)))
                     : el("p", { class: "muted small", text: "Rulebooks in data/Books are added on re-index." })),
      el("div", { class: "doc-group" }, el("h3", { text: `Session transcripts · ${sessions}` }),
        el("p", { class: "muted small" },
          sessions ? "They're listed, numbered and asked about on the " : "Transcripts in data/transcripts are added on re-index, then listed on the ",
          el("a", { href: "#sessions" }, "Sessions"), " page.")));
  } catch (e) {
    if (groups.isConnected) groups.replaceChildren(el("p", { class: "muted small", text: `Could not load the library: ${e.message}` }));
  }
}

/* --------------------------------------------------------------- glossary */
// config/glossary.txt, the campaign's names: Gemini reads it when it corrects a transcript,
// and the AI with every question. Everyone reads it here; the DM and admins add to it, or edit it as text.

function renderGlossary() {
  pageTitle("Glossary");
  const page = el("div", { class: "profile-inner glossary-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Reference" }),
      el("h2", { text: "Glossary" }),
      el("p", { class: "muted", text: "The campaign's names and words, spelled the way the table wants them. Gemini reads it when it corrects a transcript, and the AI reads it with every question. The DM and admins add to it." })),
    el("p", { class: "muted small", text: "Opening the glossary…" }));
  $("#profile").replaceChildren(page);
  api("/api/glossary").then((g) => drawGlossary(page, g))
    .catch((e) => page.isConnected && page.lastChild.replaceWith(el("p", { class: "note error", role: "alert", text: `Could not open the glossary: ${e.message}` })));
}

// `lit`: a line just added, to show where it went
function drawGlossary(page, g, note = null, lit = "") {
  if (!page.isConnected) return;
  const redraw = (next, n, l) => { drawGlossary(page, next, n, l); refreshStatus(); };
  const say = el("p", { class: "library-note" + (note && note.error ? " error" : ""), role: "status", text: note ? note.text : "" });
  const fail = (e) => { say.className = "library-note error"; say.textContent = e.message; };
  // the NPCs still missing stay open, under the same section, while the DM adds them one by one
  const was = page.querySelector(".glossary-missing");
  const kept = was && { open: was.open, section: was.querySelector("select").value };
  const tools = g.can_edit ? [glossarySync(g, redraw, fail, kept), glossaryAdd(g, redraw, fail)] : [];
  page.replaceChildren(...[page.firstChild, say, ...tools,
    ...glossaryList(g, g.can_edit ? () => glossaryEditor(page, g, redraw) : null)].filter(Boolean));
  const line = lit && [...page.querySelectorAll(".glossary-lines li")].find((li) => li.dataset.text === lit);
  if (line) {
    line.scrollIntoView({ block: "center", behavior: calm() ? "auto" : "smooth" });
    lightUp(line);
  }
}

// Where the glossary and the NPC pages name someone differently, which side to believe,
// and the NPCs the glossary doesn't have yet. A name changed on an NPC's page changes
// the glossary by itself; what's left here is older, or was written differently on each side.
function glossarySync(g, redraw, fail, kept) {
  const diffs = g.renames, missing = g.missing || [];
  const post = async (url, body, button, said) => {
    button.disabled = true;
    try { const next = await api(url, jsonBody("POST", body)); redraw(next, { text: said(next) }); }
    catch (e) { button.disabled = false; fail(e); }
  };
  const when = (x) => (x.named_when ? ` ${ago(x.named_when)}` : "");
  const why = (x) => ({
    page: `${x.named_by} renamed the page from ${x.to}${when(x)}, so the glossary is behind.`,
    glossary: "Found in the sessions under a misheard name: the glossary lists it as another way of writing it.",
    conflict: `${x.named_by} named the page ${x.name}${when(x)}, but the glossary ${x.sure ? `writes it ${x.to}` : `has ${x.to}, which sounds like it`}. Which is right?`,
    check: "Found in the sessions. The names only sound alike, so check they're the same one.",
  })[x.advice];
  const row = (x) => {
    const said = {
      page: () => `The glossary calls them ${x.name} now, and keeps ${x.to} under Other spellings.`,
      glossary: () => (x.into ? `${x.name} joined ${x.to}: their moments and spellings are on ${x.to}'s page now.`
        : `${x.name} is ${x.to} now. The old spelling still finds them, and the glossary lists it under Other spellings.`),
      skip: () => `${x.name} stays as it is, and so does the glossary.`,
    };
    const act = (body, kind) => (e) => post("/api/glossary/renames", { npc: x.npc, to: x.to, ...body }, e.currentTarget, said[kind]);
    const usePage = el("button", { class: "btn" + (x.advice === "page" ? " btn-primary" : ""), type: "button", dir: "auto",
      title: `The glossary's line for ${x.to} says ${x.name} instead`, onclick: act({ keep: "page" }, "page") }, `Use “${x.name}”`);
    const useGlossary = el("button", { class: "btn" + (x.advice === "glossary" ? " btn-primary" : ""), type: "button", dir: "auto",
      title: x.into ? `They become one NPC, on ${x.to}'s page` : `The NPC page is renamed ${x.to}`,
      onclick: act({}, "glossary") }, x.into ? `Merge into ${x.to}` : `Use “${x.to}”`);
    return el("li", { class: "rename-row sync-row" + (x.advice === "conflict" ? " conflict" : "") },
      el("div", { class: "sync-names" },
        el("span", { class: "sync-side" }, el("span", { class: "sync-label", text: "NPC page" }),
          el("a", { href: `#npcs/${x.npc}`, dir: "auto", text: x.name })),
        el("span", { class: "rename-arrow", "aria-hidden": "true", text: "≠" }),
        el("span", { class: "sync-side" }, el("span", { class: "sync-label", text: "Glossary" }), el("strong", { dir: "auto", text: x.to }))),
      el("p", { class: "sync-why", text: why(x) }),
      x.line ? el("p", { class: "rename-line", dir: "auto", text: x.line }) : null,
      el("div", { class: "rename-actions" }, usePage, useGlossary,
        el("button", { class: "inline-btn", type: "button", onclick: act({ skip: true }, "skip") }, "Not the same")));
  };
  // Sync takes the clear ones: names changed on the pages go into the glossary, misheard pages take the glossary's
  const clear = diffs.filter((x) => x.advice === "page" || (x.advice === "glossary" && !x.into));
  const ups = clear.filter((x) => x.advice === "page").length, downs = clear.length - ups;
  const left = diffs.length - clear.length;
  const sync = clear.length ? el("div", { class: "sync-bar" },
    el("button", { class: "btn btn-primary", type: "button", onclick: (e) => post("/api/glossary/sync", {}, e.currentTarget, (next) => {
      const s = next.synced, done = [];
      if (s.glossary.length) done.push(`the glossary writes ${listOf(s.glossary)} as ${s.glossary.length === 1 ? "the page does" : "their pages do"}`);
      if (s.pages.length) done.push(`${plural(s.pages.length, "NPC page")} took the glossary's spelling (${listOf(s.pages)})`);
      return done.length ? `In step: ${done.join(", and ")}.${next.renames.length ? ` ${plural(next.renames.length, "difference")} left for you.` : ""}`
        : "Nothing was clear enough to sync.";
    }) }, `Sync ${clear.length}`),
    el("span", { class: "muted small", text: [ups ? `${plural(ups, "name")} from the NPC pages into the glossary` : "",
      downs ? `the glossary's spelling onto ${plural(downs, "NPC page")}` : ""].filter(Boolean).join("; ")
      + (left ? `. ${left === 1 ? "One needs" : `${left} need`} you below.` : ".") })) : null;
  return el("section", { class: "glossary-renames" },
    el("h3", { class: "section-label" }, "The glossary and the NPC pages",
      el("span", { class: "label-meta", text: diffs.length ? plural(diffs.length, "difference") : "in step" })),
    el("p", { class: "muted small", text: diffs.length
      ? "Names they write differently, and which side to believe. Either way, the other spelling is kept, so the transcripts still find them."
      : "They agree on every NPC's name. A name changed on an NPC's page changes here too." }),
    sync,
    diffs.length ? el("ul", { class: "rename-list" }, diffs.map(row)) : null,
    missing.length ? glossaryMissing(g, missing, post, kept) : null);
}

// NPCs the glossary has no line for: adding one helps Gemini spell them in the next transcript
function glossaryMissing(g, missing, post, kept) {
  const sections = g.name_sections || [];
  const pick = el("select", {}, (sections.length ? sections : ["Campaign names"]).map((t, i, all) =>
    el("option", { value: t, selected: t === (all.includes(kept && kept.section) ? kept.section
      : all.find((x) => /npc|campaign/i.test(x)) || all[0]) }, t)));
  const add = (ids) => (e) => post("/api/glossary/npcs", { npcs: ids, section: pick.value }, e.currentTarget,
    (next) => `Added ${listOf(next.added)} under ${pick.value}, with their other spellings. Gemini and the chats use them from the next transcript and question.`);
  const important = missing.filter((x) => x.important);
  return el("details", { class: "glossary-missing", open: Boolean(kept && kept.open) },
    el("summary", {}, "NPCs the glossary doesn't have yet", el("span", { class: "label-meta", text: missing.length })),
    el("p", { class: "muted small", text: "Adding one writes their name and the first sentence of their summary, and their other spellings under Other spellings." }),
    el("div", { class: "form-row missing-tools" },
      el("label", { class: "field" }, el("span", { text: "Add them under" }), pick),
      important.length ? el("button", { class: "btn", type: "button", onclick: add(important.map((x) => x.npc)) },
        important.length === 1 ? "Add the important one" : `Add the ${important.length} important ones`) : null),
    el("ul", { class: "missing-list" }, missing.map((x) => el("li", { class: "missing-row" },
      el("div", { class: "missing-who" },
        el("a", { href: `#npcs/${x.npc}`, dir: "auto", text: x.name }),
        x.important ? el("span", { class: "imp-badge", text: "Important" }) : null,
        x.sessions ? el("span", { class: "muted small", text: `in ${plural(x.sessions, "session")}` }) : null,
        x.summary ? el("span", { class: "missing-summary", dir: "auto", text: x.summary }) : null),
      el("button", { class: "inline-btn", type: "button", onclick: add([x.npc]) }, "Add")))));
}

function glossaryAdd(g, redraw, fail) {
  const sections = g.sections.filter((s) => s.title);
  if (!sections.length) sections.push({ title: "Campaign names", spellings: false });
  const select = el("select", {}, sections.map((s) => el("option", { value: s.title }, s.title)));
  select.value = (sections.find((s) => /campaign/i.test(s.title)) || sections[0]).title;
  const input = el("input", { type: "text", dir: "auto", maxlength: 600, autocomplete: "off", required: true });
  const hint = el("span", { class: "form-note" });
  const explain = () => {
    const spellings = (sections.find((s) => s.title === select.value) || {}).spellings;
    input.placeholder = spellings ? "Valthoraak / Falorak / فالثوراك" : "Valthoraak -- the BBEG; misheard as Falorak";
    hint.textContent = spellings ? "Every way it gets written, separated by /. The first is the one to use."
      : "The name first, then what it is or how it gets misheard.";
  };
  select.addEventListener("change", explain);
  explain();
  const add = el("button", { class: "btn btn-primary", type: "submit" }, "Add");
  return el("form", { class: "glossary-add", onsubmit: async (e) => {
    e.preventDefault();
    const line = input.value.trim().split(/\s+/).join(" ");
    if (!line) return;
    add.disabled = true;
    try {
      const next = await api("/api/glossary/lines", jsonBody("POST", { section: select.value, line }));
      redraw(next, { text: `Added to ${select.value}. The AI uses it from the next question.` }, line);
    } catch (err) { add.disabled = false; fail(err); }
  } },
    el("h3", { class: "section-label", text: "Add to the glossary" }),
    el("div", { class: "form-row" },
      el("label", { class: "field" }, el("span", { text: "Section" }), select),
      el("label", { class: "field grow" }, el("span", { text: "Name, and what it is" }), input)),
    el("div", { class: "form-actions" }, add, hint));
}

// Every section and its lines, with a search over them; the notes ('#' lines) are left out.
function glossaryList(g, edit) {
  const box = el("div", { class: "glossary-sections" }, g.sections.map((s) => el("section", { class: "glossary-section" },
    el("h3", { class: "section-label" }, s.title || "At the top", el("span", { class: "label-meta", text: s.lines.length })),
    el("ul", { class: "glossary-lines" }, s.lines.map((l) => glossaryLine(l, s.spellings))))));
  const none = el("p", { class: "muted small", hidden: true, text: "Nothing in the glossary has those words." });
  const search = el("input", { type: "search", class: "rule-search-input", dir: "auto", placeholder: "Find a name or a word",
    "aria-label": "Find in the glossary", oninput: () => {
      const q = search.value.trim().toLowerCase();
      let any = false;
      for (const section of box.children) {
        let shown = 0;
        for (const li of section.querySelectorAll("li")) {
          li.hidden = Boolean(q) && !li.dataset.text.toLowerCase().includes(q);
          shown += !li.hidden;
        }
        section.hidden = !shown;
        any ||= shown > 0;
      }
      none.hidden = any;
    } });
  const changed = g.changed ? ` Last changed on the site by ${g.changed.by || "someone"} on ${g.changed.when}.` : "";
  return [
    el("div", { class: "rule-tools" }, el("div", { class: "rule-search" }, search),
      edit ? el("button", { class: "btn", type: "button", onclick: edit }, "Edit as text") : null),
    g.sections.length ? box : el("p", { class: "muted", text: edit ? "The glossary is empty. Add the campaign's names above." : "The glossary is empty." }), none,
    edit ? el("p", { class: "glossary-foot muted small", text: `Saved in ${g.file}.${changed} Its notes (lines starting with #) aren't shown here; Edit as text has them.` })
      : el("p", { class: "glossary-foot muted small", text: `${changed.trim()} A name missing or spelled wrong? Tell the DM.`.trim() })];
}

function glossaryLine(l, spellings) {
  if (spellings) {   // "Hareedy / Haridy / هريدي -- a note"
    const cut = l.text.indexOf(" -- ");
    const names = (cut < 0 ? l.text : l.text.slice(0, cut)).split("/").map((x) => x.trim()).filter(Boolean);
    return el("li", { "data-text": l.text },
      el("strong", { dir: "auto", text: names[0] || l.text }),
      // the "/" outside each name, or an Arabic one carries it to its far side
      names.slice(1).flatMap((n) => [el("span", { class: "sep", "aria-hidden": "true", text: "/" }), el("span", { class: "also", dir: "auto", text: n })]),
      cut >= 0 ? el("span", { class: "gloss-rest", dir: "auto", text: ` ${l.text.slice(cut + 1)}` }) : null);
  }
  return el("li", { "data-text": l.text, dir: "auto" }, l.head ? el("strong", { text: l.head }) : null, l.head ? l.text.slice(l.head.length) : l.text);
}

function glossaryEditor(page, g, redraw) {
  const area = el("textarea", { class: "glossary-text", spellcheck: "false", "aria-label": "The glossary, as text" });
  area.value = g.text;
  const say = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button", onclick: async () => {
    save.disabled = true;
    try { redraw(await api("/api/glossary", jsonBody("PUT", { text: area.value, version: g.version })), { text: "Saved. The AI uses it from the next question." }); }
    catch (e) { save.disabled = false; say.className = "form-note error"; say.textContent = e.message; }
  } }, "Save");
  page.replaceChildren(page.firstChild, el("section", { class: "glossary-editor" },
    el("h3", { class: "section-label", text: "The glossary, as text" }),
    el("p", { class: "muted small", text: "“## ” starts a section, and lines starting with # are notes for whoever edits it. Under Other spellings: one name per line, every way it gets written, separated by /, the one to use first." }),
    area,
    el("div", { class: "form-actions" }, save,
      el("button", { class: "btn", type: "button", onclick: () => drawGlossary(page, g) }, "Cancel"), say)));
  area.focus({ preventScroll: true });
  area.setSelectionRange(0, 0);
  area.scrollTop = 0;
}

async function reindexLibrary() {
  const btn = $("#reindex");
  btn.disabled = true;
  setNote("Indexing new and changed files…");
  refreshStatus();
  try { const r = await api("/api/reindex", { method: "POST" }); setNote(`Index: ${r.summary}`); }
  catch (e) { setNote(`Re-index failed: ${e.message}`, true); }
  finally { btn.disabled = false; filesChanged(); }
}

// Files came, went or were renumbered: the pages and counts that show them ask again.
function filesChanged() {
  loadFocusOptions.reset(); loadSessions.reset();
  if (state.view.kind === "library") loadDocuments();
  if (state.view.kind === "sessions") renderSessions();
  else loadSessions().then(renderPartyList, () => {});
  refreshStatus();
}

// What a Library file is (app.py file_place): each kind has its folder, which the rest of the site reads.
const FILE_KINDS = {
  book: "A book or other writing",
  session: "A session: its notes, write-up or transcript",
  character: "A character's sheet",
  lore: "Lore: the world, its places and people",
  rules: "A rules book (for the rules chat)",
};
const SESSION_IN_NAME = /(?:^|[^a-z])(?:session|sess|s)[\s_.#-]*0*(\d{1,4})(?!\d)/i;
const DATE_IN_NAME = /(?<!\d)(\d{4}-\d{2}-\d{2})(?!\d)/;
const nameSlug = (t) => t.toLowerCase().normalize("NFKD").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");

// the kind a file already in the Library is, from its folder
function guessFolder(path) {
  const folder = path.split("/").slice(-2, -1)[0];
  return { sessions: "session", characters: "character", lore: "lore", rules: "rules" }[folder] || "book";
}

// The fields saying what one file is: its kind, and the session's number and date, or whose sheet.
function kindFields(name, kind = null) {
  const stem = name.replace(/\.[^.]+$/, "");
  const characters = (state.party && state.party.characters) || [];
  const whose = characters.find((c) => [c.name, c.id].some((n) => n && nameSlug(stem).split("-").includes(nameSlug(n))));
  const number = (stem.match(SESSION_IN_NAME) || [])[1] || "";
  kind = kind || (number ? "session" : whose ? "character" : "book");
  const id = `k${Math.random().toString(36).slice(2, 8)}`;
  const pick = el("select", { id: `${id}-kind`, "aria-label": `What ${name} is` },
    Object.entries(FILE_KINDS).map(([k, label]) => el("option", { value: k, selected: k === kind }, label)));
  const num = el("input", { type: "number", min: 1, max: 9999, value: number, id: `${id}-n`, placeholder: "12" });
  const day = el("input", { type: "date", value: (stem.match(DATE_IN_NAME) || [])[1] || "", id: `${id}-d` });
  const who = el("select", { id: `${id}-c` }, el("option", { value: "", text: characters.length ? "Whose?" : "No characters in the party yet" }),
    characters.map((c) => el("option", { value: c.id, selected: whose && c.id === whose.id }, c.name)));
  const sessionBits = el("span", { class: "what-more" },
    el("label", { for: num.id, text: "Session" }), num, el("label", { for: day.id, text: "played on" }), day,
    el("span", { class: "muted small", text: "(the day if you like)" }));
  const characterBits = el("span", { class: "what-more" }, el("label", { for: who.id, text: "Whose" }), who);
  const sync = () => {
    sessionBits.hidden = pick.value !== "session";
    characterBits.hidden = pick.value !== "character";
  };
  pick.addEventListener("change", sync);
  sync();
  return {
    node: el("div", { class: "what-row" }, el("span", { class: "what-name", dir: "auto", text: name }), pick, sessionBits, characterBits),
    value: () => {
      const v = { kind: pick.value };
      if (pick.value === "session") {
        if (num.value) v.session = Number(num.value);
        if (day.value) v.date = day.value;
      }
      if (pick.value === "character") v.character = who.value;
      return v;
    },
  };
}

// Files dropped or chosen: asked what each is before they go in.
async function askWhat(fileList) {
  const files = [...fileList];
  const input = $("#file-input");
  if (input) input.value = "";
  if (!files.length) return;
  await loadParty();
  $("#ask-what")?.remove();
  const rows = files.map((f) => ({ f, fields: kindFields(f.name) }));
  const add = el("button", { class: "btn btn-primary", type: "button", text: files.length > 1 ? `Add the ${files.length}` : "Add it" });
  const box = el("div", { class: "ask-what", id: "ask-what", role: "group", "aria-labelledby": "ask-what-title" },
    el("p", { class: "small", id: "ask-what-title" }, el("b", { text: "What is it?" }),
      " A session's file shows on the Sessions page under its number; a character's sheet on their page; a rules book is read by the rules chat."),
    el("ul", {}, rows.map((r) => el("li", {}, r.fields.node))),
    el("div", { class: "what-actions" }, add, el("button", { class: "link-btn", type: "button", onclick: () => box.remove() }, "Cancel")));
  add.addEventListener("click", async () => {
    box.remove();
    // the same kind together (a session or a sheet is its own), so the index is made once for them
    const groups = new Map();
    for (const r of rows) {
      const meta = r.fields.value(), key = JSON.stringify(meta);
      if (!groups.has(key)) groups.set(key, { meta, files: [] });
      groups.get(key).files.push(r.f);
    }
    for (const g of groups.values()) await upload(g.files, "ask", g.meta);
  });
  $("#library-note").after(box);
}

// A file called like one in the Library already, with other contents: asked, file by file, whether it
// replaces the old one (put aside in data\documents\.deleted) or both are kept.
function askSameName(files, meta = {}) {
  const note = $("#library-note");
  if (!note || !files.length) return;
  const old = $("#same-name");
  const box = old || el("div", { class: "same-name", id: "same-name", role: "group", "aria-label": "Files with the same name" });
  const rows = files.map((f) => {
    const li = el("li", {}, el("span", { dir: "auto" }, el("b", { text: f.name }),
      meta.kind === "character" ? " would stand in for the sheet there now." : " is in the Library already, with other contents."));
    const pick = (how) => { li.remove(); if (!box.querySelector("li")) box.remove(); upload([f], how, meta); };
    li.append(el("span", { class: "same-name-actions" },
      el("button", { class: "btn btn-primary", type: "button", onclick: () => pick("replace") }, "Replace it"),
      el("button", { class: "btn", type: "button", onclick: () => pick("keep") }, "Keep both"),
      el("button", { class: "link-btn", type: "button", onclick: () => { li.remove(); if (!box.querySelector("li")) box.remove(); } }, "Don't add it")));
    return li;
  });
  if (old) {
    old.querySelector("ul").append(...rows);
    return;
  }
  box.append(el("p", { class: "small", text: "Replace the old one with the new, or keep both (the new one gets a (2) after its name, and the chat reads both)? A replaced file is kept in data\\documents\\.deleted." }),
    el("ul", {}, rows));
  note.after(box);
}

async function upload(fileList, sameName = "ask", meta = { kind: "book" }) {
  const files = [...fileList];
  if (!files.length) return;
  const form = new FormData();
  files.forEach((f) => form.append("files", f, f.name));
  form.append("same_name", sameName);
  for (const [k, v] of Object.entries(meta)) form.append(k, v);
  setNote(`Uploading ${files.length} file${files.length > 1 ? "s" : ""} and indexing… large PDFs take a minute.`);
  const btn = $("#reindex"), input = $("#file-input");
  btn.disabled = true;
  try {
    const r = await api("/api/documents", { method: "POST", body: form });
    const rejected = Object.entries(r.rejected || {}).map(([n, why]) => `${n}: ${why}`);
    const failed = Object.entries(r.failed || {}).map(([n, why]) => `${n.split("/").pop()}: ${why}`);
    const parts = [];
    const renamed = sameName === "keep" ? r.saved : [];
    const where = { session: "to the sessions", character: "as the sheet", lore: "to the lore", rules: "to the rules books" }[meta.kind];
    if (r.saved.length) parts.push(`Added ${r.saved.length === 1 ? r.saved[0] : r.saved.length}${where ? ` ${where}` : ""}. Index: ${r.summary}.`);
    if ((r.replaced || []).length) parts.push(`Replaced ${r.replaced.join(", ")}; the old one is in data\\documents\\.deleted.`);
    if (renamed.length) parts.push(`Both kept: the new one is ${renamed.join(", ")}.`);
    if (rejected.length) parts.push(`Not added: ${rejected.join("; ")}.`);
    if (failed.length) parts.push(`Could not read: ${failed.join("; ")}.`);
    if ((r.same || []).length) parts.push(`${plural(r.same.length, "file")} with the same name as one there: choose below.`);
    for (const c of r.compared || []) parts.push(c.started ? `Comparing ${c.note.split("/").pop()} with its session: see it on the Sessions page.` : c.why);
    setNote(parts.join(" "), (!r.saved.length && !(r.same || []).length) || failed.length > 0);
    askSameName(files.filter((f) => (r.same || []).includes(f.name)), meta);
  } catch (e) {
    setNote(`Upload failed: ${e.message}`, true);
  } finally {
    btn.disabled = false;
    input.value = "";
    filesChanged();
  }
}

/* --------------------------------------------------------------- sessions */

// The campaign as it happened, newest first: each session's number, name and date, who was at
// the table, the notes written about it, the NPCs met and the rulings made. Asking about one is
// a button of its own. The DM and admins set each one's number, date, time and name here.
let litSession = null;    // the session to come back to after a change redraws the page
async function renderSessions() {
  pageTitle("Sessions");
  const box = $("#profile");
  loadSessions.reset();
  loadSettled.reset();
  let all;
  try { [all] = await Promise.all([loadSessions(), loadParty().catch(() => null), loadNpcs().catch(() => null), loadLevels().catch(() => null), loadRecaps().catch(() => null), loadSettled().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "sessions") return;
  renderPartyList();
  const was = $(".sessions-page #library-note");   // what a change said stays through the redraw
  const entries = chronicle(all);
  const unnumbered = entries.filter((d) => d.kind === "recording" && !d.number).length;
  const top = Math.max(0, ...entries.map((d) => d.number || 0));
  box.replaceChildren(el("div", { class: "profile-inner sessions-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Chronicle" }),
      el("h2", { text: "Sessions" }),
      el("p", { class: "muted", text: state.canNumber
        ? `The campaign so far, newest first. Give each session its number, when it was played and a name${top ? `; the next one is session ${top + 1}` : ""}.`
          + (unnumbered ? ` ${plural(unnumbered, "session")} still ${unnumbered === 1 ? "has" : "have"} no number.` : "")
        : "The campaign so far, newest first." })),
    el("p", { class: "library-note" + (was && was.classList.contains("error") ? " error" : ""), id: "library-note", role: "status", text: was ? was.textContent : "" }),
    settleWaiting(),
    entries.length ? el("ol", { class: "chronicle" }, newestFirst(entries).map((d) => el("li", {}, sessionCard(d, top))))
      : el("p", { class: "muted note", text: state.canEdit ? "No sessions yet. Transcribe a recording, then re-index in the Library." : "No sessions yet." })));
  refillSettled();
  const key = litSession || state.view.id;
  litSession = null;
  // a link can name any part of a session: its card is under the first part's name
  const entry = key && entries.find((d) => d.parts.some((x) => sessionKey(x) === key));
  const at = entry && document.getElementById(`session-${sessionKey(entry)}`);
  if (at) { at.scrollIntoView({ block: "start" }); if (state.view.id === key) lightUp(at); }
}

function sessionCard(d, top) {
  const key = sessionKey(d), when = sessionWhen(d), parts = d.parts || [d];
  const card = el("article", { class: "session-card" + (d.number ? "" : " unnumbered"), id: `session-${key}` });
  const characters = state.party ? state.party.characters : [], npcs = state.npcs ? state.npcs.npcs : [];
  // a player who left the party is an NPC now (Lord Riven): their seat opens their page
  const table = d.speakers.map((name) => {
    const c = characters.find((x) => sameName(x.name, name)), n = !c && npcs.find((x) => sameName(x.name, name));
    return c ? el("a", { class: "seat", href: `#${c.id}` }, avatar(c, "sm"), el("span", { text: c.name }))
      : n ? el("a", { class: "seat", href: `#npcs/${n.id}`, dir: "auto" }, el("span", { text: n.name }))
      : el("span", { class: "seat", dir: "auto" }, el("span", { text: name }));
  });
  // the names it keeps coming back to, then the NPCs met in it that the count missed
  const met = npcs.filter((n) => parts.some((x) => x.session && (n.session_ids || []).includes(x.session)));
  const named = [...d.talked_about, ...met.filter((n) => !d.talked_about.some((t) => t.npc === n.id)).map((n) => ({ name: n.name, npc: n.id }))];
  // an unnumbered one already has its date as its heading
  const facts = [d.number || d.name ? when.text : "Not numbered yet", d.length_s ? hoursOf(d.length_s) : "",
    parts.length > 1 ? plural(parts.length, "recording") : "",
    d.kind === "notes" ? "From the notes: no recording" : ""].filter(Boolean).join(" · ");
  const ask = el("button", { class: "btn", type: "button", disabled: !d.indexed, onclick: () => askAboutSession(d),
    title: d.indexed ? "Ask the story chat, searching only this session" : "The chats can't search it yet" }, "Ask about this session");
  let reader = null;
  const read = d.kind === "recording" ? el("button", { class: "btn", type: "button", "aria-expanded": "false", onclick: () => {
    if (reader) reader.hidden = !reader.hidden;
    else reader = card.appendChild(sessionReader(d));
    read.setAttribute("aria-expanded", String(!reader.hidden));
    read.textContent = reader.hidden ? "Read the transcript" : "Hide the transcript";
  } }, "Read the transcript") : null;
  const actions = el("div", { class: "form-actions session-actions" }, ask, read,
    !d.indexed ? el("span", { class: "muted small", text: state.canEdit ? "Not in the archive yet: re-index it in the Library." : "The chats can't search it yet." }) : null,
    state.canNumber && d.kind === "recording"
      ? el("button", { class: "btn", type: "button", onclick: () => card.replaceChildren(sessionForm(d, top, () => card.replaceWith(sessionCard(d, top)))) },
        d.number ? "Edit details" : "Number it") : null);
  const rows = [
    ...d.notes.map((n) => sessionNotes(n)),
    settleBox(d),
    !d.notes.length && state.canEdit && d.number
      ? el("p", { class: "muted small", text: `No notes for it yet. A file in data/documents/sessions named “Session ${d.number}” shows here.` }) : null,
    table.length ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "At the table" }), el("div", { class: "seats" }, table)) : null,
    named.length ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Comes up" }), comesUp(named)) : null,
    sessionRecap(d),
    sessionLevels(d),
    d.rulings ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Rulings" }),
      el("a", { href: "#rules/sessions", onclick: () => { state.nextRuleSession = d.session; } }, plural(d.rulings, "ruling"))) : null,
  ];
  card.append(
    el("header", { class: "session-head" },
      el("span", { class: "ledger-no" + (d.number ? "" : " none"), "aria-hidden": "true", text: d.number ?? "–" }),
      el("div", { class: "session-title" },
        el("h3", { dir: "auto", text: sessionHeading(d) }),
        el("p", { class: "session-facts", text: facts }))),
    ...rows.filter(Boolean),    // append() would write a null out as the word "null"
    actions);
  return card;
}

// The names a session keeps coming back to, most telling first; the rest on a click.
function comesUp(named) {
  const name = (t) => (t.npc ? el("a", { href: `#npcs/${t.npc}`, dir: "auto", title: t.lines ? `Named in ${plural(t.lines, "line")}` : "Met in it" }, t.name)
    : el("span", { dir: "auto", title: `Named in ${plural(t.lines, "line")}` }, t.name));
  const list = (items) => items.flatMap((t, i) => [i ? ", " : "", name(t)]);
  const box = el("p", { class: "session-npcs" }, list(named.slice(0, 10)));
  if (named.length > 10) {
    box.append(" and ", el("button", { class: "link-btn", type: "button",
      onclick: () => box.replaceChildren(...list(named)) }, `${named.length - 10} more`));
  }
  return box;
}

// What was said, ten minutes at a time, from the start or from anywhere on the slider:
// reading a stretch of it is the surest way to tell which session it was.
const READ_SPAN = 600;
const clockOf = (s) => [s / 3600, (s % 3600) / 60, s % 60].map((n) => String(Math.floor(n)).padStart(2, "0")).join(":");

function sessionReader(d, start = null) {
  const parts = d.parts || [d];
  let part = (start && start.part) || parts[0], from = 0, until = 0, length = part.length_s;
  const list = el("ol", { class: "mentions reader-lines", tabindex: "0", "aria-label": "The transcript" });
  const status = el("span", { class: "muted small", role: "status" });
  const later = el("button", { class: "btn", type: "button", onclick: () => load(until, true) }, "Next 10 minutes");
  const clock = el("output", { class: "clock reader-clock", text: clockOf(0) });
  const slider = el("input", { type: "range", min: 0, max: Math.max(0, length - 60), step: 60, value: 0, "aria-label": "Where in the recording" });
  slider.addEventListener("input", () => { clock.textContent = clockOf(Number(slider.value)); });
  slider.addEventListener("change", () => load(Number(slider.value)));
  const pick = parts.length > 1 ? el("div", { class: "segmented reader-parts", role: "group", "aria-label": "Recording" },
    parts.map((x, i) => el("button", { type: "button", "aria-pressed": String(x === part), onclick: (e) => {
      for (const b of pick.children) b.setAttribute("aria-pressed", String(b === e.currentTarget));
      part = x; length = x.length_s; slider.max = Math.max(0, length - 60);
      load(0);
    } }, `Part ${i + 1} · ${hoursOf(x.length_s)}`))) : null;

  async function load(at, more = false) {
    later.disabled = true;
    status.textContent = "Opening…";
    let r;
    try { r = await api(`/api/sessions/${encodeURIComponent(part.session)}/lines?at=${at}&span=${READ_SPAN}`); }
    catch (e) { status.textContent = e.message; later.disabled = false; return; }
    until = r.until;
    if (!more) from = at;
    const lines = r.lines.map((line) => el("li", { class: "mention" },
      el("span", { class: "clock", text: line.clock }),
      el("div", {}, el("span", { class: "speaker", dir: "auto", text: line.speaker }), el("span", { class: "line", dir: "auto", text: line.text }))));
    if (more) list.append(...lines);
    else {
      list.replaceChildren(...lines);
      list.scrollTop = 0;
      slider.value = at;
      clock.textContent = clockOf(at);
    }
    if (!list.childElementCount) list.append(el("li", { class: "muted small", text: "Nobody speaks in these ten minutes." }));
    status.textContent = `${clockOf(from)} to ${clockOf(until)}, of ${clockOf(r.length_s)}`;
    later.hidden = until >= r.length_s;
    later.disabled = false;
  }
  const box = el("section", { class: "session-reader" },
    pick,
    el("div", { class: "reader-seek" }, el("span", { class: "meet-label", text: "Jump to" }), slider, clock),
    list,
    el("div", { class: "form-actions" }, later, status));
  load(start ? Math.floor(start.at) : 0);
  return box;
}

/* ---------------------------------------------------------- settling notes */
// A note added for a session the site has already is compared with its recap, its other notes and
// what was said at the table (settle.py). Each point is new, or the note and the site disagree;
// those with "Settle session notes" settle it. What's settled is the session's final word: the chats
// search it before the transcripts and trust it over them.
const loadSettled = once(async () => (state.settled = await api("/api/settled")));
const settleBoxes = new Map();          // each card's box, to fill again when something changes
let settlePoll = 0;

function settledFor(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  return state.settled && state.settled.sessions.find((s) => keys.has(s.session) || s.parts.some((p) => keys.has(p))) || null;
}

function settleBox(d) {
  const box = el("div", { class: "settle-box" });
  settleBoxes.set(box, d);
  fillSettle(box, d);
  return box;
}

function refillSettled(r) {
  if (r) state.settled = r;
  for (const [box, d] of settleBoxes) {
    if (box.isConnected) fillSettle(box, d);
    else settleBoxes.delete(box);
  }
  const waiting = $("#settle-waiting");
  if (waiting) waiting.replaceWith(settleWaiting());
  // a comparison still going: look again in a moment
  clearTimeout(settlePoll);
  if (state.view.kind === "sessions" && state.settled && state.settled.sessions.some((s) => s.compares.some((c) => c.status === "running"))) {
    settlePoll = setTimeout(async () => { loadSettled.reset(); try { refillSettled(await loadSettled()); } catch (e) {} }, 3000);
  }
}

function settleWaiting() {
  const n = state.settled && state.settled.can_settle ? state.settled.waiting : 0;
  return el("p", { class: "settle-waiting", id: "settle-waiting", hidden: !n, role: "status" },
    n ? `${plural(n, "point")} from the session notes ${n === 1 ? "waits" : "wait"} to be settled, below.` : "");
}

function fillSettle(box, d) {
  const s = settledFor(d), can = state.settled && state.settled.can_settle;
  if (!s) { box.replaceChildren(); return; }
  const send = async (method, url, body) => {
    try { refillSettled(await api(url, body ? jsonBody(method, body) : { method })); }
    catch (e) { box.prepend(el("p", { class: "form-note error", role: "alert", text: e.message })); }
  };
  const facts = s.facts.length ? el("div", { class: "session-row settled-facts" },
    el("span", { class: "meet-label", text: "Settled" }),
    el("ul", {}, s.facts.map((f) => el("li", {},
      el("span", { dir: "auto", text: f.text }),
      el("span", { class: "muted small", text: ` ${f.note ? `from ${f.note}` : ""}${f.by ? `, by ${f.by}` : ""}` }),
      can ? confirmButton(el("button", { class: "link-btn", type: "button", text: "Take it back" }), "Take it back",
        () => send("DELETE", `/api/settled/${encodeURIComponent(s.session)}/facts/${f.id}`)) : null)))) : null;
  box.replaceChildren(...[facts, ...s.compares.map((c) => compareBlock(d, s, c, can, send))].filter(Boolean));
}

const BACKS = { note: "backs the note", site: "backs the site", neither: "backs neither" };
const TABLE_SAYS = { note: "What was said at the table backs the note.", site: "What was said at the table backs what the site says.",
  neither: "What was said at the table backs neither.", unclear: "What was said at the table doesn't settle it." };

function compareBlock(d, s, c, can, send) {
  if (c.status === "running") {
    return el("p", { class: "settle-running muted small", role: "status" },
      `Comparing ${c.title} with the session${c.of ? `: the transcript, part ${c.done} of ${c.of}` : ""}…`);
  }
  if (c.status === "failed") {
    return el("div", { class: "settle-failed small" }, el("span", { text: `${c.title} couldn't be compared: ${c.error}` }),
      can ? el("button", { class: "link-btn", type: "button", onclick: () => compareNote(c.note) }, "Compare it again") : null);
  }
  const open = c.points.filter((p) => !p.answer);
  const fresh = c.points.filter((p) => p.kind === "new").length, apart = c.points.length - fresh;
  const head = c.points.length
    ? `${c.title} compared with the session: ${[fresh ? `${fresh} new` : "", apart ? `${apart} where they disagree` : ""].filter(Boolean).join(", ")}`
      + (open.length ? ` · ${open.length} to settle` : " · all settled")
    : `${c.title} compared with the session: nothing new, and nothing it disagrees with.`;
  const url = `/api/settled/${encodeURIComponent(s.session)}/${c.id}`;
  const details = el("details", { class: "settle-compare", open: Boolean(open.length && can) },
    el("summary", { text: head }),
    el("ol", { class: "settle-points" }, c.points.map((p) => el("li", { class: `settle-point ${p.kind}${p.answer ? " done" : ""}` },
      el("div", { class: "settle-topic" }, el("span", { class: `settle-kind ${p.kind}`, text: p.kind === "new" ? "New" : "They disagree" }),
        el("b", { dir: "auto", text: p.topic })),
      el("p", { class: "settle-says" }, el("span", { class: "meet-label", text: "The note" }), el("span", { dir: "auto", text: p.note })),
      p.kind === "conflict" ? el("p", { class: "settle-says" }, el("span", { class: "meet-label", text: "The site" }), el("span", { dir: "auto", text: p.site })) : null,
      p.heard.length ? el("div", { class: "settle-heard" },
        el("span", { class: "meet-label", text: "At the table" }),
        el("ul", {}, p.heard.map((h) => el("li", {},
          el("button", { class: "link-btn clock", type: "button", title: "Read the transcript from here",
            onclick: (e) => openReaderAt(d, h, e.currentTarget) }, h.at),
          el("span", { class: "speaker", dir: "auto", text: ` ${h.speaker}: ` }),
          el("span", { class: "line", dir: "auto", text: h.quote }),
          el("span", { class: `settle-backs ${h.backs}`, text: BACKS[h.backs] })))),
        p.table ? el("p", { class: "muted small", text: TABLE_SAYS[p.table] }) : null) : null,
      p.answer ? el("p", { class: "settle-answer small" },
        el("span", { text: p.answer.choice === "skip" ? `Left out, by ${p.answer.by}.` : `Settled by ${p.answer.by}: ` }),
        p.answer.choice === "skip" ? null : el("span", { dir: "auto", text: p.answer.text }),
        can ? el("button", { class: "link-btn", type: "button", onclick: () => send("DELETE", `${url}/${p.id}`) }, "Undo") : null)
        : can ? settleChoices(p, `${url}/${p.id}`, send) : null))),
    can ? el("p", { class: "muted small" }, `${c.model ? `By ${c.model}, ` : ""}${plural(c.calls, "AI call")}. `,
      el("button", { class: "link-btn", type: "button", onclick: () => compareNote(c.note) }, "Compare it again")) : null);
  return details;
}

// The ways to settle one point; "Write our own" opens a box with the note's words to start from.
function settleChoices(p, url, send) {
  const row = el("div", { class: "settle-choices" });
  const own = () => {
    const text = el("textarea", { rows: 2, maxlength: 600, dir: "auto", "aria-label": "What really happened" }, p.note);
    text.value = p.note;
    const save = el("button", { class: "btn btn-primary", type: "button", text: "Settle it" });
    save.addEventListener("click", () => { save.disabled = true; send("POST", url, { choice: "own", text: text.value }); });
    row.replaceChildren(el("label", { class: "settle-own" }, el("span", { class: "small", text: "What really happened" }), text),
      el("div", { class: "settle-buttons" }, save, el("button", { class: "link-btn", type: "button", onclick: () => row.replaceWith(settleChoices(p, url, send)) }, "Cancel")));
    text.focus();
  };
  const pick = (label, choice, primary = false) => el("button", { class: primary ? "btn btn-primary" : "btn", type: "button",
    onclick: (e) => { e.currentTarget.disabled = true; send("POST", url, { choice }); } }, label);
  row.append(el("div", { class: "settle-buttons" }, ...(p.kind === "conflict"
    ? [pick("The note is right", "note", p.table === "note"), pick("The site is right", "site", p.table === "site")]
    : [pick("Add it", "note", true), pick("Leave it out", "skip")]),
    el("button", { class: "btn", type: "button", onclick: own }, "Write our own")));
  return row;
}

async function compareNote(path) {
  const note = $(".sessions-page #library-note");
  try {
    const r = await api("/api/settled/compare", jsonBody("POST", { note: path }));
    if (note) note.textContent = r.started ? `Comparing it with the session: ${plural(r.calls, "AI call")}. It shows here when it's done.` : r.why;
    loadSettled.reset();
    refillSettled(await loadSettled());
  } catch (e) { if (note) { note.textContent = e.message; note.classList.add("error"); } }
}

// The transcript, opened at the line a point was heard in.
function openReaderAt(d, h, from) {
  const card = from.closest(".session-card");
  const parts = d.parts || [d];
  card.querySelector(".session-reader")?.remove();
  const reader = card.appendChild(sessionReader(d, { part: parts.find((x) => x.session === h.part) || parts[0], at: Math.max(0, (h.s || 0) - 30) }));
  reader.scrollIntoView({ block: "nearest" });
}

// Notes about a session: the start of them, and the rest on a click.
function sessionNotes(n) {
  const SHORT = 360;
  const long = n.text.length > SHORT;
  const text = el("div", { class: "session-recap-text", dir: "auto", text: long ? `${n.text.slice(0, SHORT).replace(/\s+\S*$/, "")}…` : n.text });
  const more = long ? el("button", { class: "link-btn", type: "button", onclick: () => { text.textContent = n.text; more.remove(); } }, "Read all the notes") : null;
  const compare = state.settled && state.settled.can_settle && n.path.includes("/sessions/")
    ? el("button", { class: "link-btn", type: "button", title: "Compare these notes with the session's recap, other notes and transcript",
      onclick: () => compareNote(n.path) }, "Compare with the session") : null;
  return el("section", { class: "session-recap" }, el("span", { class: "meet-label", text: "Notes" }), text, more, compare);
}

// Its number, the day and time it was played, and a name. Only what changed is sent. A session
// recorded in parts gets them on every part, but for the time, which is when the first began.
function sessionForm(d, top, cancel) {
  const when = sessionWhen(d), parts = d.parts || [d];
  const number = el("input", { type: "number", min: 1, max: 9999, step: 1, inputmode: "numeric", value: d.number ?? "", placeholder: String(top ? top + 1 : 19) });
  const date = el("input", { type: "date", value: when.date });
  const time = el("input", { type: "time", value: when.time });
  const name = el("input", { type: "text", maxlength: 120, dir: "auto", value: d.name || "", placeholder: "The siege of Dawn" });
  const note = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
  const started = d.start && d.start.includes("T") ? new Date(d.start) : null;
  const form = el("form", { class: "rule-form session-form", onsubmit: async (e) => {
    e.preventDefault();
    const body = {};
    if (number.value !== String(d.number ?? "")) body.number = number.value.trim() ? Number(number.value) : null;
    if (date.value !== when.date || time.value !== when.time) { body.date = date.value; body.time = time.value; }  // the two go together
    if (name.value.trim() !== (d.name || "")) body.name = name.value;
    if (!Object.keys(body).length) { cancel(); return; }
    save.disabled = true;
    note.textContent = "Saving…";
    try {
      let r;
      for (const [i, x] of parts.entries()) {
        const mine = i ? Object.fromEntries(Object.entries(body).filter(([k]) => k !== "time")) : body;
        const got = Object.keys(mine).length ? await api(`/api/sessions/${encodeURIComponent(x.session)}`, jsonBody("PUT", mine)) : null;
        r = r || got;
      }
      litSession = sessionKey(d);
      setNote(r.indexed === false ? r.note : `Saved: ${r.number ? `Session ${r.number}` : "the session"}${r.name ? `, “${r.name}”` : ""}. The chats call it ${r.title}.`);
      loadRules.reset(); loadRuleSessions.reset(); loadFocusOptions.reset(); loadNpcs.reset();
      loadFocusOptions().then(renameFocus, () => {});
      filesChanged();
    } catch (err) { note.textContent = err.message; note.classList.add("error"); save.disabled = false; }
  } },
  el("h3", { text: d.number ? `Session ${d.number}` : "A session" }),
  el("div", { class: "form-row" },
    el("label", { class: "field field-num" }, el("span", { text: "Number" }), number),
    el("label", { class: "field" }, el("span", { text: "Played on" }), date),
    el("label", { class: "field" }, el("span", { text: "Started at" }), time)),
  el("label", { class: "field" }, el("span", { text: "Name (optional)" }), name),
  el("p", { class: "muted small", text: [parts.length > 1 ? `Recorded in ${parts.length} parts, from ${parts.map((x) => x.session).join(" and ")}` : `Recording ${d.session}`,
    started && !Number.isNaN(started.getTime())
      ? `Craig started it at ${started.toTimeString().slice(0, 5)} on ${longDate(isoDay(started))}, on this computer's clock` : "",
    "Recordings with the same number are one session, shown as its parts"].filter(Boolean).join(". ") + "." }),
  el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: cancel }, "Cancel"), note));
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); cancel(); } });
  requestAnimationFrame(() => (d.number ? name : number).focus());
  return form;
}

/* ------------------------------------------------------------------ party */

const SHEET_PREVIEW = 4;      // sheet pages shown before "Show all"
const SHEET_TYPES = ".pdf,.docx,.md,.markdown,.txt,.html,.htm";
const MENTION_PREVIEW = 6;    // mentions per session shown before "Show all"
const plural = (n, word) => `${n.toLocaleString()} ${word}${n === 1 ? "" : "s"}`;
const mains = () => (state.party ? state.party.characters.filter((c) => c.role === "main") : []);
const companions = () => (state.party ? state.party.characters.filter((c) => c.role === "companion") : []);

// The server shrinks images to the width asked for (96, 192, 384 or 800 px), so a
// 34px circle doesn't download a 600 KB painting. Twice the shown size stays sharp
// on high-density screens.
function sizedImage(url, width) {
  return `${url}${url.includes("?") ? "&" : "?"}w=${width}`;
}
const AVATAR_WIDTH = { xs: 96, sm: 96, "": 96, lg: 192, xl: 384 };

function avatar(c, size = "") {
  return c.portrait
    ? el("img", { class: `avatar ${size}`, src: sizedImage(c.portrait, AVATAR_WIDTH[size] || 192), alt: "", loading: "lazy" })
    : el("span", { class: `avatar mono ${size}`, "aria-hidden": "true", text: (c.name.trim()[0] || "?").toUpperCase() });
}

// The roster and comics hardly change, so one request serves every view for a
// minute, and calls made while it's on its way share it. Through the tunnel each
// request is a round trip worth saving.
const FRESH_MS = 60_000;
function once(load) {
  let pending = null, at = 0;
  const get = () => {
    if (!pending || Date.now() - at > FRESH_MS) {
      at = Date.now();
      pending = load();
      pending.catch(() => { pending = null; });   // a failure is asked again next time, not kept
    }
    return pending;
  };
  get.reset = () => { pending = null; };   // after a change, the next call asks again
  return get;
}

const loadParty = once(async () => {
  try {
    state.party = await api("/api/party");
    state.partyError = null;
  } catch (e) {
    state.party = { characters: [] };
    state.partyError = e.message;
  }
  renderPartyList();
  return state.party;
});

function renderPartyList() {
  const items = [];
  if (state.partyError) items.push(el("li", { class: "chat-empty error", text: `config/party.toml: ${state.partyError}` }));
  items.push(...mains().map((c) => el("li", {},
    el("a", { class: "party-row", href: `#${c.id}` }, avatar(c, "sm"),
      el("span", { class: "who-text" },
        el("span", { class: "n", text: c.name }),
        el("span", { class: "s", text: (levelOf(c) && levelOf(c).text) || c.title || (c.player ? `played by ${c.player}` : "") }))))));
  items.push(navRow("#companions", "Companions", companions().length ? plural(companions().length, "companion") : "none yet"));
  $("#party-list").replaceChildren(...items);
  const npcs = state.npcs && state.npcs.npcs, starred = npcs ? npcs.filter((n) => n.starred).length : 0;
  const notes = state.lore && state.lore.notes, sessions = state.sessions, comics = state.comics;
  const places = notes ? notes.filter(isPlace).length : 0, maps = state.maps && state.maps.maps;
  const things = notes ? notes.filter(isItem).length : 0;
  // what happened at the table, and the world it happened in
  $("#chronicle-list").replaceChildren(
    navRow("#sessions", "Sessions", !sessions ? "" : sessions.length ? plural(chronicle(sessions).length, "session") : "none yet"),
    navRow("#comics", "Comics", !comics ? "" : comics.length ? plural(comics.length, "comic") : "none yet"));
  $("#world-list").replaceChildren(
    navRow("#npcs", "NPCs", !npcs ? "" : !npcs.length ? "none yet" : `${plural(npcs.length, "NPC")}${starred ? `, ${starred} starred by you` : ""}`),
    navRow("#places", "Places", !notes ? "" : places ? plural(places, "place") : "none yet"),
    navRow("#items", "Items", !notes ? "" : things ? plural(things, "item") : "none yet"),
    navRow("#maps", "Maps", !maps ? "" : maps.length ? plural(maps.length, "map") : "none yet"),
    navRow("#connections", "Connections", !state.links ? "who carries, guards, serves what" : state.links.links.length ? plural(state.links.links.length, "link") : "none yet"),
    navRow("#lore", "Lore notes", !notes ? "" : notes.length > places + things ? plural(notes.length - places - things, "note") : "none yet"));
  markNav();
}

// Sheets come from PDFs as printed lines; join them back into paragraphs,
// lists and headings so they read like the document rather than a dump.
// `drop` holds the lines printed on every page (a running header), left out.
function reflow(text, drop = new Set()) {
  const lines = text.split("\n").map((l) => l.trim()).filter((l) => !drop.has(l) && !/^\d{1,3}$/.test(l));
  const widths = lines.filter(Boolean).map((l) => l.length).sort((a, b) => a - b);
  // a full line's width: high enough that a page of short labels and values doesn't pass for prose
  const full = widths.length ? widths[Math.floor(widths.length * 0.9)] : 80;
  const blocks = [];
  let open = null;
  const close = () => { if (open) blocks.push(open); open = null; };
  for (const line of lines) {
    if (!line) { close(); continue; }
    const bullet = line.match(/^[-•◆◇▪■●○]\s+(.*)$/);
    const short = line.length < full * 0.72;
    const ends = /[.!?:;…"”’)\]]$/.test(line);
    const title = short && !ends && line.length < 64 && /^[\p{Lu}\p{N}"“]/u.test(line);
    // a short title after a finished sentence starts something new ("Age" after "...as humans.")
    if (open && title && line.length < 40 && /[.!?…"”]$/.test(open.text)) close();
    if (bullet) { close(); open = { type: "li", text: bullet[1] }; }
    else if (open) {
      open.text = /[a-z]-$/.test(open.text) ? open.text.slice(0, -1) + line : `${open.text} ${line}`;
    } else if (title) {
      blocks.push({ type: "h", text: line }); continue;
    } else open = { type: "p", text: line };
    if (short) close();
  }
  close();
  return facts(blocks);
}

// A sheet's "At a glance" table comes out as a label over each value (Race / Goliath...);
// three or more in a row become a list of facts. (A label over a long passage is a story's heading.)
function facts(blocks) {
  const label = (b) => b && b.type === "h" && b.text.length <= 20 && b.text.split(/\s+/).length <= 2 && b.text !== b.text.toUpperCase();
  const value = (b) => b && b.type !== "li" && b.text.length <= 140;
  const out = [];
  for (let i = 0; i < blocks.length;) {
    let n = 0;
    while (label(blocks[i + 2 * n]) && value(blocks[i + 2 * n + 1])) n++;
    if (n >= 3) {
      out.push({ type: "facts", pairs: Array.from({ length: n }, (_, k) => [blocks[i + 2 * k].text, blocks[i + 2 * k + 1].text]) });
      i += 2 * n;
    } else out.push(blocks[i++]);
  }
  return out;
}

// The lines printed on most pages of a sheet: its running header or footer.
function runningLines(pages) {
  if (pages.length < 3) return new Set();
  const count = new Map();
  for (const p of pages) for (const l of new Set(p.text.split("\n").map((x) => x.trim()).filter(Boolean))) count.set(l, (count.get(l) || 0) + 1);
  return new Set([...count].filter(([l, n]) => l.length < 80 && n >= Math.max(3, pages.length / 2)).map(([l]) => l));
}

function renderBlocks(blocks) {
  const out = [];
  let list = null;
  for (const b of blocks) {
    if (b.type === "li") { if (!list) out.push(list = el("ul")); list.append(el("li", { dir: "auto", text: b.text })); continue; }
    list = null;
    if (b.type === "facts") {
      out.push(el("dl", { class: "sheet-facts" }, b.pairs.flatMap(([k, v]) => [el("dt", { dir: "auto", text: k }), el("dd", { dir: "auto", text: v })])));
      continue;
    }
    out.push(b.type === "h" ? el("h4", { dir: "auto", text: b.text }) : el("p", { dir: "auto", text: b.text }));
  }
  return out;
}

function askFresh(question, scope = "story") {
  if (state.controller) return;
  state.scope = scope;
  newConversation(scope);
  navigate("chat");
  ask(question);
}

function characterQuestions(c) {
  const n = c.name;
  return c.role === "companion"
    ? [`Who is ${n}, and how did they come to travel with ${partyName()}?`, `What has ${n} done in the sessions?`,
       `What do the others say about ${n}?`]
    : [`Who is ${n}?`, `What has ${n} done in the sessions so far?`, `What do the others say about ${n}?`];
}

function renderSheet(c) {
  const section = el("section", { class: "sheet" });
  const label = el("h3", { class: "section-label" }, "Sheet");
  section.append(label);
  // the players see that it's missing; how to add it is for the admins, who keep the files
  const setup = (text) => (state.canEdit ? el("details", { class: "setup-hint" }, el("summary", {}, "How to add it"), el("p", { class: "muted small", text })) : null);
  const tools = c.can_replace_sheet ? sheetUpload(c, section) : null;
  if (!c.sheet) {
    section.append(el("p", { class: "muted note", text: "Character sheet unavailable." }), tools, tools ? null : setup(c.role === "main"
      ? `Put ${c.name}'s PDF in data/documents/characters, then set sheet = "data/documents/characters/${c.name}.pdf" for them in config/party.toml.`
      : `Notes about ${c.name} can go in data/documents/lore; set sheet in config/party.toml to show one here.`));
    return section;
  }
  if (c.sheet.error) {
    section.append(el("p", { class: "muted note", text: "The character sheet can't be shown right now." }), tools,
      setup(`${c.sheet.path} can't be read: ${c.sheet.error}`));
    return section;
  }
  const pages = c.sheet.sections, running = runningLines(pages);
  label.append(el("span", { class: "label-meta", text: `${c.sheet.path.split("/").pop()} · ${plural(pages.length, "section")}` }));
  if (tools) section.append(tools);
  const nodes = pages.map((p) => el("article", { class: "sheet-page" },
    el("div", { class: "page-no", text: p.location || "" }),
    el("div", { class: "sheet-text" }, p.heading ? el("h4", { dir: "auto", text: p.heading }) : null, renderBlocks(reflow(p.text, running)))));
  const body = el("div", { class: "sheet-body" }, nodes.slice(0, SHEET_PREVIEW));
  section.append(body);
  if (nodes.length > SHEET_PREVIEW) {
    const more = el("button", { class: "btn sheet-more", type: "button", text: `Show all ${pages.length}`,
      onclick: () => { body.append(...nodes.slice(SHEET_PREVIEW)); more.remove(); } });
    section.append(more);
  }
  return section;
}

// Their player (or a role with "sheets") puts up a new copy of the sheet; the old one is kept aside.
function sheetUpload(c, section) {
  const note = el("span", { class: "muted small", role: "status" });
  const picker = filePicker(c.sheet ? "Upload a new sheet" : "Upload their sheet", SHEET_TYPES, false, async ([file]) => {
    const input = picker.querySelector("input");
    input.disabled = true;
    note.textContent = `Uploading ${file.name} and indexing it…`;
    const form = new FormData();
    form.append("file", file);
    try {
      const r = await api(`/api/party/${encodeURIComponent(c.id)}/sheet`, { method: "POST", body: form });
      if (r.same) { note.textContent = "That's the sheet already here: nothing changed."; input.disabled = false; return; }
      await renderProfile(c.id);
      const said = document.querySelector(".sheet-tools [role=status]");
      if (said) said.textContent = r.replaced ? `New sheet up. The old one is kept in data/documents/.deleted.` : "Sheet up.";
    } catch (e) {
      note.textContent = e.message;
      input.disabled = false;
    }
  });
  return el("div", { class: "sheet-tools" }, picker,
    el("span", { class: "muted small", text: c.story && c.story.status !== "none"
      ? "PDF, Word, Markdown or text. Then have the AI read their story again." : "PDF, Word, Markdown or text." }), note);
}

/* ------------------------------------------------------------ their story */
// Their life in order and the people in it, as the AI read them from their sheet.
// Everything links to the part of the sheet it comes from, so it can be checked.

const STORY_GROUPS = [["family", "Family"], ["mentor", "Teachers"], ["friend", "Friends & allies"],
  ["love", "Love"], ["enemy", "Enemies & rivals"], ["other", "Others"]];
const FEELINGS = { loves: ["Loved", "warm"], trusts: ["Trusted", "warm"], respects: ["Respected", "warm"],
  grateful: ["Grateful to", "warm"], misses: ["Missed", "warm"], complicated: ["Complicated", "mixed"],
  distrusts: ["Distrusted", "cold"], resents: ["Resented", "cold"], fears: ["Feared", "cold"], hates: ["Hated", "cold"] };

function renderStory(c) {
  const s = c.story;
  if (!s || s.status === "none") return null;
  const section = el("section", { class: "story", id: "story" }, el("h3", { class: "section-label" }, `From ${c.name}'s story`));
  const readButton = (label, cls) => el("button", { class: cls, type: "button", onclick: async (e) => {
    e.currentTarget.disabled = true;
    try { c.story = await api(`/api/party/${encodeURIComponent(c.id)}/story`, { method: "POST" }); }
    catch (err) { c.story = { ...s, error: err.message }; }
    section.replaceWith(renderStory(c));
  } }, label);

  if (s.running) {
    section.append(el("div", { class: "story-busy", role: "status" }, el("span", { class: "dot busy", "aria-hidden": "true" }),
      `Reading ${c.name}'s story. The AI reads all of it at once, so this takes a minute or two.`));
    pollStory(c, section);
    return section;
  }
  if (s.error) section.append(el("p", { class: "note error", role: "alert", text: `The last reading didn't work: ${s.error}` }));
  const st = s.story;
  if (!st) {
    section.append(el("div", { class: "story-empty" },
      el("p", { text: `The AI can read ${c.name}'s story and lay out ${c.name}'s life as a timeline, with the people in it: family, teachers, friends and enemies, and how ${c.name} feels about each of them.` }),
      s.can_read
        ? el("div", { class: "form-actions" }, readButton(`Read ${c.name}'s story`, "btn btn-primary"),
            el("span", { class: "muted small", text: `One call to ${s.models[0]}` }))
        : el("p", { class: "muted small", text: `${c.name}'s player, the DM or an admin can have it read.` })));
    return section;
  }

  // The people and the timeline are long: each folds away on its own, folded at first, and stays
  // as its reader left it. A name clicked anywhere opens the people to that person.
  const show = (name) => {
    folds.people.open = true;
    const card = [...section.querySelectorAll(".kin")].find((d) => d.dataset.name === name);
    if (!card) return;
    card.open = true;
    card.scrollIntoView({ block: "center", behavior: calm() ? "auto" : "smooth" });
    lightUp(card);
  };
  const family = st.people.filter((p) => p.group === "family").length;
  const folds = {
    people: storyFold("people", "Family & people", [plural(st.people.length, "person").replace("persons", "people"),
      family && family < st.people.length ? `${family} family` : ""], storyPeople(c, st)),
    timeline: storyFold("timeline", "Timeline", [plural(st.events.length, "event")], storyTimeline(st, show)),
  };

  if (s.status === "changed") {
    section.append(el("p", { class: "note waiting" }, `${c.name}'s sheet has changed since this was read. `,
      s.can_read ? readButton("Read it again", "inline-btn") : null));
  }
  section.append(storyGlance(st, show), folds.people, folds.timeline,
    el("div", { class: "story-foot" },
      el("p", { class: "muted small" }, `Read by ${st.model} on ${st.read}. The AI can get things wrong: each item links to the page of the sheet it comes from.`,
        st.dropped.length && s.can_read ? ` Left out because the story never names them: ${st.dropped.join(", ")}.` : ""),
      s.can_read ? readButton("Read it again", "btn") : null));
  return section;
}

// One fold of the story, open or shut as this browser last left it (shut the first time).
function storyFold(key, title, counts, body) {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem("lorekeeper.storyOpen")) || {}; } catch (e) {}
  const fold = el("details", { class: "story-fold", id: `story-${key}`, open: Boolean(saved[key]) },
    el("summary", {}, el("span", { class: "fold-title", text: title }),
      el("span", { class: "fold-count", text: counts.filter(Boolean).join(" · ") })),
    body);
  fold.addEventListener("toggle", () => {
    try {
      const now = JSON.parse(localStorage.getItem("lorekeeper.storyOpen")) || {};
      localStorage.setItem("lorekeeper.storyOpen", JSON.stringify({ ...now, [key]: fold.open }));
    } catch (e) {}
  });
  return fold;
}

// The questions people ask first: who their family is, who trained them, who they hate.
function storyGlance(st, show) {
  const name = (p, extra) => el("button", { class: "glance-name", type: "button", onclick: () => show(p.name) },
    el("span", { dir: "auto", text: p.name }), p.status === "dead" ? el("span", { class: "glance-dim", title: "Dead", text: " †" }) : null,
    extra ? el("span", { class: "glance-dim", text: ` · ${extra}` }) : null);
  const rows = [
    ["Family", st.people.filter((p) => p.group === "family")],
    ["Trained by", st.people.filter((p) => p.group === "mentor" || p.taught), (p) => p.taught],
    ["Friends", st.people.filter((p) => p.group === "friend")],
    ["Hates", st.people.filter((p) => p.feeling === "hates")],
  ];
  return el("dl", { class: "glance" }, rows.filter(([label, list]) => list.length || label === "Hates").map(([label, list, extra]) =>
    el("div", { class: "glance-row" }, el("dt", { text: label }),
      el("dd", {}, list.length ? list.map((p) => name(p, extra && extra(p))) : el("span", { class: "muted", text: "No one, as far as the story says" })))));
}

function storyTimeline(st, show) {
  // events next to each other in the same chapter of their life go under its name
  const eras = [];
  for (const e of st.events) {
    if (!eras.length || eras.at(-1).name !== e.era) eras.push({ name: e.era, events: [] });
    eras.at(-1).events.push(e);
  }
  return el("div", { class: "timeline" },
    eras.map((era) => el("section", { class: "tl-era" },
      era.name ? el("h4", { class: "tl-era-name", text: era.name }) : null,
      el("ol", { class: "tl-events" }, era.events.map((e) => {
        const meta = [...e.people.map((n) => el("button", { class: "tl-person", type: "button", title: `Who ${n} is`, onclick: () => show(n) }, n)),
          e.place ? el("span", { class: "tl-place", text: e.place }) : null, ...partLinks(st, e.parts)].filter(Boolean);
        return el("li", { class: `tl-event ${e.kind}` },
          el("div", { class: "tl-when", text: e.when }),
          el("div", { class: "tl-body" },
            el("div", { class: "tl-title", dir: "auto", text: e.title }),
            e.text ? el("p", { class: "tl-text", dir: "auto", text: e.text }) : null,
            meta.length ? el("div", { class: "tl-meta" }, meta) : null));
      })))));
}

function storyPeople(c, st) {
  const box = el("div", { class: "story-people" });
  for (const [key, label] of STORY_GROUPS) {
    const members = st.people.filter((p) => (key === "enemy" ? p.group === "enemy" || p.group === "rival" : p.group === key));
    if (!members.length) continue;
    box.append(el("section", { class: "people-group" },
      el("h4", { class: "people-group-name" }, label, el("span", { class: "tab-n", text: members.length })),
      el("ul", { class: "people-grid" }, members.map((p) => el("li", {}, personCard(c, st, p))))));
  }
  return box;
}

function personCard(c, st, p) {
  const ch = p.link && p.link.kind === "character" && state.party ? state.party.characters.find((x) => x.id === p.link.id) : null;
  const face = ch ? avatar(ch) : el("span", { class: `avatar mono kin-mono ${p.group}`, "aria-hidden": "true",
    text: (p.name.replace(/^the\s+/i, "").trim()[0] || "?").toUpperCase() });
  const [feeling, tone] = FEELINGS[p.feeling] || [];
  const page = p.link ? el("a", { class: "room-link", href: p.link.kind === "npc" ? `#npcs/${p.link.id}` : `#${p.link.id}` },
    p.link.kind === "npc" ? "Their NPC page" : "Their page") : null;
  return el("details", { class: "kin", "data-name": p.name },
    el("summary", {}, face,
      el("span", { class: "kin-text" },
        el("span", { class: "kin-name", dir: "auto", text: p.name }),
        p.role ? el("span", { class: "kin-role", dir: "auto", text: p.role }) : null),
      el("span", { class: "kin-tags" },
        feeling ? el("span", { class: `feel ${tone}`, title: `How ${c.name} feels about them: ${p.feeling}`, text: feeling }) : null,
        p.status === "dead" || p.status === "missing" ? el("span", { class: "fate", text: p.status === "dead" ? "Dead" : "Missing" }) : null)),
    el("div", { class: "kin-more" },
      p.summary ? el("p", { dir: "auto", text: p.summary }) : null,
      p.taught ? el("p", {}, el("strong", { text: "Taught: " }), p.taught) : null,
      p.why ? el("p", {}, el("strong", { text: "Why: " }), p.why) : null,
      p.aliases.length || p.era ? el("p", { class: "muted small", text: [p.era, p.aliases.length ? `also called ${p.aliases.join(", ")}` : ""].filter(Boolean).join(" · ") }) : null,
      el("div", { class: "kin-actions" },
        el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(`Who is ${p.name}, and what are they to ${c.name}?`) }, `Ask about ${p.name}`),
        page,
        p.parts.length ? el("span", { class: "kin-parts" }, "In the sheet:", partLinks(st, p.parts.slice(0, 6))) : null)));
}

function partLinks(st, parts) {
  return parts.map((n) => el("button", { class: "part-link", type: "button", title: "Show this page of the sheet",
    onclick: () => showSheetPart(n) }, st.parts[n] || `part ${n}`));
}

// Scroll to one page of the sheet below, opening the rest of it if it's folded away.
function showSheetPart(n) {
  const sheet = $("#profile .sheet");
  if (!sheet) return;
  const more = sheet.querySelector(".sheet-more");
  if (more) more.click();
  const page = sheet.querySelectorAll(".sheet-page")[n - 1];
  if (!page) return;
  page.scrollIntoView({ block: "start", behavior: calm() ? "auto" : "smooth" });
  lightUp(page);
}

function lightUp(node) {
  node.classList.remove("lit");
  void node.offsetWidth;   // start the animation again
  node.classList.add("lit");
}

// While the AI reads, ask every few seconds; the section redraws itself when it's done.
function pollStory(c, section) {
  setTimeout(async () => {
    if (!section.isConnected) return;
    try { c.story = await api(`/api/party/${encodeURIComponent(c.id)}/story`); }
    catch (e) { pollStory(c, section); return; }
    if (section.isConnected) section.replaceWith(renderStory(c));
  }, 4000);
}

function renderAppearances(c) {
  const box = $("#appearances");
  if (!c) { box.replaceChildren(); return; }
  const parts = [];
  if (!c.appearances.length) {
    parts.push(el("p", { class: "cards-empty", text: `${c.name} doesn't come up in the recorded sessions yet.` }));
    if (state.canEdit) parts.push(el("p", { class: "muted small", text: "If the transcripts spell the name another way, add that spelling to aliases in config/party.toml." }));
  }
  for (const s of c.appearances) {
    const stats = [];
    if (s.spoken_lines) stats.push(`${plural(s.spoken_lines, "line")} spoken · ${s.spoken_minutes} min`);
    stats.push(s.mention_count ? `named ${plural(s.mention_count, "time")} by others` : "not named by others");
    const items = s.mentions.map((m) => el("li", { class: "mention" },
      el("span", { class: "clock", text: m.clock }),
      el("div", {}, el("span", { class: "speaker", text: m.speaker }), el("span", { class: "line", dir: "auto", text: m.text })),
      c.can_suggest ? el("button", { class: "add-line", type: "button", title: `Add this to ${c.name}'s page`, "aria-label": `Add this line to ${c.name}'s page`,
        onclick: () => writeUp({ kind: "character", target: c.id, only: [], append: quoteLine(m.speaker, m.clock, m.text, s.title), source: `${s.title}, ${m.clock}` }) }, "+") : null));
    const list = el("ol", { class: "mentions" }, items.slice(0, MENTION_PREVIEW));
    const group = el("section", { class: "app-group" },
      el("h3", { text: s.title }), el("div", { class: "app-stats", text: stats.join(" · ") }), items.length ? list : null);
    if (items.length > MENTION_PREVIEW) {
      const more = el("button", { class: "link-btn", type: "button",
        text: s.mention_count > items.length ? `Show the first ${items.length} of ${s.mention_count}` : `Show all ${items.length}`,
        onclick: () => { list.replaceChildren(...items); more.remove(); } });
      group.append(more);
    }
    parts.push(group);
  }
  if (c.documents.length) {
    parts.push(el("section", { class: "app-group" }, el("h3", { text: "In your documents" }),
      el("ol", { class: "mentions" }, c.documents.map((d) => el("li", { class: "doc-mention" },
        el("div", { class: "speaker" }, d.title, el("span", { class: "muted", text: ` · ${plural(d.count, "passage")}` })),
        d.snippets.map((sn) => el("div", { class: "line", dir: "auto" },
          sn.where ? el("span", { class: "clock", text: `${sn.where} ` }) : null, sn.text)))))));
  }
  box.replaceChildren(...parts);
}

// The latest lines where the others name them, on the page itself; the side panel has them all.
function sessionMoments(c) {
  const picked = [];
  for (const s of [...c.appearances].reverse()) {
    for (const m of s.mentions.slice(0, 3)) if (picked.length < 6) picked.push({ s, m });
  }
  if (!picked.length) return null;
  const all = c.appearances.reduce((n, s) => n + s.mention_count, 0);
  return el("section", { class: "moments-inline" },
    el("h3", { class: "section-label" }, "In the sessions",
      el("span", { class: "label-meta", text: `named ${plural(all, "time")} in ${plural(c.appearances.length, "session")}` })),
    el("ol", { class: "mentions" }, picked.map(({ s, m }) => el("li", { class: "mention" },
      el("span", { class: "clock", text: m.clock }),
      el("div", {}, el("span", { class: "speaker", text: `${m.speaker} · ${s.title}` }), el("span", { class: "line", dir: "auto", text: m.text }))))),
    all > picked.length ? el("button", { class: "link-btn", type: "button", onclick: openCatalog }, `All ${plural(all, "moment")}`) : null);
}

async function renderProfile(id) {
  const box = $("#profile");
  // The roster already knows the top of the page: it shows while the rest comes,
  // with the very portrait that stays, so it can fly here from where it was clicked.
  const card = state.party && state.party.characters.find((x) => x.id === id);
  const face = card ? flyTo(avatar(card, "xl")) : null;
  box.replaceChildren(el("div", { class: "profile-inner" }, card ? profileHero(card, face) : null,
    el("p", { class: "muted", text: "Opening the page…" })));
  renderAppearances(null);
  let c;
  const levelsReady = loadLevels().catch(() => null);     // the level's history, and the DM's Correct
  try { c = await api(`/api/party/${encodeURIComponent(id)}`); await levelsReady; }
  catch (e) {
    box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message })));
    return;
  }
  if (state.view.kind !== "character" || state.view.id !== id) return;   // navigated away meanwhile
  $("#chat-title").textContent = c.name;
  document.title = `${c.name} · ${partyName()} Lore`;

  // With little written about them yet, the page leads with what the table said about them and
  // the people in their story, and the empty parts come after.
  const thin = DETAIL_KEYS.filter((k) => c.written.fields[k]).length < 2;
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("div", { class: "profile-top" + (c.picture ? " has-figure" : "") },
      el("div", { class: "profile-main" },
        profileHero(c, face || flyTo(avatar(c, "xl"))),
        levelBlock(c),
        c.summary ? el("p", { class: "summary", dir: "auto", text: c.summary }) : null,
        el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
          characterQuestions(c).map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q) }, q)))),
      c.picture ? characterFigure(c) : null),
    ...(thin ? [sessionMoments(c), renderStory(c), renderWritten(c)] : [renderWritten(c), renderStory(c), sessionMoments(c)]),
    renderSheet(c)));
  renderAppearances(c);
  const draft = takeDraft("character", id);
  if (draft) openWriting(c, $("#written"), draft.only, draft);
  else if (state.openWriting === id) { state.openWriting = null; openWriting(c, $("#written")); }
}

function profileHero(c, face) {
  const yours = c.yours || Boolean(state.status && state.status.user && state.status.user.character === c.id);
  const facts = [c.role === "companion" ? `Companion of ${partyName()}` : c.player ? `Played by ${c.player}` : "Player character"];
  if (c.sessions) facts.push(`In ${plural(c.sessions, "session")}`);
  if (c.spoken_lines) facts.push(`${plural(c.spoken_lines, "line")} spoken`);
  if (c.mentions) facts.push(`Named ${plural(c.mentions, "time")} by others`);
  return el("header", { class: "hero" + (c.portrait ? " has-portrait" : "") },
    face,
    el("div", { class: "hero-text" },
      el("div", { class: "eyebrow", text: yours ? "Your character" : c.role === "companion" ? "Companion" : partyName() }),
      el("h2", { text: c.name }),
      c.full_name && c.full_name !== c.name ? el("div", { class: "full", text: c.full_name }) : null,
      c.title ? el("div", { class: "title-line", text: c.title }) : null,
      el("div", { class: "facts" }, facts.map((f) => el("span", { class: "chip", text: f }))),
      // Each spelling isolated, so a mix of Arabic and Latin names keeps its order.
      c.aliases.length ? el("div", { class: "aliases" }, "Also written ",
        ...c.aliases.flatMap((a, i) => [i ? " · " : "", el("bdi", { text: a })])) : null,
      c.voice && !c.picture ? voiceButton(c) : null,
      c.can_change_art ? el("a", { class: "art-link", href: `#art/${c.id}` }, "Change picture or voice") : null));
}

const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;

// Their full-body picture in an arch; a video or GIF moves, without sound.
function characterFigure(c) {
  return el("aside", { class: "plate" },
    el("a", { class: "arch", href: c.picture, target: "_blank", rel: "noopener", "aria-label": `${c.name}: the whole picture` },
      figureMedia(c)),
    c.voice ? voiceButton(c) : null);
}

function figureMedia(c) {
  const still = c.picture_still && sizedImage(c.picture_still, 800);
  if (c.picture_video && !(calm() && still)) {
    const video = el("video", { src: c.picture, poster: still, autoplay: true, loop: true, playsinline: true, "aria-hidden": "true" });
    video.muted = true;      // only a muted video may start by itself
    return video;
  }
  return el("img", { src: calm() && still ? still : sizedImage(c.picture, 800), alt: "" });
}

const SPEAKER = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 9.5h3.5L12 5.5v13l-4.5-4H4z"/><path class="wave" d="M15.5 9a4 4 0 0 1 0 6M18.5 6.5a7.5 7.5 0 0 1 0 11"/></svg>';

// A voice to hear, and stop again. With `timed`, how long it is shows once known.
function hearButton(src, label, { timed = false } = {}) {
  const audio = sound.track(el("audio", { src, preload: timed ? "metadata" : "none" }));
  const text = el("span", { class: "voice-label", text: label });
  const time = timed ? el("span", { class: "voice-time" }) : null;
  const button = el("button", { class: "voice-btn", type: "button", "aria-pressed": "false" },
    el("span", { class: "voice-icon", html: SPEAKER }), text, time, audio);
  if (time) audio.addEventListener("loadedmetadata", () => { if (isFinite(audio.duration)) time.textContent = mmss(audio.duration); });
  const playing = (on) => {
    button.setAttribute("aria-pressed", String(on));
    button.classList.toggle("playing", on);
    text.textContent = on ? "Stop" : label;
  };
  audio.addEventListener("pause", () => playing(false));
  button.addEventListener("click", () => {
    if (!audio.paused) return audio.pause();
    stopReading();
    for (const other of document.querySelectorAll(".voice-btn audio")) if (other !== audio) other.pause();
    if (soundLevel() === 0) {        // muted under Sound: say so rather than play nothing
      text.textContent = "Sound is off";
      setTimeout(() => { if (audio.paused) text.textContent = label; }, 1800);
      return;
    }
    audio.volume = soundLevel();
    audio.currentTime = 0;
    audio.play().then(() => playing(true), () => playing(false));
  });
  return button;
}

const soundLevel = () => (window.sound ? sound.level() : 1);

/* ------------------------------------------------------------ read aloud */
// The Listen button under an answer: ElevenLabs reads it with their own key, in the
// voice chosen under Sound (listen.py). A long answer comes in parts, the next one
// fetched while this one plays. Stop, or Escape, stops it.

let reading = null;     // the answer being read now: {key, button, audio, state, note, done}
const SILENCE = "data:audio/wav;base64,UklGRnQAAABXQVZFZm10IBAAAAABAAEAQB8AAEAfAAABAAgAZGF0YVAAAACAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgICAgA==";

const mayListen = () => Boolean(state.status && state.status.listen && window.sound && sound.get().answers);

function listenButton(conv, i) {
  const key = `${conv.id}:${i}`;
  const button = el("button", { class: "voice-btn listen-btn", type: "button", "aria-pressed": "false",
                                title: "Read it aloud, with your own ElevenLabs key" },
    el("span", { class: "voice-icon", html: SPEAKER }), el("span", { class: "voice-label", text: "Listen" }));
  if (reading && reading.key === key) {        // drawn again while it reads: the same one
    reading.button = button;
    paintReading(reading);
  }
  button.addEventListener("click", () => (reading && reading.key === key ? stopReading() : readAloud(conv, i, key, button)));
  return button;
}

function paintReading(r, error = "") {
  const b = r.button;
  if (!b) return;
  const on = reading === r;
  b.classList.toggle("playing", on && r.state === "playing");
  b.classList.toggle("loading", on && r.state === "loading");
  b.setAttribute("aria-pressed", String(on));
  b.querySelector(".voice-label").textContent = !on ? "Listen" : r.state === "loading" ? "Getting it ready…" : "Stop";
  let note = b.nextElementSibling && b.nextElementSibling.classList.contains("listen-note") ? b.nextElementSibling : null;
  const say = error || (on ? r.note : "");
  if (!say) { if (note) note.remove(); return; }
  if (!note) { note = el("span", { class: "listen-note", role: "status" }); b.after(note); }
  note.className = "listen-note" + (error ? " error" : "");
  note.textContent = say;
}

function stopReading() {
  if (!reading) return;
  const r = reading;
  reading = null;
  r.audio.pause();
  if (r.done) r.done(false);
  paintReading(r);
}

async function readAloud(conv, i, key, button) {
  stopReading();
  for (const other of document.querySelectorAll(".voice-btn audio")) other.pause();
  const me = reading = { key, button, audio: sound.track(new Audio()), state: "loading", note: "" };
  if (soundLevel() === 0) { reading = null; return paintReading(me, "Sound is off: turn it up under Sound, in the menu at the top right."); }
  // A phone plays only what a tap started: a moment of silence now lets the answer play once it's ready
  me.audio.src = SILENCE;
  me.audio.play().catch(() => {});
  paintReading(me);
  let job;
  try { job = await api("/api/listen", jsonBody("POST", { text: conv.messages[i].content })); }
  catch (e) { if (reading === me) { reading = null; paintReading(me, e.message); } return; }
  if (reading !== me) return;
  me.note = `${job.voice} reads it · ` + (job.characters
    ? `${job.characters.toLocaleString()} characters of your ElevenLabs allowance`
    : "heard before, so it costs nothing");
  const part = (n) => fetch(`/api/listen/${job.id}/${n}`).then(async (res) => {
    if (!res.ok) throw new Error((await res.json().catch(() => ({}))).detail || `It couldn't be read (${res.status}).`);
    return URL.createObjectURL(await res.blob());
  });
  let next = part(0);
  for (let n = 0; n < job.parts; n++) {
    let src;
    try { src = await next; }
    catch (e) { if (reading === me) { reading = null; paintReading(me, e.message); } return; }
    if (reading !== me) { URL.revokeObjectURL(src); return; }
    if (n + 1 < job.parts) { next = part(n + 1); next.catch(() => {}); }    // the next, while this one plays
    me.audio.src = src;
    me.audio.volume = soundLevel();
    me.state = "playing";
    paintReading(me);
    const finished = new Promise((done) => { me.done = done; me.audio.onended = () => done(true); });
    try { await me.audio.play(); }
    catch (e) {
      URL.revokeObjectURL(src);
      if (reading === me) { reading = null; paintReading(me, "The browser didn't let it play: press Listen again."); }
      return;
    }
    const whole = await finished;
    URL.revokeObjectURL(src);
    if (!whole || reading !== me) return;
  }
  reading = null;
  paintReading(me);
}

document.addEventListener("keydown", (e) => { if (e.key === "Escape" && reading) stopReading(); });

const mmss = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, "0")}`;

// What they say when their player signs in, to hear again here.
function voiceButton(c) {
  return hearButton(c.voice, `Hear ${c.name}`);
}

/* ---------------------------------------------------- pictures and voices */
// A character's full-body picture and the voice that greets their player, or the
// DM's own (#art/dm): their player, the DM or an admin changes them here. Nothing
// in assets/ changes, so the original stays a click away. Every voice put up is a
// sample for the voice clone (ElevenLabs), which says whatever they type.

async function renderArt(owner) {
  const c = state.party && state.party.characters.find((x) => x.id === owner);
  pageTitle(`${owner === "dm" ? "Dungeon Master" : c ? c.name : owner}: picture and voice`);
  let a;
  try { a = await api(`/api/art/${encodeURIComponent(owner)}`); }
  catch (e) {
    $("#profile").replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message })));
    return;
  }
  if (state.view.kind === "art" && state.view.id === owner) drawArt(a);
}

function drawArt(a, note = null) {
  const base = `/api/art/${encodeURIComponent(a.owner)}`;
  const dm = a.owner === "dm", whose = dm ? "the DM's" : `${a.name}'s`, greeted = dm ? "the DM" : `${a.name}'s player`;
  const clip = (s, n = 40) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
  const named = (item) => `“${item.kind === "phrase" || (item.kind === "line" && item.text) ? clip(item.text) : item.name}”`;
  const status = el("p", { class: "form-note art-note", role: "status" });
  const tell = (text, error = false) => { status.textContent = text; status.classList.toggle("error", error); };
  if (note) tell(note.text, note.error);

  // Each change answers with the whole page, drawn again with what happened. True when it went in.
  const act = async (request, said, changed = true) => {
    let next;
    try { next = await request(); }
    catch (e) { tell(e.message, true); return false; }
    if (changed) { loadParty.reset(); refreshStatus(); }      // the roster, Home and the greeting show it
    if (state.view.kind === "art" && state.view.id === a.owner) drawArt(next, typeof said === "function" ? said(next) : { text: said });
    return true;
  };
  const choose = (body, said) => act(() => api(base, jsonBody("PUT", body)), said);
  const remove = (item) => act(() => api(`${base}/items/${item.id}`, { method: "DELETE" }),
    `${named(item)} is put aside: Restore brings it back, under Deleted at the bottom.`, false);
  const upload = (what, files, said, greet = false) => {
    const big = files.find((f) => f.size > a.max_mb * 1024 * 1024);
    if (big) return tell(`${big.name} is larger than ${a.max_mb} MB.`, true);
    const form = new FormData();
    files.forEach((f) => form.append(what === "pictures" ? "file" : "files", f, f.name));
    if (greet) form.append("greet", "true");
    tell(`Putting up ${files.length === 1 ? files[0].name : plural(files.length, "file")}…`);
    act(() => api(`${base}/${what}`, { method: "POST", body: form }), said, what === "pictures" || greet);
  };
  const uploaded = (greet) => (next) => {
    const n = next.added.length;
    const done = !n ? "" : greet ? `${greeted[0].toUpperCase()}${greeted.slice(1)} hears it at sign-in now. It's a sample for the clone too.`
      : `${plural(n, "sample")} added.`;
    return { text: [done, ...Object.values(next.rejected || {})].filter(Boolean).join(" "), error: !n };
  };

  // -- the picture
  const tiles = [];
  if (a.original.picture) {
    tiles.push(artTile(a.original.picture, a.original_video, "The original", "in assets/", !a.picture,
      () => choose({ picture: "" }, "Back to the original picture.")));
  }
  for (const p of a.pictures) {
    tiles.push(artTile(p.url, p.video, p.name, `${p.by} · ${p.added.slice(0, 10)}`, a.picture === p.id,
      () => choose({ picture: p.id }, `${named(p)} is the picture now.`), () => remove(p)));
  }
  const picture = el("section", { class: "art-section" },
    el("h3", { text: "Picture" }),
    el("p", { class: "form-hint", text: `${dm ? "What greets the DM at sign-in" : `On ${a.name}'s page, and what greets their player at sign-in`}: a picture, an animated GIF, or a short MP4 or WebM video that moves without sound, up to ${a.max_mb} MB. A new one is used at once; the earlier ones stay here.` }),
    tiles.length ? el("div", { class: "art-grid" }, tiles) : el("p", { class: "muted", text: "No picture yet." }),
    el("div", { class: "art-buttons" }, filePicker(tiles.length ? "Change the picture…" : "Put up a picture…",
      a.types.picture.join(","), false, (files) => upload("pictures", files, `${named(files[0])} is the picture now.`))));

  // -- the greeting, and the samples the clone learns from
  const sampleTypes = a.types.sample.join(",");
  const greeting = [...a.samples, ...a.phrases].find((v) => v.id === a.voice);
  const voiceActions = (item) => el("span", { class: "art-actions" },
    a.voice === item.id ? el("span", { class: "change-tag", text: "Greets" })
      : el("button", { class: "btn", type: "button", onclick: () => choose({ voice: item.id }, `${named(item)} greets ${greeted} now.`) }, "Greet with this"),
    item.kind === "phrase" ? el("a", { class: "link-btn", href: item.url,
      download: `${a.name} - ${clip(item.text)}.mp3`.replace(/[\\/:*?"<>|]+/g, "") }, "Download") : null,
    a.voice === item.id ? null : el("button", { class: "link-btn", type: "button", onclick: () => remove(item) }, "Delete"));
  const voice = el("section", { class: "art-section" },
    el("h3", { text: "Greeting" }),
    el("p", { class: "form-hint", text: `What ${greeted} hears on signing in${dm ? "" : `, and the voice on ${a.name}'s page`}: MP3, M4A, OGG, Opus, WAV or AAC.` }),
    el("div", { class: "art-greeting" },
      greeting ? hearButton(greeting.url, greeting.kind === "phrase" ? named(greeting) : greeting.name, { timed: true })
        : a.original.voice ? hearButton(a.original.voice, "The original", { timed: true })
        : el("span", { class: "muted", text: "No voice yet: nobody speaks at sign-in." }),
      greeting && a.original.voice ? el("button", { class: "link-btn", type: "button",
        onclick: () => choose({ voice: "" }, "Back to the original greeting.") }, "Back to the original") : null),
    el("div", { class: "art-buttons" },
      filePicker("Change the greeting…", sampleTypes, false, (files) => upload("voices", files, uploaded(true), true))));

  // The voice on this PC learns from one sample with its words typed in; ElevenLabs from the sound alone
  const local = a.keys.includes(a.local.label), localFirst = a.keys[0] === a.local.label;
  const sampleRow = (s) => {
    const words = el("input", { type: "text", class: "art-words", dir: "auto", value: s.text, maxlength: 2000,
      placeholder: local ? "What it says (the voice on this PC needs it)" : "What it says (optional)",
      "aria-label": `What ${s.name} says` });
    words.addEventListener("change", async () => {
      try { await api(`${base}/items/${s.id}`, jsonBody("PUT", { text: words.value })); tell(`Saved what ${named(s)} says.`); }
      catch (e) { tell(e.message, true); }
    });
    // On this PC a line takes its mood from the sample it's said from: the one marked with that mood
    const mood = local ? el("input", { type: "text", class: "art-words art-mood", value: s.mood || "", maxlength: 60,
      list: "art-moods", placeholder: "Mood", "aria-label": `The mood ${s.name} is said in`,
      title: "How it's said (angry, gentle, amused…): a line with that mood in [brackets] is said from this sample" }) : null;
    if (mood) mood.addEventListener("change", async () => {
      const said = mood.value.trim();
      try {
        await api(`${base}/items/${s.id}`, jsonBody("PUT", { mood: said }));
        tell(said ? `A line marked [${said}] is said from ${named(s)} now.` : `${named(s)} has no mood now: it can be the usual one.`);
      } catch (e) { tell(e.message, true); }
    });
    return el("li", { class: "art-row" + (a.voice === s.id ? " in-use" : "") },
      hearButton(s.url, s.name, { timed: true }), mood ? el("span", { class: "art-fields" }, words, mood) : words,
      el("span", { class: "art-sub", text: `${s.by} · ${s.added.slice(0, 10)}` }), voiceActions(s));
  };
  const samples = el("section", { class: "art-section" },
    el("h3", { text: "Voice samples" }),
    el("p", { class: "form-hint", text: `Every voice put up here, greetings too, is a sample the voice clone learns ${whose} voice from. One voice only, with no music or anyone talking over it; clips of 10 to 30 seconds, a minute or two in all, are plenty.${local ? " The voice on this PC says each line from one of them, 5 to 10 seconds with exactly what it says typed in, and takes its mood from it: give a sample said angrily the mood “angry”, and a line marked [angry] is said from it." : ""}` }),
    a.samples.length ? el("ul", { class: "art-list" }, a.samples.map(sampleRow)) : el("p", { class: "muted", text: "No samples yet." }),
    local ? el("datalist", { id: "art-moods" }, ["calm", "angry", "cold", "gentle", "amused", "sad", "proud", "whisper", "afraid", "mocking"]
      .map((m) => el("option", { value: m }))) : null,
    el("div", { class: "art-buttons" }, filePicker("Add samples…", sampleTypes, true, (files) => upload("voices", files, uploaded(false)))));

  // -- the voice clone, and what it said
  const clone = el("section", { class: "art-section" }, el("h3", { text: "Voice clone" }));
  const made = a.clone;
  if (!a.keys.length) {
    clone.append(el("p", { class: "form-hint", text: `Nothing can make ${whose} voice yet. Whoever runs the site sets up the voice on this PC (free: ${a.local.setup}), or adds ${a.clone_key} (or ELEVEN_API_KEY, for everyone) to .env for a paid ElevenLabs plan. Then it's made here from the samples.` }));
  } else {
    const clean = el("input", { type: "checkbox" });
    const make = el("button", { class: made ? "btn" : "btn btn-primary", type: "button" }, made ? "Make it again" : "Make the voice");
    make.disabled = !a.samples.length || a.cloning;
    make.addEventListener("click", async () => {
      make.disabled = true;
      make.textContent = "Making the voice…";
      tell("Learning the voice: a few seconds.");
      const ok = await act(() => api(`${base}/clone`, jsonBody("POST", { clean: clean.checked })), (next) => ({ text: [next.switched,
        next.clone.verify ? "Made, but ElevenLabs wants to verify the voice before it speaks: do that under Voices on elevenlabs.io."
          : "The voice is ready: write something for it to say."].filter(Boolean).join(" ") }), false);
      if (!ok) { make.disabled = false; make.textContent = made ? "Make it again" : "Make the voice"; }
    });
    const n = a.samples.length;
    clone.append(...[
      el("p", { class: "form-hint" + (made && made.stale ? " warn" : ""), text: made
        ? `Made by ${made.by} on ${made.made.slice(0, 10)} ${made.note ? `with ${made.key}, ${made.note}` : `from ${plural(made.samples, "sample")}${made.key ? `, with ${made.key}` : ""}`}.${!made.stale ? ""
          : made.key === a.local.label ? " There are new samples since: those with a mood are used for it already; make it again to choose the usual one from them too."
          : " The samples have changed since: make it again to learn from them."}`
        : !n ? "Put up a voice sample first."
        : localFirst ? `This PC learns it from one sample: the newest with what it says typed in and no mood, ${a.local.shortest} to ${a.local.longest} seconds long (5 to 10 is best). A line in a mood is said from the sample with that mood.`
        : `ElevenLabs learns it from ${n > 25 ? "the 25 newest samples" : n === 1 ? "the sample" : `the ${n} samples`}, in a few seconds.` }),
      local && n && !a.samples.some((s) => s.text.trim()) ? el("p", { class: "form-hint warn", text: `Type in what a short sample says (${a.local.shortest} to ${a.local.longest} seconds): the voice on this PC learns from one with its words.` }) : null,
      made && made.verify ? el("p", { class: "form-hint warn", text: "ElevenLabs wants to verify this voice before it speaks: do that under Voices on elevenlabs.io." }) : null,
      a.keys.length > 1 ? el("p", { class: "form-hint", text: `Keys, in the order they're tried: ${a.keys.join(", ")}. When one is out of credits the next takes over, and learns the voice from the same samples first.` }) : null,
      el("div", { class: "art-buttons" }, make,
        el("label", { class: "art-check" }, clean, "Take out background noise first (only for noisy samples: it can spoil clean ones)")),
    ].filter(Boolean));
    if (made) {
      const text = el("textarea", { dir: "auto", rows: 3, maxlength: a.max_phrase, placeholder: `What should ${dm ? "the DM" : a.name} say?` });
      const count = el("span", { class: "art-sub" });
      const counted = () => { count.textContent = `${text.value.length} / ${a.max_phrase} · ${localFirst ? "free on this PC" : "each character comes off the ElevenLabs quota"}`; };
      counted();
      text.addEventListener("input", counted);
      const go = el("button", { class: "btn btn-primary", type: "submit" }, "Say it");
      const tags = localFirst ? el("p", { class: "form-hint", text: "[pause] makes a silence ([brief pause] and [long pause] too), and [laughs] and [sighs] are sounds. A mood in brackets, [angry] or [Quiet anger, firm voice], isn't read out: the line is said from the sample whose mood suits it (Mood, beside each sample), since the voice takes its mood from the sample. Without one, it's said from the usual sample." }) : null;
      // Or the sample to say it from, chosen by hand
      const voiced = a.samples.filter((s) => s.text.replace(/\[[^\[\]\n]*\]/g, "").trim());
      const like = localFirst && voiced.length > 1 ? el("select", { class: "art-like" },
        el("option", { value: "" }, "As the [mood] in it says, else as usual"),
        voiced.map((s) => el("option", { value: s.id }, `${s.mood || "No mood"}: “${clip(s.text.replace(/\[[^\[\]\n]*\]/g, "").trim(), 44)}”`))) : null;
      const form = el("form", { class: "art-say" }, el("label", { class: "field" }, el("span", { text: "Say something" }), text),
        tags, like ? el("label", { class: "field art-like-field" }, el("span", { text: "Say it like" }), like) : null,
        el("div", { class: "art-buttons" }, go, count));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!text.value.trim()) return text.focus();
        go.disabled = true;
        go.textContent = "Saying it…";
        if (localFirst) tell("This PC is saying it. After a few quiet minutes the first phrase takes longer: the model is waking up.");
        const ok = await act(() => api(`${base}/say`, jsonBody("POST", { text: text.value, sample: like ? like.value : "" })), (next) => {
          requestAnimationFrame(() => { const hear = $(`[data-art="${next.said}"] .voice-btn`); if (hear) hear.click(); });
          return { text: [next.switched, "Said, and kept below: hear it again, download it or greet with it."].filter(Boolean).join(" ") };
        }, false);
        if (!ok) { go.disabled = false; go.textContent = "Say it"; }
      });
      clone.append(form);
    }
  }
  if (a.phrases.length) {
    clone.append(el("h4", { text: "What it said" }), el("ul", { class: "art-list" }, a.phrases.map((p) =>
      el("li", { class: "art-row" + (a.voice === p.id ? " in-use" : ""), "data-art": p.id },
        hearButton(p.url, "Hear it", { timed: true }),
        el("p", { class: "art-said", dir: "auto", text: p.text }),
        el("span", { class: "art-sub", text: `${p.by} · ${p.added.slice(0, 10)}${p.key ? ` · ${p.key}` : ""}${p.like ? ` · like ${p.like}` : ""}` }), voiceActions(p)))));
  }

  // -- lines for each page: said as their player opens it, one at random
  const groupOf = (k) => (k.startsWith("to:") ? "to" : k.startsWith("from:") ? "from" : "page");
  const linePage = el("select", { "aria-label": "For which page" },
    [["page", "Pages"], ["to", "Speaking to someone, on their page"], ["from", "Answering who comes to this page"]].map(([g, label]) => {
      const pages = Object.entries(a.pages).filter(([k]) => groupOf(k) === g);
      return pages.length ? el("optgroup", { label }, pages.map(([k, v]) => el("option", { value: k, text: v }))) : null;
    }));
  const pageHint = el("p", { class: "form-hint" });
  const sayHint = () => {
    const k = linePage.value, them = a.pages[k].replace(/^Opening (.*)'s page$/, "$1").replace(/^Answering /, "");
    pageHint.textContent = groupOf(k) === "to" ? `Said as ${greeted} opens ${them}'s page. ${them} then answers with one of their lines for ${a.name}, if they have one (their Picture and voice page, Answering ${a.name}).`
      : k === "from:anyone" ? `Said back to whoever speaks to ${a.name} on this page and has no answer of their own below.`
      : groupOf(k) === "from" ? `Said back right after ${them} speaks to ${a.name} on this page (their line for Opening ${a.name}'s page). ${them === "the DM" ? "The DM hears" : `${them}'s player hears`} it.`
      : "";
  };
  linePage.addEventListener("change", sayHint);
  sayHint();
  const addLines = (form, said) => {
    form.append("page", linePage.value);
    tell("Adding…");
    return act(() => api(`${base}/lines`, { method: "POST", body: form }), (next) => ({
      text: [next.added.length ? `${said} for ${a.pages[linePage.value]}.` : "", ...Object.values(next.rejected || {})].filter(Boolean).join(" "),
      error: !next.added.length }), false);
  };
  const lineRow = (l) => el("li", { class: "art-row" + (l.off ? " is-off" : ""), "data-art": l.id },
    hearButton(l.url, "Hear it", { timed: true }),
    el("p", { class: "art-said", dir: "auto", text: l.text || l.name.replace(/\.[^.]+$/, "") }),
    el("span", { class: "art-sub", text: `${l.by} · ${l.added.slice(0, 10)}${l.off ? " · switched off" : ""}` }),
    el("span", { class: "art-actions" },
      el("button", { class: "btn", type: "button", "aria-pressed": String(!l.off),
        onclick: () => act(() => api(`${base}/lines/${l.id}`, jsonBody("PUT", { on: !!l.off })),
          `${named(l)} is ${l.off ? "on again" : "switched off: it stays here, never said"}.`, false) }, l.off ? "Switch on" : "Switch off"),
      el("button", { class: "link-btn", type: "button", onclick: () => remove(l) }, "Delete")));
  const lineAdders = el("div", { class: "line-add" },
    el("label", { class: "field" }, el("span", { text: "For the page" }), linePage), pageHint,
    el("div", { class: "art-buttons" }, filePicker("Add recordings…", a.line_types.join(","), true, (files) => {
      const big = files.find((f) => f.size > a.max_mb * 1024 * 1024);
      if (big) return tell(`${big.name} is larger than ${a.max_mb} MB.`, true);
      const form = new FormData();
      files.forEach((f) => form.append("files", f, f.name));
      addLines(form, files.length === 1 ? `${named(files[0])} added` : `${plural(files.length, "line")} added`);
    })));
  if (a.clone && a.phrases.length) {
    const pick = el("select", { "aria-label": "One of the clone's phrases" },
      a.phrases.map((p) => el("option", { value: p.id, text: clip(p.text, 60) })));
    lineAdders.append(el("div", { class: "line-from" }, pick, el("button", { class: "btn", type: "button", onclick: () => {
      const form = new FormData();
      form.append("phrase", pick.value);
      addLines(form, "That phrase is a line");
    } }, "Use this phrase")));
  }
  if (a.clone && a.keys.length) {
    const text = el("input", { type: "text", maxlength: a.max_phrase, placeholder: "What they say as the page opens", "aria-label": "A line for the clone to say" });
    const go = el("button", { class: "btn", type: "button" }, "Say it as a line");
    go.addEventListener("click", async () => {
      if (!text.value.trim()) return tell("Write what they should say.", true);
      const form = new FormData();
      form.append("text", text.value.trim());
      go.disabled = true; go.textContent = "Saying it…";
      if (!(await addLines(form, "Said, and kept as a line"))) { go.disabled = false; go.textContent = "Say it as a line"; }
    });
    lineAdders.append(el("div", { class: "line-from" }, text, go));
  }
  const lines = el("section", { class: "art-section" },
    el("h3", { text: "Lines for each page" }),
    el("p", { class: "form-hint", text: `What ${dm ? "the DM" : a.name} says as ${greeted} opens a page: one of its lines at random, never the same one twice running, at most once every few minutes, and never over another sound. Only ${greeted} hears them${dm ? "" : `, but for ${a.name}'s answers, which whoever came to the page hears`}. A recording, or the clone's voice. Switched off, a line stays here.` }),
    ...Object.entries(a.pages).map(([k, v]) => {
      const mine = a.lines.filter((l) => l.page === k);
      return mine.length ? el("div", { class: "line-page" }, el("h4", { text: v }), el("ul", { class: "art-list" }, mine.map(lineRow))) : null;
    }).filter(Boolean),
    a.lines.length ? null : el("p", { class: "muted", text: "No lines yet." }),
    lineAdders);

  // -- put aside, to bring back
  const KIND = { picture: "Picture", sample: "Sample", phrase: "Said by the clone", line: "Line" };
  const deleted = a.deleted.length ? el("details", { class: "sugg-more art-deleted" },
    el("summary", {}, `Deleted (${a.deleted.length})`),
    el("ul", { class: "art-list" }, a.deleted.map((d) => el("li", { class: "art-row" },
      !d.url ? el("span") : d.kind !== "picture" ? hearButton(d.url, "Hear it", { timed: true })
        : el("a", { class: "art-mini", href: d.url, target: "_blank", rel: "noopener", "aria-label": `${d.name}: the whole picture` },
          d.video ? el("span", { class: "change-tag", text: "Video" }) : el("img", { src: sizedImage(d.url, 96), alt: "" })),
      el("span", { class: "art-said", dir: "auto", text: d.kind === "phrase" || d.kind === "line" ? d.text || d.name : d.name }),
      el("span", { class: "art-sub", text: `${KIND[d.kind]} · deleted by ${d.deleted_by} on ${d.deleted.slice(0, 10)}` }),
      el("span", { class: "art-actions" }, el("button", { class: "btn", type: "button",
        onclick: () => act(() => api(`${base}/items/${d.id}/restore`, jsonBody("POST", {})), `${named(d)} is back.`, false) }, "Restore")))))) : null;

  $("#profile").replaceChildren(el("div", { class: "profile-inner art-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow" }, dm ? "Dungeon Master" : el("a", { href: `#${a.owner}` }, a.name)),
      el("h2", { text: "Picture and voice" }),
      el("p", { class: "muted", text: `Change ${whose} picture and the voice that greets ${greeted}, and have a clone of the voice say whatever you type. The originals, and everything put up here, stay to go back to.` })),
    status, picture, voice, samples, clone, lines, deleted));
}

function artTile(url, video, label, sub, used, use, remove = null) {
  let media;
  if (video) {
    // it moves while pointed at, without sound
    media = el("video", { src: url, loop: true, playsinline: true, preload: "metadata", "aria-hidden": "true" });
    media.muted = true;
    media.addEventListener("mouseenter", () => media.play().catch(() => {}));
    media.addEventListener("mouseleave", () => media.pause());
  } else {
    media = el("img", { src: sizedImage(url, 384), alt: "", loading: "lazy" });
  }
  return el("figure", { class: "art-tile" + (used ? " in-use" : "") },
    el("a", { class: "art-thumb", href: url, target: "_blank", rel: "noopener", "aria-label": `${label}: the whole picture` }, media),
    el("figcaption", {},
      el("span", { class: "art-name", dir: "auto", text: label }),
      el("span", { class: "art-sub", text: sub }),
      el("span", { class: "art-actions" },
        used ? el("span", { class: "change-tag", text: "In use" }) : el("button", { class: "btn", type: "button", onclick: use }, "Use this"),
        remove && !used ? el("button", { class: "link-btn", type: "button", onclick: remove }, "Delete") : null)));
}

// A button that opens the file chooser.
function filePicker(label, accept, multiple, onFiles) {
  const input = el("input", { type: "file", accept, multiple });
  input.addEventListener("change", () => {
    const files = [...input.files];
    input.value = "";
    if (files.length) onFiles(files);
  });
  return el("label", { class: "btn file-btn" }, input, label);
}

function renderCompanions() {
  $("#chat-title").textContent = "Companions";
  document.title = `Companions · ${partyName()} Lore`;
  const comps = companions();
  const grid = el("div", { class: "companion-grid" }, comps.map((c) => el("a", { class: "companion-card", href: `#${c.id}` },
    avatar(c, "lg"),
    el("div", { class: "cc-body" },
      el("h3", { text: c.name }),
      c.title ? el("div", { class: "cc-title", text: c.title }) : null,
      c.summary ? el("p", { dir: "auto", text: c.summary }) : null,
      el("div", { class: "cc-meta", text: c.mentions
        ? `Named ${plural(c.mentions, "time")} in ${plural(c.sessions, "session")}` : "Not in the transcripts yet" })))));
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Companions" }),
      el("p", { class: "muted", text: "Those who travel with the party. Each has a page with their notes and every time the sessions mention them." })),
    comps.length ? grid : el("p", { class: "muted note", text: 'No companions yet. Add them to config/party.toml with role = "companion".' })));
  $("#appearances").replaceChildren(el("p", { class: "cards-empty", text: "Open a companion to see where they come up in the sessions." }));
}

/* ----------------------------------------------------------------- comics */

const loadComics = once(async () => {
  try { takeComics(await api("/api/comics")); state.comicsError = null; }
  catch (e) { state.comics = []; state.comicsError = e.message; }
  renderPartyList();
  return state.comics;
});

function takeComics(r) { state.comics = r.comics; state.comicsMax = r.max_mb || 50; }

// A comic's details, for the add form and the change box.
function comicFields(m = {}) {
  const title = el("input", { type: "text", maxlength: 120, dir: "auto", value: m.title || "", placeholder: "Its title", "aria-label": "Title" });
  const date = el("input", { type: "date", value: m.date || "", "aria-label": "Date" });
  const summary = el("textarea", { rows: 3, dir: "auto", maxlength: 2000, placeholder: "What happens in it, in a sentence or two.", "aria-label": "Summary" });
  summary.value = m.summary || "";
  const had = new Set((m.characters || []).map((c) => c.id || c.name));
  const roster = state.party ? state.party.characters : [];
  // a name in comic.toml the roster doesn't know stays, ticked
  const others = (m.characters || []).filter((c) => !c.id).map((c) => ({ id: c.name, name: c.name }));
  const ticks = [...roster, ...others].map((c) => {
    const box = el("input", { type: "checkbox", value: c.name, checked: had.has(c.id) });
    return el("label", { class: "check-chip" }, box, c.name);
  });
  const box = el("div", { class: "comic-fields" },
    el("label", { class: "field" }, el("span", { text: "Title" }), title),
    el("label", { class: "field field-date" }, el("span", { text: "Date" }), date),
    el("label", { class: "field field-wide" }, el("span", { text: "Summary" }), summary),
    ticks.length ? el("fieldset", { class: "field field-wide cast-pick" }, el("legend", { text: "Characters in it" }), ticks) : null);
  box.values = () => ({ title: title.value.trim(), date: date.value, summary: summary.value.trim(),
    characters: ticks.map((t) => t.querySelector("input")).filter((i) => i.checked).map((i) => i.value) });
  box.title = title;
  return box;
}

// Pages in a row to put in order: drag them, or ↑ ↓ (which also work with keys and on phones).
// items: [{key, src, label}]; a page marked off (Take out) is left out when saved.
function pageOrder(items, { removable = false } = {}) {
  const list = el("ol", { class: "page-order" });
  let dragging = null;
  const draw = (focus = null) => {
    list.replaceChildren(...items.map((item, n) => {
      const move = (by) => () => { items.splice(n + by, 0, items.splice(n, 1)[0]); draw(`${item.key}:${by}`); };
      const btn = (by, text, label) => el("button", { class: "btn icon-only", type: "button", disabled: n + by < 0 || n + by >= items.length,
        title: label, "aria-label": `${label}: ${item.label}`, "data-key": `${item.key}:${by}`, onclick: move(by) }, text);
      const out = removable ? el("button", { class: "link-btn", type: "button", "aria-pressed": String(Boolean(item.out)),
        onclick: () => { item.out = !item.out; draw(); } }, item.out ? "Keep it" : "Take out") : null;
      const li = el("li", { class: "page-tile" + (item.out ? " out" : ""), draggable: "true" },
        el("span", { class: "page-no", text: item.out ? "–" : String(items.slice(0, n + 1).filter((x) => !x.out).length) }),
        item.src ? el("img", { src: item.src, alt: "", draggable: "false" }) : el("span", { class: "page-file", dir: "auto", text: item.label }),
        el("div", { class: "page-tools" }, btn(-1, "←", "Earlier"), btn(1, "→", "Later"), out));
      li.addEventListener("dragstart", (e) => { dragging = n; e.dataTransfer.effectAllowed = "move"; e.dataTransfer.setData("text/plain", String(n)); li.classList.add("dragging"); });
      li.addEventListener("dragend", () => { dragging = null; li.classList.remove("dragging"); });
      li.addEventListener("dragover", (e) => { if (dragging !== null) { e.preventDefault(); li.classList.add("drop-here"); } });
      li.addEventListener("dragleave", () => li.classList.remove("drop-here"));
      li.addEventListener("drop", (e) => {
        e.preventDefault();
        if (dragging === null || dragging === n) return draw();
        items.splice(n, 0, items.splice(dragging, 1)[0]);
        dragging = null;
        draw();
      });
      return li;
    }));
    const again = focus && list.querySelector(`[data-key="${CSS.escape(focus)}"]`);
    if (again) (again.disabled ? [...again.parentElement.querySelectorAll("button.icon-only")].find((b) => b !== again) : again).focus();
  };
  draw();
  list.redraw = draw;
  return list;
}

const natural = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: "base" });
const tooBig = (files) => files.find((f) => f.size > (state.comicsMax || 50) * 1024 * 1024);

// "Add a comic" on the Comics page: its details and its pages, pictures (put in order here) or one PDF.
function comicAddBox() {
  const fields = comicFields();
  const file = el("input", { type: "file", multiple: true, accept: "image/png,image/jpeg,image/webp,application/pdf,.pdf", "aria-label": "The pages: pictures or a PDF" });
  let items = [];
  const order = el("div", { class: "page-order-slot" });
  file.addEventListener("change", () => {
    for (const it of items) if (it.src) URL.revokeObjectURL(it.src);
    items = [...file.files].sort((a, b) => natural(a.name, b.name)).map((f, n) => ({
      key: `f${n}`, file: f, label: f.name, src: f.type.startsWith("image/") ? URL.createObjectURL(f) : null }));
    order.replaceChildren(items.length ? pageOrder(items) : "",
      items.length ? el("p", { class: "muted small", text: "In this order: drag a page, or use ← and →. A PDF's own pages keep their order." }) : "");
  });
  const said = el("span", { class: "form-note", role: "status" });
  const go = el("button", { class: "btn btn-primary", type: "button" }, "Add the comic");
  go.addEventListener("click", async () => {
    const v = fields.values();
    if (!v.title) { said.textContent = "Give it a title first."; fields.title.focus(); return; }
    if (!items.length) { said.textContent = "Choose its pages first: pictures, or one PDF."; return; }
    const big = tooBig(items.map((i) => i.file));
    if (big) { said.textContent = `${big.name} is larger than ${state.comicsMax} MB.`; return; }
    const form = new FormData();
    for (const [k, val] of Object.entries(v)) if (k !== "characters") form.append(k, val);
    for (const name of v.characters) form.append("characters", name);
    for (const it of items) form.append("files", it.file, it.file.name);
    go.disabled = true;
    said.textContent = `Putting up ${plural(items.length, "file")}…`;
    try {
      const r = await api("/api/comics", { method: "POST", body: form });
      takeComics(r);
      renderPartyList();
      navigate(`comics/${r.id}`);
    } catch (e) { said.textContent = `Not added: ${e.message}`; go.disabled = false; }
  });
  return el("details", { class: "map-add comic-add" }, el("summary", {}, "Add a comic"),
    el("div", { class: "map-add-body" }, fields,
      el("label", { class: "field field-wide" }, el("span", { text: "Pages" }), file), order,
      el("div", { class: "form-actions" }, go, said)),
    el("p", { class: "muted small", text: "Pictures (PNG, JPEG or WebP), one per page, or a PDF: the site takes each page's picture out of it. It goes in assets\\comics, in a folder of its own." }));
}

// "Change this comic" under a comic: its details, its pages in order (or taken out), more pages, or delete it.
function comicEditBox(m) {
  const fields = comicFields(m);
  const items = m.pages.map((src, n) => ({ key: `p${n + 1}`, n: n + 1, src: sizedImage(src, 192), label: `Page ${n + 1}` }));
  const order = pageOrder(items, { removable: true });
  const more = el("input", { type: "file", multiple: true, accept: "image/png,image/jpeg,image/webp,application/pdf,.pdf", "aria-label": "More pages" });
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    const v = fields.values();
    if (!v.title) { said.textContent = "It needs a title."; fields.title.focus(); return; }
    const kept = items.filter((i) => !i.out).map((i) => i.n);
    const added = [...more.files].sort((a, b) => natural(a.name, b.name));
    if (!kept.length && !added.length) { said.textContent = "Keep one page at least, or delete the comic."; return; }
    const big = tooBig(added);
    if (big) { said.textContent = `${big.name} is larger than ${state.comicsMax} MB.`; return; }
    save.disabled = true;
    said.textContent = "Saving…";
    try {
      let r = await api(`/api/comics/${m.id}`, jsonBody("PUT", { ...v, order: kept }));
      if (added.length) {
        const form = new FormData();
        for (const f of added) form.append("files", f, f.name);
        said.textContent = `Putting up ${plural(added.length, "file")}…`;
        r = await api(`/api/comics/${r.id}/pages`, { method: "POST", body: form });
      }
      takeComics(r);
      renderPartyList();
      state.comicNote = "Saved.";
      if (r.id === m.id) renderComic(m.id); else navigate(`comics/${r.id}`);
    } catch (e) { said.textContent = `Not saved: ${e.message}`; save.disabled = false; }
  });
  const del = confirmButton(el("button", { class: "btn", type: "button" }, "Delete the comic"), "Delete it", async () => {
    try {
      takeComics(await api(`/api/comics/${m.id}`, { method: "DELETE" }));
      renderPartyList();
      navigate("comics");
    } catch (e) { said.textContent = `Not deleted: ${e.message}`; }
  });
  return el("details", { class: "map-add comic-edit" }, el("summary", {}, "Change this comic"),
    el("div", { class: "map-add-body" }, fields,
      el("div", { class: "field field-wide" }, el("span", { text: "Pages: drag them, or use ← and →" }), order),
      el("label", { class: "field field-wide" }, el("span", { text: "Add pages after these (pictures or a PDF)" }), more),
      el("div", { class: "form-actions" }, save, del, said)),
    el("p", { class: "muted small", text: "A page taken out goes to a deleted folder inside the comic's folder; a deleted comic to assets\\comics\\deleted." }));
}

// The comic's characters: their portrait and a link to their page when the roster knows them.
function castChips(comic, linked = true) {
  return comic.characters.map((who) => {
    const c = who.id && state.party ? state.party.characters.find((ch) => ch.id === who.id) : null;
    return c ? el(linked ? "a" : "span", { class: "cast", href: linked ? `#${c.id}` : null }, avatar(c, "xs"), c.name)
             : el("span", { class: "cast", text: who.name });
  });
}

function renderComics() {
  $("#chat-title").textContent = "Comics";
  document.title = `Comics · ${partyName()} Lore`;
  const comics = state.comics || [];
  const grid = el("div", { class: "comic-grid" }, comics.map((m) => el("a", { class: "comic-card", href: `#comics/${m.id}` },
    el("img", { class: "comic-cover", src: sizedImage(m.pages[0], 800), alt: "", loading: "lazy" }),
    el("div", { class: "cc-body" },
      el("h3", { text: m.title }),
      el("div", { class: "cc-meta", text: [plural(m.pages.length, "page"), m.date].filter(Boolean).join(" · ") }),
      m.summary ? el("p", { dir: "auto", text: m.summary }) : null,
      m.characters.length ? el("div", { class: "cast-row" }, castChips(m, false)) : null))));
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Comics" }),
      el("p", { class: "muted", text: "The party's adventures, drawn." })),
    state.comicsError ? el("p", { class: "note error", text: state.comicsError }) : null,
    comics.length ? grid : el("p", { class: "muted note",
      text: can("comics") ? "No comics yet. Add one below, or put each comic's pages in a folder of its own, assets/comics/<title>/, named 01, 02, 03 … so they read in order."
        : "No comics yet." }),
    can("comics") ? comicAddBox() : null));
  $("#appearances").replaceChildren(el("p", { class: "cards-empty", text: "Open a comic to see its pages here." }));
}

function renderComic(id) {
  const comics = state.comics || [];
  const i = comics.findIndex((m) => m.id === id);
  if (i < 0) {
    $("#chat-title").textContent = "Comics";
    $("#profile").replaceChildren(el("div", { class: "profile-inner" },
      el("p", { class: "muted note", text: "That comic isn't in assets/comics any more." }),
      el("a", { href: "#comics", text: "All comics" })));
    $("#appearances").replaceChildren();
    return;
  }
  const m = comics[i];
  $("#chat-title").textContent = m.title;
  document.title = `${m.title} · ${partyName()} Lore`;
  const pages = m.pages.map((src, n) => el("figure", { class: "comic-page", id: `page-${n + 1}` },
    el("a", { href: src, target: "_blank", rel: "noopener", title: "Open full size" },
      el("img", { src, alt: `${m.title}, page ${n + 1}`, loading: n < 2 ? "eager" : "lazy" }))));
  const step = (j, label) => (comics[j] ? el("a", { class: "btn", href: `#comics/${comics[j].id}` }, `${label} ${comics[j].title}`) : el("span"));
  const note = state.comicNote;
  state.comicNote = null;
  $("#profile").replaceChildren(el("div", { class: "profile-inner comic-reader" },
    el("header", { class: "page-head" },
      el("a", { class: "eyebrow", href: "#comics", text: "Comics" }),
      el("h2", { text: m.title }),
      m.date ? el("div", { class: "muted small", text: m.date }) : null,
      m.summary ? el("p", { class: "summary", dir: "auto", text: m.summary }) : null,
      m.characters.length ? el("div", { class: "cast-row" }, castChips(m)) : null),
    note ? el("p", { class: "note ok", role: "status", text: note }) : null,
    can("comics") ? comicEditBox(m) : null,
    el("div", { class: "comic-pages" }, pages),
    el("nav", { class: "comic-nav" }, step(i - 1, "←"), step(i + 1, "→"))));
  $("#appearances").replaceChildren(
    el("div", { class: "app-group" },
      el("h3", { text: plural(m.pages.length, "page") }),
      el("div", { class: "comic-thumbs" }, m.pages.map((src, n) => el("button", {
        class: "comic-thumb", type: "button", "aria-label": `Page ${n + 1}`,
        onclick: () => { closePanels(); $(`#page-${n + 1}`).scrollIntoView({ behavior: "smooth", block: "start" }); } },
        el("img", { src: sizedImage(src, 192), alt: "", loading: "lazy" }), el("span", { text: n + 1 }))))),
    m.characters.length ? el("div", { class: "app-group" }, el("h3", { text: "In this comic" }),
      el("div", { class: "cast-col" }, castChips(m))) : null);
}

/* ------------------------------------------------------------------ rules */

// #rules: the rulebooks, read rule by rule, and the house rules. #rules/sessions:
// the rules found in the transcripts. #rules/book/<id>[/<n>]: one book, one rule.
// Admins and the DM add, edit and delete rules; every change is indexed at once,
// so the rules chat can cite it.
const EMPTY_RULES = { books: [], house: [], sessions: [], rulings: 0, categories: [], kinds: [], can_edit: false, extraction: {} };
const KIND_CLASS = { "house rule": "house", ruling: "ruling", explanation: "explain" };
const lastPart = (heading) => (heading ? heading.split(" > ").pop() : "");

const loadRules = once(async () => {
  try { state.rules = await api("/api/rules"); state.rulesError = null; }
  catch (e) { state.rules = { ...EMPTY_RULES }; state.rulesError = e.message; }
  renderRulesList();
  return state.rules;
});
const loadRuleSessions = once(async () => (state.ruleSessions = (await api("/api/rules/sessions")).sessions));

async function loadBook(id) {
  if (!state.books[id]) state.books[id] = await api(`/api/rules/books/${encodeURIComponent(id)}`);
  return state.books[id];
}

function pageTitle(text) {
  $("#chat-title").textContent = text;
  document.title = `${text} · ${partyName()} Lore`;
}

function renderRulesList() {
  const r = state.rules, s = state.status;
  const items = [];
  if (state.rulesError) items.push(el("li", { class: "chat-empty error", text: state.rulesError }));
  if (r) {
    const read = r.sessions.filter((x) => x.batches_total && x.batches_done >= x.batches_total).length;
    // house rules: those added on the site, and the entries of house-rules files
    const house = r.house.length + r.books.filter((b) => b.house).reduce((n, b) => n + b.entries, 0);
    items.push(navRow("#rules", "Books & house rules", `${plural(r.books.filter((b) => !b.house).length, "book")} · ${plural(house, "house rule")}`));
    // each book folds away under the shelf; it opens by itself on a book's page
    if (r.books.length) {
      const reading = state.view.kind === "book";
      let open = reading;
      try { open = reading || localStorage.getItem("lorekeeper.navBooks") === "1"; } catch (e) {}
      const books = el("details", { class: "nav-sub", open }, el("summary", {}, plural(r.books.length, "book")),
        el("ul", { class: "party-list" }, r.books.map((b) => el("li", {}, el("a", {
          class: "party-row sub", href: b.entries ? `#rules/book/${b.id}` : "#rules", title: b.note || b.title },
          el("span", { class: "who-text" }, el("span", { class: "n", text: b.title }),
            el("span", { class: "s", text: b.entries ? plural(b.entries, b.house ? "rule" : "section") : b.indexed ? "can't be searched yet" : "not read yet" })))))));
      books.addEventListener("toggle", () => { if (!reading) try { localStorage.setItem("lorekeeper.navBooks", books.open ? "1" : "0"); } catch (e) {} });
      items.push(el("li", {}, books));
    }
    items.push(navRow("#rules/sessions", "Rulings from the sessions", `${plural(r.rulings, "ruling")} · ${read} of ${plural(r.sessions.length, "session")} read`));
  } else {
    items.push(navRow("#rules", "Books & house rules"), navRow("#rules/sessions", "Rulings from the sessions"));
  }
  items.push(navRow("#library", "Library", s ? plural(s.documents, "file") : ""));
  if (s && s.glossary != null) items.push(navRow("#glossary", "Glossary", plural(s.glossary, "name")));
  $("#rules-list").replaceChildren(...items);
  markNav();
}

function rulesHead(page, title, text) {
  return el("header", { class: "page-head" },
    el("div", { class: "eyebrow", text: "Rules" }),
    el("h2", { text: title }),
    el("p", { class: "muted", text }),
    el("nav", { class: "rules-tabs", "aria-label": "Rules pages" },
      el("a", { href: "#rules", "aria-current": page === "books" ? "page" : null }, "Books & house rules"),
      el("a", { href: "#rules/sessions", "aria-current": page === "sessions" ? "page" : null }, "From the sessions")));
}

function ruleCard(rule, page) {
  const meta = [];
  if (rule.where) meta.push(rule.where);
  if (rule.by) meta.push(`added by ${rule.by}${rule.added ? ` on ${rule.added}` : ""}`);
  else if (rule.source === "session") meta.push("found in the transcript");
  if (rule.edited) meta.push(`edited${rule.edited_by ? ` by ${rule.edited_by}` : ""}`);
  const name = rule.title || rule.text.slice(0, 80);
  const actions = [el("button", { type: "button", onclick: () => askFresh(`${name}: how does this work at our table, and what do the books say?`, "rules") }, "Ask about this")];
  if (rule.session && rule.at != null) actions.push(el("button", { type: "button", onclick: () => showMoment(rule) }, "Show the moment"));
  if (state.rules.can_edit) {
    actions.push(el("button", { type: "button", onclick: () => { state.editing = rule.id; renderRulesView(); } }, "Edit"));
    actions.push(confirmButton(el("button", { type: "button", text: "Delete" }), "Delete it", async () => {
      try { await api(`/api/rules/${encodeURIComponent(rule.id)}`, { method: "DELETE" }); }
      catch (e) { state.rulesNote = { text: `Could not delete: ${e.message}`, error: true }; }
      refreshRules();
    }));
  }
  return el("article", { class: "rule-card", id: `rule-${rule.id}` },
    el("div", { class: "rule-head" },
      el("span", { class: `rule-kind ${KIND_CLASS[rule.kind] || ""}`, text: rule.kind }),
      rule.category ? el("span", { class: "rule-cat", text: rule.category }) : null,
      page === "sessions" && rule.clock ? el("span", { class: "clock", text: rule.clock }) : null),
    rule.title ? el("h3", { dir: "auto", text: rule.title }) : null,
    el("p", { class: "rule-text", dir: "auto", text: rule.text }),
    rule.quote ? el("blockquote", { class: "rule-quote", dir: "auto" },
      rule.speaker ? el("span", { class: "speaker", text: rule.speaker }) : null, el("span", { text: rule.quote })) : null,
    el("div", { class: "rule-foot" },
      meta.length ? el("span", { class: "rule-meta", text: meta.join(" · ") }) : null,
      el("span", { class: "rule-actions" }, actions)));
}

function ruleForm(rule, page) {
  const r = state.rules;
  const isNew = !rule.id;
  const field = (label, control, cls = "") => el("label", { class: `field ${cls}` }, el("span", { text: label }), control);
  const select = (name, options, value) => el("select", { name },
    options.map(([v, label]) => el("option", { value: v, selected: v === value }, label)));
  const kinds = r.kinds.length ? r.kinds : ["ruling", "house rule", "explanation"];
  const note = el("span", { class: "form-note", role: "status" });
  const form = el("form", { class: "rule-form", id: `rule-${rule.id || "new"}` },
    el("h3", { text: isNew ? (page === "books" ? "New house rule" : "New ruling") : "Edit this rule" }),
    field("The rule", el("textarea", { name: "text", rows: 4, dir: "auto", required: true, maxlength: 3000, text: rule.text || "",
      placeholder: page === "books" ? "Drinking a potion is a bonus action; giving one to someone else takes an action."
                                    : "Sneak Attack works with thrown daggers." })),
    el("div", { class: "form-row" },
      field("Short title", el("input", { name: "title", value: rule.title || "", dir: "auto", maxlength: 140, placeholder: "Potions" }), "grow"),
      field("Kind", select("kind", kinds.map((k) => [k, k[0].toUpperCase() + k.slice(1)]), rule.kind || (page === "books" ? "house rule" : "ruling"))),
      field("Category", el("input", { name: "category", value: rule.category || "", list: "rule-categories", maxlength: 40, placeholder: "Combat" }))),
    page === "sessions"
      ? el("div", { class: "form-row" },
          field("Session", select("session", [["", "Not tied to a session"], ...r.sessions.map((s) => [s.id, s.title])], rule.session || ""), "grow"),
          field("At", el("input", { name: "at", value: rule.clock || "", placeholder: "01:23:45", inputmode: "numeric", maxlength: 8, pattern: "[0-9:]*" })))
      : field("Where it comes from", el("input", { name: "where", value: rule.where || "", maxlength: 140, placeholder: "The DM, session 4 · instead of PHB p. 195" })),
    el("datalist", { id: "rule-categories" }, r.categories.map((c) => el("option", { value: c }))),
    el("div", { class: "form-actions" },
      el("button", { class: "btn btn-primary", type: "submit" }, isNew ? "Add the rule" : "Save"),
      el("button", { class: "btn", type: "button", onclick: () => { state.editing = null; renderRulesView(); } }, "Cancel"),
      note));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const body = { page, ...Object.fromEntries(new FormData(form)) };
    note.textContent = "Saving and indexing…";
    note.classList.remove("error");
    form.querySelectorAll("button").forEach((b) => { b.disabled = true; });
    try {
      const res = await api(isNew ? "/api/rules" : `/api/rules/${encodeURIComponent(rule.id)}`, {
        method: isNew ? "POST" : "PUT", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      state.editing = null;
      state.rulesNote = res.indexed ? { text: `${isNew ? "Added" : "Saved"}. The rules chat can find it now.` }
                                    : { text: res.note || "Saved." };
      await refreshRules();
    } catch (err) {
      note.textContent = err.message;
      note.classList.add("error");
      form.querySelectorAll("button").forEach((b) => { b.disabled = false; });
    }
  });
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); state.editing = null; renderRulesView(); } });
  requestAnimationFrame(() => form.querySelector("textarea").focus());
  return form;
}

// A note about the last change, shown once above the page.
function takeRulesNote() {
  const n = state.rulesNote;
  state.rulesNote = null;
  return n ? el("p", { class: "note" + (n.error ? " error" : " ok"), role: "status", text: n.text }) : null;
}

function searchBar(page, onFilter) {
  const input = el("input", { type: "search", class: "rule-search-input", value: state.ruleQuery, dir: "auto", "aria-label": "Search the rules",
    placeholder: page === "books" ? "Search the books and house rules…" : "Filter the rules from the sessions…" });
  let timer = null;
  input.addEventListener("input", () => {
    clearTimeout(timer);
    timer = setTimeout(() => { state.ruleQuery = input.value; onFilter(); }, page === "books" ? 250 : 60);
  });
  const askIt = el("button", { class: "btn", type: "button", title: "The rules chat searches by meaning, not just words",
    onclick: () => { const q = input.value.trim(); if (q) askFresh(q, "rules"); else input.focus(); } }, "Ask the rules chat");
  return el("div", { class: "rule-search" }, input, askIt);
}

// "Player's Handbook (2024)" -> ["Player's Handbook", "2024"]
const splitTitle = (title) => { const m = title.match(/^(.*?)\s*\(([^()]+)\)$/); return m ? [m[1], m[2]] : [title, ""]; };
// The rules chat goes by the 2024 books; the others are for monsters, places and ideas.
const isCurrent = (b) => /\b2024\b/.test(b.title);
const sortBooks = (books) => [...books].sort((x, y) =>
  isCurrent(y) - isCurrent(x) || Boolean(y.entries) - Boolean(x.entries) || x.title.localeCompare(y.title));

function renderRulesBooks() {
  const r = state.rules;
  pageTitle("Books & house rules");
  const editing = state.editing;
  // House rules are one list: those added here, and the ones in house-rules files.
  const files = r.books.filter((b) => b.house), books = sortBooks(r.books.filter((b) => !b.house));
  const count = r.house.length + files.reduce((n, b) => n + b.entries, 0);
  const house = el("section", { class: "rules-section" },
    el("h3", { class: "section-label" }, "House rules",
      el("span", { class: "label-meta", text: count ? plural(count, "rule") : "" }),
      r.can_edit && editing !== "new" ? el("button", { class: "btn label-btn", type: "button",
        onclick: () => { state.editing = "new"; renderRulesView(); } }, "Add a house rule") : null),
    editing === "new" ? ruleForm({}, "books") : null,
    r.house.length ? el("div", { class: "rule-list" }, r.house.map((rule) => (editing === rule.id ? ruleForm(rule, "books") : ruleCard(rule, "books")))) : null,
    files.map((b) => el("div", { class: "house-file" },
      el("h4", {}, "From the file ", b.entries ? el("a", { href: `#rules/book/${b.id}`, text: b.title }) : el("span", { text: b.title })),
      el("ul", { class: "house-entries", id: `house-${b.id}` },
        el("li", { class: "muted small", text: b.entries ? "Opening…" : b.note || "Not read yet." })))),
    !count && !files.length && editing !== "new" ? el("p", { class: "muted note", text: r.can_edit
      ? "None yet. Add the rules your table plays by; the rules chat puts them above the books."
      : "None yet. The DM or an admin adds them here." }) : null);
  const current = books.filter(isCurrent), other = books.filter((b) => !isCurrent(b)), both = current.length && other.length;
  const shelf = el("section", { class: "rules-section" },
    el("h3", { class: "section-label" }, "Rulebooks", el("span", { class: "label-meta", text: books.length ? plural(books.length, "book") : "" })),
    books.length ? null : el("p", { class: "muted note", text: state.canEdit
      ? "No rulebooks yet. Put the PDFs in data/Books, then re-index in the Library." : "No rulebooks yet." }),
    both ? el("h4", { class: "shelf-label", text: "The rules we play by" }) : null,
    current.length ? el("div", { class: "tomes" }, current.map(bookTile)) : null,
    both ? el("h4", { class: "shelf-label", text: "Older editions and other books" }) : null,
    both ? el("p", { class: "muted note", text: "The rules chat goes by the 2024 books. It uses these for monsters, places and ideas, and says when it does." }) : null,
    other.length ? el("div", { class: "tomes" }, other.map(bookTile)) : null);
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    rulesHead("books", "Books & house rules", "The rules your table plays by, and the books behind them. Search them here, or ask the rules chat."),
    takeRulesNote(),
    searchBar("books", updateBookResults),
    bookPicks(r),
    el("div", { id: "rule-results", hidden: true }),
    el("div", { id: "rule-default", class: "rules-body" }, house, shelf)));
  for (const b of files.filter((f) => f.entries)) {
    loadBook(b.id).then((book) => {
      const list = document.getElementById(`house-${b.id}`);
      if (list) list.replaceChildren(...book.entries.map((e) => el("li", {},
        el("a", { href: `#rules/book/${b.id}/${e.n}`, dir: "auto", text: lastPart(e.heading) || "Introduction" }))));
    }).catch(() => {});
  }
  if (state.ruleQuery.trim()) updateBookResults();
}

// A rulebook on the shelf, like a cover: its name, its edition, and how much of it can be searched.
function bookTile(b) {
  const [name, edition] = splitTitle(b.title);
  const readable = b.entries > 0;
  const why = readable ? "" : !b.indexed ? (state.canEdit ? b.note : "Not read yet.")
    : state.canEdit ? b.note : "Can't be searched yet: it's a scanned book with no text in it.";
  return el(readable ? "a" : "div", { class: "tome" + (readable ? "" : " unread") + (isCurrent(b) ? " current" : ""),
    href: readable ? `#rules/book/${b.id}` : null },
    el("span", { class: "tome-name", dir: "auto", text: name }),
    edition ? el("span", { class: "tome-edition", text: edition }) : null,
    readable ? el("span", { class: "tome-count", text: plural(b.entries, "section") }) : el("span", { class: "tome-note", text: why }));
}

// What the Books page's search looks in: everything, or the books picked (any number of them).
function bookPicks(r) {
  const house = r.house.length || r.books.some((b) => b.house && b.entries);
  const choices = [...(house ? [["house", "House rules"]] : []),
    ...sortBooks(r.books.filter((b) => !b.house && b.entries)).map((b) => [b.id, b.title])];
  if (choices.length < 2) return null;
  const known = new Set(choices.map(([id]) => id));
  state.ruleBooks = state.ruleBooks.filter((id) => known.has(id));   // a book that's gone
  const row = el("div", { class: "cat-row book-picks", role: "group", "aria-label": "Search in" });
  const draw = () => row.replaceChildren(el("span", { class: "picks-label", text: "Search in" }),
    ...[["", "Everything"], ...choices].map(([id, title]) => {
      const on = id ? state.ruleBooks.includes(id) : !state.ruleBooks.length;
      return el("button", { class: "cat-chip" + (on ? " on" : ""), type: "button", "aria-pressed": String(on), dir: "auto",
        onclick: () => {
          state.ruleBooks = !id ? [] : on ? state.ruleBooks.filter((x) => x !== id) : [...state.ruleBooks, id];
          draw();
          updateBookResults();
        } }, title);
    }));
  draw();
  return row;
}

let searchSeq = 0;
async function updateBookResults() {
  const results = $("#rule-results"), fallback = $("#rule-default");
  if (!results) return;
  const q = state.ruleQuery.trim();
  results.hidden = !q; fallback.hidden = Boolean(q);
  if (!q) return;
  const books = state.rules.books;
  // the house rules are the ones added here ("house") and the house-rules files
  const ids = state.ruleBooks.flatMap((id) => (id === "house" ? ["house", ...books.filter((b) => b.house).map((b) => b.id)] : [id]));
  const names = state.ruleBooks.map((id) => (id === "house" ? "the house rules" : (books.find((b) => b.id === id) || {}).title)).filter(Boolean);
  const where = names.length ? ` in ${listOf(names)}` : "";
  const seq = ++searchSeq;
  results.replaceChildren(el("p", { class: "muted note", text: "Searching…" }));
  let res;
  try { res = await api(`/api/rules/search?page=books&q=${encodeURIComponent(q)}${ids.length ? `&books=${ids.join(",")}` : ""}`); }
  catch (e) { results.replaceChildren(el("p", { class: "note error", text: e.message })); return; }
  if (seq !== searchSeq) return;
  const n = res.results.length;
  results.replaceChildren(
    el("p", { class: "muted small", text: n ? `${plural(n, "result")}${n >= 60 ? " (the first 60)" : ""}${where} with every word. The rules chat searches by meaning.`
                                          : `Nothing${where} has all of those words. Try fewer${names.length ? " or more books" : ""}, or ask the rules chat: it searches by meaning.` }),
    el("div", { class: "rule-list" }, res.results.map((hit) => (hit.type === "rule" ? ruleCard(hit.rule, "books")
      : el("a", { class: "rule-hit", href: `#rules/book/${hit.book}/${hit.n}` },
          el("div", { class: "hit-where" }, el("span", { text: hit.book_title }), el("span", { class: "clock", text: hit.location })),
          el("div", { class: "hit-heading", dir: "auto", text: hit.heading ? hit.heading.split(" > ").join(" › ") : "(untitled)" }),
          el("div", { class: "hit-snippet", dir: "auto", text: hit.snippet }))))));
}

function matchesRule(rule, words, category) {
  if (category && rule.category !== category) return false;
  const text = [rule.title, rule.text, rule.quote, rule.category, rule.speaker, rule.kind].join(" ").toLowerCase();
  return words.every((w) => text.includes(w));
}

async function renderRulesSessions() {
  const r = state.rules;
  pageTitle("Rules from the sessions");
  let groups;
  try { groups = await loadRuleSessions(); }
  catch (e) {
    $("#profile").replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message })));
    return;
  }
  if (state.view.kind !== "rules" || state.view.page !== "sessions") return;
  const editing = state.editing;
  const categories = [...new Set(groups.flatMap((g) => g.rules.map((x) => x.category)).filter(Boolean))].sort();
  const list = el("div", { class: "rules-body" });
  const chips = el("div", { class: "cat-row" });
  const key = (g) => g.id || "loose";
  if (!groups.some((g) => key(g) === state.ruleSession)) state.ruleSession = "";
  const fill = () => {
    const words = state.ruleQuery.toLowerCase().split(/\s+/).filter(Boolean);
    const filtering = words.length || state.ruleCategory;
    chips.replaceChildren(...["", ...categories].map((c) => el("button", {
      class: "cat-chip" + (state.ruleCategory === c ? " on" : ""), type: "button", "aria-pressed": String(state.ruleCategory === c),
      onclick: () => { state.ruleCategory = c; fill(); } }, c || "All")));
    const shown = groups.filter((g) => !state.ruleSession || key(g) === state.ruleSession)
      .map((g) => ({ ...g, rules: g.rules.filter((x) => matchesRule(x, words, state.ruleCategory)) }))
      .filter((g) => g.rules.length || !filtering);
    list.replaceChildren(...(shown.length ? shown.map(sessionGroup)
      : [el("p", { class: "muted note", text: "No rule from the sessions matches that." })]));
  };
  fill();
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    rulesHead("sessions", "From the sessions", "Rulings the DM made, house rules decided and rules explained at the table, each with the moment it was said."),
    takeRulesNote(),
    extractBox(),
    el("div", { class: "rule-tools" }, searchBar("sessions", fill),
      groups.length > 1 ? toolPick("Session", [["", "All sessions"], ...groups.map((g) => [key(g), g.title])], state.ruleSession,
        (v) => { state.ruleSession = v; fill(); }) : null,
      r.can_edit && editing !== "new" ? el("button", { class: "btn", type: "button",
        onclick: () => { state.editing = "new"; renderRulesView(); } }, "Add a ruling") : null),
    editing === "new" ? ruleForm({}, "sessions") : null,
    categories.length ? chips : null,
    list));
  renderSessionIndex();
}

function sessionGroup(g) {
  const read = !g.id ? "" : g.total && g.done >= g.total
    ? `read${g.extracted ? ` ${g.extracted.slice(0, 10)}` : ""}${g.model ? ` by ${g.model.split(" (")[0]}` : ""}`
    : g.total ? `read ${g.done} of ${g.total} parts` : "not read yet";
  return el("section", { class: "rules-section", id: `rs-${g.id || "loose"}` },
    el("h3", { class: "section-label session-label" }, g.title, el("span", { class: "label-meta", text: [plural(g.rules.length, "rule"), read].filter(Boolean).join(" · ") })),
    g.rules.length ? el("div", { class: "rule-list" }, g.rules.map((x) => (state.editing === x.id ? ruleForm(x, "sessions") : ruleCard(x, "sessions"))))
      : el("p", { class: "muted note", text: g.total ? "No rules came up in this session." : "Not read for rules yet." }));
}

function extractBox() {
  const r = state.rules, x = r.extraction || {};
  const unread = r.sessions.filter((s) => !(s.batches_total && s.batches_done >= s.batches_total));
  const box = el("div", { class: "extract-box", id: "extract-box" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.found || 0, "rule")} found so far` }));
    pollExtraction();
    return box;
  }
  box.append(el("div", { class: "extract-line" },
    el("span", { class: "dot" + (unread.length ? "" : " ok") }),
    unread.length ? `${plural(unread.length, "session")} not read for rules yet.` : "Every session has been read for rules."));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  else if (x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.found || 0, "rule")}.` }));
  if (r.can_edit && unread.length) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, "Find the rules in them");
    start.addEventListener("click", () => confirmExtraction(box, start));
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: "The language model reads each transcript in parts, one call per part, and writes down every ruling, house rule and rule explained at the table." }));
  return box;
}

// It spends the day's LLM calls, so say how many first.
async function confirmExtraction(box, button) {
  button.disabled = true;
  let plan;
  try { plan = await api("/api/rules/extract", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ dry_run: true }) }); }
  catch (e) { button.disabled = false; box.append(el("p", { class: "note error", text: e.message })); return; }
  const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
  const row = el("div", { class: "form-actions" }, go,
    el("button", { class: "btn", type: "button", onclick: () => refreshRules() }, "Cancel"),
    el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` }));
  button.parentNode.replaceWith(row);
  go.addEventListener("click", async () => {
    go.disabled = true;
    try { await api("/api/rules/extract", { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }); }
    catch (e) { state.rulesNote = { text: e.message, error: true }; }
    refreshRules();
  });
}

let extractTimer = null;
function pollExtraction() {
  clearTimeout(extractTimer);
  extractTimer = setTimeout(async () => {
    let x;
    try { x = await api("/api/rules/extract"); } catch (e) { pollExtraction(); return; }
    if (state.rules) state.rules.extraction = x;
    const here = state.view.kind === "rules" && state.view.page === "sessions";
    if (x.running) {
      if (here && $("#extract-box")) $("#extract-box").replaceWith(extractBox()); else pollExtraction();
    } else if (here) refreshRules();
    else { loadRules.reset(); loadRuleSessions.reset(); }
  }, 3000);
}

function renderSessionIndex() {
  const groups = state.ruleSessions || [];
  $("#appearances").replaceChildren(
    el("section", { class: "app-group" }, el("h3", { text: "Sessions" }),
      el("ol", { class: "mentions" }, groups.map((g) => el("li", { class: "doc-mention" },
        el("button", { class: "panel-link", type: "button", onclick: () => {
          closePanels();
          const target = document.getElementById(`rs-${g.id || "loose"}`);
          if (target) target.scrollIntoView({ behavior: "smooth", block: "start" });
        } }, g.title),
        el("span", { class: "muted small", text: plural(g.rules.length, "rule") }))))),
    el("p", { class: "cards-empty", text: "“Show the moment” on a rule opens the lines around it here." }));
}

async function showMoment(rule, back = renderSessionIndex) {
  // a page with no side panel (Places, Maps, ...) gets one for the moment; the next page sets it back
  if (app.classList.contains("bare")) {
    app.classList.remove("bare");
    $("#open-catalog").hidden = false;
    $("#appearances").hidden = false;
    $("#catalog-title").textContent = "Session moments";
  }
  openCatalog();
  const box = $("#appearances");
  box.replaceChildren(el("p", { class: "cards-empty", text: "Opening the moment…" }));
  let m;
  try { m = await api(`/api/rules/moment?session=${encodeURIComponent(rule.session)}&at=${rule.at}`); }
  catch (e) { box.replaceChildren(el("div", { class: "error-box", role: "alert", text: e.message })); return; }
  let here = null;
  const items = m.lines.map((line) => {
    const slot = el("div", { class: "fix-slot" });
    const add = state.status && state.status.lore ? el("button", { class: "add-line", type: "button", title: "Add this to a page", "aria-label": "Add this line to a page",
      onclick: async () => {
        if (slot.firstChild) { slot.replaceChildren(); return; }
        slot.append(await targetPicker({ text: `${rule.title || ""} ${line.text}`, npcs: rule.npc ? [rule.npc] : [],
          intro: "Add this line to the page it belongs on, as a suggestion you can still change:",
          onPick: (target) => writeUp({ ...target, append: quoteLine(line.speaker, line.clock, line.text, m.title), source: `${m.title}, ${line.clock}` }),
          onCancel: () => slot.replaceChildren() }));
      } }, "+") : null;
    const li = el("li", { class: "mention" },
      el("span", { class: "clock", text: line.clock }),
      el("div", {}, el("span", { class: "speaker", text: line.speaker }), el("span", { class: "line", dir: "auto", text: line.text }), slot),
      add);
    if (!here && line.start_s >= rule.at - 0.5) { here = li; li.classList.add("here"); }
    return li;
  });
  box.replaceChildren(el("section", { class: "app-group" },
    el("h3", { text: m.title }),
    el("div", { class: "app-stats", text: `Around ${m.clock} · ${rule.title || "the rule"}` }),
    items.length ? el("ol", { class: "mentions" }, items) : el("p", { class: "cards-empty", text: "No lines there any more." }),
    back ? el("button", { class: "link-btn", type: "button", onclick: back }, "All sessions") : null));
  if (here) here.scrollIntoView({ block: "center" });
}

// A book's contents, by its first heading (the chapter); each rule indented by depth.
function chapters(book) {
  const out = [];
  for (const e of book.entries) {
    const path = e.heading ? e.heading.split(" > ") : [];
    const name = path[0] || "Front matter";
    if (!out.length || out[out.length - 1].name !== name) out.push({ name, entries: [] });
    out[out.length - 1].entries.push({ ...e, path });
  }
  return out;
}

function contentsList(book, groups, current, compact) {
  return groups.map((ch) => {
    const open = current != null ? ch.entries.some((e) => e.n === current) : groups.length <= 2;
    return el("details", { class: "contents-group", open },
      el("summary", {}, el("span", { dir: "auto", text: ch.name }), el("span", { class: "label-meta", text: ch.entries.length })),
      el("ol", { class: "contents-list" + (compact ? " compact" : "") }, ch.entries.map((e) => el("li", {},
        el("a", { href: `#rules/book/${book.id}/${e.n}`, class: e.n === current ? "active" : null, "aria-current": e.n === current ? "page" : null,
                  style: `padding-inline-start:${8 + Math.max(0, e.path.length - 2) * 14}px` },
          el("span", { dir: "auto", text: e.path.length > 1 ? e.path[e.path.length - 1] : "Introduction" }),
          el("span", { class: "clock", text: e.location.replace(/^pp?\. /, "") }))))));
  });
}

async function renderBook(id, n) {
  const box = $("#profile");
  let book;
  try { book = await loadBook(id); }
  catch (e) {
    box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }),
      el("a", { href: "#rules", text: "All rulebooks" })));
    return;
  }
  if (state.view.kind !== "book" || state.view.id !== id) return;
  const groups = chapters(book);
  $("#appearances").replaceChildren(el("nav", { class: "app-group contents", "aria-label": "Contents" },
    el("h3", {}, el("a", { href: `#rules/book/${id}`, text: book.title })), contentsList(book, groups, n, true)));
  const current = $("#appearances a.active");
  if (current) current.scrollIntoView({ block: "center" });

  if (n == null) {
    pageTitle(book.title);
    box.replaceChildren(el("div", { class: "profile-inner" },
      el("header", { class: "page-head" },
        el("a", { class: "eyebrow", href: "#rules", text: "Rulebooks" }),
        el("h2", { text: book.title }),
        el("div", { class: "facts" }, el("span", { class: "chip", text: plural(book.entries.length, book.kind === "pdf" ? "section" : "rule") }),
          el("span", { class: "chip", text: plural(groups.length, "chapter") }))),
      el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
        [`What are the most important rules in ${book.title}?`, `What in ${book.title} matters most for our campaign?`]
          .map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q, "rules") }, q))),
      el("section", { class: "contents-page" }, contentsList(book, groups, null, false))));
    return;
  }
  box.replaceChildren(el("div", { class: "profile-inner" }, el("p", { class: "muted", text: "Opening the rule…" })));
  let entry;
  try { entry = await api(`/api/rules/books/${encodeURIComponent(id)}/${n}`); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "book" || state.view.id !== id || state.view.n !== n) return;
  const path = entry.heading ? entry.heading.split(" > ") : [];
  const title = path.length ? path[path.length - 1] : `${book.title}, ${entry.location}`;
  pageTitle(title);
  const step = (side, label) => (side ? el("a", { class: "btn", href: `#rules/book/${id}/${side.n}` },
    label === "←" ? `← ${lastPart(side.heading) || "Before"}` : `${lastPart(side.heading) || "Next"} →`) : el("span"));
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("a", { class: "eyebrow", href: `#rules/book/${id}`, text: book.title }),
      el("h2", { dir: "auto", text: title }),
      path.length > 1 ? el("div", { class: "entry-path", dir: "auto", text: path.slice(0, -1).join(" › ") }) : null,
      el("div", { class: "facts" }, el("span", { class: "chip", text: entry.location }),
        el("span", { class: "chip", text: plural(entry.text.split(/\s+/).filter(Boolean).length, "word") }))),
    el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
      [`How does ${title} work?`, `Has ${title} come up in our sessions?`]
        .map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q, "rules") }, q))),
    el("article", { class: "sheet-text entry-text" }, renderBlocks(reflow(entry.text))),
    el("nav", { class: "comic-nav" }, step(entry.prev, "←"), step(entry.next, "→"))));
}

function renderRulesView() {
  const v = state.view;
  if (v.kind === "book") return renderBook(v.id, v.n);
  if (v.kind !== "rules") return null;
  return v.page === "sessions" ? renderRulesSessions() : renderRulesBooks();
}

// After a change: ask the server again and draw the page where it was.
async function refreshRules() {
  loadRules.reset(); loadRuleSessions.reset(); loadFocusOptions.reset();
  const top = $("#profile").scrollTop;
  await loadRules();
  await renderRulesView();
  $("#profile").scrollTop = top;
}

/* ----------------------------------------------------------------- people */

// Admins see who can sign in and take a login away. Adding people and setting
// passwords stays on the server (scribe users), so no password passes through the site.
const ROLE_NAMES = { admin: "Admin", dm: "DM", editor: "Editor", member: "Member" };
const ROLE_A = { admin: "an admin", dm: "the DM", editor: "an editor", member: "a member" };

async function renderPeople(note = null) {
  pageTitle("People");
  const box = $("#profile");
  let res;
  try { res = await api("/api/users"); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  await loadParty().catch(() => {});
  if (state.view.kind !== "people") return;
  const status = el("p", { class: "library-note" + (note && note.error ? " error" : ""), role: "status", text: note ? note.text : "" });
  const characters = state.party ? state.party.characters : [];
  const plays = (u) => {
    const select = el("select", { class: "plays", "aria-label": `Who ${u.name} plays` },
      el("option", { value: "" }, u.role === "dm" ? "Runs the world" : "Plays no one"),
      characters.map((c) => el("option", { value: c.id, selected: c.id === u.character }, c.name)));
    select.addEventListener("change", async () => {
      const name = select.selectedOptions[0].textContent;
      try {
        await api(`/api/users/${encodeURIComponent(u.name)}/character`, jsonBody("PUT", { character: select.value }));
        renderPeople({ text: select.value ? `${u.name} plays ${name}: their Home shows ${name}, and they can write about them.`
                                          : u.role === "dm" ? `${u.name} runs the world and plays no one.` : `${u.name} plays no one now.` });
        refreshStatus();
      } catch (e) { renderPeople({ text: `Could not change it: ${e.message}`, error: true }); }
    });
    return select;
  };
  // where the tasks given to them are emailed: they set it on Tasks, an admin here
  const email = (u) => {
    const input = el("input", { type: "email", class: "plays", value: u.email || "", placeholder: "No email: tasks aren't sent",
      autocomplete: "off", "aria-label": `${u.name}'s email address, for the tasks given to them` });
    input.addEventListener("change", async () => {
      try {
        const r = await api(`/api/users/${encodeURIComponent(u.name)}/email`, jsonBody("PUT", { email: input.value }));
        renderPeople({ text: r.email ? `Tasks for ${u.name} are emailed to ${r.email}.` : `${u.name}'s tasks aren't emailed now.` });
      } catch (e) { renderPeople({ text: `Not saved: ${e.message}`, error: true }); }
    });
    // a lost phone: every sign-in of theirs ends, their password kept
    const out = confirmButton(el("button", { class: "link-btn", type: "button" }, "Sign out everywhere"), `Sign ${u.name} out everywhere`, async () => {
      try {
        await api(`/api/users/${encodeURIComponent(u.name)}/sign-out`, { method: "POST" });
        renderPeople({ text: u.you ? "Your other sign-ins are ended; this one goes on." : `${u.name} is signed out everywhere. Their password is the same.` });
      } catch (e) { renderPeople({ text: `Not signed out: ${e.message}`, error: true }); }
    });
    return el("div", { class: "person-email" },
      el("label", {}, el("span", { class: "muted small", text: "Email" }), input), out);
  };
  const row = (u) => el("li", { class: "person" },
    el("span", { class: "person-name", text: u.name }),
    el("span", { class: `person-role ${u.role}`, text: ROLE_NAMES[u.role] || u.role }),
    plays(u),
    u.you ? el("span", { class: "muted small", text: "You" })
      : confirmButton(el("button", { class: "btn", type: "button" }, "Remove"), `Remove ${u.name}`, async () => {
        try {
          await api(`/api/users/${encodeURIComponent(u.name)}`, { method: "DELETE" });
          renderPeople({ text: `Removed ${u.name}. They can't sign in any more.` });
        } catch (e) { renderPeople({ text: `Could not remove ${u.name}: ${e.message}`, error: true }); }
      }),
    email(u));
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("h2", { text: "People" }),
      el("p", { class: "muted", text: "Who can sign in to the site, and who each of them plays: their Home shows that character, and they can write about them. Removing someone signs them out at once." }),
      el("p", { class: "muted" }, "Roles, and what each role may do, are on ", el("a", { href: "#privileges" }, "Privileges"), ".")),
    status,
    res.users.length ? el("ul", { class: "people" }, res.users.map(row))
      : el("p", { class: "muted note", text: "Nobody has a login, so the site is open on this computer only." }),
    el("section", { class: "people-help" },
      el("h3", { text: "Adding people and passwords" }),
      el("p", { class: "muted", text: "These run on the computer the site runs on, so passwords never pass through the site:" }),
      el("pre", {}, el("code", { text: [
        "scribe users add NAME          # a member; --dm, --editor or --admin for those roles",
        "scribe users passwd NAME       # a new password, if they forgot theirs",
        "scribe users role NAME dm      # admin, dm, editor or member (or on Privileges)",
        "scribe users character NAME vaelor   # who they play; none to unlink",
        "scribe users email NAME a@gmail.com  # where their tasks go; none removes it",
      ].join("\n") }))),
    healthSection(),
    backupsSection()));
}

// For admins: what's wrong or running out, in one place (/api/health), instead of in the console.
function healthSection() {
  const box = el("section", { class: "health", "aria-labelledby": "health-title" },
    el("h3", { id: "health-title", text: "How the site is doing" }), el("p", { class: "muted", text: "Loading…" }));
  const gb = (n) => `${(n / 1073741824).toFixed(1)} GB`;
  // the calls are counted by Google's day, which turns at midnight UTC-8 (keys.py quota_day): shown by your clock
  const today = new Date();
  const newDay = new Date(Date.UTC(today.getUTCFullYear(), today.getUTCMonth(), today.getUTCDate(), 8))
    .toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  const row = (level, what, text, more = "") => el("li", { class: level },
    el("span", { class: "health-what", text: what }), el("span", { text }), more ? el("span", { class: "muted", text: more }) : null);
  const draw = (h) => {
    const rows = [];
    if (h.startup_error) rows.push(row("bad", "Start-up", h.startup_error, "Fix it and restart scribe serve."));
    for (const f of h.broken || []) {
      rows.push(row("bad", "A broken file", `${f.file}: ${f.error}`, "Left out of its page, and nothing is saved over it, until it's fixed by hand (or taken from a backup)."));
    }
    if (!h.ai.length) rows.push(row("", "AI", `Answers come from ${h.llm}.`));
    for (const m of h.ai) {
      if (!m.keys.length) { rows.push(row("bad", m.model, "No Gemini key: put GEMINI_API=… in .env.")); continue; }
      const left = m.keys.reduce((n, k) => n + (k.resting_s === null ? 0 : Math.max(0, k.limit - k.used)), 0);
      const keys = m.keys.map((k) => `${k.key}: ${k.used} of ${k.limit} used`
        + (k.resting_s === null ? ", out for today" : k.resting_s ? `, resting ${k.resting_s} s (asked too fast)` : "")).join(" · ");
      rows.push(row(!left ? "bad" : left < 5 ? "warn" : "", m.model, `${left} AI calls left today`, `${keys}. Google's new day starts at ${newDay}.`));
    }
    const b = h.backup;
    if (!b.on) rows.push(row("warn", "Backups", "Off: set backups under [server] in config\\rag.toml."));
    else if (b.error) rows.push(row("bad", "Backups", b.error));
    else if (!b.last) rows.push(row("warn", "Backups", "None yet: the first is made tonight, or now with Back up now below."));
    else {
      const old = Date.now() - Date.parse(b.last.made) > 2 * 86400000;
      rows.push(row(old ? "warn" : "", "Backups", `The last ${ago(b.last.made)}, ${fileSize(b.last.size)}.`, old ? "Older than two days: is the site left running at night?" : ""));
    }
    rows.push(row(h.disk.low ? "bad" : "", "Disk", `${gb(h.disk.free)} free of ${gb(h.disk.total)}`, h.disk.low ? "A session's recordings take near 1 GB: make room before the next one." : ""));
    rows.push(shareRow(h.usage));
    if (h.index_stale) rows.push(row("warn", "Search", "The index was made with another embedding model: run scribe rag ingest --rebuild."));
    else if (!h.models_loaded) rows.push(row("", "Search", "Its models are still loading."));
    box.replaceChildren(box.firstChild, el("ul", { class: "health-list" }, rows));
  };
  // each player's share of the day's AI calls: who asked how many today, and the share to change
  const shareRow = (u) => {
    const input = el("input", { type: "number", min: 0, max: 1000, step: 1, value: u.share, class: "share-in", "aria-label": "Questions a day for each player (0: no limit)" });
    const said = el("span", { class: "muted small", role: "status" });
    input.addEventListener("change", async () => {
      try {
        const r = await api("/api/usage/share", jsonBody("PUT", { share: Number(input.value) }));
        said.textContent = r.share ? `Saved: ${plural(r.share, "question")} a day each.` : "Saved: no limit.";
        refreshStatus();
      } catch (e) { said.textContent = e.message; }
    });
    const who = Object.entries(u.asked).map(([n, k]) => `${n} ${k}`).join(" · ") || "nobody has asked yet";
    return el("li", { class: u.share && Object.values(u.asked).some((k) => k >= u.share) ? "warn" : "" },
      el("span", { class: "health-what", text: "Questions" }),
      el("span", {}, el("label", { class: "share" }, "Each player may ask ", input, " a day"), " ", said),
      el("span", { class: "muted", text: `Today: ${who}. 0 is no limit; a question takes 1 to 4 AI calls. Who may ask beyond it is on Privileges (Ask beyond the daily share). Google's new day starts at ${newDay}.` }));
  };
  api("/api/health").then(draw, (e) => box.replaceChildren(box.firstChild, el("div", { class: "error-box", role: "alert", text: e.message })));
  return box;
}

// The nightly backups (backup.py): when they're made, the ones kept, and one now.
const fileSize = (n) => (n >= 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

// One backup's things that differ from today (restore.py), each to bring back on its own.
function backupThings(name) {
  const box = el("div", { class: "backup-things" }, el("p", { class: "muted small", text: "Looking through it…" }));
  const url = `/api/backups/${encodeURIComponent(name)}/things`;
  const draw = (things, note = null) => {
    const said = note ? el("p", { class: "library-note" + (note.error ? " error" : ""), role: "status", text: note.text }) : null;
    if (!things.length) {
      box.replaceChildren(...[said, el("p", { class: "muted small", text: "Nothing in it differs from today's site: every NPC, note, place, recap and map in it is as it is now." })].filter(Boolean));
      return;
    }
    box.replaceChildren(...[said,
      el("p", { class: "muted small", text: "What's in it that's gone since, or changed since. Bringing one back puts it as it was that night; today's copy is kept beside the backups, under replaced." }),
      el("ul", {}, things.map((t) => {
        const back = confirmButton(el("button", { class: "link-btn", type: "button", text: t.state === "gone since" ? "Bring it back" : "Put it back as it was" }),
          "Bring it back now", async () => {
          try {
            const r = await api(url, jsonBody("POST", { thing: t.id }));
            const left = await api(url);
            draw(left.things, { text: `Brought back: ${r.title}.` + (r.kept ? ` Today's is kept in ${r.kept}.` : "") });
          } catch (e) { draw(things, { text: e.message, error: true }); }
        });
        return el("li", {}, el("span", { dir: "auto", text: t.title }), el("span", { class: "muted small", text: t.state }), back);
      }))].filter(Boolean));
  };
  api(url).then((r) => draw(r.things), (e) => box.replaceChildren(el("div", { class: "error-box", role: "alert", text: e.message })));
  return box;
}

function backupsSection() {
  const box = el("section", { class: "backups", "aria-labelledby": "backups-title" },
    el("h3", { id: "backups-title", text: "Backups" }), el("p", { class: "muted", text: "Loading…" }));
  const draw = (b, note = null) => {
    const said = el("p", { class: "library-note" + (note && note.error ? " error" : ""), role: "status", text: note ? note.text : "" });
    if (!b.on) {
      box.replaceChildren(box.firstChild, el("p", { class: "muted", text: "Backups are off: set backups under [server] in config\\rag.toml, then restart the site." }));
      return;
    }
    const now = el("button", { class: "btn", type: "button", text: "Back up now" });
    now.addEventListener("click", async () => {
      now.disabled = true;
      now.textContent = "Backing up…";
      try {
        const r = await api("/api/backups", { method: "POST" });
        draw(r, { text: `Backed up: ${r.made.name}, ${fileSize(r.made.size)}.` });
      } catch (e) { draw(b, { text: e.message, error: true }); }
    });
    const when = (iso) => `${ago(iso)}, ${iso.slice(11, 16)}`;
    box.replaceChildren(...[box.firstChild,
      el("p", { class: "muted", text: `Every night at ${String(b.hour).padStart(2, "0")}:00 by this computer's clock, a zip of everything the site changes: the lore, NPCs, places, plans, rules, glossary, privileges, logins, the library, the sessions, and the pictures and voices put up. The newest ${b.kept} stay in ${b.folder}. Your keys in .env aren't in it: keep your own copy of that.` }),
      b.error ? el("div", { class: "error-box", role: "alert", text: b.error }) : null,
      el("div", { class: "backup-actions" }, now, said),
      b.backups.length
        ? el("ul", { class: "backup-list" }, b.backups.map((x) => {
            const look = el("button", { class: "link-btn", type: "button", text: "Bring one thing back" });
            const li = el("li", {},
              el("span", { class: "backup-when", text: when(x.made) }),
              el("span", { class: "muted small", text: `${fileSize(x.size)} · ${x.files} files · ${x.by}` }),
              el("span", { class: "backup-do" }, look,
                el("a", { class: "link-btn", href: `/api/backups/${encodeURIComponent(x.name)}`, download: x.name, text: "Download" })));
            look.addEventListener("click", () => {
              const open = li.querySelector(".backup-things");
              if (open) { open.remove(); look.setAttribute("aria-expanded", "false"); return; }
              look.setAttribute("aria-expanded", "true");
              li.append(backupThings(x.name));
            });
            return li;
          }))
        : el("p", { class: "muted note", text: "None yet: the first is made tonight, or now with Back up now." }),
      el("p", { class: "muted small", text: "To bring back one NPC, note, place, recap or map's pins: Bring one thing back on that night's backup. To bring back all of it: stop scribe serve, unzip it into the project folder so its config and data folders replace those there, and start the site again." }),
    ].filter(Boolean));
  };
  api("/api/backups").then((b) => draw(b), (e) => box.replaceChildren(box.firstChild, el("div", { class: "error-box", role: "alert", text: e.message })));
  return box;
}

/* ------------------------------------------------------------------ tasks */
// Tasks given to the players (tasks.py): to review a page of the site, or anything else. Each player
// sees theirs and ticks it done, with what they found; whoever has Give tasks gives them and sees who
// did what. Each is emailed to the address the player gives here (mailer.py).

const taskDay = (d) => new Date(`${d}T12:00:00`).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });

async function renderTasks(note = null) {
  pageTitle("Tasks");
  const box = $("#profile");
  let res;
  try { res = await api("/api/tasks"); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "tasks") return;
  const said = el("p", { class: "library-note" + (note && note.error ? " error" : ""), role: "status", text: note ? note.text : "" });
  const again = async (call, done) => {          // a change, then the page again (and the badge)
    try { await call(); renderTasks(done ? { text: done } : null); refreshStatus(); }
    catch (e) { said.textContent = e.message; said.classList.add("error"); }
  };
  const today = localDay();
  const due = (t, done) => !t.due ? null : el("span", { class: "task-due" + (!done && t.due < today ? " late" : ""),
    text: `${!done && t.due < today ? "Was due" : "Due"} ${taskDay(t.due)}` });
  const body = (t) => [
    t.text ? el("div", { class: "task-text", dir: "auto" }, t.text.split(/\n{2,}/).map((p) => el("p", { text: p }))) : null,
    t.link ? el("a", { class: "btn task-open", href: `#${t.link}` }, "Open the page to look at") : null];

  // your email, where the tasks given to you are sent
  const mailBox = () => {
    if (!res.me) return el("p", { class: "muted note", text: "Nobody signs in on this site, so tasks have nobody to go to: add logins first (scribe users add)." });
    const input = el("input", { type: "email", value: res.my_email, placeholder: "you@gmail.com", autocomplete: "email", "aria-label": "Your email address" });
    const save = el("button", { class: "btn", type: "submit" }, "Save");
    const form = el("form", { class: "task-email" }, el("label", { for: "task-email-in", text: "Your email" }), input, save,
      el("p", { class: "muted small", text: res.my_email ? "Tasks given to you are emailed here, and listed below." : "Give an address and the tasks given to you are emailed to you too. Only those who give tasks and the admins see it." }));
    input.id = "task-email-in";
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      again(() => api("/api/me/email", jsonBody("PUT", { email: input.value })),
        input.value.trim() ? `Your tasks are emailed to ${input.value.trim()} from now on.` : "Your tasks aren't emailed now.");
    });
    return form;
  };

  // a task given to you: tick it done, with what you found
  const mine = (t) => {
    const done = t.done[res.me];
    const reply = el("textarea", { rows: 2, maxlength: 2000, dir: "auto", placeholder: "What you found, if anything (optional)", "aria-label": `What you found: ${t.title}` });
    return el("li", { class: "task" + (done ? " done" : "") },
      el("div", { class: "task-head" }, el("h3", { dir: "auto", text: t.title }), due(t, done)),
      el("p", { class: "muted small", text: `From ${t.by || "the DM"}, ${ago(t.added)}` + (t.others_done ? ` · ${plural(t.others_done, "other")} done` : "") }),
      ...body(t),
      done ? el("div", { class: "task-done" },
        el("p", {}, el("b", { text: `Done ${ago(done.at)}.` }), done.reply ? ` You said: ${done.reply}` : ""),
        el("button", { class: "link-btn", type: "button", onclick: () => again(() => api(`/api/tasks/${t.id}/done`, jsonBody("PUT", { done: false }))) }, "Not done after all"))
        : el("div", { class: "task-reply" }, reply,
          el("button", { class: "btn btn-primary", type: "button", onclick: () => again(() => api(`/api/tasks/${t.id}/done`, jsonBody("PUT", { done: true, reply: reply.value })),
            `Done: ${t.title}.`) }, "Done")));
  };

  // giving a task, or changing one
  const taskForm = (t = null) => {
    const title = el("input", { type: "text", maxlength: 140, dir: "auto", value: t ? t.title : "", placeholder: "Check the recap of session 12", "aria-label": "The task" });
    const text = el("textarea", { rows: 3, maxlength: 4000, dir: "auto", placeholder: "What to look for, or what to do (optional)", "aria-label": "What to do" });
    text.value = t ? t.text : "";
    const link = el("input", { type: "text", maxlength: 300, value: t ? t.link : state.taskLink || "", placeholder: "npcs/abo-el-wafa, or the page's address",
      "aria-label": "A page of the site to look at" });
    state.taskLink = "";
    const dueIn = el("input", { type: "date", value: t ? t.due : "", "aria-label": "Due by" });
    const who = res.people.map((p) => el("label", { class: "task-who" },
      el("input", { type: "checkbox", value: p.name, checked: t ? t.to.includes(p.name) : false }), ` ${p.name}`,
      p.email ? null : el("span", { class: "muted small", text: " (no email)" })));
    const all = el("button", { class: "link-btn", type: "button", onclick: () => who.forEach((w) => { w.querySelector("input").checked = true; }) }, "Everyone");
    const save = el("button", { class: "btn btn-primary", type: "submit" }, t ? "Save" : "Give it");
    const form = el("form", { class: "task-form" },
      el("label", { class: "field wide" }, el("span", { text: "The task" }), title),
      el("label", { class: "field wide" }, el("span", { text: "What to do" }), text),
      el("label", { class: "field" }, el("span", { text: "A page to look at" }), link),
      el("label", { class: "field" }, el("span", { text: "Due by" }), dueIn),
      el("fieldset", { class: "field wide task-people" }, el("legend", { text: "For" }), ...who, all),
      el("div", { class: "form-actions" }, save,
        t ? el("button", { class: "btn", type: "button", onclick: () => renderTasks() }, "Cancel") : null));
    form.addEventListener("submit", (e) => {
      e.preventDefault();
      const to = who.map((w) => w.querySelector("input")).filter((c) => c.checked).map((c) => c.value);
      const fields = { title: title.value, text: text.value, link: link.value, due: dueIn.value, to };
      save.disabled = true;
      again(async () => {
        try { await api(t ? `/api/tasks/${t.id}` : "/api/tasks", jsonBody(t ? "PUT" : "POST", fields)); }
        catch (err) { save.disabled = false; throw err; }
        setTimeout(() => { if (state.view.kind === "tasks") renderTasks(); }, 3000);     // how the emails went
      }, t ? "Saved." : `Given to ${to.join(", ")}.` + (res.mail.ready ? " Emailing them now." : ""));
    });
    return form;
  };

  // a task given: who has done it, what they said, how emailing them went
  const MAILED = { sent: "emailed", "no email address": "no email address" };
  const given = (t) => {
    const card = el("li", { class: "task" });
    card.append(...[
      el("div", { class: "task-head" }, el("h3", { dir: "auto", text: t.title }), due(t, t.to.every((n) => t.done[n]))),
      el("p", { class: "muted small", text: `Given by ${t.by || "the DM"} ${ago(t.added)}` }),
      ...body(t),
      el("ul", { class: "task-progress" }, t.to.map((n) => {
        const d = t.done[n], m = t.mailed[n];
        return el("li", { class: d ? "done" : "" }, el("b", { text: n }),
          el("span", { text: d ? ` done ${ago(d.at)}` : " not yet" }),
          m ? el("span", { class: "muted small" + (m in MAILED ? "" : " error"), text: ` · ${MAILED[m] || `not emailed: ${m}`}` }) : null,
          d && d.reply ? el("blockquote", { dir: "auto", text: d.reply }) : null);
      })),
      el("div", { class: "map-pop-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => card.replaceChildren(taskForm(t)) }, "Change"),
        t.to.some((n) => !t.done[n]) && res.mail.ready ? el("button", { class: "link-btn", type: "button",
          onclick: () => again(async () => { await api(`/api/tasks/${t.id}/email`, { method: "POST" }); setTimeout(() => { if (state.view.kind === "tasks") renderTasks(); }, 3000); },
            "Emailing those who haven't done it again.") }, "Email them again") : null,
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Delete" }), "Delete the task",
          () => again(() => api(`/api/tasks/${t.id}`, { method: "DELETE" }), `Deleted: ${t.title}.`)))].filter(Boolean));
    return card;
  };

  const giving = res.can_give ? [
    el("section", { class: "task-give" },
      el("h3", { text: "Give a task" }),
      res.mail.ready ? el("p", { class: "muted small", text: `Each player it's for is emailed from ${res.mail.from}, and reminded the day before it's due.` })
        : el("p", { class: "muted small", text: "Emails are off: put GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env (the guide, D.16). Tasks still show here." }),
      taskForm()),
    el("section", {}, el("h3", { text: "Given" }),
      res.given.length ? el("ul", { class: "tasks" }, res.given.map(given)) : el("p", { class: "muted note", text: "None yet." }))] : [];
  const open = res.mine.filter((t) => !t.done[res.me]), finished = res.mine.filter((t) => t.done[res.me]);
  box.replaceChildren(el("div", { class: "profile-inner tasks-page" },
    el("header", { class: "page-head" }, el("h2", { text: "Tasks" }),
      el("p", { class: "muted", text: res.can_give ? "Give the players something to do or to review, and see who has done it and what they said." : "What you've been asked to do or to look at. Tick each one done, with what you found." })),
    said, mailBox(),
    res.me ? el("section", {}, el("h3", { text: "For you" }),
      open.length ? el("ul", { class: "tasks" }, open.map(mine)) : el("p", { class: "muted note", text: "Nothing to do." }),
      finished.length ? el("details", { class: "task-finished" }, el("summary", {}, `Done (${finished.length})`), el("ul", { class: "tasks" }, finished.map(mine))) : null) : null,
    ...giving));
  if (state.view.focus === "give") box.querySelector(".task-form input")?.focus();
}

/* ------------------------------------------------------------- privileges */
// What each role may do, like a Discord server's roles: a switch for each privilege,
// kept by the server (privileges.py), and who has which role. Admins may do everything,
// always, and alone see People and this page. A switch counts from their next click.

const ROLE_GROUP = { admin: "Admins", dm: "The DM", editor: "Editors", member: "Members" };

async function renderPrivileges(note = null) {
  pageTitle("Privileges");
  const box = $("#profile");
  let p;
  try { p = await api("/api/privileges"); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind === "privileges") drawPrivileges(box, p, note);
}

function drawPrivileges(box, p, note = null) {
  const pick = p.roles.find((r) => r.key === state.privRole) || p.roles.find((r) => r.key !== "admin") || p.roles[0];
  state.privRole = pick.key;
  const redraw = (next, n = null) => { drawPrivileges(box, next, n); refreshStatus(); };
  const say = el("p", { class: "library-note" + (note && note.error ? " error" : ""), role: "status", text: note ? note.text : "" });
  const fail = (e) => { say.className = "library-note error"; say.textContent = e.message; };
  const holders = (role) => p.users.filter((u) => u.role === role);
  const people = (n) => (n === 1 ? "1 person" : `${n} people`);
  const admin = pick.key === "admin", name = ROLE_NAMES[pick.key], group = ROLE_GROUP[pick.key];

  const tabs = el("div", { class: "role-tabs", role: "tablist", "aria-label": "Roles" }, p.roles.map((r) =>
    el("button", { class: `role-tab ${r.key}` + (r === pick ? " on" : ""), type: "button", role: "tab", "aria-selected": String(r === pick),
      onclick: () => { state.privRole = r.key; drawPrivileges(box, p); } },
      el("span", { class: "role-dot", "aria-hidden": "true" }),
      el("span", { class: "role-tab-name", text: ROLE_NAMES[r.key] }),
      el("span", { class: "role-tab-count", text: people(holders(r.key).length) + (r.changed ? " · changed" : "") }))));

  // one switch for each privilege, by group; the admins' stay on
  const has = new Set(pick.can);
  const row = (label, about, input) => el("label", { class: "priv-row" + (input.disabled ? " locked" : "") },
    el("span", { class: "priv-text" }, el("span", { class: "priv-label", text: label }), el("span", { class: "priv-about", text: about })), input);
  const toggle = (x) => {
    const input = el("input", { type: "checkbox", class: "switch", role: "switch", checked: has.has(x.key), disabled: admin,
      "aria-label": `${name}: ${x.label}` });
    input.addEventListener("change", async () => {
      input.disabled = true;
      try {
        const next = await api("/api/privileges", jsonBody("PUT", { role: pick.key, privilege: x.key, on: input.checked }));
        redraw(next, { text: `${group}: “${x.label}” is ${input.checked ? "on" : "off"}, from their next click.` });
      } catch (e) { input.checked = !input.checked; input.disabled = false; fail(e); }
    });
    return row(x.label, x.about, input);
  };
  const groups = [...new Set(p.privileges.map((x) => x.group))].map((title) => el("section", { class: "priv-group" },
    el("h3", { class: "section-label", text: title }), p.privileges.filter((x) => x.group === title).map(toggle)));
  const theirs = el("section", { class: "priv-group" }, el("h3", { class: "section-label", text: "Admins only" }),
    row("Manage people and privileges", "See who can sign in, link them to their characters, remove them, give roles, and this page. It has no switch, so the admins can never be locked out.",
      el("input", { type: "checkbox", class: "switch", role: "switch", checked: admin, disabled: true, "aria-label": `${name}: manage people and privileges` })));

  // who has it; everyone has one role, so giving it moves them here
  const here = holders(pick.key), others = p.users.filter((u) => u.role !== pick.key && !u.you);
  const give = others.length ? el("select", { class: "give-role", "aria-label": `Give the ${name} role to someone` },
    el("option", { value: "" }, `Make someone ${ROLE_A[pick.key]}…`),
    others.map((u) => el("option", { value: u.name }, `${u.name} (${ROLE_NAMES[u.role]} now)`))) : null;
  if (give) {
    give.addEventListener("change", async () => {
      const who = give.value;
      if (!who) return;
      give.disabled = true;
      try {
        redraw(await api(`/api/users/${encodeURIComponent(who)}/role`, jsonBody("PUT", { role: pick.key })),
          { text: `${who} is ${ROLE_A[pick.key]} now, from their next click.` });
      } catch (e) { give.disabled = false; give.value = ""; fail(e); }
    });
  }
  const members = el("section", { class: "role-people" },
    el("h3", { class: "section-label" }, "Who has it", el("span", { class: "label-meta", text: here.length })),
    here.length ? el("ul", { class: "role-names" }, here.map((u) => el("li", { class: "chip", text: u.you ? `${u.name} (you)` : u.name })))
      : el("p", { class: "muted small", text: "Nobody yet." }),
    give,
    p.users.length ? el("p", { class: "muted small", text: "Everyone has one role, so this takes them out of their old one. Another admin changes yours." }) : null);

  const reset = !admin && pick.changed ? el("button", { class: "btn", type: "button", onclick: async (e) => {
    e.currentTarget.disabled = true;
    try { redraw(await api(`/api/privileges/${pick.key}/reset`, { method: "POST" }), { text: `${group} have the defaults again.` }); }
    catch (err) { e.currentTarget.disabled = false; fail(err); }
  } }, "Back to the defaults") : null;
  const panel = el("div", { class: `role-panel ${pick.key}`, role: "tabpanel", "aria-label": name },
    el("div", { class: "role-head" },
      el("div", {}, el("h3", { class: "role-name" }, el("span", { class: "role-dot", "aria-hidden": "true" }), name),
        el("p", { class: "muted", text: pick.about })), reset),
    members, ...groups, theirs);

  box.replaceChildren(el("div", { class: "profile-inner wide privileges-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Admin" }),
      el("h2", { text: "Privileges" }),
      el("p", { class: "muted", text: "What each role may do, and who has which role. A change counts from their next click; nobody has to sign in again." })),
    say,
    p.users.length ? null : el("p", { class: "muted note", text: "Nobody has a login yet, so the site is open on this computer and whoever is at it may do everything. These switches count once there are logins (scribe users add)." }),
    el("div", { class: "privileges" }, tabs, panel)));
}

/* ------------------------------------------------------------------- lore */

// What the players write: details about their own character, lore notes, and
// what we know about the NPCs. Anyone suggests; an admin or the DM accepts, and only
// then does it reach the archive (their own changes go straight in). The forms
// ask for detail, because the chats can only answer from what is written.
const loadLore = once(async () => (state.lore = await api("/api/lore")));
const loadNpcs = once(async () => (state.npcs = await api("/api/npcs")));
const reviewer = () => Boolean(state.status && state.status.lore && state.status.lore.review);
// What their role may do (the Privileges page sets it): "library", "sessions", "delete_notes", ...
const can = (key) => Boolean(state.status && state.status.can && state.status.can.includes(key));
const jsonBody = (method, body) => ({ method, headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
const KIND_NAME = { character: "Character", npc: "NPC", note: "Lore note" };
const DETAIL_KEYS = ["appearance", "personality", "backstory", "goals", "bonds", "notes"];
const LONG_FIELDS = new Set(["summary", "appearance", "personality", "backstory", "goals", "bonds", "notes", "details", "text"]);
const ROWS = { summary: 3, backstory: 7, details: 6, text: 6 };

// Each box asks questions to answer, not a label to fill: "kind.field" first, then "field".
const PROMPTS = {
  "character.title": "One line, like: Bladesinger of House Veyron",
  "character.summary": "Who they are in three or four sentences: where they come from, what they do, what they want.",
  appearance: "Height, build, face, eyes, hair, scars, clothes, how they sound, the first thing people notice.",
  personality: "How do they talk and act? What makes them laugh, angry or afraid? Their habits, ideals and flaws.",
  backstory: "Where were they born, and who raised them? What happened before they met the party? Name the people and places, and say when.",
  goals: "What do they want now, and in the long run? What would they never do, and why?",
  bonds: "Family, friends, rivals, enemies, patrons. How do they feel about each member of the party, and why?",
  "character.notes": "Secrets the party knows, items that matter, debts, promises, what they have learned.",
  name: "The name the party uses",
  aliases: "Other spellings, with commas: ثورين, Thorinn",
  "npc.summary": "Who they are in a sentence or two: race, calling, whose side they are on.",
  details: "Everything we know: where they live, who they work for, what they want, what they did with or to the party, and in which session.",
  "note.title": "The Silver Order",
  text: "What it is, where, who is involved, what happened and in which session. Name names.",
};

// A note about the last change, shown once at the top of the page.
function takeLoreNote() {
  const n = state.loreNote;
  state.loreNote = null;
  return n ? el("p", { class: "note" + (n.error ? " error" : " ok"), role: "status", text: n.text }) : null;
}

function detailTips(kind) {
  const about = kind === "character" ? "your character" : kind === "npc" ? "them" : "it";
  return el("aside", { class: "tips" },
    el("h4", { text: "Be as detailed as you can" }),
    el("p", { text: `The chats answer only from what is written here, so every name, place and reason you add about ${about} is something they can tell the table later.` }),
    el("ul", {}, ["Name the people and places, even small ones.", "Say when: which session, or how long before the campaign.",
      "Write why, not only what: what they wanted, felt or feared.", "Arabic or English, whichever comes easier."]
      .map((t) => el("li", { text: t }))));
}

// Counts the words written into the boxes that changed, and says whether that's enough.
function detailMeter(form) {
  const fillBar = el("i"), bar = el("span", { class: "meter-bar" }, fillBar), text = el("span", { class: "meter-text" });
  const update = () => {
    let words = 0;
    for (const box of form.querySelectorAll("textarea[data-before], input[data-before]")) {
      if (box.value.trim() !== box.dataset.before.trim()) words += box.value.trim().split(/\s+/).filter(Boolean).length;
    }
    const level = !words ? 0 : words < 25 ? 1 : words < 90 ? 2 : 3;
    fillBar.style.width = `${Math.min(100, (words / 120) * 100)}%`;
    bar.dataset.level = level;
    text.textContent = ["Change the boxes you want to; leave the rest as they are.",
      `${plural(words, "word")} so far. Add who, where, when and why.`,
      `${plural(words, "word")}. A good start: names, places and the session it happened in make it more useful.`,
      `${plural(words, "word")}. Plenty of detail, thank you.`][level];
  };
  form.addEventListener("input", update);
  requestAnimationFrame(update);
  return el("div", { class: "detail-meter", role: "status" }, bar, text);
}

// One suggestion's form. Changing something that is there, only the parts in
// `only` open (the rest wait as buttons under them), so changing one thing means
// one box; something new opens every box. Boxes start with what is there now (or,
// changing one of yours that still waits, with what you sent); only what differs
// from what is there now is sent.
// `draft`, a suggestion started elsewhere: its `source`, and a line to `append`
// to the first part opened (with no part open, it waits for one to be chosen).
// `look`, a kind of note with its own words, like a place: its `fixed` fields go in
// as they are, without a box, and its `labels` and `prompts` name the boxes.
async function suggestForm({ kind, target = "", now = {}, title, onDone, onCancel, suggestion = null, only = null, draft = null, look = null }) {
  const lore = await loadLore();
  const fixed = (look && look.fixed) || {};
  const labels = { ...lore.fields[kind], ...(look && look.labels) }, keys = Object.keys(labels).filter((k) => !(k in fixed));
  const open = new Set(suggestion ? Object.keys(suggestion.fields) : only || keys);
  const note = el("span", { class: "form-note", role: "status" });
  let quote = draft && draft.append;
  const control = (key) => {
    const before = now[key] || "", placeholder = (look && look.prompts[key]) || PROMPTS[`${kind}.${key}`] || PROMPTS[key] || "";
    let value = suggestion && key in suggestion.fields ? suggestion.fields[key] : before;
    if (quote && LONG_FIELDS.has(key)) { value = value ? `${value}\n\n${quote}` : quote; quote = null; }
    if (key === "topic") {
      return el("select", { name: key, "data-before": before },
        ["", ...lore.topics].map((t) => el("option", { value: t, selected: t === value }, t || "Choose one")));
    }
    return LONG_FIELDS.has(key)
      ? el("textarea", { name: key, rows: ROWS[key] || 4, dir: "auto", maxlength: 8000, placeholder, "data-before": before, text: value })
      : el("input", { name: key, value, dir: "auto", maxlength: key === "aliases" ? 300 : 140, placeholder, "data-before": before });
  };
  const made = {};
  const field = (key) => made[key] || (made[key] = el("label", { class: "field" }, el("span", { text: labels[key] }), control(key)));
  const boxes = el("div", { class: "form-fields" }), parts = el("div", { class: "part-chips" });
  const send = el("button", { class: "btn btn-primary", type: "submit" });
  const source = el("input", { name: "source", dir: "auto", maxlength: 300, value: suggestion ? suggestion.source : draft ? draft.source || "" : "",
    placeholder: "Session 12, my backstory notes, what the DM told us…" });
  const form = el("form", { class: "rule-form suggest-form" },
    el("h3", { text: title }),
    open.size === keys.length && !suggestion ? detailTips(kind) : el("p", { class: "form-hint", text: quote && !open.size
      ? "Choose the part it belongs in: the line is added to the end of it, to put in your own words."
      : reviewer() ? "Change only what needs it. It goes in as soon as you save."
      : "Change only what's wrong or missing. Whoever reviews it sees your words next to what's there now." }),
    boxes, parts,
    el("label", { class: "field" }, el("span", { text: "Why, or where it comes from (optional)" }), source),
    el("div", { class: "form-actions" }, send, el("button", { class: "btn", type: "button", onclick: onCancel }, "Cancel"), note));
  form.querySelector(".form-actions").before(detailMeter(form));
  const changedBoxes = () => [...form.querySelectorAll("[data-before]")].filter((b) => b.value.trim() !== b.dataset.before.trim());
  const relabel = () => {
    const n = changedBoxes().length;
    send.textContent = suggestion ? "Save the changes" : reviewer() ? (n > 1 ? `Save ${n} changes` : "Save")
      : n > 1 ? `Send ${n} changes for review` : "Send for review";
  };
  // More parts open from the buttons under the boxes, or from the pencil beside a part while the form is open.
  form.openParts = (more) => {
    more.forEach((k) => open.add(k));
    draw();
    const box = made[more[0]] && made[more[0]].querySelector("textarea, input, select");
    if (box) toEnd(box);
  };
  function draw() {
    boxes.replaceChildren(...keys.filter((k) => open.has(k)).map(field));
    const closed = keys.filter((k) => !open.has(k));
    parts.hidden = !closed.length;
    parts.replaceChildren(el("span", { class: "part-chips-label", text: open.size ? "Also change:" : "What would you like to change?" }),
      ...closed.map((k) => el("button", { class: "cat-chip", type: "button", onclick: () => form.openParts([k]) }, labels[k])));
    relabel();
  }
  draw();
  form.addEventListener("input", relabel);
  const busy = (yes) => form.querySelectorAll("button").forEach((b) => { b.disabled = yes; });
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    const changed = Object.fromEntries(changedBoxes().map((box) => [box.name, box.value]));
    if (!Object.keys(changed).length) {
      note.textContent = suggestion ? "That is the same as what is there now: take it back instead."
        : open.size ? "Change something first." : "Choose what to change first.";
      note.classList.add("error");
      return;
    }
    note.textContent = suggestion ? "Saving…" : reviewer() ? "Saving and indexing…" : "Sending…";
    note.classList.remove("error");
    busy(true);
    try {
      const res = suggestion
        ? await api(`/api/lore/suggestions/${encodeURIComponent(suggestion.id)}`, jsonBody("PUT", { fields: changed, source: source.value }))
        : await api("/api/lore/suggestions", jsonBody("POST", { kind, target, fields: target ? changed : { ...fixed, ...changed }, source: source.value }));
      refreshStatus();
      loadParty.reset(); loadNpcs.reset(); loadLore.reset(); loadFocusOptions.reset();
      onDone(suggestion ? { text: "Changed. Whoever reviews it sees your new version." }
        : res.suggestion.status === "accepted"
        ? (res.indexed === false ? { text: res.note } : { text: "Saved. The chats can find it now." })
        : { text: "Sent. An admin or the DM reads it before it goes in; their answer shows on Home and under Suggestions. You can still change it until then." });
    } catch (err) {
      note.textContent = err.message;
      note.classList.add("error");
      busy(false);
    }
  });
  form.addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); onCancel(); } });
  requestAnimationFrame(() => {
    form.scrollIntoView({ block: "start", behavior: "smooth" });
    const first = boxes.querySelector("textarea, input, select");
    if (first) toEnd(first);
    else parts.querySelector("button").focus({ preventScroll: true });
  });
  return form;
}

// Open the page a suggestion is about, with its form started: from a chat answer
// or a line of a session. (Already there: draw it again, which opens the form.)
function writeUp(draft) {
  state.draft = draft;
  const hash = draft.kind === "character" ? draft.target : draft.kind === "npc" ? `npcs/${draft.target}` : placeNote(draft.target) ? "places" : itemNote(draft.target) ? "items" : "lore";
  if (decodeURIComponent(location.hash.slice(1)) !== hash) { navigate(hash); return; }
  if (draft.kind === "character") renderProfile(draft.target);
  else if (draft.kind === "npc") renderNpc(draft.target);
  else renderLoreNotes();
}

function takeDraft(kind, target) {
  const d = state.draft;
  if (!d || d.kind !== kind || (target !== undefined && d.target !== target)) return null;
  state.draft = null;
  return d;
}

const quoteLine = (speaker, clock, text, session) => `${speaker}, in ${session} (${clock}): “${text}”`;
const normalizeName = (text) => (text || "").toLowerCase().normalize("NFKD").replace(/\p{M}/gu, "").replace(/\s+/g, " ").trim();

// Who or what a suggestion is about: the ones `text` names first, then everyone
// it can be about. Characters: your own (an admin or the DM, anyone's).
async function targetPicker({ text = "", notes = [], npcs: cited = [], characters = [], intro, onPick, onCancel }) {
  await Promise.allSettled([loadParty(), loadNpcs(), loadLore()]);
  const low = normalizeName(text);
  // where the text first names it: what comes first is most likely what it's about (only cited: after those)
  const first = (cite, ...names) => Math.min(cite ? 1e9 : Infinity,
    ...names.filter((x) => x && normalizeName(x).length > 2).map((x) => low.indexOf(normalizeName(x))).filter((i) => i >= 0));
  const mine = state.status && state.status.user && state.status.user.character;
  const chars = (state.party ? state.party.characters : []).filter((c) => reviewer() || c.id === mine);
  const npcs = state.npcs ? [...state.npcs.npcs].sort((a, b) => a.name.localeCompare(b.name)) : [];
  const allNotes = state.lore ? state.lore.notes : [];
  const opt = (value, label) => el("option", { value }, label);
  const top = [
    ...chars.map((c) => [first(characters.includes(c.id), c.name, ...(c.aliases || [])), `character:${c.id}`, c.name]),
    ...npcs.map((n) => [first(cited.includes(n.id), n.name, ...(n.aliases || [])), `npc:${n.id}`, n.name]),
    ...allNotes.map((n) => [first(notes.includes(n.note), n.title), `note:${n.note}`, `Lore note: ${n.title}`]),
  ].filter(([at]) => at < Infinity).sort((a, b) => a[0] - b[0]).map(([, value, label]) => opt(value, label));
  const pick = el("select", { "aria-label": "What it's about" },
    top.length ? el("optgroup", { label: "Named here" }, top) : null,
    chars.length ? el("optgroup", { label: chars.length > 1 ? "Characters" : "Your character" }, chars.map((c) => opt(`character:${c.id}`, c.name))) : null,
    npcs.length ? el("optgroup", { label: "NPCs" }, npcs.map((n) => opt(`npc:${n.id}`, n.name))) : null,
    el("optgroup", { label: "Lore notes" }, opt("note:", "A new lore note"), allNotes.map((n) => opt(`note:${n.note}`, n.title))));
  const go = () => {
    const [kind, target] = pick.value.split(/:(.*)/s);
    onPick({ kind, target, only: kind === "npc" ? ["details"] : kind === "note" ? (target ? ["text"] : null) : [] });
  };
  const box = el("div", { class: "picker" },
    el("p", { text: intro }),
    el("div", { class: "form-actions" }, pick,
      el("button", { class: "btn btn-primary", type: "button", onclick: go }, "Write it"),
      el("button", { class: "btn", type: "button", onclick: onCancel }, "Cancel")));
  requestAnimationFrame(() => pick.focus());
  return box;
}

// Focus a box with the cursor after what is already in it, ready to add to it.
function toEnd(box) {
  box.focus({ preventScroll: true });
  if (box.setSelectionRange && box.value) box.setSelectionRange(box.value.length, box.value.length);
}

// One of yours, still waiting: it can be changed until an admin or the DM decides.
function waitingNote(s, where, now, redraw) {
  const edit = async () => {
    if (where.querySelector(".suggest-form")) return;
    let form = null;
    form = await suggestForm({ kind: s.kind, target: s.target, now, suggestion: s, title: "Change what you sent",
      onCancel: () => form.remove(), onDone: (note) => { state.loreNote = note; redraw(); } });
    where.append(form);
  };
  return el("p", { class: "note waiting" }, `What you sent on ${s.created.slice(0, 10)} is waiting for review; you can still change it. `,
    el("button", { class: "inline-btn", type: "button", onclick: edit }, "Edit it"));
}

const PENCIL = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M4 20h4L19 9l-4-4L4 16z"/><path d="M13.5 6.5l4 4"/></svg>';
// The parts of a character's page start folded to a line each, unless this browser chose "Open all".
const PARTS_OPEN = "lorekeeper.parts-open";
const partsOpen = () => { try { return localStorage.getItem(PARTS_OPEN) === "1"; } catch (e) { return false; } };

// On a character's page: what the players wrote, and the way to write more. Each
// part has its own pencil, so changing the looks opens just the looks.
function renderWritten(c) {
  const section = el("section", { class: "written", id: "written" });
  const fields = c.written.fields, by = c.written.by;
  const label = c.yours ? `Write about ${c.name}` : reviewer() ? "Change it" : "Suggest a change";
  const write = (only) => openWriting(c, section, only);
  const shown = DETAIL_KEYS.filter((k) => fields[k]);
  const fold = shown.length > 1 ? el("button", { class: "btn label-btn", type: "button" }) : null;
  section.append(el("h3", { class: "section-label" }, "From the players", fold,
    c.can_suggest ? el("button", { class: "btn label-btn", type: "button", onclick: () => write() }, label) : null));
  const note = takeLoreNote();
  if (note) section.append(note);
  const now = { title: c.title, summary: c.summary, ...c.written.fields };
  for (const s of c.your_waiting) section.append(waitingNote(s, section, now, () => renderProfile(c.id)));
  const others = c.waiting - c.your_waiting.length;
  if (others) section.append(othersWaiting(others, c.name));
  if (shown.length) {
    const rows = shown.map((k) => {
      const part = el("details", { class: "part" },
        el("summary", {},
          el("span", { class: "part-name" }, c.fields[k], by[k] ? el("span", { class: "by", text: `from ${by[k]}` }) : null),
          el("span", { class: "part-peek", dir: "auto", text: fields[k] })),
        el("div", { class: "part-text", dir: "auto", text: fields[k] }));
      part.open = partsOpen();
      const what = `Edit ${c.fields[k].toLowerCase()}`;
      return el("div", { class: "part-row" }, part, c.can_suggest
        ? el("button", { class: "part-edit", type: "button", html: PENCIL, title: what, "aria-label": what, onclick: () => write([k]) }) : null);
    });
    if (fold) {
      const all = rows.map((r) => r.querySelector("details"));
      const relabel = () => { fold.textContent = all.every((d) => d.open) ? "Close all" : "Open all"; };
      fold.addEventListener("click", () => {
        const opening = !all.every((d) => d.open);
        all.forEach((d) => { d.open = opening; });
        try { localStorage.setItem(PARTS_OPEN, opening ? "1" : "0"); } catch (e) {}
        relabel();
      });
      all.forEach((d) => d.addEventListener("toggle", relabel));
      relabel();
    }
    section.append(el("div", { class: "parts" }, rows));
    const missing = DETAIL_KEYS.filter((k) => !fields[k]);
    if (c.can_suggest && missing.length) {
      section.append(el("p", { class: "muted note" }, "Not written yet: ",
        missing.flatMap((k, i) => [i ? (i === missing.length - 1 ? " and " : ", ") : null,
          el("button", { class: "inline-btn", type: "button", onclick: () => write([k]) }, c.fields[k].toLowerCase())]), "."));
    }
  } else if (c.yours && c.your_waiting.length) {
    section.append(el("p", { class: "muted note", text: "Nothing is in yet: once an admin or the DM accepts what you sent, it shows here." }));
  } else if (c.yours) {
    section.append(el("div", { class: "nudge" },
      el("p", { text: `Nobody has written about ${c.name} yet, and you know them best. Tell the archive how they look, where they come from and what they want. The more detail you give, the better the chats can answer about them.` }),
      el("button", { class: "btn btn-primary", type: "button", onclick: () => write() }, label)));
  } else {
    section.append(el("p", { class: "muted note", text: c.can_suggest
      ? `Nothing is written about ${c.name} yet.`
      : `Nothing is written about ${c.name} yet. Whoever plays them can add it.` }));
  }
  section.append(historyBox("character", c.id, () => renderProfile(c.id)));
  return section;
}

// Waiting suggestions by others: reviewers review them, the rest say whether they remember it the same way.
function othersWaiting(n, name) {
  return el("p", { class: "note waiting" }, reviewer()
    ? `${plural(n, "suggestion")} about ${name} ${n === 1 ? "is" : "are"} waiting for you. `
    : `${plural(n, "suggestion")} about ${name} from the others ${n === 1 ? "is" : "are"} waiting. Say if you remember it the same way: `,
  el("a", { href: "#suggestions" }, reviewer() ? "Review them" : "see them"));
}

// Every accepted change to a page, with what it replaced; an admin or the DM can undo one.
function historyBox(kind, target, redraw) {
  const list = el("div", { class: "history-list" });
  const box = el("details", { class: "history" }, el("summary", {}, "Changes so far"), list);
  box.addEventListener("toggle", async () => {
    if (!box.open || list.dataset.loaded) return;
    list.dataset.loaded = "1";
    list.replaceChildren(el("p", { class: "muted small", text: "Opening…" }));
    let data;
    try { data = await api(`/api/lore/history?kind=${encodeURIComponent(kind)}&target=${encodeURIComponent(target)}`); }
    catch (e) { list.replaceChildren(el("p", { class: "note error", text: e.message })); return; }
    if (!data.changes.length) { list.replaceChildren(el("p", { class: "muted small", text: "No changes from the site yet." })); return; }
    list.replaceChildren(...data.changes.map((ch) => {
      const parts = Object.entries(ch.fields);
      const note = el("span", { class: "form-note", role: "status" });
      const undo = reviewer() && !ch.new && !ch.undone && parts.length
        ? confirmButton(el("button", { class: "btn", type: "button" }, "Undo"), "Undo it", async () => {
          try {
            const r = await api(`/api/lore/history/${encodeURIComponent(ch.id)}/undo`, { method: "POST" });
            state.loreNote = { text: r.indexed === false ? r.note : "Undone: what it replaced is back, and the chats read it now. The undo is in the changes too." };
            loadParty.reset(); loadNpcs.reset(); loadLore.reset();
            redraw();
          } catch (e) { note.textContent = e.message; note.classList.add("error"); }
        }) : null;
      return el("article", { class: "history-item" + (ch.undone ? " undone" : "") },
        el("div", { class: "rule-meta", text: `${ch.when}: ${ch.new ? "added" : "changed"} by ${ch.by || "someone"}`
          + `${ch.accepted_by && ch.accepted_by !== ch.by ? `, accepted by ${ch.accepted_by}` : ""}${ch.undone ? `. Undone by ${ch.undone_by} on ${ch.undone.slice(0, 10)}` : ""}` }),
        ch.why ? el("p", { class: "sugg-why", dir: "auto" }, el("span", { class: "sugg-why-label", text: "Why: " }), ch.why) : null,
        parts.map(([k, v]) => el("section", { class: "change" },
          el("div", { class: "change-head" }, el("h4", { class: "change-label", text: data.fields[k] || k })),
          diffView(v.before, v.after, k))),
        undo ? el("div", { class: "form-actions" }, undo, note) : null);
    }));
  });
  return box;
}

// `only`: the parts to open. Without it, your own character opens what's still
// unwritten (every part, the first time); anyone else's lets you choose.
async function openWriting(c, section, only, draft = null) {
  const open = section.querySelector(".suggest-form");
  if (open && !draft) { if (only) open.openParts(only); return; }
  if (open) open.remove();
  if (section.dataset.opening) return;
  const fields = c.written.fields;
  if (!only) only = !DETAIL_KEYS.some((k) => fields[k]) && c.yours ? null : c.yours ? DETAIL_KEYS.filter((k) => !fields[k]) : [];
  section.dataset.opening = "1";
  let form = null;
  try {
    form = await suggestForm({ kind: "character", target: c.id, now: { title: c.title, summary: c.summary, ...fields }, only, draft,
      title: c.yours ? `Write about ${c.name}` : `${reviewer() ? "Change" : "Suggest a change to"} ${c.name}`,
      onCancel: () => form.remove(),
      onDone: (note) => { state.loreNote = note; renderProfile(c.id); } });
  } finally { delete section.dataset.opening; }
  section.append(form);
}

/* ------------------------------------------------------------------- npcs */

// #npcs: everyone the party has met. Stars are each account's own; "important"
// is one mark for everyone, set by an admin or the DM.
const STAR = '<svg viewBox="0 0 24 24" aria-hidden="true"><path d="M12 3.4l2.6 5.4 5.9.8-4.3 4.1 1.1 5.9L12 16.8l-5.3 2.8 1.1-5.9-4.3-4.1 5.9-.8z"/></svg>';
const NPC_FILTERS = [["all", "Everyone"], ["starred", "Your stars"], ["important", "Important"], ["rank", "Bosses"]];
const NPC_RANKS = [["", "NPC"], ["mini boss", "Mini boss"], ["boss", "Boss"]];
const rankName = (rank) => (NPC_RANKS.find(([v]) => v === rank) || NPC_RANKS[0])[1];
const rankBadge = (n) => (n.rank ? el("span", { class: "rank-badge" + (n.rank === "boss" ? " boss" : ""), text: rankName(n.rank) }) : null);

// A boss, a mini boss or a plain NPC: a choice for those who mark the bosses, a badge for the rest.
function rankPick(n, redraw) {
  if (!n.can_rank) return rankBadge(n);
  const pick = el("select", { class: "rank-pick", "aria-label": `What ${n.name} is` },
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
const momentWhen = (m) => m.clock || "notes";
const momentSource = (m) => `${m.session_title}, ${m.clock || "the notes"}`;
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
  return el("article", { class: "npc-card" + (n.important ? " important" : "") },
    el("a", { class: "npc-link", href: `#npcs/${n.id}` },
      el("h4", { class: "npc-name", dir: "auto", text: n.name }),
      n.aliases.length ? el("div", { class: "npc-aliases" }, ...n.aliases.flatMap((a, i) => [i ? ", " : "", el("bdi", { text: a })])) : null,
      el("p", { class: "npc-summary" + (n.summary ? "" : " muted"), dir: "auto", text: n.summary || "Nobody has said who they are yet." }),
      el("span", { class: "npc-meta", text: where })),
    el("div", { class: "npc-marks" }, starButton(n, redraw), rankBadge(n), n.important ? el("span", { class: "imp-badge", text: "Important" }) : null, detailBadge(n)));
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
  else if (x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.new || 0, "new NPC")}.` }));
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
  try { [n] = await Promise.all([api(`/api/npcs/${encodeURIComponent(id)}`), loadNpcs(), loadParty().catch(() => null)]); }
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
    el("div", { class: "ask-row" }, el("span", { class: "meet-label", text: "Ask" }),
      npcQuestions(n).map((q) => el("button", { class: "ask-chip", type: "button", onclick: () => askFresh(q) }, q))),
    known, moments, linksSection(`npc:${n.id}`, n.name), tools));
  const draft = takeDraft("npc", id);
  if (draft) suggest(draft.only || ["details"], draft);
}

/* ---------------------------------------------- places, items and lore notes */
// A place is a lore note under Place, an item one under Item: the Places and Items pages have
// those, Lore notes the rest. All are written, reviewed, indexed and undone the same way.

const AS_PLACE = { fixed: { topic: "Place" }, labels: { title: "Name", text: "What it's like" },
  prompts: { title: "Solania", text: "Where it is, what it looks like, who lives or rules there, and what the party did there and in which session. Name names." } };

const AS_ITEM = { fixed: { topic: "Item" }, labels: { title: "Name", text: "What it is" },
  prompts: { title: "The Moonlit Blade", text: "What it is and what it does, what it looks like, who has it now, and where and in which session the party got it." } };

function isPlace(note) { return note.topic === "Place"; }
function isItem(note) { return note.topic === "Item"; }
const shelfOf = (note) => (isPlace(note) ? "places" : isItem(note) ? "items" : "lore");

function placeNote(id) { return Boolean(id && state.lore && state.lore.notes.some((n) => n.note === id && isPlace(n))); }
function itemNote(id) { return Boolean(id && state.lore && state.lore.notes.some((n) => n.note === id && isItem(n))); }

const ITEM_GOT = [["", "All"], ["bought", "Bought"], ["found", "Found"]];
// who has an item, or where it lies ("in the crypt")
const hasIt = (who) => (/^(in|at|on|under|inside|near|by|with)\s/i.test(who) ? who : `${who} has it`);

// The words for each of the three pages.
const SHELVES = {
  lore: { title: "Lore notes", one: "note", query: "noteQuery", look: null },
  places: { title: "Places", one: "place", query: "placeQuery", look: AS_PLACE },
  items: { title: "Items", one: "item", query: "itemQuery", look: AS_ITEM },
};

async function renderLoreNotes() {
  const kind = state.view.kind, places = kind === "places", items = kind === "items", shelf = SHELVES[kind], query = shelf.query;
  pageTitle(shelf.title);
  const box = $("#profile");
  let lore;
  try { loadLore.reset(); lore = await loadLore(); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== kind) return;
  renderPartyList();
  const draft = takeDraft("note");
  if (draft && draft.target) { state[query] = ""; state.noteTopic = ""; }     // so its card shows
  const notes = lore.notes.filter((n) => shelfOf(n) === kind);
  const slot = el("div"), list = el("div", { class: "rule-list" }), chips = el("div", { class: "cat-row" });
  // the chips: the notes' topics; on Items, who has them
  const chipOf = items ? (n) => (n.holder ? n.holder.who : "") : (n) => n.topic, picked = items ? "itemHolder" : "noteTopic";
  const topics = places ? [] : [...new Set(notes.map(chipOf).filter(Boolean))].sort();
  if (!topics.includes(state[picked])) state[picked] = "";
  const fill = () => {
    const words = state[query].toLowerCase().split(/\s+/).filter(Boolean);
    chips.replaceChildren(...["", ...topics].map((t) => el("button", { class: "cat-chip" + (state[picked] === t ? " on" : ""), type: "button",
      "aria-pressed": String(state[picked] === t), onclick: () => { state[picked] = t; fill(); } }, t || (items ? "Everyone's" : "All"))));
    const shown = notes.filter((n) => (!state[picked] || chipOf(n) === state[picked]) && (!items || !state.itemGot || n.got === state.itemGot)
      && words.every((w) => `${n.title} ${n.text} ${n.kind || ""} ${n.holder ? n.holder.who : ""}`.toLowerCase().includes(w)));
    if (NOTE_ORDER[state.noteSort]) shown.sort(NOTE_ORDER[state.noteSort]);     // else newest first, as they come
    list.replaceChildren(...(shown.length ? shown.map(noteCard) : [el("p", { class: "muted note", text: notes.length
      ? `No ${shelf.one} matches that.`
      : places ? "No places yet. Add the first one: a town, a temple, a road the party took."
      : items ? "No items yet. Add the first one: a sword with a name, a key, a letter the party carries."
      : "No notes yet. Write the first one: a faction you met, a legend someone told, something that happened." })]));
  };
  const write = async (from = null) => {
    if (slot.firstChild) return;
    slot.append(await suggestForm({ kind: "note", look: shelf.look, draft: from,
      title: kind === "lore" ? (reviewer() ? "Write a lore note" : "Write a lore note for review")
        : reviewer() ? `Add ${places ? "a place" : "an item"}` : `Add ${places ? "a place" : "an item"} for review`,
      onCancel: () => slot.replaceChildren(), onDone: (note) => { state.loreNote = note; renderLoreNotes(); } }));
  };
  const search = el("input", { type: "search", class: "rule-search-input", value: state[query], dir: "auto",
    "aria-label": `Search the ${shelf.one}s`, placeholder: items ? "Search the items, or who has them…" : `Search the ${shelf.one}s…` });
  search.addEventListener("input", () => { state[query] = search.value; fill(); });
  fill();
  const finder = places ? lore.places : items ? lore.items : null;
  box.replaceChildren(el("div", { class: "profile-inner" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: shelf.title }),
      places ? el("p", { class: "muted", text: "Where the party has been or heard of, and what they know of each place: found in the sessions, or written by the players and checked by an admin or the DM. Both chats answer from them." })
        : items ? el("p", { class: "muted", text: "What the party has found, been given, used or lost: what each is, how it looks, and who has it now. Found in the sessions, or written by the players and checked by an admin or the DM. Both chats answer from them." })
        : el("p", { class: "muted" }, "Factions, legends and events worth remembering, written by the players and checked by an admin or the DM. Both chats answer from them. Places and items have ",
          el("a", { href: "#places" }, "pages"), " ", el("a", { href: "#items" }, "of their own"), ".")),
    takeLoreNote(),
    el("div", { class: "rule-tools" }, el("div", { class: "rule-search" }, search),
      items ? el("fieldset", { class: "segmented", "aria-label": "Bought or found" }, ITEM_GOT.map(([value, label]) =>
        el("label", {}, el("input", { type: "radio", name: "item-got", value, checked: state.itemGot === value,
          onchange: () => { state.itemGot = value; fill(); } }), el("span", { text: label })))) : null,
      notes.length > 1 ? toolPick("Sort", kind === "lore" ? NOTE_SORTS : PLACE_SORTS, state.noteSort, (v) => { state.noteSort = v; keepSort("notes", v); fill(); }) : null,
      el("button", { class: "btn", type: "button", onclick: () => write() }, places ? "Add a place" : items ? "Add an item" : "Write a note")),
    slot,
    topics.length > 1 ? chips : null,
    list,
    // finding them is the DM's and editors' job, after the list everyone came for
    finder && finder.can_find ? placeFindBox(finder, kind) : null,
    finder && finder.can_find ? removedNamesBox(kind, renderLoreNotes) : null));
  if (draft && draft.target) {
    const card = list.querySelector(`[data-note="${CSS.escape(draft.target)}"]`);
    if (card) { card.suggest(draft); card.scrollIntoView({ block: "start" }); }
  } else if (draft) write(draft);
  else if (state.openNote) { state.openNote = false; write(); }
}

const NOTE_SORTS = [["newest", "Newest"], ["updated", "Last updated"], ["title", "Title"]];
const PLACE_SORTS = [["newest", "Newest"], ["updated", "Last updated"], ["title", "Name"], ["described", "Most described"]];
const NOTE_ORDER = {
  described: (a, b) => byDetail(a, b) || a.title.localeCompare(b.title),
  updated: (a, b) => (b.updated || "").localeCompare(a.updated || ""),
  title: (a, b) => a.title.localeCompare(b.title),
};

function noteCard(note) {
  const meta = [note.by ? `from ${note.by}` : "found in the sessions", note.added];
  if (note.edited_by) meta.push(`changed by ${note.edited_by}`);
  const place = isPlace(note), item = isItem(note), seen = note.seen || [], one = place ? "place" : item ? "item" : "note";
  const finder = (place || item) && Boolean(state.lore && state.lore[place ? "places" : "items"] && state.lore[place ? "places" : "items"].can_find);
  const card = el("article", { class: "rule-card note-card", "data-note": note.note });
  card.suggest = async (draft = null) => {
    if (card.querySelector(".suggest-form")) return;
    let form = null;
    form = await suggestForm({ kind: "note", look: place ? AS_PLACE : item ? AS_ITEM : null, target: note.note, now: note, only: ["text"], draft,
      title: `${reviewer() ? "Change" : "Suggest a change to"} this ${one}`,
      onCancel: () => form.remove(), onDone: (n) => { state.loreNote = n; renderLoreNotes(); } });
    card.append(form);
  };
  const actions = [
    el("button", { type: "button", onclick: () => askFresh(`${note.title}: what do we know about it?`) }, "Ask about this"),
    el("button", { type: "button", onclick: () => card.suggest() }, reviewer() ? "Change it" : "Suggest a change")];
  if (finder && state.lore.notes.filter((n) => n.topic === note.topic).length > 1) {
    actions.push(el("button", { type: "button", onclick: () => samePlace(card, note) }, `Same ${one} as…`));
  }
  if (place || item) {
    actions.push(el("button", { type: "button", onclick: () => navigate(`connections/${place ? "place" : "item"}:${note.note}`) }, "Connections"));
  }
  const found = (place || item) && seen.length > 0;
  if (item && finder) {        // bought or found: the AI's guess, or nobody's yet, set right here
    for (const got of note.got ? [note.got === "bought" ? "found" : "bought"] : ["bought", "found"]) {
      actions.push(el("button", { type: "button", onclick: async () => {
        try { await api(`/api/lore/notes/${encodeURIComponent(note.note)}/got`, jsonBody("PUT", { got })); state.loreNote = { text: `${note.title}: ${got}.` }; }
        catch (e) { state.loreNote = { text: e.message, error: true }; }
        loadLore.reset(); renderLoreNotes();
      } }, `Mark it ${got}`));
    }
  }
  if (can("delete_notes") || (finder && note.found)) {
    // a place or item found in the sessions is remembered as not one there, so reading them again doesn't bring it back
    actions.push(confirmButton(el("button", { type: "button", text: found ? `Not ${place ? "a place" : "an item"}` : "Delete" }), found ? "Take it off" : "Delete it", async () => {
      try { await api(`/api/lore/notes/${encodeURIComponent(note.note)}`, { method: "DELETE" }); state.loreNote = { text: found ? `${note.title} is off the ${place ? "Places" : "Items"} page.` : "Deleted." }; }
      catch (e) { state.loreNote = { text: `Could not delete: ${e.message}`, error: true }; }
      loadLore.reset(); loadFocusOptions.reset(); loadMaps.reset();     // its pins came off the maps
      renderLoreNotes();
    }));
  }
  const been = seen.some((m) => m.been);
  const about = [note.kind, place && found ? (been ? "the party has been there" : "heard of, not visited yet") : "",
    item && note.got ? note.got : "", item && note.holder ? hasIt(note.holder.who) : "",
    note.detail >= DETAILED ? "described in detail" : ""].filter(Boolean).join(" · ");
  card.append(...[
    place || item ? null : el("div", { class: "rule-head" }, el("span", { class: "rule-kind house", text: note.topic || "Other" })),
    el("h3", { dir: "auto", text: note.title }),
    about || (note.aliases && note.aliases.length)
      ? el("p", { class: "place-about muted small", dir: "auto" }, about, note.aliases && note.aliases.length ? `${about ? " · " : ""}also written ${note.aliases.join(", ")}` : "")
      : null,
    note.text ? el("p", { class: "rule-text", dir: "auto", text: note.text }) : null,
    (place || item) && seen.some((m) => m.looks) ? el("div", { class: "place-looks" }, el("h4", { text: "How it looks" }), looksList(seen, false)) : null,
    place ? placeMaps(note) : null,
    place ? placeRoutes(note) : null,
    found ? placeMoments(note, seen) : null,
    el("div", { class: "rule-foot" }, el("span", { class: "rule-meta", text: meta.join(", ") }), el("span", { class: "rule-actions" }, actions)),
  ].filter(Boolean));
  return card;
}

// Where a place is on the maps: each pin opens its map there; a place with a map of its own links it too.
function placeMaps(note) {
  const on = note.maps || [];
  if (!on.length && !note.own_map) return null;
  const links = on.map((x) => el("a", { href: `#maps/${x.map}/${x.pin}`, text: x.name }));
  return el("p", { class: "place-maps small" },
    on.length ? ["On the map: ", ...links.flatMap((a, i) => (i ? [", ", a] : [a]))] : null,
    note.own_map ? [on.length ? " · " : "", el("a", { href: `#maps/${note.own_map}` }, "Its own map")] : null);
}

// How far a place is from the others: "Klifra · half a day". Those with "Edit the travel times" add,
// change and remove them; a route goes both ways, so it shows on both places' cards.
function routeText(r) { return [[r.time, r.distance].filter(Boolean).join(", "), r.how].filter(Boolean).join(" "); }

function placeRoutes(note) {
  const R = state.lore && state.lore.routes, routes = note.routes || [], edit = Boolean(R && R.can_edit);
  if (!routes.length && !edit) return null;
  const titles = new Map(state.lore.notes.filter(isPlace).map((n) => [n.note, n.title]));
  const box = el("div", { class: "place-routes" });
  const changed = (text) => { state.loreNote = { text }; loadLore.reset(); loadMaps.reset(); renderLoreNotes(); };
  const open = (other) => (e) => { e.preventDefault(); state.placeQuery = titles.get(other) || ""; renderLoreNotes(); };
  const draw = () => box.replaceChildren(...[
    routes.length ? el("h4", { text: "Travel times" }) : null,
    routes.length ? el("ul", { class: "route-list" }, routes.map((r) => el("li", {},
      el("a", { href: "#places", dir: "auto", onclick: open(r.other) }, titles.get(r.other) || r.other),
      el("span", { class: "route-time", text: routeText(r) }),
      r.note ? el("span", { class: "muted small", dir: "auto", text: r.note }) : null,
      edit ? el("span", { class: "route-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => box.replaceChildren(routeForm(note, r, titles, changed, draw)) }, "Change"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Remove" }), "Remove it", async () => {
          try { await api(`/api/routes/${r.id}`, { method: "DELETE" }); changed(`The way to ${titles.get(r.other)} is off.`); }
          catch (e) { state.loreNote = { text: e.message, error: true }; renderLoreNotes(); }
        })) : null))) : null,
    edit ? el("button", { class: "link-btn route-add", type: "button",
      onclick: () => box.replaceChildren(routeForm(note, null, titles, changed, draw)) }, routes.length ? "Add another" : "Add how far it is from another place") : null,
  ].filter(Boolean));
  draw();
  return box;
}

function routeForm(note, r, titles, changed, back) {
  const others = [...titles].filter(([id]) => id !== note.note).sort((a, b) => a[1].localeCompare(b[1]));
  const to = el("select", { "aria-label": "To which place" }, el("option", { value: "", text: "Choose a place…" }),
    others.map(([id, title]) => el("option", { value: id, text: title, selected: r && r.other === id })));
  const time = el("input", { type: "text", maxlength: 60, placeholder: "half a day, 2 days", value: r ? r.time : "", "aria-label": "How long" });
  const distance = el("input", { type: "text", maxlength: 60, placeholder: "30 miles", value: r ? r.distance || "" : "", "aria-label": "How far" });
  const list = `route-how-${note.note}`;
  const how = el("input", { type: "text", maxlength: 40, list, placeholder: "on foot, by boat…", value: r ? r.how : "", "aria-label": "How they travel" });
  const what = el("input", { type: "text", maxlength: 300, placeholder: "A note: the river road, dangerous at night…", value: r ? r.note : "", "aria-label": "A note" });
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
  const form = el("form", { class: "route-form" },
    el("label", { class: "field" }, el("span", { text: `From ${note.title} to` }), to),
    el("label", { class: "field" }, el("span", { text: "How long" }), time),
    el("label", { class: "field" }, el("span", { text: "How far" }), distance),
    el("label", { class: "field" }, el("span", { text: "How" }), how,
      el("datalist", { id: list }, ((state.lore.routes || {}).how || []).map((h) => el("option", { value: h })))),
    el("label", { class: "field wide" }, el("span", { text: "Note" }), what),
    el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: back }, "Cancel"), said));
  form.addEventListener("submit", async (e) => {
    e.preventDefault();
    if (!to.value) { said.textContent = "Choose the other place."; return to.focus(); }
    if (!time.value.trim() && !distance.value.trim()) { said.textContent = 'Say how long or how far: "half a day", "30 miles".'; return time.focus(); }
    save.disabled = true;
    const body = { from: note.note, to: to.value, time: time.value, distance: distance.value, how: how.value, note: what.value };
    try {
      await api(r ? `/api/routes/${r.id}` : "/api/routes", jsonBody(r ? "PUT" : "POST", body));
      changed(`${note.title} to ${titles.get(to.value)}: ${routeText(body)}.`);
    } catch (err) { said.textContent = err.message; save.disabled = false; }
  });
  setTimeout(() => (r ? time : to).focus(), 0);
  return form;
}

// Where a place comes up in the sessions, as on an NPC's page; folded away, so the list stays short.
function placeMoments(note, seen) {
  const groups = new Map();
  for (const m of seen) groups.set(m.session_title, [...(groups.get(m.session_title) || []), m]);
  return el("details", { class: "place-moments" },
    el("summary", {}, `In the sessions · ${plural(seen.length, "moment")}`),
    [...groups].map(([title, items]) => el("div", { class: "moment-group" }, el("h4", { text: title }),
      el("ol", { class: "moments" }, items.map((m) => el("li", {},
        el("span", { class: "clock" + (m.notes ? " from-notes" : ""), text: momentWhen(m) }),
        el("div", { class: "moment-body" },
          m.what ? el("p", { dir: "auto", text: m.what }) : null,
          m.holder ? el("p", { class: "muted small", dir: "auto", text: hasIt(m.holder) }) : null,
          m.quote ? el("blockquote", { class: "rule-quote", dir: "auto", text: m.quote }) : null,
          el("div", { class: "moment-actions" }, momentLink(m, note.title)))))))));
}

// One place (or item) found under two names: this one goes into the one chosen, moments, spellings and all.
function samePlace(card, note) {
  if (card.querySelector(".same-place")) return;
  const one = isItem(note) ? "item" : "place";
  const others = state.lore.notes.filter((n) => n.topic === note.topic && n.note !== note.note).sort((a, b) => a.title.localeCompare(b.title));
  const into = el("select", { "aria-label": `Which ${one} ${note.title} really is` },
    el("option", { value: "" }, `Choose the same ${one}…`), others.map((n) => el("option", { value: n.note }, n.title)));
  const go = el("button", { class: "btn btn-primary", type: "button", disabled: true }, "Merge them");
  const said = el("span", { class: "form-note", role: "status" });
  into.addEventListener("change", () => {
    go.disabled = !into.value;
    const other = others.find((n) => n.note === into.value);
    said.textContent = other ? `${note.title} becomes another spelling of ${other.title}, with its moments and what was written.` : "";
  });
  const box = el("div", { class: "same-place form-actions" }, into, go,
    el("button", { class: "btn", type: "button", onclick: () => box.remove() }, "Cancel"), said);
  go.addEventListener("click", async () => {
    go.disabled = true;
    try {
      await api(`/api/lore/notes/${encodeURIComponent(note.note)}/merge`, jsonBody("POST", { into: into.value }));
      state.loreNote = { text: `Merged ${note.title} into ${others.find((n) => n.note === into.value).title}.` };
    } catch (e) { state.loreNote = { text: `Could not merge: ${e.message}`, error: true }; }
    loadLore.reset(); loadFocusOptions.reset(); loadMaps.reset();     // its pins now stand for the place kept
    renderLoreNotes();
  });
  card.append(box);
  into.focus();
}

// Finding places (or items) in the sessions, like the NPCs: one LLM call per part of a session.
const FIND_WORDS = {
  places: { one: "place", button: "Find the places in them",
    about: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down every place the party goes to or hears of, with the moments it comes up and how it looks. Places written by hand get those moments too, and keep what was written." },
  items: { one: "item", button: "Find the items in them",
    about: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down every item the party finds, buys, is given, uses or loses: what it is, whether it was bought or found, how it looks, who has it, and how fully the DM describes it. Items written by hand get those moments too, and keep what was written." },
};

function placeFindBox(data, what = "places") {
  const x = data.extraction || {}, unread = data.sessions - data.sessions_read, w = FIND_WORDS[what];
  const box = el("div", { class: "extract-box", id: "place-find" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.new || 0, `new ${w.one}`)} so far` }));
    pollPlaceFind(what);
    return box;
  }
  box.append(el("div", { class: "extract-line" }, el("span", { class: "dot" + (unread ? "" : " ok") }),
    !data.sessions ? "No sessions to read yet." : unread ? `${plural(unread, "session")} not read for ${what} yet.` : `Every session has been read for ${what}.`));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  else if (x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.new || 0, `new ${w.one}`)}.` }));
  if (unread) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, w.button);
    start.addEventListener("click", () => confirmPlaceFind(start, what));
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: w.about }));
  return box;
}

// It spends the day's LLM calls, so say how many first.
async function confirmPlaceFind(button, what = "places") {
  button.disabled = true;
  let plan;
  try { plan = await api(`/api/${what}/find`, jsonBody("POST", { dry_run: true })); }
  catch (e) { button.disabled = false; button.after(el("p", { class: "note error", text: e.message })); return; }
  const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
  button.parentNode.replaceWith(el("div", { class: "form-actions" }, go,
    el("button", { class: "btn", type: "button", onclick: () => renderLoreNotes() }, "Cancel"),
    el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` })));
  go.addEventListener("click", async () => {
    go.disabled = true;
    try { await api(`/api/${what}/find`, jsonBody("POST", {})); }
    catch (e) { state.loreNote = { text: e.message, error: true }; }
    renderLoreNotes();
  });
}

let placeFindTimer = null;
function pollPlaceFind(what = "places") {
  clearTimeout(placeFindTimer);
  placeFindTimer = setTimeout(async () => {
    let x;
    try { x = await api(`/api/${what}/find`); } catch (e) { pollPlaceFind(what); return; }
    const here = state.view.kind === what;
    if (x.running) {
      if (here && $("#place-find") && state.lore && state.lore[what]) {
        state.lore[what].extraction = x;
        $("#place-find").replaceWith(placeFindBox(state.lore[what], what));
      } else pollPlaceFind(what);
    } else if (here) renderLoreNotes();        // what it found, and how far it got
  }, 3000);
}

/* ------------------------------------------------------------ connections */
// The links between the party, the NPCs, the places and the items (rag/links.py), drawn as a graph,
// like Obsidian's: the things float apart, each link pulls its two together, so what belongs together
// gathers by itself. Hovering one lights its links and fades the rest; a tap opens its card. Its own
// small physics on a canvas, so there is nothing to download, and a list of every link under it for
// the keyboard and screen readers.

const loadLinks = once(async () => (state.links = await api("/api/links")));
const LINK_KINDS = [["pc", "The party"], ["npc", "NPCs"], ["place", "Places"], ["item", "Items"]];
const THING_KIND = { pc: "One of the party", npc: "NPC", place: "Place", item: "Item" };

// a thing's own page: a character's, an NPC's, or its card on Places or Items
function openNode(n) {
  if (n.kind === "pc") return navigate(n.id);
  if (n.kind === "npc") return navigate(`npcs/${n.id}`);
  if (n.kind === "place") { state.placeQuery = n.name; return navigate("places"); }
  state.itemQuery = n.name; state.itemHolder = ""; navigate("items");
}

function graphColors() {
  const s = getComputedStyle(document.documentElement), v = (name) => s.getPropertyValue(name).trim();
  return { pc: v("--brass"), npc: v("--accent"), place: v("--ok"), item: v("--mist"), boss: v("--ember"),
    ink: v("--ink"), faint: v("--ink-3"), rule: v("--rule"), halo: v("--surface"), hot: v("--ember"), font: v("--font-ui") };
}

// The graph in `host`: data {nodes: [{ref, kind, name, rank}], links: [{from, to, says, found, kept}]}.
// opts: focus (a ref, lit from the start), onPick(node or null), label. Returns {pick(ref), fit()}.
function forceGraph(host, data, opts = {}) {
  const canvas = el("canvas", { class: "graph-canvas", tabindex: "0", role: "img",
    "aria-label": opts.label || "The links between things, drawn as a graph. The list below has them all." });
  host.replaceChildren(canvas);
  const ctx = canvas.getContext("2d");
  const N = data.nodes.map((n, i) => ({ ...n, i, x: 0, y: 0, vx: 0, vy: 0, deg: 0, fx: null, fy: null }));
  const byRef = new Map(N.map((n) => [n.ref, n]));
  const L = data.links.filter((k) => byRef.has(k.from) && byRef.has(k.to)).map((k) => ({ ...k, a: byRef.get(k.from), b: byRef.get(k.to) }));
  const near = new Map(N.map((n) => [n.ref, new Set()]));
  for (const e of L) { e.a.deg++; e.b.deg++; near.get(e.a.ref).add(e.b.ref); near.get(e.b.ref).add(e.a.ref); }
  // a spiral to start from, the most linked in the middle (the focus first), so it settles the same way each time
  const first = (n) => (n.ref === opts.focus ? -1 : -n.deg);
  [...N].sort((p, q) => first(p) - first(q)).forEach((n, j) => { const r = 14 * Math.sqrt(j), t = j * 2.39996; n.x = r * Math.cos(t); n.y = r * Math.sin(t); });
  const radius = (n) => (n.kind === "pc" ? 9 : 5) + Math.min(9, Math.sqrt(n.deg) * 1.7) + (n.rank === "boss" ? 3 : n.rank ? 1.5 : 0);
  const famous = new Set([...N].sort((p, q) => q.deg - p.deg).slice(0, Math.max(6, Math.round(N.length * 0.08))).filter((n) => n.deg).map((n) => n.ref));
  const faces = new Map();      // the party's portraits, drawn in their circles once loaded
  for (const n of N) {
    if (n.kind !== "pc" || !n.portrait) continue;
    const img = new Image();
    img.onload = () => { faces.set(n.ref, img); redraw(); };
    img.src = sizedImage(n.portrait, 96);
  }

  // follow: the view keeps the whole drawing in sight as it settles, until someone moves it themselves
  let alpha = 1, target = 0, k = 1, tx = 0, ty = 0, w = 0, h = 0, running = false, fitted = false, follow = true;
  let hover = null, picked = opts.focus ? byRef.get(opts.focus) || null : null;
  const CELL = 110, REPEL = 1400, LONG = 70, SPRING = 0.07, PULL = 0.015, KEEP = 0.6;
  const tick = () => {
    // things near each other push apart: by a grid, so a thousand of them stay quick
    const grid = new Map();
    for (const n of N) {
      const key = `${Math.floor(n.x / CELL)},${Math.floor(n.y / CELL)}`;
      if (!grid.has(key)) grid.set(key, []);
      grid.get(key).push(n);
    }
    for (const n of N) {
      const cx = Math.floor(n.x / CELL), cy = Math.floor(n.y / CELL);
      for (let gx = cx - 1; gx <= cx + 1; gx++) for (let gy = cy - 1; gy <= cy + 1; gy++) {
        for (const m of grid.get(`${gx},${gy}`) || []) {
          if (m.i <= n.i) continue;
          let dx = n.x - m.x, dy = n.y - m.y, d2 = dx * dx + dy * dy;
          if (d2 > CELL * CELL) continue;
          if (d2 < 1) { dx = Math.random() - 0.5; dy = Math.random() - 0.5; d2 = 1; }
          const f = (REPEL * alpha) / (d2 * Math.sqrt(d2));
          n.vx += dx * f; n.vy += dy * f; m.vx -= dx * f; m.vy -= dy * f;
        }
      }
    }
    // each link pulls its two to a set length; the less linked end moves more
    for (const e of L) {
      const dx = e.b.x - e.a.x, dy = e.b.y - e.a.y, d = Math.hypot(dx, dy) || 1, f = ((d - LONG) / d) * SPRING * alpha;
      const share = e.b.deg / (e.a.deg + e.b.deg);
      e.a.vx += dx * f * share; e.a.vy += dy * f * share; e.b.vx -= dx * f * (1 - share); e.b.vy -= dy * f * (1 - share);
    }
    for (const n of N) {
      n.vx -= n.x * PULL * alpha; n.vy -= n.y * PULL * alpha;       // and all of it stays near the middle
      if (n.fx != null) { n.x = n.fx; n.y = n.fy; n.vx = n.vy = 0; continue; }
      n.vx = Math.max(-40, Math.min(40, n.vx * KEEP)); n.vy = Math.max(-40, Math.min(40, n.vy * KEEP));
      n.x += n.vx; n.y += n.vy;
    }
    alpha += (target - alpha) * 0.025;
  };

  const fit = (ease = 1) => {
    if (!N.length || !w) return;
    const xs = N.map((n) => n.x), ys = N.map((n) => n.y);
    const [x0, x1, y0, y1] = [Math.min(...xs), Math.max(...xs), Math.min(...ys), Math.max(...ys)];
    const k2 = Math.max(0.15, Math.min(2.2, (w - 60) / (x1 - x0 + 60), (h - 60) / (y1 - y0 + 60)));
    k += (k2 - k) * ease;
    tx += (-((x0 + x1) / 2) * k - tx) * ease; ty += (-((y0 + y1) / 2) * k - ty) * ease;
    fitted = true;
  };

  const draw = () => {
    if (!w || !canvas.isConnected) return;
    const c = graphColors(), dpr = window.devicePixelRatio || 1;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    ctx.translate(w / 2 + tx, h / 2 + ty);
    ctx.scale(k, k);
    const lit = hover || picked, around = lit ? near.get(lit.ref) : null;
    const shown = (n) => !lit || n === lit || around.has(n.ref);
    const line = 1 / Math.sqrt(k);
    // the links; those of the thing lit on top, with an arrow and what they say
    const hot = [];
    for (const e of L) {
      if (lit && (e.a === lit || e.b === lit)) { hot.push(e); continue; }
      ctx.globalAlpha = lit ? 0.18 : 0.75;
      ctx.strokeStyle = c.faint;
      ctx.lineWidth = 1.1 * line;
      ctx.setLineDash(e.found && !e.kept ? [4 * line, 3 * line] : []);       // found by the AI, nobody checked it yet
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
    }
    ctx.globalAlpha = 1;
    for (const e of hot) {
      ctx.strokeStyle = c.hot; ctx.fillStyle = c.hot; ctx.lineWidth = 2 * line;
      ctx.setLineDash(e.found && !e.kept ? [5 * line, 3 * line] : []);
      ctx.beginPath(); ctx.moveTo(e.a.x, e.a.y); ctx.lineTo(e.b.x, e.b.y); ctx.stroke();
      const d = Math.hypot(e.b.x - e.a.x, e.b.y - e.a.y) || 1, ux = (e.b.x - e.a.x) / d, uy = (e.b.y - e.a.y) / d;
      const tipX = e.b.x - ux * (radius(e.b) + 2), tipY = e.b.y - uy * (radius(e.b) + 2), s = 7 * line;
      ctx.setLineDash([]);
      ctx.beginPath(); ctx.moveTo(tipX, tipY); ctx.lineTo(tipX - ux * s - uy * s * 0.6, tipY - uy * s + ux * s * 0.6);
      ctx.lineTo(tipX - ux * s + uy * s * 0.6, tipY - uy * s - ux * s * 0.6); ctx.closePath(); ctx.fill();
    }
    ctx.setLineDash([]);
    // the things
    for (const n of N) {
      const r = radius(n);
      ctx.globalAlpha = shown(n) ? 1 : 0.2;
      ctx.beginPath(); ctx.arc(n.x, n.y, r, 0, Math.PI * 2);
      ctx.fillStyle = c[n.kind] || c.faint; ctx.fill();
      const face = faces.get(n.ref);
      if (face) {
        ctx.save(); ctx.beginPath(); ctx.arc(n.x, n.y, r - 1.5, 0, Math.PI * 2); ctx.clip();
        ctx.drawImage(face, n.x - r, n.y - r, r * 2, r * 2); ctx.restore();
      }
      if (n.rank) { ctx.strokeStyle = c.boss; ctx.lineWidth = (n.rank === "boss" ? 3 : 2) * line; ctx.beginPath(); ctx.arc(n.x, n.y, r + 2.5 * line, 0, Math.PI * 2); ctx.stroke(); }
      if (n === picked) { ctx.strokeStyle = c.ink; ctx.lineWidth = 2 * line; ctx.beginPath(); ctx.arc(n.x, n.y, r + 5 * line, 0, Math.PI * 2); ctx.stroke(); }
    }
    // names: the most linked, the party, and what's lit; all of them once close enough
    const size = 12 / k;
    ctx.font = `500 ${size}px ${c.font}`;
    ctx.textAlign = "center"; ctx.textBaseline = "top";
    ctx.lineJoin = "round";
    for (const n of N) {
      if (!(k > 1.3 || n.kind === "pc" || famous.has(n.ref) || (lit && shown(n)))) continue;
      if (lit && !shown(n)) continue;
      ctx.globalAlpha = 1;
      const y = n.y + radius(n) + 3 / k;
      ctx.strokeStyle = c.halo; ctx.lineWidth = 3.5 / k; ctx.strokeText(n.name, n.x, y);
      ctx.fillStyle = c.ink; ctx.fillText(n.name, n.x, y);
    }
    // what the lit links say, at their middles
    ctx.font = `italic 500 ${11 / k}px ${c.font}`; ctx.textBaseline = "middle";
    for (const e of hot) {
      const mx = (e.a.x + e.b.x) / 2, my = (e.a.y + e.b.y) / 2;
      ctx.strokeStyle = c.halo; ctx.lineWidth = 3.5 / k; ctx.strokeText(e.says, mx, my);
      ctx.fillStyle = c.hot; ctx.fillText(e.says, mx, my);
    }
    ctx.globalAlpha = 1;
  };

  const loop = () => {
    if (!canvas.isConnected) { running = false; sizer.disconnect(); return; }
    tick(); tick();                 // two steps a frame: it settles in a couple of seconds
    if (!fitted) fit();
    else if (follow) fit(0.15);
    draw();
    if (alpha > 0.004 || target) requestAnimationFrame(loop); else running = false;
  };
  const go = (a = 0.3) => { alpha = Math.max(alpha, a); if (!running) { running = true; requestAnimationFrame(loop); } };
  let pending = false;
  const redraw = () => { if (running || pending) return; pending = true; requestAnimationFrame(() => { pending = false; draw(); }); };

  const sizer = new ResizeObserver(() => {
    const dpr = window.devicePixelRatio || 1;
    w = host.clientWidth; h = host.clientHeight;
    canvas.width = Math.round(w * dpr); canvas.height = Math.round(h * dpr);
    canvas.style.width = `${w}px`; canvas.style.height = `${h}px`;
    if (!fitted) fit();
    redraw();
  });
  sizer.observe(host);

  // -- looking around: drag a thing to move it, the rest to pan; scroll or pinch to zoom
  const at = (e) => { const r = canvas.getBoundingClientRect(); return [e.clientX - r.left, e.clientY - r.top]; };
  const toGraph = ([px, py]) => [(px - w / 2 - tx) / k, (py - h / 2 - ty) / k];
  const hit = (p) => {
    const [x, y] = toGraph(p);
    let best = null, bd = Infinity;
    for (const n of N) { const d = Math.hypot(n.x - x, n.y - y); if (d < radius(n) + 6 / k && d < bd) { best = n; bd = d; } }
    return best;
  };
  const zoomAt = ([px, py], factor) => {
    follow = false;
    const [gx, gy] = toGraph([px, py]);
    k = Math.max(0.1, Math.min(6, k * factor));
    tx = px - w / 2 - gx * k; ty = py - h / 2 - gy * k;
    redraw();
  };
  const pointers = new Map();
  let gesture = null;
  canvas.addEventListener("pointerdown", (e) => {
    canvas.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, at(e));
    if (pointers.size === 1) {
      const n = hit(at(e));
      gesture = { start: at(e), moved: 0, node: n, tx, ty };
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      gesture = { pinch: true, d: Math.hypot(a[0] - b[0], a[1] - b[1]) || 1, k, mid: [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2], moved: Infinity };
      if (gesture.node) gesture.node.fx = null;
    }
  });
  canvas.addEventListener("pointermove", (e) => {
    const p = at(e);
    if (!pointers.size && e.pointerType === "mouse") {          // hovering lights a thing's links
      const n = hit(p);
      if (n !== hover) { hover = n; canvas.style.cursor = n ? "pointer" : "grab"; redraw(); }
      return;
    }
    if (!pointers.has(e.pointerId) || !gesture) return;
    pointers.set(e.pointerId, p);
    if (gesture.pinch) {
      if (pointers.size < 2) return;
      const [a, b] = [...pointers.values()], d = Math.hypot(a[0] - b[0], a[1] - b[1]);
      zoomAt(gesture.mid, (gesture.k * d) / gesture.d / k);
      return;
    }
    gesture.moved = Math.max(gesture.moved, Math.hypot(p[0] - gesture.start[0], p[1] - gesture.start[1]));
    if (gesture.moved < 4) return;
    if (gesture.node) {             // a thing dragged: it stays where it's put while held, the rest follow
      const [x, y] = toGraph(p);
      gesture.node.fx = x; gesture.node.fy = y; target = 0.25; follow = false; go(0.25);
      return;
    }
    tx = gesture.tx + p[0] - gesture.start[0]; ty = gesture.ty + p[1] - gesture.start[1];
    follow = false;
    canvas.style.cursor = "grabbing";
    redraw();
  });
  const end = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    const g = gesture;
    if (pointers.size) { if (g && g.pinch) gesture = null; return; }
    gesture = null; target = 0;
    canvas.style.cursor = hover ? "pointer" : "grab";
    if (!g || g.pinch || e.type === "pointercancel") return;
    if (g.node) { g.node.fx = g.node.fy = null; if (g.moved >= 4) return; }
    if (g.moved >= 4) return;
    pick(g.node ? g.node.ref : null);
  };
  canvas.addEventListener("pointerup", end);
  canvas.addEventListener("pointercancel", end);
  canvas.addEventListener("pointerleave", () => { if (hover) { hover = null; redraw(); } });
  canvas.addEventListener("dblclick", (e) => { const n = hit(at(e)); if (n && opts.onOpen) opts.onOpen(n); });
  canvas.addEventListener("wheel", (e) => { e.preventDefault(); zoomAt(at(e), Math.exp(-e.deltaY * 0.0015)); }, { passive: false });
  canvas.addEventListener("keydown", (e) => {
    const step = { ArrowLeft: [40, 0], ArrowRight: [-40, 0], ArrowUp: [0, 40], ArrowDown: [0, -40] }[e.key];
    if (step) { tx += step[0]; ty += step[1]; follow = false; redraw(); e.preventDefault(); }
    else if (e.key === "+" || e.key === "=") { zoomAt([w / 2, h / 2], 1.25); e.preventDefault(); }
    else if (e.key === "-") { zoomAt([w / 2, h / 2], 0.8); e.preventDefault(); }
  });

  const pick = (ref) => {
    picked = ref ? byRef.get(ref) || null : null;
    redraw();
    if (opts.onPick) opts.onPick(picked);
  };
  if (calm()) { for (let i = 0; i < 300; i++) tick(); alpha = 0; fitted = false; redraw(); }
  else { for (let i = 0; i < 60; i++) tick(); go(alpha); }
  return { pick, fit: () => { follow = true; fit(); redraw(); }, zoom: (f) => zoomAt([w / 2, h / 2], f) };
}

// What a graph shows: every thing, or those `steps` links from one; only some kinds; only what the
// party knew by a session; only links someone checked; and, unless asked, nothing without a link.
function graphPart(data, f) {
  const asOf = f.asOf === "" ? Infinity : Number(f.asOf);
  let links = data.links.filter((k) => k.first <= asOf && (!f.checked || !k.found || k.kept));
  const kinds = new Set(f.kinds);
  let nodes = data.nodes.filter((n) => kinds.has(n.kind) && n.first <= asOf);
  let keep = new Set(nodes.map((n) => n.ref));
  links = links.filter((k) => keep.has(k.from) && keep.has(k.to));
  if (f.focus && keep.has(f.focus)) {
    const near = new Map();
    for (const k of links) {
      if (!near.has(k.from)) near.set(k.from, new Set());
      if (!near.has(k.to)) near.set(k.to, new Set());
      near.get(k.from).add(k.to); near.get(k.to).add(k.from);
    }
    let seen = new Set([f.focus]), edge = new Set([f.focus]);
    for (let s = 0; s < f.steps; s++) {
      edge = new Set([...edge].flatMap((r) => [...(near.get(r) || [])]).filter((r) => !seen.has(r)));
      edge.forEach((r) => seen.add(r));
    }
    keep = seen;
    links = links.filter((k) => keep.has(k.from) && keep.has(k.to));
  }
  const linked = new Set(links.flatMap((k) => [k.from, k.to]));
  nodes = nodes.filter((n) => keep.has(n.ref) && (f.lonely || linked.has(n.ref) || n.ref === f.focus));
  return { nodes, links };
}

// "Kael carries the iron key · Session 3", for a thing's card and the list.
function linkLine(k, names, from = null) {
  const other = from && k.from !== from;
  const when = [...new Set(k.seen.map((s) => s.session_title).filter(Boolean))];
  return { text: other ? `${names.get(k.from)} ${k.says} ${names.get(from)}` : `${names.get(k.from)} ${k.says} ${names.get(k.to)}`,
    when: when.length ? when.slice(0, 3).join(", ") + (when.length > 3 ? ` and ${when.length - 3} more` : "")
      : k.party ? "the party" : k.by ? `added by ${k.by}` : "" };
}

async function renderConnections(focus = "") {
  pageTitle("Connections");
  const box = $("#profile");
  if (!box.querySelector(".connections-page")) box.replaceChildren(el("div", { class: "profile-inner" }, el("p", { class: "muted", text: "Drawing the connections…" })));
  let data;
  try { [data] = await Promise.all([loadLinks(), loadParty().catch(() => null)]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "connections") return;
  const portraits = new Map(((state.party && state.party.characters) || []).map((c) => [`pc:${c.id}`, c.portrait]));
  data.nodes.forEach((n) => { if (portraits.get(n.ref)) n.portrait = portraits.get(n.ref); });
  const names = new Map(data.nodes.map((n) => [n.ref, n.name])), byRef = new Map(data.nodes.map((n) => [n.ref, n]));
  const f = state.graph || (state.graph = { kinds: LINK_KINDS.map(([k]) => k), steps: 2, asOf: "", checked: false, lonely: false, focus: "" });
  if (focus !== undefined && focus !== null) f.focus = byRef.has(focus) ? focus : "";
  const redraw = () => renderConnections(f.focus);
  const changed = (text, error = false) => { state.loreNote = { text, error }; loadLinks.reset(); redraw(); };

  // -- what to show
  const list = `graph-names`;
  const find = el("input", { type: "search", list, placeholder: "Start from…", dir: "auto", "aria-label": "Start from one of them",
    value: f.focus ? names.get(f.focus) : "" });
  const pickByName = () => {
    const v = find.value.trim().toLowerCase(), n = data.nodes.find((x) => x.name.toLowerCase() === v);
    if (n) { f.focus = n.ref; history.replaceState(null, "", `#connections/${n.ref}`); redraw(); }
    else if (!v && f.focus) { f.focus = ""; history.replaceState(null, "", "#connections"); redraw(); }
  };
  find.addEventListener("change", pickByName);
  find.addEventListener("search", pickByName);
  const kinds = el("fieldset", { class: "graph-kinds", "aria-label": "What to show" }, LINK_KINDS.map(([k, label]) =>
    el("label", { class: `graph-kind ${k}` }, el("input", { type: "checkbox", checked: f.kinds.includes(k),
      onchange: (e) => { f.kinds = e.target.checked ? [...f.kinds, k] : f.kinds.filter((x) => x !== k); redraw(); } }),
      el("i", { "aria-hidden": "true" }), label)));
  const steps = f.focus ? toolPick("Steps", [["2", "Two steps"], ["1", "One step"], ["3", "Three steps"], ["9", "Everything joined"]], String(f.steps),
    (v) => { f.steps = Number(v); redraw(); }) : null;
  const asOf = data.sessions.length ? toolPick("As of", [["", "Every session"], ...data.sessions.map((s, i) => [String(i), s.title])], f.asOf,
    (v) => { f.asOf = v; redraw(); }) : null;
  const toggles = el("div", { class: "graph-toggles" },
    el("label", {}, el("input", { type: "checkbox", checked: f.checked, onchange: (e) => { f.checked = e.target.checked; redraw(); } }), "Only links someone checked"),
    el("label", {}, el("input", { type: "checkbox", checked: f.lonely, onchange: (e) => { f.lonely = e.target.checked; redraw(); } }), "Show things with no links"));

  const part = graphPart(data, f);
  const stage = el("div", { class: "graph-stage" });
  const card = el("aside", { class: "graph-card", "aria-live": "polite" });
  const cardFor = (n) => {
    if (!n) {
      card.replaceChildren(el("p", { class: "muted small", text: part.links.length
        ? "Tap a dot to see its links; drag one to move it; drag the rest, scroll or pinch to look around. Double-click a dot to open its page."
        : "" }));
      card.hidden = !part.links.length;
      return;
    }
    const mine = data.links.filter((k) => k.from === n.ref || k.to === n.ref);
    card.hidden = false;
    card.replaceChildren(
      el("div", { class: "graph-card-head" },
        el("span", { class: `graph-dot ${n.kind}`, "aria-hidden": "true" }),
        el("div", {}, el("h3", { dir: "auto", text: n.name }),
          el("p", { class: "muted small", text: [n.rank ? rankName(n.rank) : THING_KIND[n.kind], n.about].filter(Boolean).join(" · ") })),
        el("button", { class: "link-btn", type: "button", "aria-label": "Close", onclick: () => graph.pick(null) }, "Close")),
      el("div", { class: "form-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: () => openNode(n) }, "Open its page"),
        f.focus === n.ref ? null : el("button", { class: "btn", type: "button", onclick: () => { f.focus = n.ref; history.replaceState(null, "", `#connections/${n.ref}`); redraw(); } }, "Start from it"),
        el("button", { class: "btn", type: "button", onclick: () => askFresh(`${n.name}: who and what are they linked to, and how?`) }, "Ask about it")),
      mine.length ? el("ul", { class: "graph-links" }, mine.map((k) => linkItem(k, n.ref))) : el("p", { class: "muted small", text: "No links yet." }),
      data.can_edit ? addLinkForm(n) : null);
  };
  // one link, with what the DM and editors can do to it
  const linkItem = (k, from) => {
    const said = linkLine(k, names, from);
    const li = el("li", { class: k.found && !k.kept ? "unchecked" : "" },
      el("span", { dir: "auto", text: said.text }), said.when ? el("span", { class: "muted small", text: ` · ${said.when}` }) : null,
      k.found && !k.kept ? el("span", { class: "chip small", text: "not checked yet" }) : null);
    if (k.seen.length && k.seen[0].what) li.append(el("p", { class: "muted small", dir: "auto", text: k.seen[0].what }));
    if (data.can_edit && !k.party) {        // the party's own come from party.toml, not a session
      const act = async (call, text) => { try { await call(); changed(text); } catch (e) { changed(e.message, true); } };
      li.append(el("span", { class: "link-acts" },
        k.found && !k.kept ? el("button", { class: "link-btn", type: "button", onclick: () => act(() => api(`/api/links/${k.id}`, jsonBody("PUT", { kept: true })), `Kept: ${said.text}.`) }, "It's right") : null,
        el("button", { class: "link-btn", type: "button", onclick: () => {
          const says = el("input", { type: "text", maxlength: 40, value: k.says, "aria-label": "What the link says" });
          const form = el("form", { class: "link-edit" }, el("span", { text: names.get(k.from) }), says, el("span", { text: names.get(k.to) }),
            el("button", { class: "btn btn-primary", type: "submit" }, "Save"),
            el("button", { class: "btn", type: "button", onclick: () => form.replaceWith(li) }, "Cancel"));
          form.addEventListener("submit", (e) => { e.preventDefault(); act(() => api(`/api/links/${k.id}`, jsonBody("PUT", { says: says.value })), `Changed: ${names.get(k.from)} ${says.value.trim()} ${names.get(k.to)}.`); });
          li.replaceWith(form); says.select();
        } }, "Change"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Take it off" }), "Take it off",
          () => act(() => api(`/api/links/${k.id}`, { method: "DELETE" }), `Off: ${said.text}. Reading the sessions again won't bring it back.`))));
    }
    return li;
  };
  const addLinkForm = (n) => {
    const says = el("input", { type: "text", maxlength: 40, placeholder: "carries, guards, serves…", "aria-label": `What ${n.name}'s link says` });
    const to = el("input", { type: "text", list, placeholder: "Who or what", dir: "auto", "aria-label": "Linked to" });
    const said = el("span", { class: "form-note", role: "status" });
    const form = el("form", { class: "link-add" }, el("h4", { text: `Add a link from ${n.name}` }),
      el("div", { class: "link-add-row" }, says, to, el("button", { class: "btn", type: "submit" }, "Add")), said);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      const other = data.nodes.find((x) => x.name.toLowerCase() === to.value.trim().toLowerCase());
      if (!other) { said.textContent = "Choose who or what from the list."; return to.focus(); }
      if (!says.value.trim()) { said.textContent = 'Say what the link is: "carries", "guards".'; return says.focus(); }
      try { await api("/api/links", jsonBody("POST", { from: n.ref, to: other.ref, says: says.value })); changed(`Added: ${n.name} ${says.value.trim()} ${other.name}.`); }
      catch (err) { said.textContent = err.message; }
    });
    return form;
  };

  // -- the whole list, for the keyboard and for reading
  const listed = el("details", { class: "graph-list" },
    el("summary", {}, `All the links shown, as a list (${part.links.length})`),
    el("ul", { class: "graph-links" }, [...part.links].sort((a, b) => names.get(a.from).localeCompare(names.get(b.from))).map((k) => linkItem(k, null))));

  const legend = el("p", { class: "graph-legend muted small" }, LINK_KINDS.map(([k, label]) => el("span", {}, el("i", { class: `graph-dot ${k}`, "aria-hidden": "true" }), label)),
    el("span", {}, el("i", { class: "graph-dot boss", "aria-hidden": "true" }), "A boss"),
    el("span", {}, el("i", { class: "graph-dash", "aria-hidden": "true" }), "Found by the AI, not checked yet"));
  const none = !data.links.length;
  box.replaceChildren(el("div", { class: "profile-inner connections-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Connections" }),
      el("p", { class: "muted", text: "Who carries, guards, serves or belongs to what: the party, the NPCs, the places and the items, and how they're linked, read from the sessions. Each line says how, and in which session." })),
    takeLoreNote(),
    el("div", { class: "rule-tools graph-tools" }, el("div", { class: "rule-search" }, find), steps, asOf,
      f.focus ? el("button", { class: "btn", type: "button", onclick: () => { f.focus = ""; history.replaceState(null, "", "#connections"); redraw(); } }, "Show everything") : null),
    el("datalist", { id: list }, data.nodes.map((n) => el("option", { value: n.name, label: THING_KIND[n.kind] }))),
    el("div", { class: "graph-filters" }, kinds, toggles),
    none ? el("p", { class: "muted note", text: data.can_edit
      ? "No links yet. Find them in the sessions below: the language model reads each session for who carries, guards, serves or belongs to what, between the NPCs, places and items already found."
      : "No links yet. The DM or an editor finds them in the sessions." })
      : part.nodes.length ? el("div", { class: "graph-wrap" }, stage, card) : el("p", { class: "muted note", text: "Nothing to show with these choices." }),
    none ? null : legend,
    none ? null : listed,
    data.can_edit ? linkFindBox(data) : null,
    data.can_edit && data.removed ? removedLinksBox(data.removed, redraw) : null));
  if (!part.nodes.length || none) return;
  const graph = forceGraph(stage, part, { focus: f.focus, onPick: cardFor, onOpen: openNode });
  cardFor(f.focus ? byRef.get(f.focus) : null);
}

// A thing's links on its own page, with a small graph around it (one step), and a way to the whole.
function linksSection(ref, name) {
  const section = el("section", { class: "npc-links" }, el("h3", { class: "section-label" }, "Connections"));
  loadLinks().then((data) => {
    const mine = data.links.filter((k) => k.from === ref || k.to === ref);
    const names = new Map(data.nodes.map((n) => [n.ref, n.name]));
    if (!mine.length) {
      section.append(el("p", { class: "muted note" }, `No links for ${name} yet. `, el("a", { href: `#connections/${ref}` }, "The connections"), " show what's found."));
      return;
    }
    const stage = el("div", { class: "graph-stage small" });
    section.append(stage,
      el("ul", { class: "graph-links" }, mine.map((k) => {
        const said = linkLine(k, names, ref);
        return el("li", {}, el("span", { dir: "auto", text: said.text }), said.when ? el("span", { class: "muted small", text: ` · ${said.when}` }) : null);
      })),
      el("p", {}, el("a", { href: `#connections/${ref}` }, "See them in the connections")));
    const portraits = new Map(((state.party && state.party.characters) || []).map((c) => [`pc:${c.id}`, c.portrait]));
    const part = graphPart(data, { kinds: LINK_KINDS.map(([k]) => k), steps: 1, asOf: "", checked: false, lonely: false, focus: ref });
    part.nodes = part.nodes.map((n) => (portraits.get(n.ref) ? { ...n, portrait: portraits.get(n.ref) } : n));
    forceGraph(stage, part, { focus: ref, onOpen: openNode, onPick: (n) => { if (n && n.ref !== ref) openNode(n); },
      label: `${name}'s links, drawn as a graph. The list below has them.` });
  }).catch(() => section.append(el("p", { class: "muted small", text: "The connections couldn't be read." })));
  return section;
}

// Finding the links: one LLM call per part of a session, as for the items; say how many first.
function linkFindBox(data) {
  const x = data.extraction || {}, unread = data.sessions_all - data.sessions_read;
  const box = el("div", { class: "extract-box", id: "link-find" });
  if (x.running) {
    const pct = x.calls ? Math.round((100 * (x.calls_done || 0)) / x.calls) : 0;
    box.append(
      el("div", { class: "extract-line" }, el("span", { class: "dot busy" }),
        `Reading ${x.session || "the sessions"}${x.batch ? `, part ${x.batch} of ${x.batches}` : ""}…`),
      el("div", { class: "progress", role: "progressbar", "aria-valuenow": pct, "aria-valuemin": 0, "aria-valuemax": 100 }, el("i", { style: `width:${pct}%` })),
      el("div", { class: "muted small", text: `${x.calls_done || 0} of ${plural(x.calls || 0, "call")} done · ${plural(x.new || 0, "new link")} so far` }));
    pollLinkFind();
    return box;
  }
  box.append(el("div", { class: "extract-line" }, el("span", { class: "dot" + (unread ? "" : " ok") }),
    !data.sessions_all ? "No sessions to read yet." : unread ? `${plural(unread, "session")} not read for links yet.` : "Every session has been read for links."));
  if (x.error) box.append(el("p", { class: "note error", text: x.error }));
  else if (x.finished) box.append(el("p", { class: "note", text: `The last run finished at ${x.finished} and found ${plural(x.new || 0, "new link")}.` }));
  if (unread) {
    const start = el("button", { class: "btn btn-primary", type: "button" }, "Find the links in them");
    start.addEventListener("click", async () => {
      start.disabled = true;
      let plan;
      try { plan = await api("/api/links/find", jsonBody("POST", { dry_run: true })); }
      catch (e) { start.disabled = false; start.after(el("p", { class: "note error", text: e.message })); return; }
      const go = el("button", { class: "btn btn-primary", type: "button" }, `Start: ${plural(plan.calls, "call")}`);
      start.parentNode.replaceWith(el("div", { class: "form-actions" }, go,
        el("button", { class: "btn", type: "button", onclick: () => renderConnections(state.graph && state.graph.focus) }, "Cancel"),
        el("span", { class: "form-note", text: `${plural(plan.sessions, "session")}. Answers come from ${(state.status && state.status.llm) || "the language model"}.` })));
      go.addEventListener("click", async () => {
        go.disabled = true;
        try { await api("/api/links/find", jsonBody("POST", {})); }
        catch (e) { state.loreNote = { text: e.message, error: true }; }
        loadLinks.reset();
        renderConnections(state.graph && state.graph.focus);
      });
    });
    box.append(el("div", { class: "form-actions" }, start));
  }
  box.append(el("p", { class: "muted small", text: "The language model reads each session in parts, one call per part, its notes first, then its transcript, and writes down how the party, the NPCs, the places and the items already found are linked: who carries, guards, rules, serves or belongs to what, with the moment it comes up. Best after finding the NPCs, places and items. A link you took off, or changed, isn't brought back." }));
  return box;
}

let linkFindTimer = null;
function pollLinkFind() {
  clearTimeout(linkFindTimer);
  linkFindTimer = setTimeout(async () => {
    let x;
    try { x = await api("/api/links/find"); } catch (e) { pollLinkFind(); return; }
    if (state.view.kind !== "connections") return;
    if (x.running && state.links) { state.links.extraction = x; const b = $("#link-find"); if (b) b.replaceWith(linkFindBox(state.links)); else pollLinkFind(); }
    else if (!x.running) { loadLinks.reset(); renderConnections(state.graph && state.graph.focus); }
  }, 3000);
}

function removedLinksBox(count, redraw) {
  const box = el("details", { class: "removed-box" }, el("summary", {}, `Links taken off (${count})`));
  box.addEventListener("toggle", async () => {
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    let r;
    try { r = await api("/api/links/removed"); } catch (e) { box.append(el("p", { class: "note error", text: e.message })); return; }
    box.append(el("p", { class: "muted small", text: "Reading the sessions again doesn't bring these back. Let one back, and the next reading may find it again." }),
      el("ul", { class: "removed-list" }, r.removed.map((x) => el("li", {},
        el("span", { dir: "auto", text: `${x.from_name} ${x.says} ${x.to_name}` }), el("span", { class: "muted small", text: ` · ${x.date}${x.by ? `, by ${x.by}` : ""}` }),
        el("button", { class: "link-btn", type: "button", onclick: async () => {
          try { await api(`/api/links/removed/${x.n}`, jsonBody("POST", { from: x.from, to: x.to })); state.loreNote = { text: `${x.from_name} ${x.says} ${x.to_name} may be found again.` }; }
          catch (e) { state.loreNote = { text: e.message, error: true }; }
          loadLinks.reset(); redraw();
        } }, "Let it back")))));
  });
  return box;
}

// The names taken off the NPCs, places or items: reading any session again leaves them off.
function removedNamesBox(what, redraw) {
  const label = { npcs: "NPCs", places: "places", items: "items" }[what];
  const box = el("details", { class: "removed-box" }, el("summary", {}, `Names taken off the ${label}`));
  box.addEventListener("toggle", async () => {
    if (!box.open || box.dataset.loaded) return;
    box.dataset.loaded = "1";
    let r;
    try { r = await api(`/api/lore/removed/${what}`); } catch (e) { box.append(el("p", { class: "note error", text: e.message })); return; }
    if (!r.removed.length) { box.append(el("p", { class: "muted small", text: "None yet." })); return; }
    box.append(el("p", { class: "muted small", text: "Reading the sessions again, any of them, doesn't bring these back, under any of their spellings. Let one back, and the next reading may find it again." }),
      el("ul", { class: "removed-list" }, r.removed.map((x) => el("li", {},
        el("bdi", { text: x.name }), x.aliases && x.aliases.length ? el("span", { class: "muted small", dir: "auto", text: ` (${x.aliases.join(", ")})` }) : null,
        el("span", { class: "muted small", text: ` · ${x.character ? "one of the party, " : ""}${x.date || ""}${x.by ? `, by ${x.by}` : ""}` }),
        el("button", { class: "link-btn", type: "button", onclick: async () => {
          try { await api(`/api/lore/removed/${what}/${x.n}`, jsonBody("POST", { name: x.name })); state.loreNote = { text: `${x.name} may be found again.` }; }
          catch (e) { state.loreNote = { text: e.message, error: true }; }
          redraw();
        } }, "Let it back")))));
  });
  return box;
}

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

/* ------------------------------------------------------------ suggestions */

const KIND_PLURAL = { character: "Characters", npc: "NPCs", note: "Lore notes" };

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
    review ? null : el("p", { class: "muted small", text: "To suggest a change, use the pencil beside any part of a character's page, “Suggest a change” on an NPC's page, or a note's own button under Lore notes." })));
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
    : s.fields.topic === "Place" || placeNote(s.target) ? "#places" : s.fields.topic === "Item" || itemNote(s.target) ? "#items" : "#lore";
  const name = s.target ? s.target_name : `New ${KIND_NAME[s.kind].toLowerCase()}: ${s.target_name}`;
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

/* ----------------------------------------------------------------- what's new */
// What changed since your last visit (the site remembers it for each login): new sessions,
// NPCs, places, comics, level-ups and accepted suggestions, each opening its page.

async function loadNews() {
  try { state.news = await api("/api/news"); } catch (e) { state.news = null; }
}

function newsRoom() {
  const N = state.news;
  if (!N || !N.groups.length) return null;
  const when = N.since ? new Date(N.since * 1000).toLocaleDateString(undefined, { weekday: "long", day: "numeric", month: "long" }) : "";
  const seen = el("button", { class: "link-btn", type: "button", onclick: async () => {
    try { state.news = await api("/api/news/seen", { method: "POST" }); fillHome(); } catch (e) {}
  } }, "Seen them");
  return room(when ? `New since ${when}` : "What's new", seen,
    el("div", { class: "news-groups" }, N.groups.map((g) => el("div", { class: "news-group" },
      el("h4", { text: g.total > g.items.length ? `${g.label} (${g.total})` : g.label }),
      el("ul", { class: "news-list" }, g.items.map((it) => el("li", {},
        el("a", { href: it.href, dir: "auto", onclick: () => { if (it.query) state.placeQuery = it.query; } }, it.title),
        it.sub ? el("span", { class: "muted small", dir: "auto", text: ` ${it.sub.length > 90 ? `${it.sub.slice(0, 89)}…` : it.sub}` }) : null)))))),
    "wide news-room");
}

/* ----------------------------------------------------------------- page lines */
// As you open a page, your own character may say one of the lines put up for it (Picture and
// voice): at most once a page every few minutes, never over another sound, and never on the
// first page of a visit, where the greeting is. On another character's page they speak to
// them, and that character answers with a line of theirs for you, if they have one.

const LINE_GAP = 4 * 60 * 1000, LINE_KEY = "lorekeeper.lines", ANSWER_PAUSE = 450;

// The page a line is for (rag/art.py PAGES): yours, someone else's ("to:thalion"), or the kind of page
function lineKey(view) {
  const me = state.status && state.status.user;
  if (view.kind === "character") return me && me.character === view.id ? "mine" : `to:${view.id}`;
  return { lore: "places", book: "rules" }[view.kind] || view.kind;
}

// One recording, stopped by Escape or by leaving the page; true once it has played to the end
function playLine(url, started = () => {}) {
  return new Promise((resolve) => {
    const audio = sound.track(new Audio(url));
    audio.volume = soundLevel();
    const hush = (e) => { if (e.key === "Escape") audio.pause(); };
    const leave = () => audio.pause();
    const done = () => {                                      // (at the end, "pause" comes just before "ended")
      document.removeEventListener("keydown", hush);
      window.removeEventListener("hashchange", leave);
      resolve(audio.ended);
    };
    document.addEventListener("keydown", hush);
    window.addEventListener("hashchange", leave);
    for (const end of ["ended", "pause", "error"]) audio.addEventListener(end, done, { once: true });
    audio.play().then(started, () => resolve(false));
  });
}

async function pageLine(page) {
  if (!window.sound || !sound.get().lines || soundLevel() === 0 || sound.busy()) return;
  let kept = {};
  try { kept = JSON.parse(localStorage.getItem(LINE_KEY)) || {}; } catch (e) {}
  const mine = kept[page] || {};
  if (Date.now() - (mine.at || 0) < LINE_GAP) return;
  let line, answer;
  try {
    ({ line, answer } = await api(`/api/lines/${encodeURIComponent(page)}?last=${encodeURIComponent(mine.last || "")}`
      + `&answer_last=${encodeURIComponent(mine.answer || "")}`));
  } catch (e) { return; }
  if (!line) return;
  await new Promise((ok) => setTimeout(ok, 700));          // the page first, then the voice
  if (lineKey(state.view) !== page || sound.busy()) return;
  const played = () => {                                     // a line the browser held back doesn't count
    kept[page] = { at: Date.now(), last: line.id, answer: answer ? answer.id : mine.answer || "" };
    try { localStorage.setItem(LINE_KEY, JSON.stringify(kept)); } catch (e) {}
  };
  if (!(await playLine(line.url, played)) || !answer) return;
  await new Promise((ok) => setTimeout(ok, ANSWER_PAUSE));  // a breath, then they answer
  if (lineKey(state.view) !== page || sound.busy()) return;
  playLine(answer.url);
}

/* ----------------------------------------------------------------- recaps */
// "Previously on...": the AI's recap of each session, read in the DM's voice. Home shows the
// last one; #recaps shows them all, oldest first, as the story so far. The voice is made the
// first time someone presses play, and kept; an edit has it read again.

const loadRecaps = once(async () => (state.recaps = await api("/api/recaps")));

function recapRoom() {
  const R = state.recaps;
  if (!R || (!R.recaps.length && !(R.can_edit && R.missing))) return null;
  const last = R.recaps[R.recaps.length - 1];
  return room(last ? `Previously, on ${partyName()}…` : "Previously on…",
    R.recaps.length > 1 ? el("a", { class: "room-link", href: "#recaps" }, "The story so far") : null,
    last ? recapCard(last, { home: true }) : recapWriter(R), "wide recap-room");
}

// One recap: what happened, where they stopped, what's still open; play, and for the DM, Edit.
function recapCard(r, { home = false } = {}) {
  const R = state.recaps;
  const card = el("article", { class: "recap", id: `recap-${r.session}` });
  const draw = () => card.replaceChildren(...[      // replaceChildren() would write a null out as "null"
    home ? null : el("h3", {}, el("a", { href: `#sessions/${encodeURIComponent(r.session)}`, text: r.title })),
    home ? el("div", { class: "recap-of muted small", text: r.title }) : null,
    el("p", { class: "recap-happened", text: r.happened }),
    r.stopped ? el("p", { class: "recap-stopped" }, el("b", { text: "Where we stopped: " }), r.stopped) : null,
    r.open && r.open.length ? el("div", { class: "recap-open" }, el("b", { text: "Still open" }),
      el("ul", {}, r.open.map((o) => el("li", { text: o })))) : null,
    el("div", { class: "form-actions recap-actions" },
      sound.get().recaps ? recapPlay(r) : null,
      R && R.can_edit ? el("button", { class: "link-btn", type: "button", onclick: () => card.replaceChildren(recapEditor(r, draw)) }, "Edit") : null,
      r.edited_by ? el("span", { class: "muted small", text: `Corrected by ${r.edited_by}` }) : null)].filter(Boolean));
  draw();
  return card;
}

// Play: the DM's voice reads it, made the first time anyone presses play (a minute or so), then kept.
function recapPlay(r) {
  const button = el("button", { class: "voice-btn", type: "button", "aria-pressed": "false" },
    el("span", { class: "voice-icon", html: SPEAKER }), el("span", { class: "voice-label", text: "Play" }));
  const said = el("span", { class: "muted small", role: "status" });
  const label = (t) => { button.querySelector(".voice-label").textContent = t; };
  let audio = null;
  const play = () => {
    if (soundLevel() === 0) { said.textContent = "Sound is off: turn it up under Sound, in the menu at the top right."; return; }
    audio = audio || sound.track(new Audio(r.audio));
    audio.volume = soundLevel();
    audio.onended = () => { label("Play"); button.setAttribute("aria-pressed", "false"); };
    audio.play().then(() => { label("Stop"); button.setAttribute("aria-pressed", "true"); said.textContent = ""; },
      () => { said.textContent = "Press Play again to hear it."; });
  };
  const wait = async () => {
    for (let n = 0; n < 120; n++) {
      await new Promise((ok) => setTimeout(ok, 3000));
      if (!button.isConnected) return;
      let now;
      try { now = await api(`/api/recaps/${encodeURIComponent(r.session)}`); } catch (e) { continue; }
      if (now.audio) { r.audio = now.audio; button.disabled = false; label("Play"); return play(); }
      if (!now.voicing) { button.disabled = false; label("Play"); said.textContent = now.voice_error || "The voice couldn't read it."; return; }
    }
  };
  button.addEventListener("click", async () => {
    if (audio && !audio.paused) { audio.pause(); audio.currentTime = 0; label("Play"); button.setAttribute("aria-pressed", "false"); return; }
    if (r.audio) return play();
    button.disabled = true;
    label("The DM is reading it…");
    said.textContent = "The first time takes a minute or so; after that it's kept.";
    try {
      const now = await api(`/api/recaps/${encodeURIComponent(r.session)}/voice`, { method: "POST" });
      if (now.audio) { r.audio = now.audio; button.disabled = false; return play(); }
      wait();
    } catch (e) { button.disabled = false; label("Play"); said.textContent = e.message; }
  });
  return el("span", { class: "recap-play" }, button, said);
}

function recapEditor(r, back) {
  const happened = el("textarea", { rows: 5, maxlength: 1500, "aria-label": "What happened" });
  happened.value = r.happened;
  const stopped = el("textarea", { rows: 2, maxlength: 500, "aria-label": "Where they stopped" });
  stopped.value = r.stopped || "";
  const open = el("textarea", { rows: 4, "aria-label": "Still open, one a line" });
  open.value = (r.open || []).join("\n");
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      const now = await api(`/api/recaps/${encodeURIComponent(r.session)}`, jsonBody("PUT",
        { happened: happened.value, stopped: stopped.value, open: open.value.split("\n").map((x) => x.trim()).filter(Boolean) }));
      Object.assign(r, now);
      back();
    } catch (e) { said.textContent = e.message; save.disabled = false; }
  });
  return el("div", { class: "recap-editor" },
    el("label", { class: "field" }, el("span", { text: "What happened" }), happened),
    el("label", { class: "field" }, el("span", { text: "Where they stopped" }), stopped),
    el("label", { class: "field" }, el("span", { text: "Still open (one a line)" }), open),
    el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: back }, "Cancel"), said),
    el("p", { class: "muted small", text: "Saved, it goes up at once, and the DM's voice reads it again the next time someone presses play." }));
}

// The DM's button for the recaps not written yet (scribe update writes them too).
function recapWriter(R) {
  const said = el("p", { class: "form-note", role: "status" });
  const job = R.writing;
  if (job.running) {
    said.textContent = `Writing the recaps: ${job.done} of ${job.total}…`;
    if (!state.recapPoll) {
      state.recapPoll = setTimeout(async () => {
        state.recapPoll = null;
        try { state.recaps = await api("/api/recaps"); } catch (e) { return; }
        if (state.view.kind === "home") fillHome(); else if (state.view.kind === "recaps") renderRecaps(state.view.id);
      }, 4000);
    }
  } else if (job.errors && job.errors.length) said.textContent = `Not written: ${job.errors.join("; ")}`;
  const go = !job.running && R.missing ? el("button", { class: "btn", type: "button", onclick: async () => {
    try { state.recaps = await api("/api/recaps/write", { method: "POST" }); fillHome(); renderRecapsIfOpen(); }
    catch (e) { said.textContent = e.message; }
  } }, `Write ${R.missing === 1 ? "the recap" : `${R.missing} recaps`} not written yet`) : null;
  return el("div", { class: "recap-writer" },
    R.missing ? el("p", { class: "muted small", text: `${plural(R.missing, "session")} without a recap. scribe update writes them too.` }) : null,
    go, said);
}

function renderRecapsIfOpen() { if (state.view.kind === "recaps") renderRecaps(state.view.id); }

async function renderRecaps(id) {
  pageTitle("The story so far");
  const box = $("#profile");
  let R;
  try { loadRecaps.reset(); R = await loadRecaps(); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "recaps") return;
  box.replaceChildren(el("div", { class: "profile-inner recaps-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: "Chronicle" }),
      el("h2", { text: "The story so far" }),
      el("p", { class: "muted", text: "Each session's Previously on…, oldest first, written by the AI from the transcript." })),
    R.recaps.length ? el("ol", { class: "recap-list" }, R.recaps.map((r) => el("li", {}, recapCard(r))))
      : el("p", { class: "muted note", text: "No recaps yet." }),
    R.can_edit ? recapWriter(R) : null));
  const at = id && document.getElementById(`recap-${id}`);
  if (at) { at.scrollIntoView({ block: "start" }); lightUp(at); }
}

// On a session's card: its recap, a click away.
function sessionRecap(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  const r = state.recaps && state.recaps.recaps.find((x) => (x.parts || [x.session]).some((p) => keys.has(p)));
  return r ? el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Recap" }),
    el("p", { class: "session-npcs" }, `${r.happened.split(/(?<=[.!?])\s/)[0]} `, el("a", { href: `#recaps/${encodeURIComponent(r.session)}`, text: "Read it all" }))) : null;
}

/* ----------------------------------------------------------------- levels */
// Classes and levels: read once from the sheets, then milestones. Home has the party's level and,
// for the DM, "Level up the party"; each character's page has their line and its history; a
// session's card says who levelled up in it.

const loadLevels = once(async () => (state.levels = await api("/api/levels")));

function takeLevels(r) {
  state.levels = r;
  for (const c of (state.party ? state.party.characters : [])) c.levels = r.characters[c.id] || null;
  renderPartyList();
}

const levelOf = (c) => (state.levels && state.levels.characters[c.id]) || c.levels || null;
const sessionLabel = (key) => {
  const d = state.sessions && chronicle().find((x) => (x.parts || [x]).some((p) => sessionKey(p) === key));
  return d ? sessionHeading(d) : key;
};

// Home: the party's level, and the DM's box to raise it.
function levelsRoom() {
  const L = state.levels;
  if (!L) return null;
  const level = L.party_level;
  const missing = L.with_sheet.filter((id) => !L.characters[id]);
  if (!level && !L.can_level) return null;
  const last = L.history[0];
  const body = el("div", { class: "levels-room" },
    level ? el("p", { class: "party-level" }, el("span", { class: "big", text: level }), el("span", { text: "Party level" })) : null,
    level ? el("ul", { class: "level-list" }, mains().map((c) => {
      const x = L.characters[c.id];
      return el("li", {}, el("a", { href: `#${c.id}`, text: c.name }), el("span", { class: "muted", text: x ? x.text : "no level yet" }));
    })) : el("p", { class: "room-empty", text: "Nobody's level is known yet." }),
    last ? el("p", { class: "muted small", text: `Last level-up: ${sessionLabel(last.session)}, ${longDate(last.when)}.` }) : null,
    L.can_level ? levelTools(L, missing) : null);
  return room("Levels", null, body);
}

function levelTools(L, missing) {
  const said = el("p", { class: "form-note", role: "status" });
  const slot = el("div", {});
  const job = L.reading;
  if (job.running) {
    said.textContent = `Reading the sheets: ${job.done} of ${job.total}…`;
    if (!state.levelPoll) {
      state.levelPoll = setTimeout(async () => {
        state.levelPoll = null;
        try { takeLevels(await api("/api/levels")); } catch (e) { return; }
        fillHome();
      }, 2500);
    }
  } else if (job.total) {
    said.textContent = `Read ${plural(job.found, "level")} from the sheets.` + (job.errors.length ? ` Not read: ${job.errors.join("; ")}.` : "");
  }
  const read = missing.length && !job.running ? el("button", { class: "btn", type: "button", onclick: async () => {
    try { takeLevels(await api("/api/levels/read", jsonBody("POST", {}))); fillHome(); }
    catch (e) { said.textContent = e.message; }
  } }, `Read ${missing.length === 1 ? "a level" : `${missing.length} levels`} from the sheets`) : null;
  const up = Object.keys(L.characters).length ? el("button", { class: "btn btn-primary", type: "button",
    onclick: () => slot.replaceChildren(levelUpForm(L, () => slot.replaceChildren())) }, "Level up the party") : null;
  const last = L.history[0];
  const undo = last ? confirmButton(el("button", { class: "link-btn", type: "button" }, "Undo the last level-up"), "Undo it", async () => {
    try { takeLevels(await api(`/api/levels/undo/${last.id}`, { method: "POST" })); fillHome(); }
    catch (e) { said.textContent = e.message; }
  }) : null;
  return el("div", { class: "level-tools" }, el("div", { class: "form-actions" }, up, read, undo), said, slot);
}

// Each character with a level goes up one: in their class, another of theirs, or a new one; a subclass when they reach it.
function levelUpForm(L, close) {
  const sessions = state.sessions ? newestFirst(chronicle()) : [];
  const session = el("select", { "aria-label": "The session it happened in" },
    sessions.map((d) => el("option", { value: sessionKey(d) }, sessionHeading(d))));
  const rows = mains().concat(companions()).filter((c) => L.characters[c.id]).map((c) => {
    const x = L.characters[c.id];
    const pick = el("select", { "aria-label": `${c.name} goes up in` },
      x.classes.map((k) => el("option", { value: k.name }, `${k.name} ${k.level} → ${k.level + 1}`)),
      el("optgroup", { label: "A new class (multiclass)" },
        L.classes.filter((n) => !x.classes.some((k) => k.name === n)).map((n) => el("option", { value: n }, `${n} 1`))));
    const sub = el("input", { type: "text", maxlength: 60, dir: "auto", placeholder: "Subclass, if they get one now", "aria-label": `${c.name}'s new subclass` });
    const showSub = () => { const k = x.classes.find((y) => y.name === pick.value); sub.hidden = Boolean(k && k.subclass); };
    pick.addEventListener("change", showSub);
    showSub();
    const row = el("div", { class: "level-row" }, el("span", { class: "level-who" }, avatar(c, "sm"),
      el("span", {}, el("b", { text: c.name }), el("span", { class: "muted small", text: ` level ${x.level} → ${x.level + 1}` }))), pick, sub);
    row.value = () => ({ id: c.id, name: pick.value, subclass: sub.hidden ? "" : sub.value.trim() });
    return row;
  });
  const said = el("span", { class: "form-note", role: "status" });
  const go = el("button", { class: "btn btn-primary", type: "button" }, "Level up");
  go.addEventListener("click", async () => {
    if (!session.value) { said.textContent = "Choose the session first."; return; }
    go.disabled = true;
    const choices = Object.fromEntries(rows.map((r) => r.value()).map(({ id, ...v }) => [id, v]));
    try {
      takeLevels(await api("/api/levels/up", jsonBody("POST", { session: session.value, choices })));
      fillHome();
    } catch (e) { said.textContent = e.message; go.disabled = false; }
  });
  return el("div", { class: "level-up" },
    el("label", { class: "field" }, el("span", { text: "In the session" }), session),
    rows, el("div", { class: "form-actions" }, go, el("button", { class: "btn", type: "button", onclick: close }, "Cancel"), said));
}

// On a character's page: their classes, where each level came, and (for the DM) a correction.
function levelBlock(c) {
  const L = state.levels, x = levelOf(c);
  if (!x && !(L && L.can_level)) return null;
  const steps = L ? L.history.filter((h) => h.changes.some((ch) => ch.character === c.id)) : [];
  const box = el("section", { class: "level-block" });
  const draw = () => box.replaceChildren(
    el("div", { class: "level-head" },
      el("span", { class: "meet-label", text: "Level" }),
      x ? el("span", { class: "level-text" }, el("b", { text: `Level ${x.level}` }), ` · ${x.text}`) : el("span", { class: "muted", text: "Not known yet." }),
      L && L.can_level ? el("button", { class: "link-btn", type: "button", onclick: () => box.replaceChildren(levelEditor(c, x, draw)) }, x ? "Correct" : "Set it") : null),
    steps.length ? el("ol", { class: "level-steps" }, steps.map((h) => {
      const ch = h.changes.find((y) => y.character === c.id);
      return el("li", {}, el("span", { text: `Level ${ch.level}` }), ` · ${ch.class} ${ch.class_level}${ch.subclass ? ` (${ch.subclass})` : ""} · `,
        el("a", { href: `#sessions/${encodeURIComponent(h.session)}`, text: sessionLabel(h.session) }));
    })) : null);
  draw();
  return box;
}

function levelEditor(c, x, back) {
  const rows = (x ? x.classes : [{ name: "", subclass: "", level: 1 }]).map((k) => ({ ...k }));
  const list = el("div", { class: "level-edit" });
  const said = el("span", { class: "form-note", role: "status" });
  const draw = () => list.replaceChildren(...rows.map((k, n) => {
    const name = el("input", { type: "text", list: "class-names", maxlength: 60, value: k.name, placeholder: "Class", "aria-label": "Class" });
    const sub = el("input", { type: "text", maxlength: 60, dir: "auto", value: k.subclass, placeholder: "Subclass", "aria-label": "Subclass" });
    const level = el("input", { type: "number", min: 1, max: 20, value: k.level, "aria-label": "Level in it" });
    name.addEventListener("input", () => { k.name = name.value; });
    sub.addEventListener("input", () => { k.subclass = sub.value; });
    level.addEventListener("input", () => { k.level = Number(level.value) || 1; });
    return el("div", { class: "level-row" }, name, sub, level,
      el("button", { class: "link-btn", type: "button", onclick: () => { rows.splice(n, 1); draw(); } }, "Remove"));
  }), el("datalist", { id: "class-names" }, (state.levels ? state.levels.classes : []).map((n) => el("option", { value: n }))));
  draw();
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    try {
      takeLevels(await api(`/api/levels/${c.id}`, jsonBody("PUT", { classes: rows.filter((k) => k.name.trim()) })));
      x = levelOf(c);
      back();
      renderProfile(c.id);
    } catch (e) { said.textContent = e.message; }
  });
  return el("div", { class: "level-editor" }, el("span", { class: "meet-label", text: `${c.name}'s classes` }), list,
    el("div", { class: "form-actions" },
      el("button", { class: "btn", type: "button", onclick: () => { rows.push({ name: "", subclass: "", level: 1 }); draw(); } }, "Add a class"),
      save, el("button", { class: "btn", type: "button", onclick: back }, "Cancel"), said),
    el("p", { class: "muted small", text: "For a level read wrong from the sheet. To go up a level, use Level up the party on Home, so the session is kept." }));
}

// On a session's card: who levelled up in it.
function sessionLevels(d) {
  const keys = new Set((d.parts || [d]).map(sessionKey));
  const steps = state.levels ? state.levels.history.filter((h) => keys.has(h.session)) : [];
  if (!steps.length) return null;
  const names = new Map((state.party ? state.party.characters : []).map((c) => [c.id, c.name]));
  return el("div", { class: "session-row" }, el("span", { class: "meet-label", text: "Level up" }),
    el("p", { class: "session-npcs" }, steps.flatMap((h) => h.changes).flatMap((ch, i) => [i ? "; " : "",
      el("a", { href: `#${ch.character}`, text: names.get(ch.character) || ch.character }), ` reached level ${ch.level} (${ch.class} ${ch.class_level}${ch.subclass ? `, ${ch.subclass}` : ""})`])));
}

/* ----------------------------------------------------------------- search */
// One box for the whole site (Search in the top bar, or Ctrl+K): pages, glossary lines,
// session lines and rules with every word typed, at once and with no AI. Enter opens
// the first; the arrows move through them; "Ask the chat" sends the words there instead.

let searchSeq2 = 0, searchTimer = null, searchFrom = null;

function openSearch() {
  const pop = $("#search-pop"), input = $("#search-input");
  if (pop.hidden) {
    searchFrom = document.activeElement;
    pop.hidden = false;
    $("#open-search").setAttribute("aria-expanded", "true");
  }
  input.focus();
  input.select();
  if (input.value.trim().length >= 2 && !$("#search-results").firstChild) runSearch();
}

function closeSearch() {
  const pop = $("#search-pop");
  if (pop.hidden) return;
  pop.hidden = true;
  $("#open-search").setAttribute("aria-expanded", "false");
  if (searchFrom && searchFrom.isConnected) searchFrom.focus();
}

function searchHits() { return [...document.querySelectorAll("#search-results .search-hit")]; }

async function runSearch() {
  const q = $("#search-input").value.trim(), box = $("#search-results"), seq = ++searchSeq2;
  if (q.length < 2) { box.replaceChildren(el("p", { class: "search-empty", text: "Type a name, a place, a rule, or words someone said." })); return; }
  let res;
  try { res = await api(`/api/search?q=${encodeURIComponent(q)}`); }
  catch (e) { if (seq === searchSeq2) box.replaceChildren(el("p", { class: "search-empty error", text: e.message })); return; }
  if (seq !== searchSeq2) return;
  const go = (item) => () => {
    if (item.query && item.href === "#places") state.placeQuery = item.query;
    if (item.query && item.href === "#items") { state.itemQuery = item.query; state.itemHolder = ""; }
    if (item.query && item.href === "#lore") state.noteQuery = item.query;
    closeSearch();
  };
  const groups = res.groups.map((g) => el("section", { class: "search-group" },
    el("h3", {}, g.label, g.total > g.items.length ? el("span", { class: "muted", text: ` · ${g.items.length} of ${g.total}` }) : null),
    g.items.map((item) => g.kind === "session"
      ? el("div", { class: "search-session" },
          el("a", { class: "search-hit", href: item.href, onclick: go(item) },
            el("span", { class: "hit-title", dir: "auto", text: item.title }), el("span", { class: "hit-sub", text: item.sub })),
          item.lines.map((line) => el("button", { class: "search-hit search-line", type: "button",
            onclick: () => { closeSearch(); showMoment({ session: item.session, at: line.at, title: q }, null); } },
            el("span", { class: "clock", text: line.clock }),
            el("span", { class: "hit-sub", dir: "auto" }, line.speaker ? el("b", { text: `${line.speaker}: ` }) : null, line.text))))
      : el("a", { class: "search-hit", href: item.href, onclick: go(item) },
          el("span", { class: "hit-title", dir: "auto", text: item.title }),
          item.sub ? el("span", { class: "hit-sub", dir: "auto", text: item.sub }) : null))));
  const ask = el("button", { class: "search-hit search-ask", type: "button",
    onclick: () => { closeSearch(); askFresh(q); } }, "Ask the chat: ", el("q", { dir: "auto", text: q }));
  box.replaceChildren(...(groups.length ? groups : [el("p", { class: "search-empty", text: "Nothing on the site has all of those words." })]), ask);
}

function wireSearch() {
  const input = $("#search-input"), pop = $("#search-pop");
  $("#open-search").addEventListener("click", openSearch);
  $("#close-search").addEventListener("click", closeSearch);
  pop.addEventListener("click", (e) => { if (e.target === pop) closeSearch(); });   // outside the box
  input.addEventListener("input", () => { clearTimeout(searchTimer); searchTimer = setTimeout(runSearch, 160); });
  document.addEventListener("keydown", (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") { e.preventDefault(); openSearch(); return; }
    if (pop.hidden) return;
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); closeSearch(); return; }
    const hits = searchHits(), at = hits.indexOf(document.activeElement);
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = e.key === "ArrowDown" ? at + 1 : at - 1;
      if (next < 0) input.focus(); else if (hits[Math.min(next, hits.length - 1)]) hits[Math.min(next, hits.length - 1)].focus();
    } else if (e.key === "Enter" && document.activeElement === input) {
      e.preventDefault();
      clearTimeout(searchTimer);
      runSearch().then(() => { const first = searchHits()[0]; if (first) first.click(); });
    }
  }, true);
}

/* ------------------------------------------------------------------- maps */
// The campaign's maps (every picture in data/Maps): a pin for each place on them, and
// pins that open another map. Drag, scroll or pinch to look around, on any screen.
// The DM and editors (the "maps" privilege) add maps and drop, move and take off pins;
// everyone sees every pin.

const loadMaps = once(async () => {
  state.maps = await api("/api/maps");
  renderPartyList();
  return state.maps;
});

function takeMapNote() {
  const n = state.mapNote;
  state.mapNote = null;
  return n ? el("p", { class: "note" + (n.error ? " error" : " ok"), role: "status", text: n.text }) : null;
}

function placeIndex(lore) {
  return new Map(lore.notes.filter(isPlace).map((n) => [n.note, n]));
}

// A map's sub-maps, in the order set; "" gives the top maps.
function subMaps(data, id) { return data.maps.filter((x) => (x.parent || "") === id); }

// The maps a map is inside, the top one first.
function mapTrail(data, m) {
  const out = [];
  for (let at = data.maps.find((x) => x.id === m.parent); at && !out.includes(at); at = data.maps.find((x) => x.id === at.parent)) out.unshift(at);
  return out;
}

function mapTile(m, data, places, extra = "") {
  const kids = subMaps(data, m.id).length;
  return el("a", { class: "map-tile", href: `#maps/${m.id}` },
    el("img", { class: "map-thumb", src: sizedImage(m.url, 800), alt: "", loading: "lazy", width: m.w, height: m.h }),
    el("div", { class: "cc-body" },
      el("h3", { dir: "auto", text: m.name }),
      el("div", { class: "cc-meta", text: [m.pins.length ? plural(m.pins.length, "pin") : "no pins yet", kids ? plural(kids, "sub-map") : "",
        places.has(m.place) ? `the map of ${places.get(m.place).title}` : "", extra].filter(Boolean).join(" · ") }),
      m.about ? el("p", { dir: "auto", text: m.about }) : null));
}

async function renderMaps() {
  pageTitle("Maps");
  const box = $("#profile");
  let data, lore;
  try { [data, lore] = await Promise.all([loadMaps(), loadLore()]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "maps") return;
  const places = placeIndex(lore), tops = subMaps(data, "");
  const grid = el("div", { class: "map-grid" }, tops.map((m) => mapTile(m, data, places)));
  box.replaceChildren(el("div", { class: "profile-inner maps-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow", text: partyName() }),
      el("h2", { text: "Maps" }),
      el("p", { class: "muted" }, "The world, its regions and its towns. Each pin opens its place on the ",
        el("a", { href: "#places" }, "Places"), " page; drag, scroll or pinch to look around.")),
    takeMapNote(),
    data.can_edit && tops.length > 1 ? el("div", { class: "map-arrange-row" },
      el("button", { class: "btn", type: "button", onclick: (e) => arrangeMaps(tops, grid, e.currentTarget, renderMaps) }, "Order and names")) : null,
    data.maps.length ? grid : el("p", { class: "muted note", text: "No maps yet. Put a picture in data\\Maps on the server's PC, or add one here." }),
    data.can_edit ? addMapBox(data) : null));
}

// Maps on one level (the top ones, or one map's sub-maps) in a list to put in order (↑ ↓) and rename;
// the page shows them in that order, and Previous and Next follow it. done() draws the page again.
function arrangeMaps(maps, grid, button, done) {
  const rows = maps.map((m) => ({ id: m.id, name: m.name, url: m.url }));
  const list = el("ol", { class: "map-arrange" });
  const said = el("span", { class: "form-note", role: "status" });
  const draw = (focus = null) => {
    list.replaceChildren(...rows.map((r, n) => {
      const name = el("input", { type: "text", maxlength: 80, dir: "auto", value: r.name, "aria-label": `Name of map ${n + 1}` });
      name.addEventListener("input", () => { r.name = name.value; });
      const move = (by) => () => { rows.splice(n + by, 0, rows.splice(n, 1)[0]); draw(`${r.id}:${by}`); };
      const up = el("button", { class: "btn icon-only", type: "button", disabled: n === 0, title: "Earlier", "aria-label": `Move ${r.name} earlier`, onclick: move(-1), "data-key": `${r.id}:-1` }, "↑");
      const down = el("button", { class: "btn icon-only", type: "button", disabled: n === rows.length - 1, title: "Later", "aria-label": `Move ${r.name} later`, onclick: move(1), "data-key": `${r.id}:1` }, "↓");
      return el("li", {}, el("img", { src: sizedImage(r.url, 96), alt: "", width: 64, height: 44 }), name, up, down);
    }));
    // the button pressed keeps the focus; at the top or the bottom, the other one takes it
    const again = focus && list.querySelector(`[data-key="${CSS.escape(focus)}"]`);
    if (again) (again.disabled ? [...again.parentElement.querySelectorAll("button")].find((b) => b !== again) : again).focus();
  };
  draw();
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      state.maps = await api("/api/maps/order", jsonBody("PUT", { maps: rows.map((r) => ({ id: r.id, name: r.name })) }));
      loadMaps.reset();
      state.mapNote = { text: "The maps' order and names are saved." };
      done();
    } catch (e) { said.textContent = `Not saved: ${e.message}`; save.disabled = false; }
  });
  const panel = el("div", { class: "map-add map-arrange-box" },
    el("p", { class: "muted small", text: "They show in this order, and a map's arrows go to the one before and after it." }),
    list, el("div", { class: "form-actions" }, save, el("button", { class: "btn", type: "button", onclick: () => done() }, "Cancel"), said));
  grid.replaceWith(panel);
  button.disabled = true;
  list.querySelector("input").focus();
}

function addMapBox(data, parent = null) {
  const file = el("input", { type: "file", accept: "image/png,image/jpeg,image/webp,.jfif", "aria-label": "The map's picture" });
  const name = el("input", { type: "text", maxlength: 80, dir: "auto", placeholder: parent ? "Its name: a region, a town, a dungeon…" : "Its name: the world, a region, a town…", "aria-label": "The map's name" });
  const said = el("span", { class: "form-note", role: "status" });
  const go = el("button", { class: "btn btn-primary", type: "button" }, "Add the map");
  go.addEventListener("click", async () => {
    const f = file.files[0];
    if (!f) { said.textContent = "Choose the map's picture first."; return; }
    if (f.size > data.max_mb * 1024 * 1024) { said.textContent = `${f.name} is larger than ${data.max_mb} MB.`; return; }
    const form = new FormData();
    form.append("file", f, f.name);
    form.append("name", name.value);
    if (parent) form.append("parent", parent.id);
    go.disabled = true;
    said.textContent = `Putting up ${f.name}…`;
    try {
      const r = await api("/api/maps", { method: "POST", body: form });
      loadMaps.reset();
      state.maps = r;
      state.mapNote = { text: parent ? `Added inside ${parent.name}. Press Edit pins, then click the map where each place is.`
        : "Added. Press Edit pins, then click the map where each place is." };
      navigate(`maps/${r.added}`);
    } catch (e) { said.textContent = `Not added: ${e.message}`; go.disabled = false; }
  });
  return el("details", { class: "map-add" }, el("summary", {}, parent ? `Add a map inside ${parent.name}` : "Add a map"),
    el("div", { class: "map-add-body" }, file, name, el("div", { class: "form-actions" }, go, said)),
    el("p", { class: "muted small", text: "A picture: PNG, JPEG or WebP. It goes in data\\Maps, so it's in the nightly backup too." }));
}

async function renderMap(id, pinId) {
  const box = $("#profile");
  let data, lore;
  try { [data, lore] = await Promise.all([loadMaps(), loadLore()]); }
  catch (e) { box.replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message }))); return; }
  if (state.view.kind !== "map" || state.view.id !== id) return;
  const m = data.maps.find((x) => x.id === id);
  if (!m) {
    pageTitle("Maps");
    box.replaceChildren(el("div", { class: "profile-inner" },
      el("p", { class: "muted note", text: "That map isn't in data\\Maps any more." }), el("a", { href: "#maps", text: "All maps" })));
    return;
  }
  pageTitle(m.name);
  const places = placeIndex(lore);
  // the maps before and after it on its level, in the order set; round from the last to the first
  const level = subMaps(data, m.parent || ""), i = level.indexOf(m), n = level.length;
  const around = n > 1 ? { prev: level[(i - 1 + n) % n], next: level[(i + 1) % n] } : null;
  const viewer = mapViewer(m, data, places, around);
  const shows = places.get(m.place);
  const title = el("h2", { dir: "auto", text: m.name });
  const heading = data.can_edit ? el("div", { class: "map-title" }, title,
    el("button", { class: "link-btn", type: "button", onclick: () => renameMap(m, heading) }, "Rename")) : title;
  box.replaceChildren(el("div", { class: "profile-inner map-page" },
    el("header", { class: "page-head" },
      el("div", { class: "eyebrow map-trail" }, el("a", { href: "#maps", text: "Maps" }),
        mapTrail(data, m).flatMap((t) => [" › ", el("a", { href: `#maps/${t.id}`, dir: "auto", text: t.name })]), n > 1 ? ` · ${i + 1} of ${n}` : ""),
      heading,
      m.about || shows ? el("p", { class: "muted", dir: "auto" }, m.about,
        shows ? el("span", {}, m.about ? " · " : "", "the map of ", el("button", { class: "inline-btn", type: "button",
          onclick: () => { state.placeQuery = shows.title; navigate("places"); } }, shows.title)) : null) : null),
    takeMapNote(),
    viewer.node,
    mapKids(m, data, places),
    data.can_edit ? mapEditBox(m, data, places) : null));
  viewer.start(pinId);
}

// Under a map, the maps inside it: each says when no pin here opens it yet. The DM and editors add more.
function mapKids(m, data, places) {
  const kids = subMaps(data, m.id);
  if (!kids.length && !data.can_edit) return null;
  const pinned = new Set(m.pins.filter((p) => p.map).map((p) => p.map));
  const grid = el("div", { class: "map-grid" }, kids.map((k) => mapTile(k, data, places, pinned.has(k.id) ? "" : "no pin here opens it yet")));
  return el("section", { class: "map-kids" },
    kids.length ? el("div", { class: "map-kids-head" }, el("h3", { dir: "auto", text: `Maps inside ${m.name}` }),
      data.can_edit && kids.length > 1 ? el("button", { class: "btn", type: "button",
        onclick: (e) => arrangeMaps(kids, grid, e.currentTarget, () => renderMap(m.id)) }, "Order and names") : null) : null,
    kids.length ? grid : null,
    data.can_edit && kids.some((k) => !pinned.has(k.id))
      ? el("p", { class: "muted small", text: "To open one from this map: Edit pins, click where it is, and choose it under Its sub-maps." }) : null,
    data.can_edit ? addMapBox(data, m) : null);
}

// A map's name, changed where it stands.
function renameMap(m, heading) {
  const input = el("input", { type: "text", maxlength: 80, dir: "auto", value: m.name, "aria-label": "The map's name" });
  const said = el("span", { class: "form-note", role: "status" });
  const save = async () => {
    if (!input.value.trim() || input.value.trim() === m.name) return renderMap(m.id);
    try {
      state.maps = await api(`/api/maps/${m.id}`, jsonBody("PUT", { name: input.value }));
      loadMaps.reset();
      renderPartyList();
      renderMap(m.id);
    } catch (e) { said.textContent = `Not renamed: ${e.message}`; }
  };
  input.addEventListener("keydown", (e) => {
    if (e.key === "Enter") { e.preventDefault(); save(); }
    if (e.key === "Escape") { e.preventDefault(); e.stopPropagation(); renderMap(m.id); }
  });
  heading.replaceChildren(input, el("button", { class: "btn btn-primary", type: "button", onclick: save }, "Save"),
    el("button", { class: "btn", type: "button", onclick: () => renderMap(m.id) }, "Cancel"), said);
  input.focus();
  input.select();
}

// The map itself: the picture and its pins on a stage that zooms and moves inside a window.
// Pins stay the same size whatever the zoom; their place is a share of the picture's size.
// around: {prev, next}, the maps the arrows on its sides open.
// what a line drawn on a map can be (maps.py KINDS), each drawn its own way
const ROAD_KINDS = { road: "road", track: "track", river: "river", sea: "sea lane", pass: "mountain pass" };

function mapViewer(m, data, places, around = null) {
  let W = m.w || 1600, H = m.h || 1000;
  let s = 1, tx = 0, ty = 0, fit = 1, fitted = true, editing = false, openId = null, gesture = null;
  const pointers = new Map();
  const img = el("img", { class: "map-img", src: sizedImage(m.url, 1600), alt: m.name, draggable: "false" });
  const layer = el("div", { class: "map-pins" });
  const stage = el("div", { class: "map-stage" }, img, layer);
  const card = el("div", { class: "map-pop", role: "region", "aria-label": "The pin", hidden: true });
  const arrow = (side, to) => el("a", { class: `map-nav ${side}`, href: `#maps/${to.id}`,
    title: `${side === "prev" ? "Previous" : "Next"} map: ${to.name}`, "aria-label": `${side === "prev" ? "Previous" : "Next"} map: ${to.name}` },
    el("span", { "aria-hidden": "true", text: side === "prev" ? "‹" : "›" }));
  const view = el("div", { class: "map-view", tabindex: "0", "aria-label": `${m.name}. Drag to move, scroll or pinch to zoom; + and − zoom, 0 shows it all${around ? "; Page Up and Page Down open the previous and next map" : ""}.` },
    stage, around ? arrow("prev", around.prev) : null, around ? arrow("next", around.next) : null, card);
  const said = el("span", { class: "form-note", role: "status" });
  const tell = (text, error = false) => { said.textContent = text; said.classList.toggle("error", error); };
  const editBtn = data.can_edit ? el("button", { class: "btn", type: "button", "aria-pressed": "false" }, "Edit pins") : null;
  const findBtn = data.can_edit ? el("button", { class: "btn", type: "button", title: "The AI reads the names written on the map and suggests pins" }, "Find the places on it") : null;
  const tools = el("div", { class: "map-tools" },
    el("button", { class: "btn icon-only", type: "button", title: "Zoom in", "aria-label": "Zoom in", onclick: () => zoomBy(1.5) }, "+"),
    el("button", { class: "btn icon-only", type: "button", title: "Zoom out", "aria-label": "Zoom out", onclick: () => zoomBy(1 / 1.5) }, "−"),
    el("button", { class: "btn", type: "button", onclick: () => fitAll() }, "Whole map"),
    editBtn, findBtn, said);

  const size = () => { stage.style.width = `${W}px`; stage.style.height = `${H}px`; };
  const rect = () => view.getBoundingClientRect();
  const most = () => Math.max(fit * 6, 2.5);
  const apply = () => {
    stage.style.transform = `translate(${tx}px, ${ty}px) scale(${s})`;
    stage.style.setProperty("--pin", String(1 / s));
  };
  const keepIn = () => {
    const r = rect(), w = W * s, h = H * s;
    tx = w <= r.width ? (r.width - w) / 2 : Math.min(0, Math.max(r.width - w, tx));
    ty = h <= r.height ? (r.height - h) / 2 : Math.min(0, Math.max(r.height - h, ty));
  };
  const fitAll = () => {
    const r = rect();
    if (!r.width || !r.height) return;
    fit = Math.min(r.width / W, r.height / H);
    s = fit; fitted = true;
    keepIn(); apply();
  };
  const zoomAt = (to, cx, cy) => {
    const ns = Math.min(Math.max(to, fit), most());
    tx = cx - (cx - tx) * ns / s;
    ty = cy - (cy - ty) * ns / s;
    s = ns; fitted = s === fit;
    keepIn(); apply();
  };
  const zoomBy = (k) => { const r = rect(); zoomAt(s * k, r.width / 2, r.height / 2); };
  const spot = (cx, cy) => {
    const r = rect(), clip = (v) => Math.min(1, Math.max(0, v));
    return { x: clip((cx - r.left - tx) / (s * W)), y: clip((cy - r.top - ty) / (s * H)) };
  };
  const centreOn = (p, zoom) => {
    const r = rect();
    s = Math.min(Math.max(zoom, fit), most()); fitted = false;
    tx = r.width / 2 - p.x * W * s;
    ty = r.height / 2 - p.y * H * s;
    keepIn(); apply();
  };

  // -- roads, drawn by hand between pins and forks, and the trips along them. A trip between two
  // places pinned here follows the roads when they join the two (the shortest way), else it's a dashed
  // line straight across; its time sits at its middle. Clicking a road shows the trips on it, lit end to end.
  const NS = "http://www.w3.org/2000/svg";
  const svgEl = (tag, attrs) => {
    const node = document.createElementNS(NS, tag);
    for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
    return node;
  };
  const roads = () => m.roads || [];
  const nodeAt = (id) => m.pins.find((p) => p.id === id) || (m.forks || []).find((f) => f.id === id);
  const at = (id) => { const n = nodeAt(id); return [n.x, n.y]; };
  // a road whose shape is being changed: its bends as they're dragged, saved a moment after
  let shaping = null, shapeTimer = 0, lastTap = null;      // shaping: {road: id, points: [[x, y], ...]}
  const roadLine = (r) => [at(r.ends[0]), ...(shaping && shaping.road === r.id ? shaping.points : r.points), at(r.ends[1])];
  const far = (a, b) => Math.hypot((a[0] - b[0]) * W, (a[1] - b[1]) * H);
  const lengthOf = (line) => line.slice(1).reduce((sum, p, i) => sum + far(p, line[i]), 0);
  const pathOf = (line) => line.map((p, i) => `${i ? "L" : "M"}${(p[0] * W).toFixed(1)} ${(p[1] * H).toFixed(1)}`).join(" ");
  // the spot on a line nearest p
  const nearestOn = (line, p) => {
    let best = null;
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], dx = (b[0] - a[0]) * W, dy = (b[1] - a[1]) * H, full = dx * dx + dy * dy;
      const t = full ? Math.min(1, Math.max(0, ((p[0] - a[0]) * W * dx + (p[1] - a[1]) * H * dy) / full)) : 0;
      const q = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      if (!best || far(q, p) < far(best, p)) best = q;
    }
    return best;
  };
  // the place a pin stands for: its own, or that of the map it opens
  const placeOf = (id) => {
    const p = m.pins.find((x) => x.id === id);
    return !p ? "" : p.place || (data.maps.find((x) => x.id === p.map) || {}).place || "";
  };
  // the shortest way along the roads from one of `starts` to an end `goal` says yes to: {way: [road ids], ends: [first, last]}
  const along = (starts, goal, skip = null) => {
    const len = new Map(roads().map((r) => [r.id, lengthOf(roadLine(r))]));
    const dist = new Map(starts.map((id) => [id, 0])), back = new Map(), done = new Set();
    for (;;) {
      let here = null;
      for (const [id, d] of dist) if (!done.has(id) && (here === null || d < dist.get(here))) here = id;
      if (here === null) return null;
      done.add(here);
      if (goal(here)) {
        const way = [];
        let first = here;
        for (; back.has(first); first = back.get(first).from) way.unshift(back.get(first).road);
        return { way, ends: [first, here] };
      }
      for (const r of roads()) {
        const i = r.ends.indexOf(here);
        if (i < 0 || r.id === skip) continue;
        const next = r.ends[1 - i], d = dist.get(here) + len.get(r.id);
        if (!done.has(next) && !(dist.get(next) <= d)) { dist.set(next, d); back.set(next, { from: here, road: r.id }); }
      }
    }
  };
  // how long a line is, when the map says how wide it is (maps.py how_far): "about 42 miles"; "" with no scale
  const howFar = (line) => {
    if (!m.scale) return "";
    const v = lengthOf(line) / W * m.scale.across;
    return `about ${v < 10 ? v.toFixed(1) : Math.round(v).toLocaleString()} ${m.scale.unit}`;
  };
  // the places a pin's roads reach with no other place between (forks passed through), the nearest
  // first: [[place, the line there]]
  const byRoad = (pinId) => {
    const here = placeOf(pinId), dist = new Map([[pinId, 0]]), back = new Map(), done = new Set(), found = new Map();
    for (;;) {
      let at_ = null;
      for (const [id, d] of dist) if (!done.has(id) && (at_ === null || d < dist.get(at_))) at_ = id;
      if (at_ === null) break;
      done.add(at_);
      const there = at_ !== pinId && placeOf(at_);
      if (there) {
        if (there !== here && !found.has(there)) {
          const line = [];
          for (let id = at_; id !== pinId; id = back.get(id).from) {
            const { from, road } = back.get(id), pts = roadLine(road);
            line.unshift(...(road.ends[0] === from ? pts : pts.reverse()).slice(1));
          }
          found.set(there, [at(pinId), ...line]);
        }
        continue;
      }
      for (const r of roads()) {
        const i = r.ends.indexOf(at_);
        if (i < 0) continue;
        const next = r.ends[1 - i], d = dist.get(at_) + lengthOf(roadLine(r));
        if (!done.has(next) && !(dist.get(next) <= d)) { dist.set(next, d); back.set(next, { from: at_, road: r }); }
      }
    }
    return [...found].sort((a, b) => lengthOf(a[1]) - lengthOf(b[1]));
  };
  // every trip between two places pinned here: {r, way (null: no road joins them), ends: [pin, pin]}
  const tripsHere = () => {
    const pinsOf = (place) => m.pins.filter((p) => placeOf(p.id) === place).map((p) => p.id);
    return (data.routes || []).filter((r) => pinsOf(r.from).length && pinsOf(r.to).length).map((r) =>
      ({ r, ...(along(pinsOf(r.from), (id) => placeOf(id) === r.to) || { way: null, ends: [pinsOf(r.from)[0], pinsOf(r.to)[0]] }) }));
  };
  // a trip's line from its first end to its last, and the road each stretch of it is on
  const tripLine = (t) => {
    const line = [at(t.ends[0])], of = [];
    let here = t.ends[0];
    for (const id of t.way || []) {
      const r = roads().find((x) => x.id === id), forward = r.ends[0] === here, pts = roadLine(r);
      for (const p of (forward ? pts : pts.reverse()).slice(1)) { line.push(p); of.push(id); }
      here = forward ? r.ends[1] : r.ends[0];
    }
    if (!t.way) line.push(at(t.ends[1]));
    return { line, of };
  };
  // the spot `left` along a line from its start
  const alongBy = (line, left) => {
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], d = far(a, b);
      if (d && d >= left) return [a[0] + (b[0] - a[0]) * left / d, a[1] + (b[1] - a[1]) * left / d];
      left -= d;
    }
    return line[line.length - 1];
  };
  const middleOf = ({ line, of }) => {
    let left = lengthOf(line) / 2;
    for (let i = 1; i < line.length; i++) {
      const [a, b] = [line[i - 1], line[i]], d = far(a, b);
      if (d && d >= left) return { spot: [a[0] + (b[0] - a[0]) * left / d, a[1] + (b[1] - a[1]) * left / d], road: of[i - 1] };
      left -= d;
    }
    return { spot: line[0], road: of[0] };
  };
  let lit = null;                     // the road open on the card, and the trip along it: {way, ends}
  let tripOpen = null;                // the straight line open on the card: its two places, "a|b"
  const pairOf = (r) => [r.from, r.to].sort().join("|");
  const routeMarks = () => {
    if (state.hideRoutes && !drawMode) return [];
    const trips = state.hideRoutes ? [] : tripsHere(), on = new Set(lit ? lit.way : []);
    const svg = svgEl("svg", { class: "map-routes", viewBox: `0 0 ${W} ${H}`, preserveAspectRatio: "none", "aria-hidden": "true" });
    const labels = new Map();         // one label for the trips between the same two places
    for (const t of trips) {
      const key = t.way ? pairOf(t.r) + t.way.join() : pairOf(t.r);
      if (labels.has(key)) { labels.get(key).rs.push(t.r); continue; }
      labels.set(key, { t, rs: [t.r] });
      if (!t.way) {                   // a pale edge under the dashes, so they show on any map, and a wide clear line to click
        const d = pathOf(tripLine(t).line), lit_ = tripOpen === key ? " lit" : "";
        svg.append(svgEl("path", { class: `edge${lit_}`, d }), svgEl("path", { class: `path${lit_}`, d }), svgEl("path", { class: "hit", d, "data-trip": key }));
      }
    }
    const named = [];
    for (const r of [...roads()].sort((a, b) => on.has(a.id) - on.has(b.id))) {     // the lit way on top
      const d = pathOf(roadLine(r)), lit_ = on.has(r.id) ? " lit" : "", kind = r.kind ? ` ${r.kind}` : "";
      svg.append(svgEl("path", { class: `edge${kind}${lit_}`, d }), svgEl("path", { class: `road${kind}${lit_}`, d }),
        svgEl("path", { class: "hit", d, "data-road": r.id }));
      if (r.name) named.push(r);
    }
    const title = (id) => (places.get(id) || {}).title || "?";
    return [svg, ...[...labels.values()].map(({ t, rs }) => {
      const mid = middleOf(tripLine(t)), text = rs.map(routeText).join(" · ");
      const attrs = { class: "route-label", dir: "auto", style: `left:${mid.spot[0] * 100}%;top:${mid.spot[1] * 100}%`,
        title: `${title(t.r.from)} to ${title(t.r.to)}: ${rs.map(routeText).join(", ")}` };
      return t.way ? el("button", { ...attrs, type: "button", "data-road": mid.road, "data-route": t.r.id,
        onclick: (e) => { if (e.detail === 0) openRoad(mid.road, t.r.id); } }, text)
        : el("button", { ...attrs, type: "button", "data-trip": pairOf(t.r), onclick: (e) => { if (e.detail === 0) openTrip(pairOf(t.r)); } }, text);
    }), ...named.map((r) => {      // a road's name a third of the way along, clear of the trips' times at the middle
      const line = roadLine(r), at3 = alongBy(line, lengthOf(line) / 3);
      return el("span", { class: `road-name${r.kind ? ` ${r.kind}` : ""}`, dir: "auto", "aria-hidden": "true",
        style: `left:${at3[0] * 100}%;top:${at3[1] * 100}%`, text: r.name });
    }), ...(drawMode ? (m.forks || []).map((f) => el("span", { class: "map-fork", "data-fork": f.id,
      style: `left:${f.x * 100}%;top:${f.y * 100}%`, "aria-hidden": "true" })) : [])];
  };
  const routesBtn = el("button", { class: "btn", type: "button", "aria-pressed": String(!state.hideRoutes),       // the roads on or off
    onclick: (e) => { state.hideRoutes = !state.hideRoutes; e.currentTarget.setAttribute("aria-pressed", String(!state.hideRoutes)); drawPins(); } },
    "Roads and times");
  tools.insertBefore(routesBtn, editBtn || said);

  // a road open on the card: the trips along it, each from its beginning to its end; those with
  // "Edit the travel times" add one, those with "Edit the maps" take the road off
  const endName = (id) => {
    const p = m.pins.find((x) => x.id === id);
    return p ? pinName(p) : roads().filter((r) => r.ends.includes(id)).length > 1 ? "a fork" : "the road's end";
  };
  const openRoad = (roadId, routeId = null, fresh = false) => {
    const r = roads().find((x) => x.id === roadId);
    if (!r) return;
    if (shaping && shaping.road !== roadId) stopShaping();
    openId = null; tripOpen = null;
    card.replaceChildren(...roadCard(r, routeId, fresh));
    card.hidden = false;
    drawPins();
    if (fresh) card.querySelector(".road-form input")?.focus();
  };
  const roadCard = (r, routeId, fresh) => {
    if (shaping && shaping.road === r.id) return shapeCard(r);
    const trips = tripsHere().filter((t) => t.way && t.way.includes(r.id));
    const t = trips.find((x) => x.r.id === routeId) || trips[0];
    lit = t ? { way: t.way, ends: t.ends } : { way: [r.id], ends: r.ends };
    const title = (id) => (places.get(id) || {}).title || "?";
    const long = howFar(t ? tripLine(t).line : roadLine(r));
    return [
      head(t ? `${title(t.r.from)} to ${title(t.r.to)}` : r.name || `${endName(r.ends[0])} – ${endName(r.ends[1])}`),
      r.name || r.kind ? el("p", { class: "small road-kind", dir: "auto" },
        r.name && t ? el("b", { text: `${r.name}, ` }) : null, `a ${ROAD_KINDS[r.kind || "road"]}`,
        r.name ? "" : `, ${endName(r.ends[0])} – ${endName(r.ends[1])}`) : null,
      t ? el("p", { class: "road-time", dir: "auto", text: routeText(t.r) }) : el("p", { class: "muted small", text: "No travel time along this road yet." }),
      long ? el("p", { class: "small road-long", text: `${long[0].toUpperCase()}${long.slice(1)} along the road${t ? "" : ", end to end"}, measured on the map.` })
        : data.can_edit && !m.scale ? el("p", { class: "muted small", text: "Say how wide the map is (Change this map, under it) to see how long its roads are." }) : null,
      t && t.r.note ? el("p", { class: "muted small", dir: "auto", text: t.r.note }) : null,
      trips.length > 1 ? el("div", { class: "road-trips" }, el("p", { class: "muted small", text: "This stretch is on the way between:" }),
        el("ul", {}, trips.map((x) => el("li", {},
          el("button", { class: "link-btn", type: "button", dir: "auto", "aria-pressed": String(x === t), onclick: () => openRoad(r.id, x.r.id) },
            `${title(x.r.from)} to ${title(x.r.to)}`),
          el("span", { class: "route-time", dir: "auto", text: routeText(x.r) }))))) : null,
      data.can_routes ? tripForm(r, !t || fresh) : null,
      data.can_edit ? roadAbout(r) : null,
      data.can_edit ? el("div", { class: "map-pop-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => startShaping(r) }, "Change its shape"),
        el("button", { class: "link-btn", type: "button", onclick: () => startCutting(r) }, "Take part of it off"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Take the road off" }), "Take it off the map", () => removeRoad(r)),
        el("span", { class: "muted small", text: "Draw a road onto it for a branch." })) : null,
    ].filter(Boolean);
  };

  // a road's name ("the King's Road") and what it is: a road, a track, a river, a sea lane, a mountain pass
  const roadAbout = (r) => {
    const name = el("input", { type: "text", maxlength: 80, dir: "auto", value: r.name || "", placeholder: "the King's Road", "aria-label": "Its name" });
    const kind = el("select", { "aria-label": "What it is" },
      Object.entries(ROAD_KINDS).map(([k, label]) => el("option", { value: k, selected: k === (r.kind || "road") }, label[0].toUpperCase() + label.slice(1))));
    const save = el("button", { class: "btn", type: "submit" }, "Save");
    const form = el("form", { class: "road-about" },
      el("label", { class: "field" }, el("span", { text: "Its name" }), name),
      el("label", { class: "field" }, el("span", { text: "What it is" }), kind), save);
    form.addEventListener("submit", async (e) => {
      e.preventDefault();
      save.disabled = true;
      try {
        await refresh(await api(`/api/maps/${m.id}/roads/${r.id}`, jsonBody("PUT", { name: name.value, kind: kind.value })));
        tell(name.value.trim() ? `Saved: ${name.value.trim()}, a ${ROAD_KINDS[kind.value]}.` : `Saved: a ${ROAD_KINDS[kind.value]}.`);
        openRoad(r.id);
      } catch (err) { tell(`Not saved: ${err.message}`, true); save.disabled = false; }
    });
    return form;
  };

  // -- a road's shape: drag a bend to move it, or a dot between two to bend it there; a bend tapped
  // twice goes. From the keyboard: Tab to a bend, the arrows move it, Delete takes it off. Its ends
  // stay put, so what it joins stays joined. Each change is saved a moment after.
  const startShaping = (r) => {
    shaping = { road: r.id, points: r.points.map((p) => [...p]) };
    lit = { way: [r.id], ends: r.ends };
    view.classList.add("shaping");
    card.replaceChildren(...shapeCard(r));
    drawPins();
    tell("");
  };
  const shapeCard = (r) => [
    head(`${endName(r.ends[0])} – ${endName(r.ends[1])}`),
    el("p", { class: "small", text: "Drag a bend to move it, or a white dot between two to bend the road there. Tap a bend twice to take it off. The ends stay where they are." }),
    el("p", { class: "muted small", text: "With the keys: Tab to a bend; the arrows move it (with Shift, further); Delete takes it off." }),
    el("div", { class: "form-actions" },
      el("button", { class: "btn btn-primary", type: "button", onclick: async () => { const id = r.id; await stopShaping(); openRoad(id); } }, "Done"),
      el("button", { class: "btn", type: "button", onclick: () => { shaping.points = []; drawPins(); saveSoon(0); } }, "Make it straight")),
  ];
  const shapeMarks = () => {
    const r = shaping && roads().find((x) => x.id === shaping.road);
    if (!r) return [];
    const line = roadLine(r), n = shaping.points.length;
    const adds = line.slice(1).map((b, k) => {
      const a = line[k], mid = [(a[0] + b[0]) / 2, (a[1] + b[1]) / 2];
      return el("button", { class: "map-bend add", type: "button", "data-add": k, style: `left:${mid[0] * 100}%;top:${mid[1] * 100}%`,
        "aria-label": `Bend the road between ${k ? `bend ${k}` : "its start"} and ${k < n ? `bend ${k + 1}` : "its end"}`,
        onclick: (e) => { if (e.detail === 0) addBend(k, mid); } });          // Enter or Space; a drag is read from the pointer
    });
    const bends = shaping.points.map((p, i) => el("button", { class: "map-bend", type: "button", "data-bend": i,
      style: `left:${p[0] * 100}%;top:${p[1] * 100}%`, "aria-label": `Bend ${i + 1} of ${n}: the arrows move it, Delete takes it off` }));
    return [...adds, ...bends];
  };
  let saved = Promise.resolve();          // one save after another, so an older shape never lands last
  const saveShape = () => {
    clearTimeout(shapeTimer); shapeTimer = 0;
    if (!shaping) return saved;
    const road = shaping.road, points = shaping.points.map((p) => [...p]);
    saved = saved.then(async () => {
      try {
        await refresh(await api(`/api/maps/${m.id}/roads/${road}`, jsonBody("PUT", { points })));
        tell("The road's new shape is saved.");
      } catch (e) { tell(`Not saved: ${e.message}`, true); }
    });
    return saved;
  };
  const saveSoon = (wait = 700) => { clearTimeout(shapeTimer); shapeTimer = setTimeout(saveShape, wait); };
  const stopShaping = async () => {
    const saving = shapeTimer ? saveShape() : null;
    shaping = null; lastTap = null;
    view.classList.remove("shaping");
    await saving;
  };
  const addBend = (k, p) => {
    shaping.points.splice(k, 0, [...p]);
    drawPins();
    layer.querySelector(`[data-bend="${k}"]`)?.focus();
    saveSoon(0);
  };
  const dropBend = (i) => {
    shaping.points.splice(i, 1);
    drawPins();
    saveSoon(0);
  };
  // A trip along the road: from and to (the nearest places each way along it, to begin with), how
  // long or how far, and how they travel. It goes on both places' cards too.
  const tripForm = (r, open) => {
    const box = el("div", { class: "road-trip" });
    const show = () => {
      const here = [...new Set(m.pins.map((p) => placeOf(p.id)).filter(Boolean))].map((id) => places.get(id)).filter(Boolean)
        .sort((a, b) => a.title.localeCompare(b.title));
      const near = r.ends.map((end) => { const f = along([end], (id) => Boolean(placeOf(id)), r.id); return f ? placeOf(f.ends[1]) : ""; });
      const pick = (label, value) => el("select", { "aria-label": label }, el("option", { value: "", text: "Choose…" }),
        here.map((n) => el("option", { value: n.note, text: n.title, selected: n.note === value })));
      const from = pick("From", near[0]), to = pick("To", near[1] !== near[0] ? near[1] : "");
      const time = el("input", { type: "text", maxlength: 60, placeholder: "half a day, 2 days", "aria-label": "How long" });
      const distance = el("input", { type: "text", maxlength: 60, placeholder: "30 miles", "aria-label": "How far" });
      const list = `road-how-${m.id}`;
      const how = el("input", { type: "text", maxlength: 40, list, placeholder: "on foot, by cart…", "aria-label": "How they travel" });
      const said = el("span", { class: "form-note", role: "status" });
      const save = el("button", { class: "btn btn-primary", type: "submit" }, "Save");
      const form = el("form", { class: "road-form" },
        el("label", { class: "field" }, el("span", { text: "From" }), from),
        el("label", { class: "field" }, el("span", { text: "To" }), to),
        el("label", { class: "field" }, el("span", { text: "How long" }), time),
        el("label", { class: "field" }, el("span", { text: "How far" }), distance),
        el("label", { class: "field wide" }, el("span", { text: "How" }), how,
          el("datalist", { id: list }, (((state.lore || {}).routes || {}).how || []).map((h) => el("option", { value: h })))),
        el("div", { class: "form-actions" }, save, said));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!from.value || !to.value || from.value === to.value) { said.textContent = "Choose the two places it's between."; return (from.value ? to : from).focus(); }
        if (!time.value.trim() && !distance.value.trim()) { said.textContent = 'Say how long or how far: "2 days", "30 miles".'; return time.focus(); }
        save.disabled = true;
        const body = { from: from.value, to: to.value, time: time.value, distance: distance.value, how: how.value };
        try {
          const before = new Set((data.routes || []).map((x) => x.id));
          const made = (await api("/api/routes", jsonBody("POST", body))).routes.find((x) => !before.has(x.id));
          loadLore.reset();
          await refresh(await api("/api/maps"));
          tell(`${places.get(body.from).title} to ${places.get(body.to).title}: ${routeText(body)}.`);
          openRoad(r.id, made && made.id);
        } catch (err) { said.textContent = err.message; save.disabled = false; }
      });
      box.replaceChildren(form);
    };
    if (open) show();
    else box.append(el("button", { class: "link-btn", type: "button", onclick: () => { show(); box.querySelector("input").focus(); } }, "Add a travel time along it"));
    return box;
  };
  // -- part of a road taken off: click where the part begins, then where it ends (on one of its ends
  // takes it off to there). What's left stays, each piece ending at the cut.
  let cutting = null;           // {road: id, from: [x, y] | null, hover: [x, y] | null}
  const posOn = (line, p) => {  // where on the line p is nearest: the stretch it's on, how far along, the spot
    let best = null;
    for (let k = 0; k + 1 < line.length; k++) {
      const [a, b] = [line[k], line[k + 1]], dx = (b[0] - a[0]) * W, dy = (b[1] - a[1]) * H, full = dx * dx + dy * dy;
      const t = full ? Math.min(1, Math.max(0, ((p[0] - a[0]) * W * dx + (p[1] - a[1]) * H * dy) / full)) : 0;
      const q = [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];
      if (!best || far(q, p) < far(best.q, p)) best = { k, t, q };
    }
    return best;
  };
  const stretchOf = (line, a, b) => {  // the line between two spots on it
    let [p, q] = [posOn(line, a), posOn(line, b)];
    if (q.k + q.t < p.k + p.t) [p, q] = [q, p];
    return [p.q, ...line.slice(p.k + 1, q.k + 1), q.q];
  };
  const cutRoad = () => cutting && roads().find((x) => x.id === cutting.road);
  const cutCard = (r) => [
    head(r.name || `${endName(r.ends[0])} – ${endName(r.ends[1])}`),
    el("p", { class: "small", text: cutting.from
      ? "Now click where the part to take off ends: on the road, or on one of its ends to take it off to there."
      : "Click the road where the part to take off begins: on the road, or on one of its ends." }),
    el("p", { class: "muted small", text: "Only that stretch goes; the rest of the road stays, ending where you cut it. Escape stops." }),
    el("div", { class: "form-actions" },
      cutting.from ? el("button", { class: "btn", type: "button", onclick: () => { cutting.from = null; card.replaceChildren(...cutCard(r)); drawDraft(); } }, "Start again") : null,
      el("button", { class: "btn", type: "button", onclick: () => { const id = r.id; stopCutting(); openRoad(id); } }, "Cancel")),
  ];
  const startCutting = (r) => {
    if (shaping) stopShaping();
    cutting = { road: r.id, from: null, hover: null };
    lit = { way: [r.id], ends: r.ends };
    view.classList.add("editing");
    card.replaceChildren(...cutCard(r));
    drawPins(); drawDraft();
    tell("");
  };
  const stopCutting = () => {
    cutting = null;
    view.classList.toggle("editing", editing || drawMode);
    snapDot.hidden = true;
    drawDraft();
  };
  const cutAt = async (cx, cy) => {
    const r = cutRoad();
    if (!r) return stopCutting();
    const free = spot(cx, cy), q = nearestOn(roadLine(r), [free.x, free.y]);
    if (far(q, [free.x, free.y]) * s > 40) return tell("Click on the road itself.", true);
    if (!cutting.from) { cutting.from = q; card.replaceChildren(...cutCard(r)); drawDraft(); return; }
    const body = { start: cutting.from, end: q };
    try {
      await refresh(await api(`/api/maps/${m.id}/roads/${r.id}/cut`, jsonBody("POST", body)));
      stopCutting(); closeCard();
      tell("That part of the road is off the map.");
    } catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  const removeRoad = async (r) => {
    const timed = tripsHere().some((t) => t.way && t.way.includes(r.id));      // its travel times stay, drawn straight
    try {
      await refresh(await api(`/api/maps/${m.id}/roads/${r.id}`, { method: "DELETE" }));
      closeCard();
      tell(timed ? "The road is off the map. Its travel time stays, drawn straight: click the dashed line to take it off too." : "The road is off the map.");
    } catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  // A travel time with no road under it, drawn straight between its two places: what it says, and
  // for those with "Edit the travel times", taking it off. A road drawn between them carries it after.
  const openTrip = (key) => {
    const rs = tripsHere().filter((t) => !t.way && pairOf(t.r) === key).map((t) => t.r);
    if (!rs.length) return closeCard();
    if (shaping) stopShaping();
    if (cutting) stopCutting();
    openId = null; lit = null; tripOpen = key;
    const title = (id) => (places.get(id) || {}).title || "?";
    card.replaceChildren(...[
      head(`${title(rs[0].from)} to ${title(rs[0].to)}`),
      ...rs.map((r) => el("div", { class: "road-trip" },
        el("p", { class: "road-time", dir: "auto", text: routeText(r) }),
        r.note ? el("p", { class: "muted small", dir: "auto", text: r.note }) : null,
        data.can_routes ? el("div", { class: "map-pop-edit" },
          confirmButton(el("button", { class: "link-btn", type: "button", text: rs.length > 1 ? `Take "${routeText(r)}" off` : "Take this travel time off" }),
            "Take it off", () => removeTrip(r))) : null)),
      el("p", { class: "muted small", text: "No road joins them on this map, so it's drawn as a straight line."
        + (data.can_edit ? " Draw a road between them and the time goes along it." : "") }),
      data.can_routes ? el("div", { class: "map-pop-actions" },
        el("button", { class: "btn", type: "button", onclick: () => { state.placeQuery = title(rs[0].from); navigate("places"); } }, `Change it on ${title(rs[0].from)}'s card`)) : null,
    ].filter(Boolean));
    card.hidden = false;
    drawPins();
  };
  const removeTrip = async (r) => {
    const title = (id) => (places.get(id) || {}).title || "?";
    try {
      await api(`/api/routes/${r.id}`, { method: "DELETE" });
      loadLore.reset();
      await refresh(await api("/api/maps"));
      closeCard();
      tell(`The travel time from ${title(r.from)} to ${title(r.to)} is off.`);
    } catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  // -- drawing a road: click a pin, a road or anywhere to start it, along the way it goes, then a pin
  // or a road to end it (a road met is forked there), or End it here to leave it in the open
  let drawMode = false, drawing = null;   // drawing: {start: its first end, as the server takes it, line: [[x, y], ...], hover}
  const drawBtn = data.can_edit ? el("button", { class: "btn", type: "button", "aria-pressed": "false",
    title: "From a pin along the road to another pin, or onto a road drawn before: it forks there" }, "Draw a road") : null;
  // shown all the while it's on, and the hint on the map, so nothing above the map moves mid-road
  const endBtn = el("button", { class: "btn", type: "button", hidden: true, onclick: () => endInOpen() }, "End it here");
  const undoBtn = el("button", { class: "btn", type: "button", hidden: true, onclick: () => undoPoint() }, "Undo");
  const hint = el("p", { class: "map-hint", role: "status", hidden: true });
  if (drawBtn) tools.insertBefore(drawBtn, findBtn);
  tools.insertBefore(endBtn, findBtn || said);
  tools.insertBefore(undoBtn, findBtn || said);
  view.append(hint);
  const draft = svgEl("svg", { class: "map-routes", preserveAspectRatio: "none", "aria-hidden": "true" });
  const snapDot = el("span", { class: "map-snap", hidden: true, "aria-hidden": "true" });
  const drawDraft = () => {
    draft.setAttribute("viewBox", `0 0 ${W} ${H}`);
    draft.replaceChildren();
    const line = drawing ? [...drawing.line, ...(drawing.hover ? [drawing.hover] : [])] : [];
    if (line.length > 1) { const d = pathOf(line); draft.append(svgEl("path", { class: "edge", d }), svgEl("path", { class: "draft", d })); }
    const r = cutRoad();
    if (r && cutting.from) {
      const d = pathOf(stretchOf(roadLine(r), cutting.from, cutting.hover || cutting.from));
      draft.append(svgEl("path", { class: "edge", d }), svgEl("path", { class: "cut", d }));
    }
  };
  const drawTools = () => {
    endBtn.hidden = undoBtn.hidden = hint.hidden = !drawMode;
    endBtn.disabled = !(drawing && drawing.line.length > 1);
    undoBtn.disabled = !drawing;
    hint.textContent = !drawing ? "Click a place's pin, a road or anywhere to start a road."
      : "Click along the way it goes, then a pin, or a road to fork it there. Backspace undoes a click; Escape lets go.";
  };
  // what a click at (cx, cy) on `target` meets: a pin, a fork, a spot on a road, or the open map
  const hitAt = (target, cx, cy) => {
    const pin = target.closest(".map-pin[data-pin]"), fork = target.closest("[data-fork]"), road = target.closest("[data-road]");
    if (pin) { const p = nodeAt(pin.dataset.pin); return { end: { pin: p.id }, spot: [p.x, p.y] }; }
    if (fork) { const f = nodeAt(fork.dataset.fork); return { end: { fork: f.id }, spot: [f.x, f.y] }; }
    const free = spot(cx, cy), r = road && roads().find((x) => x.id === road.dataset.road);
    if (r) { const q = nearestOn(roadLine(r), [free.x, free.y]); return { end: { road: r.id, x: q[0], y: q[1] }, spot: q }; }
    return { end: { x: free.x, y: free.y }, spot: [free.x, free.y], open: true };
  };
  const drawAt = (target, cx, cy) => {
    const hit = hitAt(target, cx, cy);
    if (!drawing) { closeCard(); drawing = { start: hit.end, line: [hit.spot], hover: null }; }
    else if (!hit.open) return endRoad(hit.end, drawing.line.slice(1));
    else drawing.line.push(hit.spot);
    drawTools(); drawDraft();
  };
  const endRoad = async (end, points) => {
    try {
      const next = await api(`/api/maps/${m.id}/roads`, jsonBody("POST", { start: drawing.start, end, points }));
      drawing = null;
      await refresh(next);
      drawTools(); drawDraft();
      openRoad(next.road, null, true);
    } catch (e) { tell(`Not drawn: ${e.message}`, true); }
  };
  const endInOpen = () => {
    if (!drawing || drawing.line.length < 2) return;
    const [x, y] = drawing.line[drawing.line.length - 1];
    endRoad({ x, y }, drawing.line.slice(1, -1));
  };
  const undoPoint = () => {
    if (!drawing) return;
    drawing.line.pop();
    if (!drawing.line.length) drawing = null;
    drawTools(); drawDraft();
  };
  const hover = (e) => {
    if (e.target.closest(".map-pop, .map-nav")) { snapDot.hidden = true; return; }
    const cut = cutRoad();
    if (cut) {
      const free = spot(e.clientX, e.clientY), q = nearestOn(roadLine(cut), [free.x, free.y]);
      snapDot.hidden = false; snapDot.classList.add("joins");
      snapDot.style.left = `${q[0] * 100}%`; snapDot.style.top = `${q[1] * 100}%`;
      cutting.hover = q; drawDraft();
      return;
    }
    const hit = hitAt(e.target, e.clientX, e.clientY);
    snapDot.hidden = false;
    snapDot.classList.toggle("joins", !hit.open);
    snapDot.style.left = `${hit.spot[0] * 100}%`;
    snapDot.style.top = `${hit.spot[1] * 100}%`;
    if (drawing) { drawing.hover = hit.spot; drawDraft(); }
  };
  // Edit pins and Draw a road: one at a time
  const setMode = (mode) => {
    editing = mode === "pins"; drawMode = mode === "roads"; drawing = null;
    for (const [b, on] of [[editBtn, editing], [drawBtn, drawMode]]) {
      if (b) { b.setAttribute("aria-pressed", String(on)); b.classList.toggle("on", on); }
    }
    view.classList.toggle("editing", editing || drawMode);
    snapDot.hidden = true;
    closeCard();
    drawDraft();
    tell(editing ? "Click the map where a place is to pin it; drag a pin to move it." : "");
    drawTools();
  };
  if (drawBtn) drawBtn.addEventListener("click", () => setMode(drawMode ? "" : "roads"));

  // -- pins
  const pinName = (p) => (p.place ? (places.get(p.place) || {}).title : (data.maps.find((x) => x.id === p.map) || {}).name) || "?";
  const drawPins = () => {
    routesBtn.hidden = !roads().length && !tripsHere().length;
    const focused = layer.contains(document.activeElement) ? document.activeElement.dataset.bend : undefined;
    layer.replaceChildren(...routeMarks(), draft, ...foundMarks(), ...pinMarks(), ...shapeMarks(), snapDot);
    if (focused !== undefined) layer.querySelector(`[data-bend="${focused}"]`)?.focus({ preventScroll: true });
    drawRoadList();
  };
  // every road on the map, to open from the keyboard too (on the map, only those with a time are reachable)
  const roadList = el("details", { class: "map-roads" });
  const drawRoadList = () => {
    const all = roads();
    roadList.hidden = !all.length;
    const open = roadList.open;
    roadList.replaceChildren(el("summary", {}, `The roads on this map (${all.length})`),
      el("ul", {}, all.map((r) => {
        const long = howFar(roadLine(r));
        return el("li", {}, el("button", { class: "link-btn", type: "button", dir: "auto", onclick: () => {
          const mid = middleOf({ line: roadLine(r), of: [] }).spot;
          centreOn({ x: mid[0], y: mid[1] }, s);
          openRoad(r.id);
          card.querySelector("button")?.focus();
        } }, r.name || `${endName(r.ends[0])} – ${endName(r.ends[1])}`),
          el("span", { class: "muted", text: [r.kind ? ROAD_KINDS[r.kind] : "", long].filter(Boolean).join(", ") }));
      })));
    roadList.open = open;
  };
  const pinMarks = () => m.pins.map((p) => el("button", {
    class: "map-pin" + (p.map ? " to-map" : "") + (p.id === openId || (lit && lit.ends.includes(p.id)) ? " on" : ""), type: "button", "data-pin": p.id,
    style: `left:${p.x * 100}%;top:${p.y * 100}%`, "aria-label": pinName(p),
    // a tap is read from the pointer (below); this is Enter or Space on the pin
    onclick: (e) => { if (e.detail === 0) openPin(p.id); } },
    el("span", { class: "pin-mark", "aria-hidden": "true" }), el("span", { class: "pin-label", dir: "auto", text: pinName(p) })));
  const closeCard = () => {
    if (shaping) stopShaping();
    if (cutting) stopCutting();
    openId = null; lit = null; tripOpen = null; card.hidden = true; card.replaceChildren();
    layer.querySelector(".map-pin.new")?.remove();
    drawPins();
    history.replaceState(null, "", `#maps/${m.id}`);
  };
  const openPin = (pinId) => {
    const p = m.pins.find((x) => x.id === pinId);
    if (!p) return;
    if (shaping) stopShaping();
    openId = pinId; lit = null; tripOpen = null;
    drawPins();
    card.replaceChildren(...pinCard(p));
    card.hidden = false;
    history.replaceState(null, "", `#maps/${m.id}/${pinId}`);
  };
  const head = (title) => el("div", { class: "map-pop-head" }, el("h3", { dir: "auto", text: title }),
    el("button", { class: "link-btn", type: "button", "aria-label": "Close", onclick: closeCard }, "Close"));
  const pinCard = (p) => {
    const n = p.place ? places.get(p.place) : null;
    const other = p.map ? data.maps.find((x) => x.id === p.map) : n ? data.maps.find((x) => x.place === n.note && x.id !== m.id) : null;
    const seen = (n && n.seen) || [];
    const about = n ? [n.kind, seen.length ? (seen.some((x) => x.been) ? "the party has been there" : "heard of, not visited yet") : ""].filter(Boolean).join(" · ")
      : "Opens another map";
    const text = n && n.text ? (n.text.length > 280 ? `${n.text.slice(0, 270).trimEnd()}…` : n.text) : "";
    const reach = n ? byRoad(p.id) : [];
    return [
      head(pinName(p)),
      about ? el("p", { class: "muted small", dir: "auto", text: about }) : null,
      text ? el("p", { class: "map-pop-text", dir: "auto", text }) : n ? el("p", { class: "muted small", text: "Nothing written about it yet." }) : null,
      seen.some((x) => x.looks) ? el("p", { class: "map-pop-text muted small", dir: "auto",
        text: [...seen].filter((x) => x.looks).sort((a, b) => (b.detail || 0) - (a.detail || 0))[0].looks }) : null,
      n && (data.routes || []).some((r) => r.from === n.note || r.to === n.note) ? el("p", { class: "small map-pop-routes" },
        el("b", { text: "Travel: " }), (data.routes || []).filter((r) => r.from === n.note || r.to === n.note)
          .map((r) => `${(places.get(r.from === n.note ? r.to : r.from) || {}).title || "?"} ${routeText(r)}`).join(" · ")) : null,
      reach.length ? el("p", { class: "small map-pop-routes" },
        el("b", { text: "By road: " }), reach.map(([id, line]) => [(places.get(id) || {}).title || "?", howFar(line)].filter(Boolean).join(" ")).join(" · ")) : null,
      el("div", { class: "map-pop-actions" },
        other ? el("a", { class: "btn btn-primary", href: `#maps/${other.id}` }, p.map ? `Open ${other.name}` : `Its map: ${other.name}`) : null,
        n ? el("button", { class: "btn", type: "button", onclick: () => { state.placeQuery = n.title; navigate("places"); } }, "Read about it") : null,
        n ? el("button", { class: "btn", type: "button", onclick: () => askFresh(`${n.title}: what do we know about it?`) }, "Ask about it") : null),
      data.can_edit ? el("div", { class: "map-pop-edit" },
        el("button", { class: "link-btn", type: "button", onclick: () => { card.replaceChildren(...pinForm(p)); card.querySelector("input").select(); } }, "Change"),
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Take it off" }), "Take it off the map", () => removePin(p)),
        el("span", { class: "muted small", text: editing ? "Drag the pin to move it." : "Edit pins to move it." })) : null,
    ].filter(Boolean);
  };
  // What a pin stands on, typed: a place (suggested as you type, by any of its spellings), a map
  // ("Map: …", or its name), or a name that's none of them, which becomes a new place.
  const pinForm = (p, at = null) => {
    const used = new Set(m.pins.filter((x) => x.place && (!p || x.id !== p.id)).map((x) => x.place));
    const all = [...places.values()].sort((a, b) => a.title.localeCompare(b.title));
    const maps = data.maps.filter((x) => x.id !== m.id);
    const norm = (t) => t.toLowerCase().replace(/\s+/g, " ").trim();
    const byName = new Map();
    for (const n of all) for (const t of [n.title, ...(n.aliases || [])]) if (!byName.has(norm(t))) byName.set(norm(t), n);
    const mapNamed = new Map();
    for (const x of maps) { mapNamed.set(norm(`Map: ${x.name}`), x); if (!mapNamed.has(norm(x.name))) mapNamed.set(norm(x.name), x); }
    const list = `pin-names-${m.id}`;
    const names = el("datalist", { id: list },
      all.filter((n) => !used.has(n.note)).map((n) => el("option", { value: n.title, label: n.kind || "place" })),
      maps.filter((x) => x.parent === m.id).map((x) => el("option", { value: `Map: ${x.name}`, label: "its sub-map: the pin opens it" })),
      all.filter((n) => used.has(n.note)).map((n) => el("option", { value: n.title, label: "already on this map" })),
      maps.filter((x) => x.parent !== m.id).map((x) => el("option", { value: `Map: ${x.name}`, label: "the pin opens that map" })));
    const now = p ? (p.place ? (places.get(p.place) || {}).title : `Map: ${(data.maps.find((x) => x.id === p.map) || {}).name}`) : "";
    const pick = el("input", { type: "text", maxlength: 140, dir: "auto", list, value: now || "", autocomplete: "off",
      placeholder: "A place's name: one there is, or a new one", "aria-label": "What this pin stands on: a place's name, new or not" });
    const hint = el("p", { class: "muted small pin-hint", role: "status" });
    const target = () => {
      const v = norm(pick.value);
      if (!v) return null;
      const n = byName.get(v), x = mapNamed.get(v);
      return n && !v.startsWith("map: ") ? { place: n } : x ? { map: x } : { fresh: pick.value.trim().replace(/\s+/g, " ") };
    };
    const ok = el("button", { class: "btn btn-primary", type: "button", disabled: true }, p ? "Save" : "Pin it");
    const ready = () => {
      const t = target();
      ok.disabled = !t;
      ok.textContent = p ? "Save" : t && t.fresh ? `Add "${t.fresh}" and pin it` : "Pin it";
      hint.textContent = !t ? "Type to see the places there are; a name that isn't one yet makes a new place."
        : t.fresh ? "A new place: it goes on the Places page, to write about."
        : t.map ? `The pin opens ${t.map.name}.`
        : used.has(t.place.note) ? `${t.place.title} is pinned on this map already; this pins it again.` : "";
    };
    pick.addEventListener("input", ready);
    pick.addEventListener("keydown", (e) => { if (e.key === "Enter" && !ok.disabled) { e.preventDefault(); ok.click(); } });
    ok.addEventListener("click", async () => {
      const t = target();
      if (!t) return;
      const body = t.fresh ? { new_place: t.fresh } : t.place ? { place: t.place.note, map: "" } : { place: "", map: t.map.id };
      ok.disabled = true;
      try {
        const next = p ? await api(`/api/maps/${m.id}/pins/${p.id}`, jsonBody("PUT", body))
          : await api(`/api/maps/${m.id}/pins`, jsonBody("POST", { ...body, ...at }));
        await refresh(next, Boolean(t.fresh));
        tell(t.fresh ? `${t.fresh} is on the Places page now, to write about.` : "");
        openPin(next.pin);
      } catch (e) { tell(`Not pinned: ${e.message}`, true); ok.disabled = false; }
    });
    ready();
    return [head(p ? `Change ${pinName(p)}` : "A new pin"),
      el("div", { class: "map-pin-form" }, pick, names, hint),
      el("div", { class: "form-actions" }, ok, el("button", { class: "btn", type: "button", onclick: () => (p ? openPin(p.id) : closeCard()) }, "Cancel"))];
  };
  const newPin = (at) => {
    closeCard();
    layer.append(el("span", { class: "map-pin new", style: `left:${at.x * 100}%;top:${at.y * 100}%`, "aria-hidden": "true" },
      el("span", { class: "pin-mark" })));
    card.replaceChildren(...pinForm(null, at));
    card.hidden = false;
    card.querySelector("input").focus();
  };
  const refresh = async (next, newPlace = false) => {
    state.maps = next;
    loadMaps.reset();
    data = next;
    m = next.maps.find((x) => x.id === m.id) || m;
    if (newPlace) { loadLore.reset(); places = placeIndex(await loadLore()); }
    drawPins();
  };
  const movePin = async (pinId, at) => {
    try { await refresh(await api(`/api/maps/${m.id}/pins/${pinId}`, jsonBody("PUT", at))); tell("Moved."); }
    catch (e) { tell(`Not moved: ${e.message}`, true); drawPins(); }
  };
  const removePin = async (p) => {
    try { await refresh(await api(`/api/maps/${m.id}/pins/${p.id}`, { method: "DELETE" })); closeCard(); tell(`${pinName(p)} is off the map.`); }
    catch (e) { tell(`Not taken off: ${e.message}`, true); }
  };

  // -- moving around: one pointer drags (or, editing, moves a pin), two pinch
  view.addEventListener("pointerdown", (e) => {
    if (e.target.closest(".map-pop, .map-nav") || (e.pointerType === "mouse" && e.button !== 0)) return;
    view.setPointerCapture(e.pointerId);
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (pointers.size === 1) {
      const pin = e.target.closest(".map-pin[data-pin]"), road = e.target.closest("[data-road]"), trip = e.target.closest("[data-trip]");
      const bend = shaping && e.target.closest(".map-bend");
      snapDot.hidden = true;
      // what it's on, kept now: the pointer's held by the map from here, so pointerup's target is the map
      gesture = { x: e.clientX, y: e.clientY, tx, ty, moved: 0, pin: pin ? pin.dataset.pin : null, drag: Boolean(pin && editing),
                  target: e.target, road: road ? road.dataset.road : null, route: road ? road.dataset.route : null, trip: trip ? trip.dataset.trip : null,
                  bend: !bend ? null : bend.dataset.bend !== undefined ? { i: Number(bend.dataset.bend) } : { add: Number(bend.dataset.add) } };
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()], r = rect();
      gesture = { pinch: true, d: Math.hypot(a.x - b.x, a.y - b.y) || 1, s, tx, ty,
                  mx: (a.x + b.x) / 2 - r.left, my: (a.y + b.y) / 2 - r.top, moved: Infinity };
    }
  });
  view.addEventListener("pointermove", (e) => {
    if ((drawMode || cutting) && !pointers.size && e.pointerType === "mouse") hover(e);
    if (!pointers.has(e.pointerId) || !gesture) return;
    pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
    if (gesture.pinch) {
      if (pointers.size < 2) return;
      const [a, b] = [...pointers.values()], r = rect(), g = gesture;
      const ns = Math.min(Math.max(g.s * Math.hypot(a.x - b.x, a.y - b.y) / g.d, fit), most());
      const px = (g.mx - g.tx) / g.s, py = (g.my - g.ty) / g.s;    // the point first between the fingers stays between them
      s = ns; fitted = false;
      tx = (a.x + b.x) / 2 - r.left - px * s;
      ty = (a.y + b.y) / 2 - r.top - py * s;
      keepIn(); apply();
      return;
    }
    const dx = e.clientX - gesture.x, dy = e.clientY - gesture.y;
    gesture.moved = Math.max(gesture.moved, Math.hypot(dx, dy));
    if (gesture.moved < 5) return;
    if (gesture.bend && shaping) {                  // a bend dragged; a dot between two, dragged, is a new bend
      const here = spot(e.clientX, e.clientY), b = gesture.bend;
      if (b.add !== undefined) { shaping.points.splice(b.add, 0, [here.x, here.y]); gesture.bend = { i: b.add }; }
      else shaping.points[b.i] = [here.x, here.y];
      clearTimeout(shapeTimer);
      drawPins();
      return;
    }
    if (gesture.drag) {
      const at = spot(e.clientX, e.clientY), pin = layer.querySelector(`[data-pin="${gesture.pin}"]`);
      if (pin) { pin.style.left = `${at.x * 100}%`; pin.style.top = `${at.y * 100}%`; pin.classList.add("moving"); }
      gesture.at = at;
      return;
    }
    tx = gesture.tx + dx; ty = gesture.ty + dy; fitted = false;
    keepIn(); apply();
  });
  const end = (e) => {
    if (!pointers.delete(e.pointerId)) return;
    const g = gesture;
    if (pointers.size === 1 && g && g.pinch) {      // one finger lifted: the other drags on, and it was no tap
      const [p] = [...pointers.values()];
      gesture = { x: p.x, y: p.y, tx, ty, moved: Infinity };
      return;
    }
    if (pointers.size) return;
    gesture = null;
    if (!g || e.type === "pointercancel") return;
    if (g.bend && shaping) {
      if (g.moved >= 5) return saveSoon(0);
      if (g.bend.i === undefined) return;
      const twice = lastTap && lastTap.i === g.bend.i && Date.now() - lastTap.at < 500;   // a bend tapped twice goes
      lastTap = twice ? null : { i: g.bend.i, at: Date.now() };
      return twice ? dropBend(g.bend.i) : undefined;
    }
    if (shaping && g.moved < 5 && !g.pin && !g.road) return;      // a tap beside the road: still shaping it
    if (g.drag && g.at) return movePin(g.pin, g.at);
    if (g.moved >= 5) return;
    if (cutting) return cutAt(g.x, g.y);
    if (drawMode) return drawAt(g.target, g.x, g.y);
    if (g.pin) return openPin(g.pin);
    if (editing) return newPin(spot(e.clientX, e.clientY));
    if (g.road) return openRoad(g.road, g.route);
    if (g.trip) return openTrip(g.trip);
    if (!card.hidden) closeCard();
  };
  view.addEventListener("pointerup", end);
  view.addEventListener("pointercancel", end);
  view.addEventListener("pointerleave", () => {
    snapDot.hidden = true;
    if (drawing && drawing.hover) { drawing.hover = null; drawDraft(); }
  });
  view.addEventListener("wheel", (e) => {
    if (e.target.closest(".map-pop")) return;
    e.preventDefault();
    const r = rect();
    zoomAt(s * Math.exp(-e.deltaY * (e.deltaMode === 1 ? 0.05 : 0.0015)), e.clientX - r.left, e.clientY - r.top);
  }, { passive: false });
  view.addEventListener("dblclick", (e) => {
    if (editing || drawMode || shaping || cutting || e.target.closest(".map-pop, .map-pin, .map-nav")) return;
    const r = rect();
    zoomAt(s * 2, e.clientX - r.left, e.clientY - r.top);
  });
  view.addEventListener("keydown", (e) => {
    if (e.target.closest(".map-pop") && e.key !== "Escape") return;
    if (shaping && e.target.dataset && e.target.dataset.bend !== undefined) {      // a bend, from the keyboard
      const i = Number(e.target.dataset.bend), step = e.shiftKey ? 0.02 : 0.004, clip = (v) => Math.min(1, Math.max(0, v));
      const move = { ArrowLeft: [-step, 0], ArrowRight: [step, 0], ArrowUp: [0, -step], ArrowDown: [0, step] }[e.key];
      if (move) {
        const [x, y] = shaping.points[i];
        shaping.points[i] = [clip(x + move[0]), clip(y + move[1])];
        drawPins(); saveSoon(); e.preventDefault(); return;
      }
      if (e.key === "Delete" || e.key === "Backspace") { dropBend(i); e.preventDefault(); return; }
    }
    if (cutting && e.key === "Escape") { const id = cutting.road; stopCutting(); openRoad(id); e.preventDefault(); return; }
    if (drawMode && !e.target.closest(".map-pop, .route-label")) {     // drawing: Escape lets go of the road, then stops
      const keys = { Escape: () => (drawing ? ((drawing = null), drawTools(), drawDraft()) : setMode("")),
                     Backspace: () => undoPoint(), Enter: () => endInOpen() };
      if (keys[e.key] && (drawing || e.key === "Escape")) { keys[e.key](); e.preventDefault(); return; }
    }
    const step = 80, keys = { ArrowLeft: [step, 0], ArrowRight: [-step, 0], ArrowUp: [0, step], ArrowDown: [0, -step] };
    if (e.key === "+" || e.key === "=") zoomBy(1.5);
    else if (e.key === "-" || e.key === "_") zoomBy(1 / 1.5);
    else if (e.key === "0") fitAll();
    else if (keys[e.key]) { tx += keys[e.key][0]; ty += keys[e.key][1]; fitted = false; keepIn(); apply(); }
    else if (e.key === "Escape" && !card.hidden) { closeCard(); view.focus(); }
    else if (around && (e.key === "PageUp" || e.key === "PageDown")) navigate(`maps/${(e.key === "PageUp" ? around.prev : around.next).id}`);
    else return;
    e.preventDefault();
  });
  new ResizeObserver(() => { if (fitted) fitAll(); else { keepIn(); apply(); } }).observe(view);

  // -- the places written on it, read by the AI: faded pins until kept (they're pins then) or skipped
  let found = null;
  const findBox = el("section", { class: "map-found", hidden: true, "aria-label": "Places found on the map" });
  const foundMarks = () => (found ? [...found.found, ...found.new] : []).map((f) => el("span", {
    class: "map-pin suggested" + (f === found.hot ? " on" : ""), style: `left:${f.x * 100}%;top:${f.y * 100}%`, "aria-hidden": "true" },
    el("span", { class: "pin-mark" }), el("span", { class: "pin-label", dir: "auto", text: f.name || f.text })));
  const drop = (f) => { for (const k of ["found", "new"]) found[k] = found[k].filter((x) => x !== f); };
  const keep = async (f) => {
    const body = f.place ? { place: f.place, map: "" } : f.map ? { place: "", map: f.map } : { new_place: f.text };
    const next = await api(`/api/maps/${m.id}/pins`, jsonBody("POST", { ...body, x: f.x, y: f.y }));
    drop(f);
    await refresh(next, !f.place && !f.map);
  };
  const keepOne = (f) => async (e) => {
    const button = e.currentTarget;
    button.disabled = true;
    try { await keep(f); tell(f.place || f.map ? `${f.name} is pinned.` : `${f.text} is on the Places page now, and pinned.`); }
    catch (err) { tell(`Not pinned: ${err.message}`, true); button.disabled = false; return; }
    drawFound();
  };
  const keepAll = async (e) => {
    e.currentTarget.disabled = true;
    let kept = 0;
    for (const f of [...found.found]) {
      try { await keep(f); kept += 1; } catch (err) { tell(`${f.name}: not pinned: ${err.message}`, true); break; }
    }
    if (kept) tell(`${plural(kept, "pin")} kept. Drag any that sit a little off (Edit pins).`);
    drawFound();
  };
  const drawFound = () => {
    if (!found) { findBox.hidden = true; findBox.replaceChildren(); return; }
    const row = (f) => el("li", { onmouseenter: () => { found.hot = f; drawPins(); }, onmouseleave: () => { found.hot = null; drawPins(); } },
      el("button", { class: "link-btn", type: "button", dir: "auto", title: "Show it on the map", onclick: () => { found.hot = f; centreOn(f, fit * 2.5); drawPins(); } }, f.name || f.text),
      f.map ? el("span", { class: "muted small", text: "opens that map" })
        : f.name && f.text && f.text.toLowerCase() !== f.name.toLowerCase() ? el("span", { class: "muted small", dir: "auto", text: `written "${f.text}"` }) : null,
      el("span", { class: "found-actions" },
        el("button", { class: "btn btn-primary", type: "button", onclick: keepOne(f) }, f.place || f.map ? "Keep" : "Add the place and pin it"),
        el("button", { class: "btn", type: "button", onclick: () => { drop(f); drawPins(); drawFound(); } }, "Skip")));
    const none = !found.found.length && !found.new.length;
    findBox.replaceChildren(...[
      el("div", { class: "map-found-head" }, el("h3", { text: "Found on the map" }), el("span", { class: "muted small", text: `read by ${found.model}` })),
      none ? el("p", { class: "muted small", text: "Nothing left: every name it read is pinned here, or skipped." }) : null,
      found.found.length ? el("ul", { class: "found-list" }, found.found.map(row)) : null,
      found.new.length ? el("h4", { text: "Also written on it, not on the Places page yet" }) : null,
      found.new.length ? el("ul", { class: "found-list" }, found.new.map(row)) : null,
      el("p", { class: "muted small", text: "Faded pins are the AI's guesses: nothing is saved until you keep one. A kept pin can be dragged after (Edit pins)." }),
      el("div", { class: "form-actions" },
        found.found.length > 1 ? el("button", { class: "btn btn-primary", type: "button", onclick: keepAll }, `Keep all ${found.found.length}`) : null,
        el("button", { class: "btn", type: "button", onclick: () => { found = null; drawPins(); drawFound(); } }, none ? "Done" : "Skip the rest")),
    ].filter(Boolean));
    findBox.hidden = false;
  };
  if (findBtn) findBtn.addEventListener("click", async () => {
    findBtn.disabled = true;
    tell("The AI is looking at the map. It usually takes under a minute; when Google is busy, up to three.");
    try {
      found = await api(`/api/maps/${m.id}/find`, { method: "POST" });
      const n = found.found.length + found.new.length;
      tell(n ? `It found ${plural(n, "place")} not pinned here. Keep the ones in the right spot.` : "Every name it read is pinned here already.");
    } catch (e) { tell(`Couldn't read the map: ${e.message}`, true); }
    findBtn.disabled = false;
    drawPins();
    drawFound();
    if (found) findBox.scrollIntoView({ block: "nearest", behavior: "smooth" });
  });
  if (editBtn) editBtn.addEventListener("click", () => setMode(editing ? "" : "pins"));
  if (!m.w) img.addEventListener("load", () => { W = img.naturalWidth; H = img.naturalHeight; size(); fitAll(); drawPins(); }, { once: true });
  size();
  drawPins();
  return {
    node: el("div", { class: "map-box" }, tools, view, roadList, findBox),
    start(pinId) {
      requestAnimationFrame(() => {
        fitAll();
        const p = pinId && m.pins.find((x) => x.id === pinId);
        if (p) { centreOn(p, fit * 2.5); openPin(p.id); }
      });
    },
  };
}

// For the DM and editors, under the map: its name, the line under it, the place it shows, or delete it.
function mapEditBox(m, data, places) {
  const name = el("input", { type: "text", maxlength: 80, dir: "auto", value: m.name, "aria-label": "The map's name" });
  const about = el("input", { type: "text", maxlength: 300, dir: "auto", value: m.about, placeholder: "A line about it (optional)", "aria-label": "A line about the map" });
  const shows = el("select", { "aria-label": "The place this map shows" },
    el("option", { value: "" }, "No one place"),
    [...places.values()].sort((a, b) => a.title.localeCompare(b.title))
      .map((n) => el("option", { value: n.note, selected: n.note === m.place }, n.title)));
  // any map but this one and those inside it, as a tree
  const below = new Set(), tree = [];
  const under = (id) => { below.add(id); subMaps(data, id).forEach((k) => under(k.id)); };
  const walk = (id, depth) => subMaps(data, id).forEach((x) => { tree.push([x, depth]); walk(x.id, depth + 1); });
  under(m.id);
  walk("", 0);
  const inside = el("select", { "aria-label": "The map it's inside" },
    el("option", { value: "" }, "None: a top map"),
    tree.filter(([x]) => !below.has(x.id)).map(([x, depth]) => el("option", { value: x.id, selected: x.id === m.parent }, `${"\u2014 ".repeat(depth)}${x.name}`)));
  const across = el("input", { type: "number", min: "0", step: "any", inputmode: "decimal", value: m.scale ? m.scale.across : "",
    placeholder: "300", "aria-label": "How wide the map is, left edge to right" });
  const unit = el("select", { "aria-label": "In" }, ["miles", "km", "leagues", "feet"].map((u) =>
    el("option", { value: u, selected: u === (m.scale ? m.scale.unit : "miles") }, u)));
  const said = el("span", { class: "form-note", role: "status" });
  const save = el("button", { class: "btn btn-primary", type: "button" }, "Save");
  save.addEventListener("click", async () => {
    save.disabled = true;
    try {
      state.maps = await api(`/api/maps/${m.id}`, jsonBody("PUT", { name: name.value, about: about.value, place: shows.value, parent: inside.value,
        scale: across.value.trim() ? { across: Number(across.value), unit: unit.value } : {} }));
      loadMaps.reset();
      state.mapNote = { text: "Saved." };
      renderMap(m.id);
    } catch (e) { said.textContent = `Not saved: ${e.message}`; save.disabled = false; }
  });
  const remove = confirmButton(el("button", { class: "btn", type: "button", text: "Delete the map" }), "Delete it", async () => {
    try {
      await api(`/api/maps/${m.id}`, { method: "DELETE" });
      loadMaps.reset();
      const up = data.maps.find((x) => x.id === m.parent), kids = subMaps(data, m.id).length;
      state.mapNote = { text: `${m.name} is deleted. Its picture is in data\\Maps\\deleted, to bring back by hand.`
        + (kids ? ` Its sub-maps are now ${up ? `inside ${up.name}` : "top maps"}.` : "") };
      navigate(m.parent ? `maps/${m.parent}` : "maps");
    } catch (e) { said.textContent = `Not deleted: ${e.message}`; }
  });
  return el("details", { class: "map-add" }, el("summary", {}, "Change this map"),
    el("div", { class: "map-add-body" },
      el("label", {}, "Name", name), el("label", {}, "About", about),
      el("label", {}, "The map of", shows),
      el("p", { class: "muted small", text: "A place's pin on the other maps opens this one." }),
      el("label", {}, "Inside", inside),
      el("p", { class: "muted small", text: "The bigger map this one is a part of: a town's map inside its region's. Top maps are on the Maps page." }),
      el("label", {}, "How wide", el("span", { class: "map-scale" }, across, unit)),
      el("p", { class: "muted small", text: "From the picture's left edge to its right, as far as the table reckons. Its roads then show how long they are, and the chat knows how far it is by road. Empty for none." }),
      el("div", { class: "form-actions" }, save, remove, said)));
}

/* ---------------------------------------------------------------- routing */

// The address bar holds the page: "" is Home, #chat, #companions, #comics, #comics/<id>, #rules,
// #rules/sessions, #rules/book/<id>[/<n>], #npcs, #npcs/<id>, #places, #items, #maps, #maps/<id>[/<pin>], #connections[/<kind:id>],
// #lore, #sessions, #library, #glossary, #plans[/<id>],
// #suggestions, #people, #privileges, or #<character>.
function applyView() {
  const v = state.view, chat = v.kind === "chat", home = v.kind === "home";
  // the question box stays under the sessions, where clicking one fills it in
  $("#thread").hidden = !chat; $("#composer").hidden = !chat && !home && v.kind !== "sessions"; $("#profile").hidden = chat;
  // Home and the shelf of books have nothing for the side panel
  const bare = home || ["people", "privileges", "suggestions", "tasks", "npcs", "places", "items", "maps", "map", "connections", "recaps", "lore", "plans", "library", "glossary", "sessions", "art"].includes(v.kind) || (v.kind === "rules" && v.page === "books");
  app.classList.toggle("bare", bare);
  $("#open-catalog").hidden = bare;
  if (bare) closePanels();
  $("#trace").hidden = !chat; $("#cards").hidden = !chat; $("#appearances").hidden = chat;
  // the panel's button says what the panel holds here; on a phone, in a word
  const comic = v.kind === "comics" || v.kind === "comic";
  const [panel, short] = chat ? ["Sources", "Sources"] : comic ? ["Comic pages", "Pages"] : v.kind === "book" ? ["Contents", "Contents"]
    : ["Session moments", "Moments"];
  $("#catalog-title").textContent = panel;
  $("#panel-long").textContent = panel;
  $("#panel-short").textContent = short;
  $("#open-catalog").setAttribute("aria-label", `Show or hide ${panel.toLowerCase()}`);
  $("#open-catalog").title = `Show or hide ${panel.toLowerCase()}`;
  $("#close-catalog").setAttribute("aria-label", `Hide ${panel.toLowerCase()}`);
  if (chat) document.title = `${partyName() === "the party" ? "" : partyName() + " "}Lore`.trim();
}

function bookView(rest) {
  const [id, n] = rest.split("/");
  return { kind: "book", id, n: n === undefined || n === "" ? null : Number(n) };
}

/* ------------------------------------------------------------ page changes */
// Changing page cross-fades, and the portrait someone clicked flies to its place
// on the character's page (and back into the roster on the way home). Browsers
// without view transitions, and people who asked for less motion, just change page.
let flying = null, landing = null;
document.addEventListener("click", (e) => {
  const a = e.target.closest ? e.target.closest("a[href^='#']") : null;
  flying = a && $("img.avatar", a);
}, true);

function flyTo(node) {
  landing = node;
  node.classList.add("flies");
  node.style.viewTransitionName = "portrait";
  return node;
}

function viewChange(update) {
  if (!document.startViewTransition || calm()) return update();
  const from = flying || (state.view.kind === "character" ? $(".hero .avatar") : null);
  flying = landing = null;
  for (const x of document.querySelectorAll(".flies")) { x.classList.remove("flies"); x.style.viewTransitionName = ""; }
  if (from) { from.classList.add("flies"); from.style.viewTransitionName = "portrait"; }
  const t = document.startViewTransition(async () => {
    // A page slow to arrive isn't waited for: it shows up when it comes
    await Promise.race([Promise.resolve(update()).catch(() => {}), new Promise((r) => setTimeout(r, 300))]);
    if (from && from !== landing) from.style.viewTransitionName = "";
  });
  t.ready.catch(() => {});
}

async function route() {
  const hash = decodeURIComponent(location.hash.slice(1));
  const before = state.view;
  state.view = !hash ? { kind: "home" }
    : hash === "chat" ? { kind: "chat" }
    : hash === "people" ? { kind: "people" }
    : hash === "privileges" ? { kind: "privileges" }
    : hash === "suggestions" ? { kind: "suggestions" }
    : hash === "tasks" ? { kind: "tasks" }
    : hash === "tasks/give" ? { kind: "tasks", focus: "give" }
    : hash === "plans" ? { kind: "plans" }
    : hash.startsWith("plans/") ? { kind: "plans", id: hash.slice(6) }
    : hash === "npcs" ? { kind: "npcs" }
    : hash.startsWith("npcs/") ? { kind: "npc", id: hash.slice(5) }
    : hash === "lore" ? { kind: "lore" }
    : hash === "places" ? { kind: "places" }
    : hash === "items" ? { kind: "items" }
    : hash === "maps" ? { kind: "maps" }
    : hash === "connections" || hash.startsWith("connections/") ? { kind: "connections", focus: hash.slice(12) }
    : hash === "recaps" || hash.startsWith("recaps/") ? { kind: "recaps", id: decodeURIComponent(hash.slice(7)) || null }
    : hash.startsWith("maps/") ? { kind: "map", id: hash.split("/")[1], pin: hash.split("/")[2] || null }
    : hash === "sessions" ? { kind: "sessions" }
    : hash.startsWith("sessions/") ? { kind: "sessions", id: hash.slice(9) }
    : hash === "library" ? { kind: "library" }
    : hash === "glossary" ? { kind: "glossary" }
    : hash === "companions" ? { kind: "companions" }
    : hash === "comics" ? { kind: "comics" }
    : hash.startsWith("comics/") ? { kind: "comic", id: hash.slice(7) }
    : hash === "rules" || hash === "rules/books" ? { kind: "rules", page: "books" }
    : hash === "rules/sessions" ? { kind: "rules", page: "sessions" }
    : hash.startsWith("rules/book/") ? bookView(hash.slice(11))
    : hash.startsWith("art/") ? { kind: "art", id: hash.slice(4) }
    : { kind: "character", id: hash };
  state.cameFrom = before && before.kind === "character" ? before.id : null;
  applyView();
  closePanels();
  if (before && (before.kind !== state.view.kind || before.id !== state.view.id) && !layout.catalogHidden) {
    layout.catalogHidden = true;
    applyLayout();
  }
  markNav();
  if (before && lineKey(before) !== lineKey(state.view)) pageLine(lineKey(state.view));
  if (state.view.kind === "chat") { renderAll(); renderPartyList(); return; }
  if (state.view.kind === "home") { syncScope(); renderChatList(); renderHome(); renderPartyList(); return; }
  if (state.view.kind === "people") { $("#profile").scrollTop = 0; renderPeople(); return; }
  if (state.view.kind === "privileges") { $("#profile").scrollTop = 0; renderPrivileges(); return; }
  if (state.view.kind === "suggestions") { $("#profile").scrollTop = 0; renderSuggestions(); return; }
  if (state.view.kind === "plans") { $("#profile").scrollTop = 0; renderPartyList(); renderPlans(true); return; }
  if (state.view.kind === "tasks") { $("#profile").scrollTop = 0; renderTasks(); return; }
  if (state.view.kind === "library") { $("#profile").scrollTop = 0; renderLibrary(); return; }
  if (state.view.kind === "glossary") { $("#profile").scrollTop = 0; renderGlossary(); return; }
  if (state.view.kind === "sessions") { $("#profile").scrollTop = 0; renderSessions(); return; }
  if (state.view.kind === "rules" || state.view.kind === "book") {
    if (before.kind !== state.view.kind || before.page !== state.view.page) { state.ruleQuery = ""; state.ruleCategory = ""; state.ruleSession = ""; }
    if (state.nextRuleSession) { state.ruleSession = state.nextRuleSession; state.nextRuleSession = ""; }   // from a session's rulings
    state.editing = null;
    $("#profile").scrollTop = 0;
    await loadRules();
    renderRulesList();
    await renderRulesView();
    return;
  }
  $("#profile").scrollTop = 0;
  await loadParty();
  if (state.view.kind === "art") return renderArt(state.view.id);
  if (state.view.kind === "comics" || state.view.kind === "comic") {
    await loadComics();
    if (state.view.kind === "comics") renderComics(); else renderComic(state.view.id);
    return;
  }
  if (state.view.kind === "npcs") return renderNpcs();
  if (state.view.kind === "npc") return renderNpc(state.view.id);
  if (["lore", "places", "items"].includes(state.view.kind)) return renderLoreNotes();
  if (state.view.kind === "maps") return renderMaps();
  if (state.view.kind === "recaps") return renderRecaps(state.view.id);
  if (state.view.kind === "map") return renderMap(state.view.id, state.view.pin);
  if (state.view.kind === "connections") return renderConnections(state.view.focus || "");
  if (state.view.kind === "companions") renderCompanions();
  else if (state.view.kind === "character") await renderProfile(state.view.id);
}

// Shows the page at once (a link's hashchange comes later), and adds it to the history.
function navigate(hash) {
  if (decodeURIComponent(location.hash.slice(1)) !== hash) {
    history.pushState(null, "", hash ? `#${hash}` : location.pathname + location.search);
  }
  viewChange(route);
}

/* ----------------------------------------------------------------- status */

let statusTimer = null;
async function refreshStatus() {
  clearTimeout(statusTimer);
  let busy = false;
  try {
    const s = await api("/api/status");
    const firstLoad = !state.status, files = state.status && state.status.documents, glossed = state.status && state.status.glossary;
    const listened = state.status && state.status.listen;
    state.status = s;
    if (window.sound && s.sound) sound.keep(s.sound);     // theirs, as the server keeps them (another phone may have changed them)
    if (!firstLoad && listened !== s.listen && state.view.kind === "chat") renderThread();
    const canEdit = (s.can || []).includes("library");
    const canNumber = (s.can || []).includes("sessions");
    if (canNumber !== state.canNumber) {
      state.canNumber = canNumber;
      if (state.view.kind === "sessions") renderSessions();
    }
    if (canEdit !== state.canEdit) {
      state.canEdit = canEdit;
      document.body.classList.toggle("read-only", !canEdit);
      if (state.view.kind === "library") loadDocuments();
    }
    $("#account").hidden = !s.user;
    $("#people-link").hidden = $("#privileges-link").hidden = !(s.user && s.user.admin);
    $("#suggest-link").hidden = !s.user;
    const lore = s.lore || {}, waiting = lore.review ? lore.pending : lore.news;
    $("#suggest-badge").hidden = !waiting;
    $("#suggest-badge").textContent = waiting || "";
    $("#suggest-link").title = lore.review ? `${plural(lore.pending || 0, "suggestion")} waiting for you`
      : waiting ? `${plural(waiting, "new answer")} to what you sent` : "What you've suggested";
    $("#question").placeholder = PLACEHOLDER[state.scope] + questionsLeft();
    const plans = s.plans || {}, planNews = (plans.news || 0) + (plans.waiting || 0);
    $("#plans-link").hidden = !plans.open;
    $("#plans-badge").hidden = !planNews;
    $("#plans-badge").textContent = planNews || "";
    const toDo = (s.tasks || {}).open || 0;
    $("#tasks-link").hidden = !s.user;
    $("#tasks-badge").hidden = !toDo;
    $("#tasks-badge").textContent = toDo || "";
    $("#tasks-link").title = toDo ? `${plural(toDo, "task")} for you` : "Tasks";
    $("#give-task").hidden = !(s.user && (s.can || []).includes("tasks"));
    markMore();
    $("#plans-link").title = [plans.waiting ? `${plural(plans.waiting, "change")} waiting for you` : "",
      plans.news ? `${plural(plans.news, "plan")} with something new` : ""].filter(Boolean).join(", ") || "The guild's plans, and yours";
    if (firstLoad || files !== s.documents || glossed !== s.glossary) renderRulesList();   // the Library's and Glossary's counts
    const mine = JSON.stringify([s.user, lore, plans]);
    if (state.mine !== undefined && state.mine !== mine && state.view.kind === "home") fillHome();
    state.mine = mine;
    if (s.user) {
      $("#account-name").textContent = `${s.user.name}${({ admin: " · admin", dm: " · DM", editor: " · editor" })[s.user.role] || ""}`;
      $("#account-name").title = `Signed in as ${s.user.name}`;
    }
    $("#account-short").textContent = s.user ? s.user.name : "Site";
    const dot = $("#status-dot"), main = $("#status-main");
    if (s.warmup_error) { dot.className = "dot bad"; main.textContent = "Models failed to load"; }
    else if (s.ingesting) { dot.className = "dot busy"; main.textContent = "Indexing…"; busy = true; }
    else if (!s.models_loaded) { dot.className = "dot busy"; main.textContent = "Loading models…"; busy = true; }
    else if (!s.passages) { dot.className = "dot"; main.textContent = "No lore indexed yet"; }
    else { dot.className = "dot ok"; main.textContent = s.index_stale ? "Ready · re-index needed" : "Ready"; }
    $("#account-dot").className = dot.className;
    $("#account-menu summary").title = `${s.user ? `${s.user.name}, ` : ""}Sound, and the server: ${main.textContent}`;
    const rows = [
      ["Files", `${s.documents} (${Object.entries(s.kinds).map(([k, v]) => `${v} ${k}`).join(", ") || "none"})`],
      ["Passages", s.passages.toLocaleString()],
      ["Embedder", s.embedding_model.split("/").pop() + (s.index_stale ? " · re-index needed" : "")],
      ["Reranker", s.reranker ? s.reranker.split("/").pop() : "off"],
      ["Router", s.router],
      ["Answers", s.llm],
    ];
    if (s.warmup_error) rows.push(["Error", s.warmup_error]);
    $("#status-grid").replaceChildren(...rows.flatMap(([k, v]) => [el("dt", { text: k }), el("dd", { text: v })]));
    if (firstLoad && state.view.kind === "chat") { applyView(); if (!current()?.messages.length) renderThread(); }
    if (firstLoad && state.view.kind === "home") renderHome();
    if (firstLoad) greetOnReturn();
  } catch (e) {
    $("#status-dot").className = $("#account-dot").className = "dot bad";
    $("#status-main").textContent = "Server not reachable";
    busy = true;
  }
  statusTimer = setTimeout(refreshStatus, busy ? 3000 : 30000);
}

/* ------------------------------------------------------------------ theme */

const THEMES = ["system", "light", "dark"];
function applyTheme(name) {
  if (name === "system") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = name;
  try { name === "system" ? localStorage.removeItem("lorekeeper.theme") : localStorage.setItem("lorekeeper.theme", name); } catch (e) {}
  $("#theme").title = `Theme: ${name}`;
}

/* ------------------------------------------------------------------- wire */

function wire() {
  const textarea = $("#question");
  const grow = () => {
    textarea.style.height = "auto";
    const max = innerHeight * 0.4;
    textarea.style.height = Math.min(textarea.scrollHeight + 2, max) + "px";
    textarea.style.overflowY = textarea.scrollHeight > max ? "auto" : "hidden";
  };
  grow();
  textarea.addEventListener("input", grow);
  textarea.addEventListener("keydown", (e) => {
    if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); $("#composer").requestSubmit(); }
  });
  $("#composer").addEventListener("submit", (e) => {
    e.preventDefault();
    if (state.controller) { state.controller.abort(); return; }
    const q = textarea.value;
    if (!q.trim()) { textarea.focus(); return; }
    textarea.value = ""; grow();
    if (state.view.kind !== "chat") {   // asked on Home: a new conversation
      if (!current() || current().messages.length) newConversation(state.scope);
      navigate("chat");
    }
    ask(q);
  });

  $("#thread").addEventListener("click", (e) => {
    const cite = e.target.closest(".cite");
    if (!cite) return;
    const turn = cite.closest(".turn");
    flashSource(Number(turn.id.slice(2)), Number(cite.dataset.n));
  });

  $("#new-chat").addEventListener("click", () => {
    if (state.controller) return;
    const conv = current();
    if (!conv || conv.messages.length) newConversation();
    saveState(); navigate("chat"); closePanels(); textarea.focus();
  });
  for (const home of [$("#brand"), $("#home-link")]) {
    home.addEventListener("click", (e) => { e.preventDefault(); navigate(""); closePanels(); });
  }
  $("#focus-btn").addEventListener("click", () => ($("#focus-pop").hidden ? openFocus() : closeFocus(true)));
  $("#focus-pop").addEventListener("keydown", (e) => { if (e.key === "Escape") { e.stopPropagation(); closeFocus(true); } });
  $("#advanced-btn").addEventListener("click", () => {
    const open = $("#mode").hidden;
    $("#mode").hidden = !open;
    $("#advanced-btn").setAttribute("aria-expanded", String(open));
  });
  for (const input of document.querySelectorAll("#mode input")) input.addEventListener("change", syncMode);
  // Story or rules: a new conversation takes the choice; one already going keeps its own chat.
  for (const input of document.querySelectorAll("#scope input")) {
    input.addEventListener("change", () => {
      if (!input.checked) return;
      if (state.controller) { syncScope(); return; }
      state.scope = input.value;
      if (state.view.kind === "chat") {
        const conv = current();
        if (conv && conv.messages.length) newConversation(input.value);
        else if (conv) conv.scope = input.value;
        saveState(); renderAll();
      } else syncScope();
      textarea.focus();
    });
  }
  // On wide screens this hides and shows the side panel; on small ones it slides it over the page.
  $("#open-catalog").addEventListener("click", () => {
    if (!matchMedia(WIDE).matches) { app.classList.add("catalog-open"); $("#scrim").hidden = false; }
    else { layout.catalogHidden = !layout.catalogHidden; applyLayout(); }
  });
  $("#close-catalog").addEventListener("click", () => {
    if (matchMedia(WIDE).matches) { layout.catalogHidden = true; applyLayout(); } else closePanels();
  });
  $("#widen-catalog").addEventListener("click", () => {
    const wide = Math.round(innerWidth * 0.55);
    layout.catalog = $("#widen-catalog").classList.contains("on") ? LAYOUT_DEFAULT.catalog : wide;
    applyLayout();
  });
  makeResizer($("#catalog-resizer"), "catalog");
  addEventListener("resize", () => applyLayout(false));
  applyLayout(false);
  $("#scrim").addEventListener("click", closePanels);
  document.addEventListener("keydown", (e) => { if (e.key === "Escape") closePanels(); });

  $("#theme").addEventListener("click", () => {
    const now = document.documentElement.dataset.theme || "system";
    applyTheme(THEMES[(THEMES.indexOf(now) + 1) % THEMES.length]);
  });
  applyTheme(document.documentElement.dataset.theme || "system");
  confirmButton($("#sign-out-elsewhere"), "Sign out the others", async () => {
    const b = $("#sign-out-elsewhere");
    b.className = "link-btn";
    try {
      await api("/api/me/sign-out-elsewhere", { method: "POST" });
      b.textContent = "Signed out everywhere else";
    } catch (e) { b.textContent = `Not done: ${e.message}`; }
  });
  // the page open now, as the one a new task asks the players to look at
  $("#give-task").addEventListener("click", () => {
    const here = decodeURIComponent(location.hash.slice(1));
    state.taskLink = here.startsWith("tasks") ? "" : here;
    closeMenus();
    navigate("tasks/give");
  });

  restoreNav();
  wireMenus();
  wireSearch();
}

loadState();
wire();
{
  const conv = current();
  if (conv) { const last = conv.messages.map((m) => m.role).lastIndexOf("assistant"); state.selected = last >= 0 ? last : null; }
}
window.addEventListener("hashchange", () => viewChange(route));
route();
// sessions picked earlier may have been numbered since, on another device
if (state.focus.story.length || state.convs.some((c) => c.focus && c.focus.length)) loadFocusOptions().then(renameFocus, () => {});
refreshStatus();
Promise.all([loadParty(), loadComics()]).then(() => { if (state.view.kind === "chat" && !current()?.messages.length) renderThread(); });
// what the menus count
renderPartyList(); renderRulesList();
Promise.allSettled([loadNpcs(), loadLore(), loadSessions(), loadMaps()]).then(renderPartyList);
loadRules();
