"use strict";

/* The party: each character's page and their story. */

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
  if (voiceOwners().length) items.push(navRow("#voice", "Voices", "samples, lines and conversations"));
  $("#party-list").replaceChildren(...items);
  const npcs = state.npcs && state.npcs.npcs, starred = npcs ? npcs.filter((n) => n.starred).length : 0;
  const notes = state.lore && state.lore.notes, sessions = state.sessions, comics = state.comics;
  const places = notes ? notes.filter(isPlace).length : 0, maps = state.maps && state.maps.maps;
  const things = notes ? notes.filter(isItem).length : 0;
  // what happened at the table, and the world it happened in
  $("#chronicle-list").replaceChildren(
    navRow("#sessions", "Sessions", !sessions ? "" : sessions.length ? plural(chronicle(sessions).length, "session") : "none yet"),
    ...(mayKnow() ? [navRow("#knowledge", "Knowledge", "what the AI found, asks and proposes")] : []),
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
    section.append(el("p", { class: "muted note", text: "Character sheet unavailable." }), tools || setup(c.role === "main"
      ? `Put ${c.name}'s PDF in data/documents/characters, then set sheet = "data/documents/characters/${c.name}.pdf" for them in config/party.toml.`
      : `Notes about ${c.name} can go in data/documents/lore; set sheet in config/party.toml to show one here.`) || "");
    return section;
  }
  if (c.sheet.error) {
    section.append(el("p", { class: "muted note", text: "The character sheet can't be shown right now." }),
      ...[tools, setup(`${c.sheet.path} can't be read: ${c.sheet.error}`)].filter(Boolean));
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

// A link to a page the site doesn't have (an old one, or mistyped): say so, under its own title, with the way home.
function noSuchPage(what) {
  $("#chat-title").textContent = "No such page";
  document.title = `No such page · ${partyName()} Lore`;
  $("#profile").replaceChildren(el("div", { class: "profile-inner" },
    el("h2", { text: "No such page" }),
    el("p", { class: "muted", dir: "auto", text: `The site has no page called "${what}". It may have been renamed or taken off.` }),
    el("p", {}, el("a", { href: "#", text: "Go to Home" }), " · ",
      el("button", { class: "link-btn", type: "button", text: "Search the site", onclick: openSearch }))));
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
  const originsReady = loadOrigins().catch(() => null);
  try { c = await api(`/api/party/${encodeURIComponent(id)}`); await levelsReady; await originsReady; }
  catch (e) {
    if (state.view.kind !== "character" || state.view.id !== id) return;   // another page is showing now
    if (e.status === 404 && !card) return noSuchPage(id);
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
        originNote(c.name),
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
      c.can_change_art ? el("div", { class: "art-links" }, el("a", { class: "art-link", href: `#art/${c.id}` }, "Change picture or greeting"),
        el("a", { class: "art-link", href: `#voice/${c.id}` }, "Voice and lines")) : null));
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
