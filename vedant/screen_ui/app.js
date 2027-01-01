"use strict";
// Vedant's own page. It only shows things: every order goes to Vedant, and web pages can't reach it.
const $ = id => document.getElementById(id);
const body = document.body;
const send = (ev, more = {}) => window.chrome?.webview?.postMessage({ ev, ...more });

let state = "loading", level = 0, soft = 0, tabs = [], active = 0, laptop = false, learning = false, asking = false, serious = false, muted = false;

// ---------------------------------------------------------------- what's in the middle
function view() {
  const now = learning ? "learn" : active ? "page" : laptop ? "laptop" : "home";
  body.dataset.view = now;
  $("laptop").hidden = now !== "laptop";
  $("learn").hidden = now !== "learn";
  $("see").setAttribute("aria-pressed", String(now === "laptop"));
  $("see").textContent = now === "laptop" ? "Hide laptop" : "Show laptop";
  requestAnimationFrame(hole);
}

let last = "";
function hole() { // where the page goes: Vedant's window puts the real browser view exactly there
  const r = $("stage").getBoundingClientRect(), d = devicePixelRatio;
  const on = body.dataset.view === "page";
  const h = { x: Math.round(r.left * d), y: Math.round(r.top * d), w: on ? Math.round(r.width * d) : 0, h: Math.round(r.height * d) };
  if (JSON.stringify(h) !== last) { last = JSON.stringify(h); send("hole", h); }
}
new ResizeObserver(() => requestAnimationFrame(hole)).observe($("stage"));

function say(text) {
  const w = $("words");
  w.textContent = text;
  w.className = text.length > 190 ? "longer" : text.length > 70 ? "long" : "";
  $("said").textContent = text;
}

function drawTabs() {
  $("tabs").replaceChildren(...tabs.map(t => {
    const box = document.createElement("div"), name = document.createElement("button"), shut = document.createElement("button");
    let where = t.url;
    try { where = new URL(t.url).hostname.replace(/^www\./, "") || t.url; } catch { /* not an address yet */ }
    box.className = "tab" + (t.id === active ? " on" : "") + (t.sound ? " sound" : "") + (t.error ? " broken" : "");
    name.className = "name"; name.type = shut.type = "button";
    name.textContent = t.title || where || "New page"; name.title = t.url;
    name.onclick = () => send("tab", { id: t.id });
    shut.className = "shut"; shut.textContent = "×"; shut.setAttribute("aria-label", `Close ${name.textContent}`);
    shut.onclick = () => send("close", { id: t.id });
    box.append(name, shut);
    return box;
  }));
}

// ---------------------------------------------------------------- news from Vedant
const does = {
  state(m) { state = m.state; body.dataset.state = state; if (state === "listening") $("you").textContent = ""; },
  user(m) { $("you").textContent = m.text; },
  reply(m) { say(m.text); },
  status(m) { $("status").textContent = m.text; },
  level(m) { level = m.level; },
  tabs(m) { const before = active; tabs = m.tabs; active = m.active; if (active && !before) laptop = false; drawTabs(); view(); },
  muted(m) { muted = m.on; body.dataset.muted = muted; $("mic").setAttribute("aria-pressed", String(muted)); $("mic").textContent = muted ? "Unmute mic" : "Mute mic"; },
  laptop(m) { laptop = m.on; if (!laptop) $("live").removeAttribute("src"); view(); },
  frame(m) { $("live").src = "data:image/jpeg;base64," + m.jpeg; },
  ask(m) {
    asking = true; serious = !!m.voice;
    $("ask").hidden = false;
    $("ask").classList.toggle("easy", !m.voice);
    $("ask-q").textContent = m.question;
    $("ask-detail").textContent = m.detail || "";
    $("ask-say").textContent = m.say || "";
    $("ask-yes").hidden = m.voice; // only Master Sun's voice can say yes to these
    requestAnimationFrame(hole);
  },
  unask() { asking = serious = false; $("ask").hidden = true; requestAnimationFrame(hole); },
  learn(m) {
    learning = m.on;
    if (m.on) {
      $("learn-how").textContent = m.how;
      $("learn-line").textContent = m.line;
      $("learn-steps").replaceChildren(...Array.from({ length: m.of }, (_, i) => Object.assign(document.createElement("li"), { className: i < m.done ? "done" : "" })));
    }
    view();
  },
};
window.chrome?.webview?.addEventListener("message", e => does[e.data.do]?.(e.data));

