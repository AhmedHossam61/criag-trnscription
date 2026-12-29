"""
Every page of the lore site, opened in Chrome on a computer's width and a phone's, looking for
what a player would trip over: a script error, a call to the server that failed, an error box on
the page, or a page wider than the screen.

    .venv-qwencleo\\Scripts\\python scripts\\check_pages.py              # all of them
    .venv-qwencleo\\Scripts\\python scripts\\check_pages.py maps people  # just these (and their sub-pages)
    .venv-qwencleo\\Scripts\\python scripts\\check_pages.py --show       # with the browser on screen

Then a few flows, pressing what a player presses: typing on Home while it redraws itself, leaving a
page with something typed and not saved, writing on a comic's page, and Back with a phone's menu sheet open.

Run it before a change goes in. It works on a copy of config/, assets/ and the data the pages read,
in a folder of its own, with the tests' stand-in models and no logins (so every page is open, as for
an admin): your own data is only read. Nothing is sent anywhere; the AI isn't asked anything.

It needs Chrome or Edge (or set CHROME to the browser's path), and the `websockets` package, which
the main environment has. It exits 1 if a page has a problem, listing each one.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

# what the pages read: copied, so a look writes nothing of yours (visits, image copies)
COPY = ("config", "assets", "data/lore", "data/Maps", "data/plans", "data/rules", "data/art", "data/transcripts",
        "data/index", "data/sound.json", "data/visits.json")
WIDTHS = {"computer": (1280, 800), "phone": (390, 844)}
# the pages, as the address bar holds them (js/main.js applyView); "{x}" is the first one there is
PAGES = ["", "chat", "companions", "comics", "comics/{comic}", "comics/{comic}/write/1", "rules", "rules/sessions", "rules/book/{book}",
         "npcs", "npcs/{npc}", "places", "items", "maps", "maps/{map}", "connections", "lore", "sessions", "recaps", "knowledge", "knowledge/{session}", "library", "glossary", "plans",
         "tasks", "suggestions", "people", "privileges", "{character}", "{newest}", "art/{character}", "art/dm",
         "voice", "voice/{character}", "voice/dm"]
SETTLE_S, MOST_S = 0.7, 15.0


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def find_browser() -> str:
    if os.environ.get("CHROME"):
        return os.environ["CHROME"]
    places = [r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
              os.path.expandvars(r"%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe"),
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"]
    for found in [*places, *(shutil.which(n) or "" for n in ("google-chrome", "chromium", "chrome", "msedge"))]:
        if found and Path(found).is_file():
            return found
    sys.exit("error: no Chrome or Edge found; set CHROME to the browser's path")


def copy_site(into: Path) -> None:
    for rel in COPY:
        src = ROOT / rel
        if src.is_dir():
            shutil.copytree(src, into / rel, ignore=shutil.ignore_patterns(".cache", "*.tmp"))
        elif src.is_file():
            (into / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, into / rel)
    (into / "config" / "users.toml").unlink(missing_ok=True)      # no logins: open on this computer


def start_site(root: Path, port: int) -> None:
    import uvicorn
    from conftest import FakeEmbedder, FakeLLM, FakeReranker
    from craig_transcriber.rag.config import load_config
    from craig_transcriber.rag.engine import RagEngine
    from craig_transcriber.server.app import create_app

    config = load_config(root / "config" / "rag.toml")
    config.root, config.index_dir = root, root / "data" / "index"
    config.server.backups = ""                                    # no backup of the copy
    engine = RagEngine(config, embedder=FakeEmbedder(1024), reranker=FakeReranker(), llm=FakeLLM())
    seed_knowledge(engine)
    server = uvicorn.Server(uvicorn.Config(create_app(engine, warm_up=False), host="127.0.0.1", port=port,
                                           log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()


def seed_knowledge(engine) -> None:
    """The newest session read by a stand-in, so the Knowledge page has questions and changes to show (in the copy)."""
    from craig_transcriber.rag import knowledge as kn
    from test_knowledge import KnowLLM, finding, plan_change, proposal, question

    shutil.rmtree(engine.config.root / "data" / "knowledge", ignore_errors=True)
    sessions, npcs = kn.sessions_to_read(engine.lore), engine.lore.npcs()
    if not sessions:
        return
    who = next((n for n in npcs if n.get("summary")), None)
    name, says = (who["name"], who["summary"]) if who else ("Nobody", "")
    llm, words = KnowLLM(), "CHECK-FINDING"
    llm.read = lambda prompt, again: [] if again or "part 1 of" not in prompt else [
        finding("npc", name, f"{words} one.", line=1, quote=""), finding("npc", "Checkmate Zed", f"{words} two.", line=2, quote="", certainty="rumor", known_by=["Kael"]),
        finding("progress", "Checking", f"{words} three.", line=3, quote=""), finding("npc", "Yara Check", f"{words} four.", line=1, quote="")]

    def sort(prompt):
        if f"{words} two" not in prompt:
            return {}
        change = [{"field": "summary", "text": "Not what the page says.", "old": says}]
        clash = [proposal(prompt, f"{words} one", record=f"R{n}", name=name, changes=change) for n in range(1, 4)] if f"{words} one" in prompt else []
        return {"questions": [question(prompt, f"{words} two", ask="Who is CHECK-QUESTION?")],
                "proposals": [proposal(prompt, f"{words} two", name="Checkmate Zed"), proposal(prompt, f"{words} four", name="Yara Check"), *clash[:3]]}
    llm.sort = sort
    llm.plans = lambda prompt: {"proposals": [plan_change(prompt, f"{words} three", "new", title="CHECK-PLAN", text="A plan.", category="growth",
                                                          steps=[{"text": "First " + "w" * 90, "who": "Kael"}])]} if f"{words} three" in prompt else {}
    store = kn.Knowledge(engine.config.root / "data" / "knowledge")
    store.begin(sessions[-1])
    store.run(llm, sessions[-1], engine.lore)


def get(url: str):
    with urllib.request.urlopen(url, timeout=10) as r:
        return json.loads(r.read())


def wait_for(url: str, what: str, most: float = 30.0):
    until = time.time() + most
    while True:
        try:
            return get(url)
        except OSError:
            if time.time() > until:
                sys.exit(f"error: {what} didn't start")
            time.sleep(0.2)


def pages(base: str, only: list[str]) -> list[str]:
    """The pages to open, with a real comic, NPC, map, book and character in place of each {x}."""
    def first(path, key, field="id"):
        try:
            items = get(base + path).get(key) or []
        except OSError:
            return None
        return items[0][field] if items and isinstance(items[0], dict) else None
    ids = {"comic": first("/api/comics", "comics"), "npc": first("/api/npcs", "npcs"),
           "map": first("/api/maps", "maps"), "book": first("/api/rules", "books"),
           "session": first("/api/knowledge", "sessions", "session"),
           "character": first("/api/party", "characters")}
    try:        # and the player character added last, who has the least on their page
        ids["newest"] = [c["id"] for c in get(base + "/api/party").get("characters") or [] if c.get("role") == "main"][-1]
    except (OSError, IndexError):
        ids["newest"] = None
    out = []
    for page in PAGES:
        if only and not any(page == o or page.startswith(o + "/") for o in only):
            continue
        try:
            filled = page.format(**ids)
        except KeyError:
            continue
        if "None" not in filled.split("/"):        # none of that kind: nothing to open
            out.append(filled)
    return out


class Tab:
    """One browser tab, spoken to over Chrome's DevTools protocol."""

    def __init__(self, ws):
        self.ws, self.n, self.waiting, self.events = ws, 0, {}, []
        self.reader = asyncio.create_task(self._read())

    async def _read(self):
        async for raw in self.ws:
            msg = json.loads(raw)
            if "id" in msg and msg["id"] in self.waiting:
                self.waiting.pop(msg["id"]).set_result(msg)
            elif "method" in msg:
                self.events.append(msg)

    async def call(self, method: str, **params):
        self.n += 1
        done = asyncio.get_running_loop().create_future()
        self.waiting[self.n] = done
        await self.ws.send(json.dumps({"id": self.n, "method": method, "params": params}))
        msg = await asyncio.wait_for(done, 30)
        if "error" in msg:
            raise RuntimeError(f"{method}: {msg['error'].get('message')}")
        return msg.get("result", {})

    async def value(self, expression: str):
        r = await self.call("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=True)
        return r.get("result", {}).get("value")


# on the page, once it has settled: whatever scrolls the page sideways (the page itself, or a panel as
# wide as it: a small box that scrolls, like a code block, is meant to), what sticks out, and error boxes
LOOK = r"""(() => {
  const w = innerWidth, name = (e) => e.tagName.toLowerCase() + (e.id ? "#" + e.id : "")
    + [...e.classList].slice(0, 2).map((c) => "." + c).join("");
  const pages = [document.scrollingElement, ...[...document.querySelectorAll("body *")].filter((e) => {
    const s = getComputedStyle(e);
    // (a box scrolling one way scrolls the other too, as CSS has it: what tells a panel is its size)
    return /auto|scroll/.test(s.overflowX) && e.clientWidth >= w * 0.9 && e.clientHeight >= innerHeight / 2 && e.offsetParent;
  })];
  const clipped = (e, p) => {             // inside a box of its own that scrolls or hides what sticks out
    for (let a = e.parentElement; a && a !== p; a = a.parentElement) if (getComputedStyle(a).overflowX !== "visible") return true;
    return false;
  };
  const wide = pages.filter((p) => p.scrollWidth > p.clientWidth + 1).map((p) => {
    const edge = p === document.scrollingElement ? w : p.getBoundingClientRect().right, out = [];
    for (const e of p.querySelectorAll("*")) {
      const r = e.getBoundingClientRect();
      if (r.right > edge + 1 && r.width && e.offsetParent && !out.some((o) => o.contains(e)) && !clipped(e, p)) out.push(e);
      if (out.length >= 3) break;
    }
    return `${p === document.scrollingElement ? "the page" : name(p)} is ${p.scrollWidth}px wide on ${p.clientWidth}px`
      + (out.length ? ` (${out.map((e) => `${name(e)} reaches ${Math.round(e.getBoundingClientRect().right)}px`).join("; ")})` : "");
  });
  // a missing piece put on the page as the word for nothing
  const bare = [], words = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
  while (words.nextNode()) {
    const t = words.currentNode, e = t.parentElement;
    if (/^\s*(null|undefined|NaN|\[object \w+\])\s*$/.test(t.data) && e.offsetParent && !e.closest("script, style, textarea")) bare.push(`"${t.data.trim()}" in ${name(e)}`);
  }
  return { wide, bare: bare.slice(0, 5), boxes: [...document.querySelectorAll(".error-box")].filter((e) => e.offsetParent).map((e) => e.textContent.trim().slice(0, 160)) };
})()"""


async def check(base: str, browser: str, show: bool, todo: list[str], flows: bool = True) -> list[tuple[str, str, str]]:
    import websockets

    port, profile = free_port(), tempfile.mkdtemp(prefix="scribe-pages-chrome-")
    args = [browser, f"--remote-debugging-port={port}", f"--user-data-dir={profile}", "--no-first-run",
            "--no-default-browser-check", "--disable-extensions", "--mute-audio", "about:blank"]
    chrome = subprocess.Popen(args + ([] if show else ["--headless=new"]),
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    problems: list[tuple[str, str, str]] = []
    try:
        wait_for(f"http://127.0.0.1:{port}/json/version", "the browser")
        target = next(t for t in get(f"http://127.0.0.1:{port}/json/list") if t["type"] == "page")
        async with websockets.connect(target["webSocketDebuggerUrl"], max_size=None) as ws:
            tab = Tab(ws)
            for domain in ("Page", "Runtime", "Log", "Network"):
                await tab.call(f"{domain}.enable")
            for width_name, (w, h) in WIDTHS.items():
                await tab.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1,
                               mobile=width_name == "phone")
                for page in todo:
                    label = f"#{page}" if page else "Home"
                    await tab.call("Page.navigate", url="about:blank")
                    tab.events.clear()
                    await tab.call("Page.navigate", url=f"{base}/#{page}")
                    await settle(tab)
                    found = said(tab.events)
                    look = await tab.value(LOOK) or {}
                    found += [f"wider than the screen: {x}" for x in look.get("wide", [])]
                    found += [f"error on the page: {b}" for b in look.get("boxes", [])]
                    found += [f"a missing piece shows as {b}" for b in look.get("bare", [])]
                    problems += [(label, width_name, f) for f in found]
                    print(f"  {width_name:8} {label:22} {'ok' if not found else f'{len(found)} problem(s)'}", flush=True)
            if flows:
                problems += await run_flows(tab, base)
            tab.reader.cancel()
    finally:
        chrome.terminate()
        try:
            chrome.wait(10)
        except subprocess.TimeoutExpired:
            chrome.kill()
        shutil.rmtree(profile, ignore_errors=True)
    return problems


# The flows: each is (name, width, the page to open, a script that returns "" or what went wrong).
# Typing is done as a player's: the field focused first, then an input event.
TYPE = """const type = (x, text) => {
  x.focus(); x.dispatchEvent(new FocusEvent("focusin", { bubbles: true }));    // as a click does (a hidden window sends none)
  x.value = text; x.dispatchEvent(new Event("input", { bubbles: true }));
};
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const field = () => [...document.querySelectorAll("#profile textarea, #profile input:not([type]), #profile input[type=text]")]
  .find((x) => x.offsetParent && !x.disabled && !x.readOnly);"""
FLOWS = [
    ("typing while Home redraws", "computer", "", TYPE + """
      const edit = [...document.querySelectorAll("#rooms button")].find((b) => b.textContent === "Edit");
      if (!field() && edit) { edit.click(); await wait(200); }          // a recap's editor
      const x = field();
      if (!x) return "skipped: nothing to type into on Home";
      type(x, "half a recap");
      fillHome();                                                  // what the 30 s refresh does on a change
      await wait(200);
      return x.isConnected && x.value === "half a recap" ? "" : "what was typed was redrawn away";"""),
    ("leaving with something unsaved", "computer", "tasks/give", TYPE + """
      const x = field();
      if (!x) return "skipped: nothing to type into on #tasks/give";
      type(x, "Bring the map");
      location.hash = "npcs";
      await wait(400);
      const bar = document.querySelector("#leave-bar");
      if (!bar) return "left the page without asking";
      if (location.hash !== "#tasks/give" || !x.isConnected) return "the page went before they said";
      [...bar.querySelectorAll("button")].find((b) => b.textContent === "Stay").click();
      if (document.querySelector("#leave-bar") || x.value !== "Bring the map") return "Stay didn't keep the page";
      location.hash = "npcs";
      await wait(400);
      [...document.querySelectorAll("#leave-bar button")].find((b) => b.textContent === "Leave it").click();
      await wait(600);
      return location.hash === "#npcs" && !document.querySelector("#leave-bar") ? "" : "Leave it didn't go";"""),
    ("writing on a comic's page", "computer", "comics", TYPE + """
      const comic = (state.comics || [])[0];
      if (!comic) return "skipped: no comics";
      location.hash = `comics/${comic.id}/write/1`;
      for (let n = 0; n < 50 && !document.querySelector(".w-adds"); n++) await wait(100);
      const add = document.querySelector(".w-adds [data-kind=speech]");
      if (!add) return "the page to write on didn't open";
      add.click();
      await wait(200);
      type(document.querySelector(".w-words textarea"), "Two minutes.");
      if (!unsaved()) return "a new bubble doesn't count as unsaved";
      if (!(await writer.save())) return `not saved: ${document.querySelector(".w-acts .form-note").textContent}`;
      const { pages } = await api(`/api/comics/${comic.id}/words`);
      if (!pages[0].items.some((i) => i.text === "Two minutes.")) return "the words didn't reach the site";
      if (pages[0].clean.split("?")[1] === state.comics[0].pages[0].split("?")[1]) return "the page isn't drawn again with its words";
      location.hash = "npcs";
      await wait(500);
      return document.querySelector("#leave-bar") ? "asked about leaving after it was saved" : "";"""),
    ("downloading two sessions in one file", "computer", "sessions", TYPE + """
      const panel = document.querySelector(".summary-panel");
      if (!panel) return "skipped: no sessions";
      panel.open = true;
      const go = panel.querySelector(".btn-primary"), boxes = [...panel.querySelectorAll("input[type=checkbox]")].slice(0, 2);
      if (go.hasAttribute("href")) return "there's a download with nothing ticked";
      boxes.forEach((b) => b.click());
      panel.querySelector("input[value=txt]").click();
      await wait(100);
      await renderSessions();                                      // what a change on the page does
      const now = document.querySelector(".summary-panel"), link = now.querySelector(".btn-primary");
      if (!now.open || now.querySelectorAll("input[type=checkbox]:checked").length !== boxes.length) return "the ticks went when the page redrew";
      const r = await fetch(link.href), text = await r.text();
      if (!r.ok || !r.headers.get("content-disposition").includes(".txt")) return `the file didn't come: ${r.status}`;
      return text.includes("SUMMARY OF") ? "" : "the file isn't the summaries";"""),
    ("a new line in a plan's step", "computer", "plans", TYPE + """
      const open = [...document.querySelectorAll("#profile button")].find((b) => /^new personal plan/i.test(b.textContent.trim()));
      if (!open) return "skipped: no button for a new plan";
      open.click();
      await wait(300);
      const form = document.querySelector(".plan-form");
      if (!form) return "the form didn't open";
      type(form.querySelector("[name=title]"), "Two-line step");
      form.querySelector(".step-add").click();
      const step = form.querySelector(".step-input");
      const press = (shiftKey) => step.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", shiftKey, bubbles: true, cancelable: true }));
      type(step, "One line");
      const one = step.offsetHeight;
      if (!press(true)) return "Shift+Enter is kept from the step";
      type(step, "One line\nand another");
      if (step.value.split("\n").length !== 2 || step.offsetHeight <= one) return "the step doesn't hold two lines";
      press(false);
      await wait(1000);
      const card = [...document.querySelectorAll(".plan-card")].find((c) => c.querySelector(".plan-title").textContent === "Two-line step");
      if (!card) return "Enter didn't save the plan";
      return card.querySelector(".step-text").innerText.includes("\n") ? "" : "the saved step lost its line break";"""),
    ("Plans keeps the guild's out of sight", "computer", "plans", TYPE + """
      const tab = () => (document.querySelector(".plan-tab.on") || {}).id;
      if (!tab()) return "skipped: no tabs";
      if (tab() !== "plan-tab-mine") return `it opened on ${tab()}`;
      const button = (text) => [...document.querySelectorAll("#profile button")].find((b) => b.textContent.trim() === text);
      button("New personal plan").click();
      await wait(300);
      type(document.querySelector(".plan-form [name=title]"), "Mine to keep");
      document.querySelector(".plan-form").requestSubmit();
      await wait(1000);
      if (tab() !== "plan-tab-mine") return `a personal plan saved opened ${tab()}`;
      const card = () => [...document.querySelectorAll(".plan-card")].find((c) => c.querySelector(".plan-title").textContent === "Mine to keep");
      if (!card()) return "the plan saved isn't on Mine";
      [...card().querySelectorAll("button")].find((b) => b.textContent === "Change it").click();
      await wait(300);
      const status = card().querySelector("[name=status]");
      status.value = "done"; status.dispatchEvent(new Event("change", { bubbles: true }));
      card().querySelector(".plan-form").requestSubmit();
      await wait(1000);
      if (tab() !== "plan-tab-mine") return `a plan marked done opened ${tab()}`;
      if (!card() || !card().classList.contains("done")) return "the plan isn't done, on Mine";
      button("New guild plan").click();
      await wait(300);
      type(document.querySelector(".plan-form [name=title]"), "GUILD-SECRET");
      document.querySelector(".plan-form").requestSubmit();
      await wait(1000);
      if (tab() !== "plan-tab-mine") return `a guild plan posted opened ${tab()}`;
      const real = api;                                            // a player's change waiting for the admin
      api = async (url, o) => {
        const d = await real(url, o);
        if (url === "/api/plans" && !o) d.plans.find((p) => p.title === "GUILD-SECRET").waiting = [{ id: "c", by: "Seif", created: "2026-01-01 10:00",
          fields: { title: "GUILD-SECRET two" }, before: { title: "GUILD-SECRET" }, why: "", stale: [] }];
        return d;
      };
      await renderPlans();
      const said = document.querySelector("#profile").textContent;
      if (said.includes("GUILD-SECRET")) return "a guild plan shows on Mine";
      if (!said.includes("1 change waiting for you")) return "nothing says a change waits";
      document.querySelector("#plan-tab-guild").click();
      await wait(600);
      if (!document.querySelector("#profile").textContent.includes("GUILD-SECRET two")) return "the change waiting isn't on Guild";
      location.hash = "npcs";
      await wait(700);
      location.hash = "plans";
      await wait(1000);
      if (tab() !== "plan-tab-mine") return `opened again, it's on ${tab()}`;
      location.hash = "";
      await wait(1500);
      const home = document.querySelector("#rooms");
      if (!home || !home.children.length) return "Home didn't open";
      return /GUILD-SECRET|Mine to keep|Guild plans/.test(home.textContent) ? "Home shows plans" : "";"""),
    ("answering and approving on Knowledge", "computer", "knowledge", TYPE + """
      const link = document.querySelector(".know-row .btn[href]");
      if (!link) return "skipped: no sessions";
      if (!document.querySelector("#chronicle-list a[href='#knowledge']")) return "it isn't in the menu";
      const box = document.querySelector(".knowledge input[type=search]"), found = () => document.querySelector(".know-results").textContent;
      type(box, "check-question");
      await wait(900);
      if (!found().includes("CHECK-QUESTION") || document.querySelector(".know-rest").offsetParent) return "the search didn't find the question";
      [...document.querySelectorAll(".know-results a")].find((a) => a.textContent.includes("CHECK-QUESTION")).click();
      await wait(900);
      const at = document.querySelector(".know-question .know-ask") && [...document.querySelectorAll(".know-question")].find((c) => c.textContent.includes("CHECK-QUESTION"));
      if (!at || at.getBoundingClientRect().top > innerHeight || at.getBoundingClientRect().bottom < 0) return "the result didn't lead to its question";
      const card = (text, cls) => [...document.querySelectorAll(cls)].find((c) => c.textContent.includes(text));
      const press = async (c, text) => { [...c.querySelectorAll("button")].find((b) => b.textContent.startsWith(text)).click(); await wait(700); };
      const ask = card("CHECK-QUESTION", ".know-question"), zed = () => card("Checkmate Zed", ".know-proposal"), yara = () => card("Yara Check", ".know-proposal");
      if (!ask || !zed() || !yara()) return "the question or the changes aren't there";
      if (![...zed().querySelectorAll("button")].find((b) => b.textContent === "Approve").disabled) return "it can be approved with its question open";
      type(ask.querySelector("textarea"), "half an answer");
      await press(yara(), "Change it");
      type(yara().querySelector("textarea"), "Changed by hand.");
      yara().querySelector("form").requestSubmit();
      await wait(800);
      if (!yara().textContent.includes("Changed by hand.")) return "the change wasn't kept";
      if (card("CHECK-QUESTION", ".know-question").querySelector("textarea").value !== "half an answer") return "the answer being written went";
      await press(card("CHECK-QUESTION", ".know-question"), "Answer");
      if (!document.querySelector(".know-again")) return "it doesn't offer to look again";
      if ([...document.querySelectorAll(".know-question")].some((c) => c.offsetParent && c.textContent.includes("CHECK-QUESTION") && c.querySelector("textarea"))) return "the answered question is still asked";
      await press(yara(), "Approve");
      await press(card("CHECK-PLAN", ".know-proposal"), "Approve");
      if (!/2 changes approved/.test(document.querySelector(".know-apply").textContent)) return "two aren't approved";
      const has = async () => (await api("/api/npcs")).npcs.some((n) => n.name === "Yara Check");
      if (await has()) return "it went in before the button";
      document.querySelector(".know-apply button").click();
      for (let n = 0; n < 100 && !/put in[.]/.test(document.querySelector("#profile").textContent); n++) await wait(100);
      if (!/2 changes put in[.]/.test(document.querySelector("#profile").textContent)) return "it doesn't say what went in";
      if (!(await has())) return "the approved NPC didn't go in";
      if ((await api("/api/npcs")).npcs.some((n) => n.name === "Checkmate Zed")) return "one nobody approved went in";
      return (await api("/api/plans")).plans.some((p) => p.title === "CHECK-PLAN") ? "" : "the plan didn't go in";"""),
    ("Back with a menu sheet open", "phone", "npcs", """
      const wait = (ms) => new Promise((r) => setTimeout(r, ms));
      const menu = document.querySelector("#masthead details.nav-group");
      if (!menu) return "skipped: no menu sheet";
      menu.querySelector("summary").click();
      await wait(300);
      if (!menu.open) return "the menu sheet didn't open";
      history.back();
      await wait(500);
      return !menu.open && location.hash === "#npcs" ? "" : "Back left the page instead of closing the sheet";"""),
]


async def run_flows(tab: Tab, base: str) -> list[tuple[str, str, str]]:
    problems = []
    for name, width_name, page, script in FLOWS:
        w, h = WIDTHS[width_name]
        await tab.call("Emulation.setDeviceMetricsOverride", width=w, height=h, deviceScaleFactor=1,
                       mobile=width_name == "phone")
        await tab.call("Page.navigate", url="about:blank")
        tab.events.clear()
        await tab.call("Page.navigate", url=f"{base}/#{page}")
        await settle(tab)
        try:
            found = await tab.value(f"(async () => {{ {script} }})()") or ""
        except RuntimeError as exc:              # the page itself went away (Back left the site)
            found = f"the page went away: {exc}"
        found = found if isinstance(found, str) else str(found)
        skipped = found.startswith("skipped")
        if found and not skipped:
            problems.append((f"flow: {name}", width_name, found))
        print(f"  {width_name:8} {name:34} {found if skipped else 'ok' if not found else 'problem'}", flush=True)
    return problems


async def settle(tab: Tab) -> None:
    """Until the page has loaded and asked the server nothing for a moment (or MOST_S has passed)."""
    start, quiet_since = time.time(), None
    while time.time() - start < MOST_S:
        await asyncio.sleep(0.1)
        open_ = {}
        for e in tab.events:
            p = e.get("params", {})
            if e["method"] == "Network.requestWillBeSent" and p.get("type") not in ("EventSource", "Media"):
                open_[p["requestId"]] = True
            elif e["method"] in ("Network.loadingFinished", "Network.loadingFailed"):
                open_.pop(p.get("requestId"), None)
        loaded = any(e["method"] == "Page.loadEventFired" for e in tab.events)
        if loaded and not open_:
            quiet_since = quiet_since or time.time()
            if time.time() - quiet_since >= SETTLE_S:
                return
        else:
            quiet_since = None


def said(events: list[dict]) -> list[str]:
    """The script errors, console errors and failed calls among what the tab reported."""
    out, urls = [], {}
    for e in events:
        p = e.get("params", {})
        if e["method"] == "Runtime.exceptionThrown":
            d = p["exceptionDetails"]
            text = (d.get("exception") or {}).get("description") or d.get("text", "")
            out.append(f"script error: {text.splitlines()[0][:200]}")
        elif e["method"] == "Runtime.consoleAPICalled" and p.get("type") in ("error", "assert"):
            out.append("console: " + " ".join(str(a.get("value", a.get("description", ""))) for a in p.get("args", []))[:200])
        elif e["method"] == "Network.requestWillBeSent":
            urls[p["requestId"]] = p["request"]["url"]
        elif e["method"] == "Network.responseReceived" and p["response"]["status"] >= 400:
            out.append(f"{p['response']['status']} from {p['response']['url'].split('://', 1)[-1].split('/', 1)[-1][:120]}")
        elif e["method"] == "Network.loadingFailed" and not p.get("canceled"):
            out.append(f"failed to load {urls.get(p['requestId'], '?')[:120]}: {p.get('errorText')}")
    return list(dict.fromkeys(out))           # each once


def main() -> None:
    parser = argparse.ArgumentParser(description="Open every page of the lore site and report what's broken.")
    parser.add_argument("only", nargs="*", help="just these pages (as in the address bar: maps, people, npcs ...)")
    parser.add_argument("--show", action="store_true", help="show the browser instead of running it hidden")
    parser.add_argument("--flows", action="store_true", help="only the flows, not every page")
    args = parser.parse_args()
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")
    browser = find_browser()
    site = Path(tempfile.mkdtemp(prefix="scribe-pages-"))
    try:
        print("Copying the site's data ...", flush=True)
        copy_site(site)
        port = free_port()
        start_site(site, port)
        base = f"http://127.0.0.1:{port}"
        wait_for(base + "/api/status", "the site")
        todo = [] if args.flows else pages(base, args.only)
        if not todo and not args.flows:
            sys.exit(f"error: no such page: {', '.join(args.only)}")
        print(f"Opening {len(todo)} pages on a computer's width and a phone's ...", flush=True)
        problems = asyncio.run(check(base, browser, args.show, todo, flows=not args.only))
    finally:
        shutil.rmtree(site, ignore_errors=True)
    if problems:
        print(f"\n{len(problems)} problem(s):")
        for page, width, what in problems:
            print(f"  {page} ({width}): {what}")
        sys.exit(1)
    print(f"\nAll {len(todo)} pages are fine on both widths" + ("." if args.only else ", and the flows work."))


if __name__ == "__main__":
    main()
