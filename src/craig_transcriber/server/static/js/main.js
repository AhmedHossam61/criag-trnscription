"use strict";

/* Search, routing, the status, and starting the page. Loaded last: it starts everything. */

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

/* ---------------------------------------------------------------- routing */

// The address bar holds the page: "" is Home, #chat, #companions, #comics, #comics/<id>[/write/<n>], #rules,
// #rules/sessions, #rules/book/<id>[/<n>], #npcs, #npcs/<id>, #places, #items, #maps, #maps/<id>[/<pin>], #connections[/<kind:id>],
// #lore, #sessions, #knowledge[/<session>], #library, #glossary, #plans[/<id>],
// #suggestions, #people, #privileges, #art/<who>, #voice[/<who>], or #<character>.
function applyView() {
  const v = state.view, chat = v.kind === "chat", home = v.kind === "home";
  // the question box stays under the sessions, where clicking one fills it in
  $("#thread").hidden = !chat; $("#composer").hidden = !chat && !home && v.kind !== "sessions"; $("#profile").hidden = chat;
  // Home and the shelf of books have nothing for the side panel
  const bare = home || ["people", "privileges", "suggestions", "tasks", "npcs", "places", "items", "maps", "map", "connections", "recaps", "knowledge", "lore", "plans", "library", "glossary", "sessions", "art", "voice", "write"].includes(v.kind) || (v.kind === "rules" && v.page === "books");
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

// What's after the #, as text: a link with a stray % in it is read as it's written instead of stopping the page
function fromHash(text) {
  try { return decodeURIComponent(text); } catch (e) { return text; }
}

// Leaving a page with text typed and not saved: the page stays, and a bar asks first
let leaveAnyway = null;
function askToLeave(hash) {
  history.replaceState(history.state, "", state.here ? `#${state.here}` : location.pathname + location.search);
  $("#leave-bar")?.remove();
  const bar = el("div", { class: "leave-bar", id: "leave-bar", role: "alertdialog", "aria-label": "Unsaved text" },
    el("span", { text: "Something typed on this page isn't saved yet." }),
    el("button", { class: "btn", type: "button", text: "Stay", onclick: () => bar.remove() }),
    el("button", { class: "btn btn-danger", type: "button", text: "Leave it", onclick: () => { bar.remove(); leaveAnyway = hash; navigate(hash); } }));
  document.body.append(bar);
  bar.querySelector("button").focus();
}
window.addEventListener("beforeunload", (e) => { if (!$("#profile").hidden && unsaved()) e.preventDefault(); });

async function route() {
  const hash = fromHash(location.hash.slice(1));
  if (state.view && !$("#profile").hidden && leaveAnyway !== hash && unsaved()) return askToLeave(hash);
  leaveAnyway = null;
  $("#leave-bar")?.remove();
  state.here = hash;
  const before = state.view;
  state.view = !hash || hash === "home" ? { kind: "home" }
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
    : hash === "recaps" || hash.startsWith("recaps/") ? { kind: "recaps", id: hash.slice(7) || null }
    : hash.startsWith("maps/") ? { kind: "map", id: hash.split("/")[1], pin: hash.split("/")[2] || null }
    : hash === "sessions" ? { kind: "sessions" }
    : hash.startsWith("sessions/") ? { kind: "sessions", id: hash.slice(9) }
    : hash === "knowledge" || hash.startsWith("knowledge/") ? { kind: "knowledge", id: hash.slice(10) || null }
    : hash === "library" ? { kind: "library" }
    : hash === "glossary" ? { kind: "glossary" }
    : hash === "companions" ? { kind: "companions" }
    : hash === "comics" ? { kind: "comics" }
    : /^comics\/[^/]+\/write(\/|$)/.test(hash) && window.renderWriter ? { kind: "write", id: hash.split("/")[1], n: hash.split("/")[3] }
    : hash.startsWith("comics/") ? { kind: "comic", id: hash.split("/")[1] }
    : hash === "rules" || hash === "rules/books" ? { kind: "rules", page: "books" }
    : hash === "rules/sessions" ? { kind: "rules", page: "sessions" }
    : hash.startsWith("rules/book/") ? bookView(hash.slice(11))
    : hash.startsWith("art/") ? { kind: "art", id: hash.slice(4) }
    : hash === "voice" || hash.startsWith("voice/") ? { kind: "voice", id: hash.slice(6) }
    : { kind: "character", id: hash };
  state.cameFrom = before && before.kind === "character" ? before.id : null;
  applyView();
  if (window.hereChanged) hereChanged();      // (a site not restarted since here.js came has a page without it)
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
  if (state.view.kind === "knowledge") { $("#profile").scrollTop = 0; renderKnowledge(); return; }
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
  if (state.view.kind === "art" || state.view.kind === "voice") return renderArt(state.view.id);
  if (["comics", "comic", "write"].includes(state.view.kind)) {
    await loadComics();
    if (state.view.kind === "write") await renderWriter(state.view.id, state.view.n);
    else if (state.view.kind === "comics") renderComics(); else renderComic(state.view.id);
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
  if (fromHash(location.hash.slice(1)) !== hash) {
    // from a phone's menu sheet: the page takes the sheet's place in the history, so Back skips it
    history[history.state && history.state.sheet ? "replaceState" : "pushState"](null, "", hash ? `#${hash}` : location.pathname + location.search);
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
    state.canStrong = (s.can || []).includes("strong_model");
    if (!state.canStrong && $("#strong").checked) { $("#strong").checked = false; syncMode(); }
    $("#strong-pick").hidden = $("#mode").hidden || !state.canStrong;
    const canNumber = (s.can || []).includes("sessions"), canDelete = (s.can || []).includes("delete_sessions");
    const canReset = (s.can || []).includes("reset_sessions");
    if (canNumber !== state.canNumber || canDelete !== state.canDelete || canReset !== state.canReset) {
      state.canNumber = canNumber;
      state.canDelete = canDelete;
      state.canReset = canReset;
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
    if (window.hereCount) { hereCount(s); if (firstLoad) sayHere(); }
    $("#plans-link").title = [plans.waiting ? `${plural(plans.waiting, "change")} waiting for you` : "",
      plans.news ? `${plural(plans.news, "plan")} with something new` : ""].filter(Boolean).join(", ") || "The guild's plans, and yours";
    if (firstLoad) renderPartyList();        // the pages only some roles have
    if (firstLoad || files !== s.documents || glossed !== s.glossary) renderRulesList();   // the Library's and Glossary's counts
    const mine = JSON.stringify([s.user, lore, plans]);
    if (state.mine !== undefined && (state.mine !== mine || state.homeLater) && state.view.kind === "home") fillHome();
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
    $("#account-menu summary").title = `${s.here ? `${s.here} ${s.here === 1 ? "other" : "others"} on the site now. ` : ""}${s.user ? `${s.user.name}, ` : ""}Sound, and the server: ${main.textContent}`;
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
    $("#strong-pick").hidden = !open || !state.canStrong;
    $("#advanced-btn").setAttribute("aria-expanded", String(open));
  });
  for (const input of document.querySelectorAll("#mode input, #strong")) input.addEventListener("change", syncMode);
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
    const here = fromHash(location.hash.slice(1));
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