// ---------------------------------------------------------------- what the user does here
$("type").onsubmit = e => {
  e.preventDefault();
  const text = $("box").value.trim();
  $("box").value = "";
  if (text) send("typed", { text });
};
$("mic").onclick = () => send("mute", { on: !muted });
$("see").onclick = () => send("laptop", { on: body.dataset.view !== "laptop" });
$("hide").onclick = () => send("hide", { by: "button" });
let escaped = 0; // Esc twice puts the screen away: once was too easy to do by accident
$("ask-no").onclick = () => send("no");
$("ask-yes").onclick = () => send("yes");
addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  if (asking) send("no"); else if (learning || ["speaking", "working", "thinking"].includes(state)) send("stop");
  else if (e.timeStamp - escaped < 2500) { escaped = 0; $("status").textContent = ""; send("hide", { by: "Esc" }); }
  else { escaped = e.timeStamp; $("status").textContent = "Press Esc again to put my screen away."; setTimeout(() => { if (escaped === e.timeStamp) $("status").textContent = ""; }, 2500); }
});

// ---------------------------------------------------------------- the sky and the sun
const sky = $("sky"), g = sky.getContext("2d");
const calm = matchMedia("(prefers-reduced-motion: reduce)").matches;
// hour, high in the sky, middle, at the horizon, is it light out (dark letters)
const HOURS = [
  [0, "#0c1034", "#1c1f57", "#46307a", 0], [4.8, "#131a4c", "#35306f", "#8d4a86", 0], [6.1, "#2c3f8f", "#b0648f", "#ffae6e", 0],
  [7.4, "#5b9be0", "#a9d2f2", "#ffe6b8", 1], [12.5, "#4a98e8", "#8ec8f6", "#dff2ff", 1], [16.4, "#5a9ce0", "#b5d3ea", "#ffdf9e", 1],
  [17.8, "#33468f", "#c66b6e", "#ffb84d", 0], [18.9, "#1d2262", "#7c3f88", "#f4774f", 0], [20.5, "#101540", "#27246a", "#6a3a83", 0], [24, "#0c1034", "#1c1f57", "#46307a", 0],
];
const rgb = h => [1, 3, 5].map(i => parseInt(h.slice(i, i + 2), 16));
const mix = (a, b, k) => { const x = rgb(a), y = rgb(b); return `rgb(${x.map((v, i) => Math.round(v + (y[i] - v) * k))})`; };
const stars = Array.from({ length: 150 }, (_, i) => [((i * 7919) % 1000) / 1000, (((i * 104729) % 997) / 997) ** 1.6, .5 + ((i * 31) % 10) / 9]);

function clock() {
  const d = new Date();
  $("time").textContent = d.toLocaleTimeString("en-US", { hour: "numeric", minute: "2-digit" });
  $("day").textContent = d.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long" });
}

