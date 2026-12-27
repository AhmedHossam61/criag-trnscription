"use strict";

/* The party's lore: chat over the campaign's documents and session transcripts.
   Conversations live in this browser (localStorage); documents and the index
   live on the server. The server streams each answer as server-sent events:
   route -> plan (one per search round) -> sources -> token... -> done | error.
   Each conversation is with one of two chats: the story (notes, sheets,
   sessions) or the rules (rulebooks, house rules, rulings, and the story).

   The script is one file per page or two (static/js), loaded by index.html in its
   order: this one first, main.js last, which starts everything. They share one
   scope, as plain scripts do, so a page's file uses what this one defines; only
   what runs as a file loads (once() below, say) must come from an earlier one. */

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

// Each sign-in's chats apart: on a shared computer the next player doesn't see the last one's
const SIGNED_IN = document.querySelector('meta[name="signed-in"]')?.content || "";
const SHARED_KEY = "lorekeeper.v1";
const STORE_KEY = SIGNED_IN ? `${SHARED_KEY}:${SIGNED_IN}` : SHARED_KEY;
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
  canStrong: false,   // may have the stronger model answer (Advanced → Stronger model)
  canDelete: false,   // may delete sessions, with what belongs to them
  canReset: false,    // may reset a session: what was found in it taken off, then read again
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
  let saved = storage.get(STORE_KEY, null);
  if (!saved && STORE_KEY !== SHARED_KEY) {
    // kept before chats were each sign-in's own: the first to sign in here takes them, and they're no one else's
    saved = storage.get(SHARED_KEY, null);
    if (saved) { storage.set(STORE_KEY, saved); try { localStorage.removeItem(SHARED_KEY); } catch (e) {} }
  }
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

// Text typed into a page and not saved yet: a field's value when it was first touched, to compare with now.
// Saving redraws the form, so a saved field is a new one; search boxes aren't writing.
const typedFrom = new WeakMap();
const firstTouch = (e) => {
  const x = e.target;
  if (x.matches && x.matches("textarea, input:not([type]), input[type=text], input[type=number], input[type=date], [contenteditable]") && !typedFrom.has(x)) {
    typedFrom.set(x, x.isContentEditable ? x.textContent : x.value);
  }
};
document.addEventListener("focusin", firstTouch);
document.addEventListener("beforeinput", firstTouch);      // (a window without focus sends no focusin)

function unsaved(root = $("#profile")) {
  if (!root) return false;
  if (window.writerUnsaved && writerUnsaved()) return true;       // a comic's page, which knows what it saved itself
  return [...root.querySelectorAll("textarea, input, [contenteditable]")].some((x) =>
    typedFrom.has(x) && !x.closest("[data-own-save]") && (x.isContentEditable ? x.textContent : x.value).trim() !== typedFrom.get(x).trim());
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
      // kept to files that are all gone: other files, then Try again; or everything, at once
      msg.focusGone ? el("button", { class: "btn", type: "button", onclick: () => openFocus() }, "Pick other files") : null,
      msg.focusGone ? el("button", { class: "btn", type: "button", onclick: () => {
        conv.focus = []; state.focus[scopeOf(conv)] = []; saveState(); syncFocus(); regenerate(i);
      } }, "Search everything") : null,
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
        finishedComics().length ? el("a", { href: "#comics", class: "comp" },
          el("img", { class: "avatar xs cover", src: sizedImage(finishedComics()[0].pages[0], 96), alt: "", loading: "lazy" }), "Comics") : null)));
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
      // a passage is known by its file and its place in it: after the file changed, that place holds other words
      if (p.text.trim() !== s.text.trim()) { context.textContent = "Its file has changed since this answer: no context to show"; return; }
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
  const narrow = matchMedia(NARROW);
  // On a phone a menu is a sheet, and Back closes it as it would an app's, instead of leaving the page:
  // opening one adds a step to the history, and closing it any other way takes that step back off.
  const sheetShown = () => history.state && history.state.sheet;
  for (const d of menus()) {
    d.addEventListener("toggle", () => {
      if (d.open) closeMenus(d);
      if (d.open && narrow.matches && !sheetShown()) history.pushState({ sheet: true }, "");
      else if (!d.open && sheetShown() && !menus().some((m) => m.open)) history.back();
    });
  }
  window.addEventListener("popstate", () => { if (menus().some((m) => m.open)) closeMenus(); });
  document.addEventListener("click", (e) => {
    if (!e.target.isConnected) return;          // a list drawn again under the click
    // a page picked from a sheet takes the sheet's step in the history
    const a = e.target.closest("#masthead details.nav-group[open] a[href^='#']");
    if (a && sheetShown() && !(e.ctrlKey || e.metaKey || e.shiftKey)) { e.preventDefault(); navigate(fromHash(a.getAttribute("href").slice(1))); }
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
  if (v.kind === "comic" || v.kind === "write") return "#comics";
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
    throw Object.assign(new Error(detail), { status: res.status });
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
    const strong = Boolean(state.canStrong && $("#strong").checked);
    await streamChat({ question, history, mode, scope: scopeOf(conv), focus, strong }, (ev) => {
      if (ev.type === "route") msg.route = ev;
      else if (ev.type === "plan") { msg.plans.push(ev); renderCatalog(); }
      else if (ev.type === "sources") { msg.sources = ev.sources; renderCatalog(); }
      else if (ev.type === "token") msg.content += ev.text;
      else if (ev.type === "restart") msg.content = "";
      else if (ev.type === "done") { msg.content = ev.answer; msg.model = ev.model; msg.timing = ev.timing; }
      else if (ev.type === "error") { msg.error = ev.message; msg.focusGone = ev.code === "focus_gone"; }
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

// Auto / One-step / Multi-step and the stronger model wait behind "Advanced"; the button says
// when one is forced or the stronger model is on.
function syncMode() {
  const mode = new FormData($("#composer")).get("mode") || "auto";
  const btn = $("#advanced-btn");
  const said = [mode === "single" ? "One-step search" : mode === "multi" ? "Multi-step search" : "",
    $("#strong").checked ? "Stronger model" : ""].filter(Boolean);
  btn.textContent = said.join(" · ") || "Advanced";
  btn.classList.toggle("on", said.length > 0);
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
