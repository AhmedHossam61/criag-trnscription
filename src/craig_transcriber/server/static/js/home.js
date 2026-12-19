"use strict";

/* Home, and what's new since the last visit. */

/* ------------------------------------------------------------------- home */

// The front page: the party's crest and name, then a room for each part of the
// archive, each shown by what it holds. The question box stays at the bottom.
const loadSessions = once(async () => (state.sessions = (await api("/api/sessions")).sessions));
const recordings = () => (state.sessions || []).filter((d) => d.kind === "recording");

// One entry per session. Recordings with the same number (or, with none, the same day and name)
// are its parts, in the order the server calls them "part 1", "part 2". Notes files with no
// recording and the same number are one session too, with each file's notes.
function chronicle(all = state.sessions || []) {
  const groups = new Map();
  for (const d of all) {
    const key = d.kind !== "recording" ? `notes ${d.number}` : d.number ? `n ${d.number}` : `d ${d.date || d.session} ${d.name}`;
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
  // a recap being edited, a half-filled form: kept as it is, and Home catches up once it's saved
  if (unsaved(rooms)) { state.homeLater = true; return; }
  state.homeLater = false;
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
      el("div", { class: "art-links" }, el("a", { class: "art-link", href: "#art/dm" }, "Your picture and greeting"),
        el("a", { class: "art-link", href: "#voice/dm" }, "Your voice and lines"))));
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

// Set the question box up for one session: the story chat, searching only that session. What a session is
// comes from the chat's own list of sessions (the server's): its recordings, its notes and what was settled from them.
async function askAboutSession(d) {
  if (state.controller) return;
  const paths = (d.parts || [d]).map((x) => x.path);
  const options = await loadFocusOptions().catch(() => null);
  const listed = ((options && options.story) || []).find((g) => g.group === "Sessions");
  const items = listed ? listed.items.filter((it) => it.ids.some((id) => paths.includes(id))) : [];
  const ids = [...new Set([...paths, ...items.flatMap((it) => it.ids)])];
  state.scope = "story";
  state.focus.story = [{ key: items.length === 1 ? focusKey(items[0]) : ids.join("|"),
                         title: d.parts && d.parts.length > 1 ? sessionHeading(d) : d.title, ids }];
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
