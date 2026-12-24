"use strict";

/* Voices: the chat read aloud, the Picture and voice page, the Voices page with its conversations,
   and the lines said as a page opens. */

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
// in assets/ changes, so the original stays a click away. Their voice has a page of
// its own (Voices, #voice/<who>): the samples the voice clone learns from, the clone
// that says whatever they type, the lines said as a page opens, and the conversations.

// Whose voices this login may change: their own character's, or everyone's and the DM's (Change anyone's picture and voice)
// (as the server's may_change_art has it)
function voiceOwners() {
  const art = Boolean(state.status && (state.status.can || []).includes("art"));
  const me = state.status && state.status.user && state.status.user.character;
  return [...(state.party ? state.party.characters : []).filter((c) => art || c.id === me).map((c) => ({ id: c.id, name: c.name })),
    ...(art ? [{ id: "dm", name: "The DM" }] : [])];
}
const artShown = (owner) => ["art", "voice"].includes(state.view.kind) && state.view.id === owner;

async function renderArt(owner) {
  const voices = state.view.kind === "voice";
  if (voices && !owner) {                        // #voice: their own, else the first they may change
    if (!state.status) await refreshStatus();
    const me = state.status && state.status.user, mine = voiceOwners();
    const own = me && mine.find((o) => o.id === (me.character || (me.role === "dm" ? "dm" : "")));
    owner = (own || mine[0] || {}).id;
    if (!owner) {
      pageTitle("Voices");
      $("#profile").replaceChildren(el("div", { class: "profile-inner" }, el("p", { class: "muted note",
        text: "No voice here is yours to change: a player changes their own character's, once their login plays them (People)." })));
      return;
    }
    history.replaceState(null, "", `#voice/${owner}`);
    state.view.id = owner;
  }
  const c = state.party && state.party.characters.find((x) => x.id === owner);
  pageTitle(`${owner === "dm" ? "Dungeon Master" : c ? c.name : owner}: ${voices ? "voice" : "picture and voice"}`);
  let a;
  try { a = await api(`/api/art/${encodeURIComponent(owner)}`); }
  catch (e) {
    $("#profile").replaceChildren(el("div", { class: "profile-inner" }, el("div", { class: "error-box", role: "alert", text: e.message })));
    return;
  }
  if (artShown(owner)) drawArt(a);
}