let turn = 0, rise = 0, then = 0, drawn = "";
function paint(t) {
  requestAnimationFrame(paint);
  const quiet = !["listening", "thinking", "working", "speaking", "transcribing"].includes(state) && Math.abs(soft) < .01;
  if (t - then < (quiet || calm ? 100 : 16)) return;
  const dt = Math.min(.1, (t - then) / 1000);
  then = t;
  const w = innerWidth, h = innerHeight, d = devicePixelRatio, atHome = body.dataset.view === "home" || body.dataset.view === "learn";
  soft += ((state === "listening" || state === "speaking" ? level : 0) - soft) * Math.min(1, dt * 14);
  rise += ((state === "resting" || state === "loading" ? -.55 : state === "listening" ? .75 : state === "open" ? .5 : .25) - rise) * Math.min(1, dt * (calm ? 60 : 3));
  if (!calm) turn += dt * (state === "thinking" || state === "working" ? .9 : .03);
  const now = new Date(), hour = +(new URLSearchParams(location.search).get("hour") ?? now.getHours() + now.getMinutes() / 60);
  const key = [w, h, d, atHome, serious, state, soft.toFixed(3), rise.toFixed(3), turn.toFixed(3), hour.toFixed(2)].join();
  if (key === drawn) return;
  drawn = key;
  if (sky.width !== Math.round(w * d) || sky.height !== Math.round(h * d)) { sky.width = Math.round(w * d); sky.height = Math.round(h * d); }
  g.setTransform(d, 0, 0, d, 0, 0);
  const i = HOURS.findIndex((x, n) => hour >= x[0] && hour < (HOURS[n + 1]?.[0] ?? 25)), a = HOURS[i], b = HOURS[i + 1] ?? a, k = (hour - a[0]) / ((b[0] - a[0]) || 1);
  document.documentElement.style.setProperty("--ink", (k < .5 ? a : b)[4] ? "#141a4a" : "#f1ecff");
  const horizon = $("ground").getBoundingClientRect().top;
  const air = g.createLinearGradient(0, 0, 0, horizon);
  [1, 2, 3].forEach((n, s) => air.addColorStop([0, .58, 1][s], mix(a[n], b[n], k)));
  g.fillStyle = air; g.fillRect(0, 0, w, h);
  if (atHome && !(a[4] && b[4])) {
    const dark = hour < 5 || hour > 20 ? 1 : hour > 18.5 || hour < 6 ? .5 : 0;
    for (const [x, y, s] of stars) { g.globalAlpha = dark * (1 - y) * .8; g.fillStyle = "#fff"; g.fillRect(x * w, y * horizon, s * 1.5, s * 1.5); }
    g.globalAlpha = 1;
  }
  // The sun: a marigold. Its petals reach out with the voice; it turns while it works.
  const R = atHome ? Math.min(w * .125, h * .2) : 34, x = atHome ? w * .82 : 82, y = atHome ? horizon - R * (.35 + rise * 1.15) : h - 52;
  g.save();
  if (atHome) { g.beginPath(); g.rect(0, 0, w, horizon); g.clip(); }
  const glow = g.createRadialGradient(x, y, R * .8, x, y, R * (atHome ? 4.6 : 2.2));
  glow.addColorStop(0, "rgba(255,179,44,.5)"); glow.addColorStop(.35, "rgba(255,140,60,.16)"); glow.addColorStop(1, "rgba(255,140,60,0)");
  if (atHome) { g.fillStyle = glow; g.fillRect(0, 0, w, horizon); } else { g.fillStyle = "#131741"; g.fillRect(0, horizon, w, h - horizon); }
  const alarm = serious || state === "error", dim = state === "resting" || state === "muted" || muted;
  const rings = [[26, 1.0, .62, alarm ? "#d93a30" : "#f08a1d"], [22, .8, .5, alarm ? "#ff5a4d" : "#ffa526"], [16, .58, .4, alarm ? "#ff8c80" : "#ffc14a"]];
  g.globalAlpha = dim ? .55 : 1;
  rings.forEach(([n, far, wide, color], r) => {
    g.fillStyle = color;
    for (let p = 0; p < n; p++) {
      const beat = .5 + .5 * Math.sin(p * 2.4 + r * 1.7 + t * .009), reach = R * far * (1 + soft * (.15 + .4 * beat) * (1 - r * .22));
      const half = Math.PI / n * (1 + wide), at = turn * (r % 2 ? -1 : 1) + p / n * Math.PI * 2 + r * .21;
      g.save(); g.translate(x, y); g.rotate(at);
      g.beginPath(); g.moveTo(0, 0);
      g.bezierCurveTo(reach * .5, -reach * half * .75, reach * .98, -reach * half * .8, reach, 0);
      g.bezierCurveTo(reach * .98, reach * half * .8, reach * .5, reach * half * .75, 0, 0);
      g.fill(); g.restore();
    }
  });
  const heart = g.createRadialGradient(x, y, 0, x, y, R * .42);
  heart.addColorStop(0, "#fff3c4"); heart.addColorStop(1, alarm ? "#ffb1a8" : "#ffd873");
  g.fillStyle = heart; g.beginPath(); g.arc(x, y, R * .36, 0, Math.PI * 2); g.fill();
  g.globalAlpha = 1;
  g.restore();
}

clock(); setInterval(clock, 5000);
view(); requestAnimationFrame(paint);
document.fonts.ready.then(() => send("ready"));
