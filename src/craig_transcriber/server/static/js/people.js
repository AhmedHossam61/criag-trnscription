"use strict";

/* People, Tasks and Privileges. */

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
    res.users.length && window.hereSection ? hereSection() : null,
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
        + (k.refused ? `, not accepted by Google: check ${k.refused} in .env` : k.resting_s === null ? ", out for today" : k.resting_s ? `, resting ${k.resting_s} s (asked too fast)` : "")).join(" · ");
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
// did what: the open ones, then those on hold, missed (past their day) and done, kept in lists that
// fold away. Each is emailed to the address the player gives here (mailer.py).

const taskDay = (d) => new Date(`${d}T12:00:00`).toLocaleDateString([], { weekday: "short", day: "numeric", month: "short" });

const taskListsOpen = new Set();      // the folded lists left open, so a change doesn't close them

// a list of tasks folded away under its name and how many it holds; nothing when there are none
function taskList(name, tasks, card) {
  if (!tasks.length) return null;
  const list = el("details", { class: "task-kept" }, el("summary", {}, `${name} (${tasks.length})`), el("ul", { class: "tasks" }, tasks.map(card)));
  list.open = taskListsOpen.has(name);
  list.addEventListener("toggle", () => { if (list.isConnected) taskListsOpen[list.open ? "add" : "delete"](name); });
  return list;
}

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

  const held = (t) => t.hold ? el("p", { class: "muted small", text: `On hold since ${ago(t.hold.at)}${t.hold.by ? `, by ${t.hold.by}` : ""}` }) : null;

  // your email, where the tasks given to you are sent
  const mailBox = () => {
    if (!res.me) return el("p", { class: "muted note", text: "Nobody signs in on this site, so tasks have nobody to go to: add logins first (scribe users add)." });
    const input = el("input", { type: "email", value: res.my_email, placeholder: "you@gmail.com", autocomplete: "email", "aria-label": "Your email address" });
    const save = el("button", { class: "btn", type: "submit" }, "Save");
    const form = el("form", { class: "task-email" }, el("label", { for: "task-email-in", text: "Your email" }), input, save,
      el("p", { class: "muted small", text: res.my_email ? "Tasks given to you are emailed here, and listed below." : "Give an address and the tasks given to you are emailed to you too. A code to set a new password goes there too, if you forget yours. Only those who give tasks and the admins see it." }));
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
      el("div", { class: "task-head" }, el("h3", { dir: "auto", text: t.title }), due(t, done || t.hold)),
      el("p", { class: "muted small", text: `From ${t.by || "the DM"}, ${ago(t.added)}` + (t.others_done ? ` · ${plural(t.others_done, "other")} done` : "") }),
      ...body(t),
      done ? el("div", { class: "task-done" },
        el("p", {}, el("b", { text: `Done ${ago(done.at)}.` }), done.reply ? ` You said: ${done.reply}` : ""),
        el("button", { class: "link-btn", type: "button", onclick: () => again(() => api(`/api/tasks/${t.id}/done`, jsonBody("PUT", { done: false }))) }, "Not done after all"))
        : t.hold ? held(t)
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

  // an email to yourself, so a wrong App Password shows now and not on the next task
  const testEmail = async (button) => {
    button.disabled = true;
    said.classList.remove("error");
    said.textContent = "Sending a test email…";
    try {
      const sent = await api("/api/tasks/test-email", { method: "POST" });
      said.textContent = `Sent to ${sent.sent_to}: if it isn't there in a minute, look in Spam.`;
    } catch (e) { said.textContent = `The test email didn't go: ${e.message}`; said.classList.add("error"); }
    button.disabled = false;
  };

  // a task given: who has done it, what they said, how emailing them went
  const MAILED = { sent: "emailed", "no email address": "no email address" };
  const allDone = (t) => t.to.every((n) => t.done[n]);
  const given = (t) => {
    const card = el("li", { class: "task" });
    card.append(...[
      el("div", { class: "task-head" }, el("h3", { dir: "auto", text: t.title }), due(t, allDone(t) || t.hold)),
      el("p", { class: "muted small", text: `Given by ${t.by || "the DM"} ${ago(t.added)}` }),
      allDone(t) ? null : held(t),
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
        allDone(t) ? null : el("button", { class: "link-btn", type: "button",
          onclick: () => again(() => api(`/api/tasks/${t.id}/hold`, jsonBody("PUT", { hold: !t.hold })), t.hold ? `Off hold: ${t.title}.` : `On hold: ${t.title}.`) },
          t.hold ? "Take off hold" : "Put on hold"),
        !allDone(t) && !t.hold && res.mail.ready ? el("button", { class: "link-btn", type: "button",
          onclick: () => again(async () => { await api(`/api/tasks/${t.id}/email`, { method: "POST" }); setTimeout(() => { if (state.view.kind === "tasks") renderTasks(); }, 3000); },
            "Emailing those who haven't done it again.") }, "Email them again") : null,
        confirmButton(el("button", { class: "link-btn", type: "button", text: "Delete" }), "Delete the task",
          () => again(() => api(`/api/tasks/${t.id}`, { method: "DELETE" }), `Deleted: ${t.title}.`)))].filter(Boolean));
    return card;
  };

  // where each one given goes: done by everyone, on hold, past its day, or still open
  const where = (t) => allDone(t) ? "done" : t.hold ? "hold" : t.due && t.due < today ? "missed" : "open";
  const sorted = { open: [], hold: [], missed: [], done: [] };
  res.given.forEach((t) => sorted[where(t)].push(t));

  const giving = res.can_give ? [
    el("section", { class: "task-give" },
      el("h3", { text: "Give a task" }),
      res.mail.ready ? el("p", { class: "muted small" }, `Each player it's for is emailed from ${res.mail.from}, and reminded the day before it's due. `,
        el("button", { class: "link-btn", type: "button", onclick: (e) => testEmail(e.currentTarget) }, "Send a test email"))
        : el("p", { class: "muted small", text: "Emails are off: put GMAIL_ADDRESS and GMAIL_APP_PASSWORD in .env (the guide, D.16). Tasks still show here." }),
      taskForm()),
    el("section", {}, el("h3", { text: "Given" }),
      sorted.open.length ? el("ul", { class: "tasks" }, sorted.open.map(given))
        : el("p", { class: "muted note", text: res.given.length ? "None open now." : "None yet." }),
      taskList("On hold", sorted.hold, given), taskList("Missed", sorted.missed, given), taskList("Done by everyone", sorted.done, given))] : [];
  const finished = res.mine.filter((t) => t.done[res.me]), waiting = res.mine.filter((t) => !t.done[res.me] && t.hold);
  const open = res.mine.filter((t) => !t.done[res.me] && !t.hold);
  box.replaceChildren(el("div", { class: "profile-inner tasks-page" },
    el("header", { class: "page-head" }, el("h2", { text: "Tasks" }),
      el("p", { class: "muted", text: res.can_give ? "Give the players something to do or to review, and see who has done it and what they said." : "What you've been asked to do or to look at. Tick each one done, with what you found." })),
    said, mailBox(),
    res.me ? el("section", {}, el("h3", { text: "For you" }),
      open.length ? el("ul", { class: "tasks" }, open.map(mine)) : el("p", { class: "muted note", text: "Nothing to do." }),
      taskList("Yours on hold", waiting, mine), taskList("Done", finished, mine)) : null,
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