function drawArt(a, note = null) {
  const voices = state.view.kind === "voice";   // the Voices page: samples, the clone, lines and conversations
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
    if (artShown(a.owner)) drawArt(next, typeof said === "function" ? said(next) : { text: said });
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
    el("p", { class: "form-hint" }, `What ${greeted} hears on signing in${dm ? "" : `, and the voice on ${a.name}'s page`}: MP3, M4A, OGG, Opus, WAV or AAC. Or greet with one of the samples, or something the clone said, on `,
      el("a", { href: `#voice/${a.owner}` }, `${whose} Voices page`), "."),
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
      const tags = localFirst ? el("p", { class: "form-hint", text: "[pause] makes a silence ([brief pause] and [long pause] too), and [laughs] and [sighs] are sounds. A mood in brackets, [angry] or [Quiet anger, firm voice], isn't read out: what follows it is said from the sample whose mood suits it (Mood, beside each sample), since the voice takes its mood from the sample. A new mood further on changes the sample there, and the parts are joined: [Dry] Well, well… [Brief pause, amused] I trust you slept. Without a mood, it's said from the usual sample." }) : null;
      // Or the sample to say it from, chosen by hand
      const voiced = a.samples.filter((s) => s.text.replace(/\[[^\[\]\n]*\]/g, "").trim());
      const like = localFirst && voiced.length > 1 ? el("select", { class: "art-like" },
        el("option", { value: "" }, "As each [mood] in it says, else as usual"),
        voiced.map((s) => el("option", { value: s.id }, `${s.mood || "No mood"}: “${clip(s.text.replace(/\[[^\[\]\n]*\]/g, "").trim(), 44)}”`))) : null;
      // Or a second model on this PC, to compare: the same line, said by each
      const choices = a.choices || [];
      const by = choices.length ? el("select", { class: "art-like" },
        el("option", { value: "" }, a.keys[0] || "The usual voice"),
        choices.map((c) => el("option", { value: c.id }, c.label))) : null;
      const byHint = by ? el("p", { class: "form-hint", text: `To compare: say the same line with each, and every phrase below says which said it.${choices.some((c) => c.english_only) ? ` ${choices.filter((c) => c.english_only).map((c) => c.label).join(", ")} says English only, and leaves [laughs] and [sighs] out.` : ""}` }) : null;
      const form = el("form", { class: "art-say" }, el("label", { class: "field" }, el("span", { text: "Say something" }), text),
        tags, like ? el("label", { class: "field art-like-field" }, el("span", { text: "Say it like" }), like) : null,
        by ? el("label", { class: "field art-like-field" }, el("span", { text: "Said by" }), by) : null, byHint,
        el("div", { class: "art-buttons" }, go, count));
      form.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (!text.value.trim()) return text.focus();
        go.disabled = true;
        go.textContent = "Saying it…";
        if (localFirst || (by && by.value)) tell("This PC is saying it. After a few quiet minutes the first phrase takes longer: the model is waking up.");
        const ok = await act(() => api(`${base}/say`, jsonBody("POST", { text: text.value, sample: like ? like.value : "", model: by ? by.value : "" })), (next) => {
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
  const GROUPS = [["page", "Pages"], ["to", "Speaking to someone, on their page"], ["from", "Answering who comes to this page"]];
  // which pages have a line, and who waits for an answer
  const hasLine = (k) => a.lines.some((l) => l.page === k && !l.off && l.url);
  const covered = (k) => hasLine(k) || (groupOf(k) === "from" && hasLine("from:anyone"));
  const nameOf = { dm: "the DM" };
  Object.entries(a.pages).forEach(([k, v]) => {
    const id = k.replace(/^(to|from):/, "");
    if (id !== k && id !== "anyone") nameOf[id] = v.replace(/^Opening (.*)'s page$/, "$1").replace(/^Answering /, "");
  });
  const Name = (id) => nameOf[id].replace(/^the/, "The");
  const waiting = a.talk.to_me.filter((id) => !covered(`from:${id}`));
  const unanswered = Object.keys(a.pages).filter((k) => groupOf(k) === "to" && hasLine(k) && !a.talk.answer_me.includes(k.slice(3)));
  const empty = Object.keys(a.pages).filter((k) => !covered(k));
  const mark = (k) => (waiting.includes(k.slice(5)) && groupOf(k) === "from" ? " · waiting for an answer" : covered(k) ? "" : " · no line yet");
  const linePage = el("select", { "aria-label": "For which page" },
    GROUPS.map(([g, label]) => {
      const pages = Object.entries(a.pages).filter(([k]) => groupOf(k) === g);
      return pages.length ? el("optgroup", { label }, pages.map(([k, v]) => el("option", { value: k, text: v + mark(k) }))) : null;
    }));
  if (waiting.length) linePage.value = `from:${waiting[0]}`;
  const asked = state.linePage && a.pages[state.linePage];    // an empty square of the conversations, to fill
  if (asked) linePage.value = state.linePage;
  state.linePage = "";
  const pageHint = el("p", { class: "form-hint" });
  const sayHint = () => {
    const k = linePage.value, them = a.pages[k].replace(/^Opening (.*)'s page$/, "$1").replace(/^Answering /, "");
    pageHint.textContent = groupOf(k) === "to" ? `Said as ${greeted} opens ${them}'s page. ${them} then answers with one of their lines for ${a.name}, if they have one (their Voices page, Answering ${a.name}).`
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
    // it grows with the line, and keeps its line breaks: a pasted line with its [directions] stays readable
    const text = el("textarea", { class: "line-text", rows: 2, dir: "auto", maxlength: a.max_phrase,
      placeholder: "What they say as the page opens: [a mood] before the words, and a new one where it changes",
      "aria-label": "A line for the clone to say" });
    const grow = () => { text.style.height = "auto"; text.style.height = `${text.scrollHeight + 2}px`; };
    text.addEventListener("input", grow);
    const go = el("button", { class: "btn", type: "button" }, "Say it as a line");
    text.addEventListener("keydown", (e) => { if (e.key === "Enter" && (e.ctrlKey || e.metaKey)) go.click(); });
    go.addEventListener("click", async () => {
      if (!text.value.trim()) return tell("Write what they should say.", true);
      const form = new FormData();
      form.append("text", text.value.trim());
      go.disabled = true; go.textContent = "Saying it…";
      if (!(await addLines(form, "Said, and kept as a line"))) { go.disabled = false; go.textContent = "Say it as a line"; }
    });
    lineAdders.append(el("div", { class: "line-from line-say" }, text,
      el("div", { class: "art-buttons" }, go, el("span", { class: "art-sub", text: "Ctrl+Enter says it too" }))));
  }
  const pickPage = (k) => { linePage.value = k; sayHint(); linePage.focus(); };
  const pageButton = (k) => el("button", { class: "chip line-todo", type: "button", onclick: () => pickPage(k) }, a.pages[k]);
  const me = dm ? "the DM" : a.name;
  const todo = el("div", { class: "line-todos" },
    waiting.map((id) => el("p", { class: "line-wait" },
      `${Name(id)} speaks to ${a.name} on this page, and ${a.name} has no answer yet: `, pageButton(`from:${id}`))),
    unanswered.map((k) => el("p", { class: "line-wait" },
      `${Name(k.slice(3))} has no answer yet for ${me} on their page (theirs to add: Answering ${dm ? "the DM" : a.name}, or Answering anyone else).`)),
    el("p", { class: "art-sub", text: `${Object.keys(a.pages).length - empty.length} of ${plural(Object.keys(a.pages).length, "page")} have a line${hasLine("from:anyone") ? " (Answering anyone else stands in for the answers with none of their own)" : ""}.` }),
    empty.length ? el("details", { class: "sugg-more" },
      el("summary", {}, `No line yet (${empty.length})`),
      GROUPS.map(([g, label]) => {
        const none = empty.filter((k) => groupOf(k) === g);
        return none.length ? el("div", { class: "line-todo-group" }, el("span", { class: "art-sub", text: label }),
          el("div", { class: "line-todo-list" }, none.map(pageButton))) : null;
      })) : null);
  const lines = el("section", { class: "art-section" },
    el("h3", { text: "Lines for each page" }),
    el("p", { class: "form-hint", text: `What ${dm ? "the DM" : a.name} says as ${greeted} opens a page: one of its lines at random, never the same one twice running, at most once every few minutes, and never over another sound. Only ${greeted} hears them${dm ? "" : `, but for ${a.name}'s answers, which whoever came to the page hears`}. A recording, or the clone's voice. Switched off, a line stays here.` }),
    todo,
    ...Object.entries(a.pages).map(([k, v]) => {
      const mine = a.lines.filter((l) => l.page === k);
      return mine.length ? el("div", { class: "line-page" }, el("h4", { text: v }), el("ul", { class: "art-list" }, mine.map(lineRow))) : null;
    }).filter(Boolean),
    lineAdders);

  // -- put aside, to bring back
  const KIND = { picture: "Picture", sample: "Sample", phrase: "Said by the clone", line: "Line" };
  const gone = a.deleted.filter((d) => (d.kind === "picture") !== voices);     // each page its own
  const deleted = gone.length ? el("details", { class: "sugg-more art-deleted" },
    el("summary", {}, `Deleted (${gone.length})`),
    el("ul", { class: "art-list" }, gone.map((d) => el("li", { class: "art-row" },
      !d.url ? el("span") : d.kind !== "picture" ? hearButton(d.url, "Hear it", { timed: true })
        : el("a", { class: "art-mini", href: d.url, target: "_blank", rel: "noopener", "aria-label": `${d.name}: the whole picture` },
          d.video ? el("span", { class: "change-tag", text: "Video" }) : el("img", { src: sizedImage(d.url, 96), alt: "" })),
      el("span", { class: "art-said", dir: "auto", text: d.kind === "phrase" || d.kind === "line" ? d.text || d.name : d.name }),
      el("span", { class: "art-sub", text: `${KIND[d.kind]} · deleted by ${d.deleted_by} on ${d.deleted.slice(0, 10)}` }),
      el("span", { class: "art-actions" }, el("button", { class: "btn", type: "button",
        onclick: () => act(() => api(`${base}/items/${d.id}/restore`, jsonBody("POST", {})), `${named(d)} is back.`, false) }, "Restore")))))) : null;

  const eyebrow = el("div", { class: "eyebrow" }, dm ? "Dungeon Master" : el("a", { href: `#${a.owner}` }, a.name));
  if (!voices) {
    $("#profile").replaceChildren(el("div", { class: "profile-inner art-page" },
      el("header", { class: "page-head" }, eyebrow,
        el("h2", { text: "Picture and voice" }),
        el("p", { class: "muted" }, `Change ${whose} picture and the voice that greets ${greeted}. The originals, and everything put up here, stay to go back to. The voice samples, the voice clone and the lines said as a page opens are on `,
          el("a", { href: `#voice/${a.owner}` }, `${whose} Voices page`), ".")),
      status, picture, voice, deleted));
    return;
  }
  // whose voice: a player has their own, the DM everyone's
  const owners = voiceOwners();
  const picks = owners.length > 1 ? el("nav", { class: "voice-picks", "aria-label": "Whose voice" }, owners.map((o) =>
    el("a", { class: "chip" + (o.id === a.owner ? " on" : ""), href: `#voice/${o.id}`, "aria-current": o.id === a.owner ? "page" : null }, o.name))) : null;
  const talk = el("section", { class: "art-section talk" },
    el("h3", { text: "Conversations" }),
    el("p", { class: "form-hint", text: "On each character's page (across the top), what whoever opens it says (down the side), and what the character answers them. Press ▶ to hear the two in turn. An empty square is a conversation with no line yet: press its “nothing yet”, “no line” or “no answer” to add one." }),
    el("p", { class: "muted small", text: "Reading the conversations…" }));
  drawTalk(talk, a.owner);
  $("#profile").replaceChildren(el("div", { class: "profile-inner art-page" },
    el("header", { class: "page-head" }, eyebrow,
      el("h2", { text: dm ? "The DM's voice" : `${a.name}'s voice` }),
      el("p", { class: "muted" }, `The samples ${whose} voice clone learns from, the clone that says whatever you type, and the lines said as ${greeted} opens a page. The picture and the greeting are on `,
        el("a", { href: `#art/${a.owner}` }, `${whose} Picture and voice page`), "."),
      picks),
    status, samples, clone, lines, talk, deleted));
  if (asked) requestAnimationFrame(() => { lines.scrollIntoView({ block: "start" }); linePage.focus({ preventScroll: true }); });
}

/* ---------------------------------------------------------- conversations */
// On the Voices page: character against character, what one says on the other's page beside
// what the other answers. Everyone hears every square ("Hear every conversation"); without that,
// the server leaves out the squares that aren't the viewer's, and the sound of the lines they may
// not hear (api/voices.py conversations).

let talking = null;     // the conversation playing: {button, audio, stopped}

async function drawTalk(box, owner) {
  let t;
  try { t = await api("/api/conversations"); }
  catch (e) { box.lastChild.replaceWith(el("p", { class: "form-note error", text: e.message })); return; }
  if (!box.isConnected) return;
  const name = (id) => (t.people.find((p) => p.id === id) || { name: id }).name;
  const cells = new Map(t.cells.map((c) => [`${c.by}>${c.on}`, c]));
  const hosts = t.people.filter((p) => t.cells.some((c) => c.on === p.id));
  const speakers = t.people.filter((p) => t.cells.some((c) => c.by === p.id));
  if (!t.cells.length) { box.lastChild.replaceWith(el("p", { class: "muted note", text: "Nobody else is in the party yet, so there's nobody to talk to." })); return; }
  // an empty half, to fill on the Voices page of whoever says it
  const fill = (who, page, label) => (t.may.includes(who)
    ? el("button", { class: "link-btn talk-none", type: "button", title: `Add it on ${name(who)}'s Voices page`,
      onclick: () => { state.linePage = page; if (who === owner) renderArt(owner); else navigate(`voice/${who}`); } }, label)
    : el("span", { class: "talk-none", text: label }));
  const square = (by, on) => {
    const c = cells.get(`${by}>${on}`), here = by === owner || on === owner ? " here" : "";
    if (by === on) return el("td", { class: "talk-self" + here, "aria-label": "Their own page" });
    if (!c) return el("td", { class: "talk-hidden" + here, "aria-label": "Not yours" });
    const says = c.says.length, back = c.answers.length;
    const heard = [...c.says, ...c.answers].filter((l) => l.url && l.text);
    const play = c.says.some((l) => l.url) || c.answers.some((l) => l.url) ? el("button", { class: "voice-btn talk-play", type: "button",
      "aria-label": `Hear ${name(by)} on ${name(on)}'s page${back ? `, then ${name(on)}'s answer` : ""}`,
      onclick: (e) => playTalk(c, e.currentTarget) }, el("span", { class: "voice-icon", html: SPEAKER })) : null;
    if (!says && !back) return el("td", { class: "talk-cell talk-empty" + here }, fill(by, `to:${on}`, "nothing yet"));
    return el("td", { class: `talk-cell${!says || !back ? " talk-half" : ""}${here}`, title: heard.map((l) => `“${l.text}”`).join("\n") },
      play,
      el("span", { class: "talk-lines" },
        says ? el("span", { text: `says ${says}` }) : fill(by, `to:${on}`, "no line"),
        back ? el("span", { class: c.anyone ? "talk-any" : "", text: c.anyone ? `answers anyone (${back})` : `answers ${back}` })
          : fill(on, `from:${by}`, "no answer")));
  };
  const hidden = t.cells.length < speakers.length * hosts.length - hosts.filter((h) => speakers.some((s) => s.id === h.id)).length;
  box.lastChild.replaceWith(
    el("div", { class: "talk-scroll" }, el("table", { class: "talk-grid" },
      el("thead", {}, el("tr", {}, el("th", { class: "talk-corner", scope: "col" }, el("span", { text: "Who opens it ↓" }), el("span", { text: "Whose page →" })),
        hosts.map((h) => el("th", { scope: "col", class: h.id === owner ? "here" : "" }, h.name)))),
      el("tbody", {}, speakers.map((s) => el("tr", {},
        el("th", { scope: "row", class: s.id === owner ? "here" : "" }, s.name.replace(/^the /, "The ")),
        hosts.map((h) => square(s.id, h.id))))))),
    hidden ? el("p", { class: "muted small", text: "The blank squares aren't yours: each player hears the conversations of their own character." }) : "");
}

// One of the lines said on that page, then one of the host's answers: what the two players would hear
async function playTalk(c, button) {
  const was = talking;
  if (was) { was.stopped = true; if (was.audio) was.audio.pause(); was.button.classList.remove("playing"); }
  if (was && was.button === button) return;                  // pressed again: it stops
  if (soundLevel() === 0) { button.title = "Sound is off: turn it up under Sound"; return; }
  const me = talking = { button, audio: null, stopped: false };
  button.classList.add("playing");
  for (const [said, gap] of [[c.says, 0], [c.answers, ANSWER_PAUSE]]) {
    const heard = said.filter((l) => l.url);
    if (!heard.length) continue;
    if (gap) await new Promise((ok) => setTimeout(ok, gap));
    if (me.stopped) break;
    const line = heard[Math.floor(Math.random() * heard.length)];
    if (!(await playLine(line.url, (audio) => { me.audio = audio; }))) break;
  }
  button.classList.remove("playing");
  if (talking === me) talking = null;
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

// One recording, stopped by Escape or by leaving the page; true once it has played to the end.
// `started` is handed the audio once it plays.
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
    audio.play().then(() => started(audio), () => resolve(false));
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
