// A character greets their player after signing in, and on Home when they come
// back after a while. How is theirs to choose, under Sound (the menu at the top right):
//   voice  their voice only, with nothing over the page (the default)
//   full   their picture (moving, if it is a video or a GIF) and voice, over the page
//   off    no greeting
//
// Browsers only let a page play sound once someone has clicked or typed on it.
// The voice alone then waits for their first click, tap or key anywhere. The full
// greeting on the sign-in page brings an audio element its click has unlocked; on
// Home "Hear …" becomes its main button, ready for Enter.
//
// window.sound holds their sound settings: the server keeps them (sound.py), so
// they follow them to their phone, and this browser keeps a copy, so the sign-in
// page knows them before Home has asked. Its volume and mute count for every
// sound the site plays.
(() => {
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const make = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children.filter(Boolean));
    return node;
  };

  const SOUND_KEY = "lorekeeper.sound";
  const DEFAULTS = { volume: 100, mute: false, greeting: "voice", answers: true, recaps: true, lines: true, voice: "", voice_name: "" };
  const playing = new Set();      // the site's sounds playing now, so a page's line never talks over one
  window.sound = {
    track(audio) {
      audio.addEventListener("play", () => playing.add(audio));
      for (const e of ["pause", "ended", "error"]) audio.addEventListener(e, () => playing.delete(audio));
      return audio;
    },
    busy() { return [...playing].some((a) => !a.paused && !a.ended); },
    get() {
      let kept = null;
      try { kept = JSON.parse(localStorage.getItem(SOUND_KEY)); } catch (e) {}
      return { ...DEFAULTS, ...(kept && typeof kept === "object" ? kept : {}) };
    },
    keep(settings) {        // the server's copy, or a change on its way there
      try { localStorage.setItem(SOUND_KEY, JSON.stringify({ ...window.sound.get(), ...settings })); } catch (e) {}
    },
    level() {               // how loud to play: 0 when muted
      const s = window.sound.get();
      return s.mute ? 0 : Math.min(1, Math.max(0, Number(s.volume) / 100 || 0));
    },
  };
  window.greeting = () => (window.sound.get().mute ? "off" : window.sound.get().greeting);

  // The voice alone. Held back, it plays at their first click, tap or key; Escape stops it.
  window.greetVoice = (w) => {
    if (!w.voice) return;
    const voice = window.sound.track(new Audio(w.voice));
    voice.volume = window.sound.level();
    const events = ["pointerdown", "pointerup", "keydown"];   // a touch counts once lifted
    const stopWaiting = () => events.forEach((e) => document.removeEventListener(e, unlock, true));
    function unlock(e) {
      if (e.key === "Escape") return stopWaiting();
      voice.play().then(stopWaiting, () => {});
    }
    const hush = (e) => { if (e.key === "Escape") { voice.pause(); stopWaiting(); } };
    document.addEventListener("keydown", hush);
    voice.addEventListener("ended", () => document.removeEventListener("keydown", hush));
    voice.play().catch(() => events.forEach((e) => document.addEventListener(e, unlock, true)));
  };

  // w: what /api/welcome (or signing in) answers. voice: the audio element to
  // speak with. done: runs once the greeting has gone.
  window.greet = (w, { voice = new Audio(), done = () => {} } = {}) => {
    window.sound.track(voice);
    let leaving = false, timer = null;
    const still = w.picture_still && `${w.picture_still}&w=800`;
    const figure = make("div", { className: "arch" + (w.wide ? " wide" : "") });
    if (w.picture_video && !(calm() && still)) {
      // only a muted video may start by itself
      const video = make("video", { muted: true, loop: true, autoplay: true, playsInline: true, src: w.picture });
      if (still) video.poster = still;
      figure.append(video);
    } else if (w.picture) {
      figure.append(make("img", { alt: "", src: calm() && still ? still : `${w.picture}&w=${w.wide ? 1600 : 800}` }));
    } else if (w.portrait) {
      figure.classList.add("round");
      figure.append(make("img", { alt: "", src: `${w.portrait}&w=384` }));
    } else {
      figure.hidden = true;
    }
    const hear = make("button", { type: "button", className: "btn", hidden: true, textContent: `Hear ${w.name}` });
    const go = make("button", { type: "button", className: "btn btn-primary", textContent: "Continue" });
    const box = make("section", { className: "greeting" }, figure,
      make("p", { className: "greeting-line", textContent: `Welcome back, ${w.player}` }),
      make("h2", { className: "greeting-name", textContent: w.name }),
      w.title ? make("p", { className: "greeting-title", textContent: w.title }) : null,
      make("div", { className: "greeting-actions" }, hear, go));
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-label", `${w.name} greets you`);

    const onKey = (e) => { if (e.key === "Escape") close(); };
    const later = (ms) => { clearTimeout(timer); timer = setTimeout(close, ms); };
    function close() {
      if (leaving) return;
      leaving = true;
      clearTimeout(timer);
      voice.pause();
      document.removeEventListener("keydown", onKey);
      box.classList.add("leaving");
      setTimeout(() => { box.remove(); done(); }, calm() ? 0 : 380);
    }
    go.addEventListener("click", close);
    document.addEventListener("keydown", onKey);
    document.body.append(box);
    go.focus({ preventScroll: true });

    if (!w.voice) return later(6000);
    // When the voice ends, the greeting goes on its own a moment later
    voice.addEventListener("ended", () => { if (!voice.currentSrc.startsWith("data:")) later(1400); });
    const speak = () => voice.play().then(() => {
      hear.hidden = true;
    }, () => {
      // held back: offer it, as the button Enter presses
      hear.hidden = false;
      hear.classList.add("btn-primary");
      go.classList.remove("btn-primary");
      hear.focus({ preventScroll: true });
    });
    hear.addEventListener("click", () => { voice.currentTime = 0; speak(); });
    voice.src = w.voice;
    voice.volume = window.sound.level();
    speak();
  };
})();
