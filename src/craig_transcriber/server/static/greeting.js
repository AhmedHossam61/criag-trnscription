// A character greets their player: their picture (moving, if it is a video or a
// GIF) and their voice, over the page. The sign-in page shows it right after
// signing in, and Home when they come back after a while.
//
// Browsers only let a page play sound once someone has clicked or typed on it.
// The sign-in page brings an audio element its click has unlocked, so the voice
// plays at once. On Home the browser may hold it back; then "Hear …" becomes the
// main button, ready for Enter, and plays it.
(() => {
  const calm = () => matchMedia("(prefers-reduced-motion: reduce)").matches;
  const make = (tag, props = {}, ...children) => {
    const node = Object.assign(document.createElement(tag), props);
    node.append(...children.filter(Boolean));
    return node;
  };

  // w: what /api/welcome (or signing in) answers. voice: the audio element to
  // speak with. done: runs once the greeting has gone.
  window.greet = (w, { voice = new Audio(), done = () => {} } = {}) => {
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
    speak();
  };
})();
