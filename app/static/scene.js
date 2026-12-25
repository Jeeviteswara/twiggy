// Decoration only: the crimson pool along the bottom, and cards that tilt toward the mouse.
// The page works the same without this file. The pool is a row of water columns joined by springs.
// It reads two classes that app.js sets on <body>: "busy" while Genie works, "listening" while the microphone is open.

const canvas = document.getElementById("pool"), ctx = canvas.getContext("2d");
const app = document.getElementById("app"), composer = document.getElementById("composer");
const still = matchMedia("(prefers-reduced-motion: reduce)").matches;
const GAP = 6, STEP = 1 / 120;
// How the liquid feels: raise PULL for faster waves, lower KEEP to calm down sooner.
const PULL = 0.25, SPRING = 0.0004, KEEP = 0.994, STIR = 0.13, SLOSH = 0.0012;
let W = 0, H = 0, n = 0, level = 0, h, v, specks = [], drops = [];
const random = (a, b) => a + Math.random() * (b - a);
const clamp = (x, a, b) => Math.max(a, Math.min(b, x));

/** Blotchy watercolour texture, drawn once. */
function makeTexture() {
  const w = 480, t = 200, S = 64, picture = document.createElement("canvas");
  picture.width = w; picture.height = t;
  const g = picture.getContext("2d"), image = g.createImageData(w, t);
  const grid = Float32Array.from({ length: S * S }, Math.random);
  const at = (p, r) => grid[(r & 63) * S + (p & 63)];
  const noise = (x, y) => {
    const i = Math.floor(x), j = Math.floor(y);
    let a = x - i, b = y - j;
    a = a * a * (3 - 2 * a); b = b * b * (3 - 2 * b);
    return (at(i, j) * (1 - a) + at(i + 1, j) * a) * (1 - b) + (at(i, j + 1) * (1 - a) + at(i + 1, j + 1) * a) * b;
  };
  const dark = [84, 5, 12], mid = [150, 14, 26], light = [204, 44, 52];
  for (let y = 0; y < t; y++) for (let x = 0; x < w; x++) {
    const f = noise(x / 60, y / 34) * .5 + noise(x / 24, y / 15) * .27 + noise(x / 8, y / 6) * .15 + noise(x / 2, y / 2) * .08;
    const k = clamp((f - .28) / .44, 0, 1), o = (y * w + x) * 4;
    for (let m = 0; m < 3; m++) image.data[o + m] = k < .5 ? dark[m] + (mid[m] - dark[m]) * k * 2 : mid[m] + (light[m] - mid[m]) * (k - .5) * 2;
    image.data[o + 3] = 255;
  }
  g.putImageData(image, 0, 0);
  return picture;
}
const texture = makeTexture();

/** Deep on the first page; in the chat it only reaches the message box, so it never covers text. */
const depth = () => app.hidden ? clamp(H * .2, 90, 190) : composer.offsetHeight * .72;

function resize() {
  if (innerWidth === W && innerHeight === H) return;
  const sharp = Math.min(devicePixelRatio || 1, 1.5), wider = innerWidth !== W;
  W = innerWidth; H = innerHeight;
  canvas.width = W * sharp; canvas.height = H * sharp;
  ctx.setTransform(sharp, 0, 0, sharp, 0, 0);
  if (!wider) return;
  n = Math.ceil(W / GAP) + 2;
  h = new Float32Array(n); v = new Float32Array(n);
  // Fine spray that rides on the surface, denser and higher near the sides.
  specks = Array.from({ length: Math.round(clamp(W / 6, 70, 240)) }, () => {
    const e = Math.random() ** 2 * .22;
    const u = Math.random() < .55 ? (Math.random() < .5 ? e : 1 - e) : Math.random();
    const edge = Math.max(0, 1 - Math.min(u, 1 - u) / .22);
    return { i: Math.floor(u * (n - 1)), up: Math.random() ** 2.2 * (26 + 130 * edge) + 2, r: random(.5, 1.7), len: random(1, 7), a: random(-.7, .7), o: random(.35, .9) };
  });
}

const column = (x) => clamp(Math.round(x / GAP), 0, n - 1);
const top = (x) => H - level - h[column(x)];

function push(x, r, force) {
  const a = Math.max(0, Math.floor((x - r * 2.5) / GAP)), b = Math.min(n - 1, Math.ceil((x + r * 2.5) / GAP));
  for (let i = a; i <= b; i++) { const u = (i * GAP - x) / r; v[i] = clamp(v[i] + force(u) * Math.exp(-u * u), -7, 7); }
}
function spray(x, y, count, vx, power) {
  for (let i = 0; i < count && drops.length < 260; i++)
    drops.push({ x: x + random(-14, 14), y, vx: vx * random(.3, 1) + random(-110, 110), vy: -random(.3, 1) * power, r: random(.7, 2.6) });
}

let last = null;
function stir(event) {
  const p = { x: event.clientX, y: event.clientY, t: performance.now() }, q = last;
  last = p;
  if (!q || p.t - q.t > 150) return;
  const dx = clamp(p.x - q.x, -260, 260), dy = clamp(p.y - q.y, -160, 160);
  const gap = Math.max(0, top(p.x) - p.y), near = .1 + .9 * Math.exp(-gap / 130);
  for (let i = 0; i < n; i++) v[i] += dx * SLOSH * (i / n - .5) * 2; // the whole pool tips a little
  const parts = Math.max(1, Math.ceil(Math.abs(dx) / 20)); // a wave ahead of the mouse, a dip behind it
  for (let s = 1; s <= parts; s++) push(q.x + dx * s / parts, 42, (u) => near * (dx / parts * STIR * u - dy / parts * .05));
  const speed = Math.hypot(dx, dy);
  if (gap < 40 && speed > 16) spray(p.x, top(p.x), Math.min(9, speed / 7), dx * 9, 260 + Math.min(speed, 90) * 6);
}
function tap(event) {
  if (event.target.closest?.("a, button, input, select, dialog, .card, .messages")) return;
  const y = top(event.clientX);
  if (event.clientY > y - 40) { push(event.clientX, 34, () => -6); spray(event.clientX, y, 34, 0, 820); }
  else drops.push({ x: event.clientX, y: event.clientY, vx: 0, vy: 60, r: 4, big: true });
}

function step() {
  for (let i = 0; i < n; i++) {
    const left = h[i ? i - 1 : 0], right = h[i < n - 1 ? i + 1 : i];
    v[i] = (v[i] + PULL * (left + right - 2 * h[i]) - SPRING * h[i]) * KEEP;
  }
  const highest = app.hidden ? 170 : 26;
  for (let i = 0; i < n; i++) h[i] = clamp(h[i] + v[i], -level * .75, highest);
  for (let k = drops.length; k--;) {
    const d = drops[k];
    d.vy += 1500 * STEP; d.x += d.vx * STEP; d.y += d.vy * STEP;
    if (d.vy > 0 && d.y > top(d.x)) {
      drops.splice(k, 1);
      if (d.big) { push(d.x, 26, () => -5); spray(d.x, top(d.x), 20, 0, 560); }
      else if (d.x > 0 && d.x < W) push(d.x, 9, () => -d.r * .22);
    }
  }
}

const surface = (i, t) => H - level - h[i] - Math.sin(i * .035 + t * .9) * 3 - Math.sin(i * .013 - t * .6) * 4;
function outline(yAt) {
  ctx.beginPath(); ctx.moveTo(-GAP, yAt(0));
  for (let i = 0; i < n - 1; i++) { const a = yAt(i), b = yAt(i + 1); ctx.quadraticCurveTo(i * GAP, a, (i + .5) * GAP, (a + b) / 2); }
  ctx.lineTo(W + GAP, yAt(n - 1));
}
const close = () => { ctx.lineTo(W + GAP, H + 4); ctx.lineTo(-GAP, H + 4); ctx.closePath(); };

function draw(t) {
  ctx.clearRect(0, 0, W, H);
  const front = (i) => surface(i, t);
  outline((i) => H - level - 11 - h[i] * .65 - Math.sin(i * .028 - t * .8 + 2) * 6); close(); // pale wash behind
  ctx.fillStyle = "rgba(190,40,48,.38)"; ctx.fill();
  ctx.lineCap = "round"; ctx.strokeStyle = "#8E0B16";
  if (app.hidden) for (const s of specks) {
    const lift = s.up * clamp(1 + v[s.i] * .25, .4, 2.2), x = s.i * GAP + s.a * lift * .3, y = front(s.i) - lift;
    ctx.globalAlpha = s.o; ctx.lineWidth = s.r * 2;
    ctx.beginPath(); ctx.moveTo(x, y); ctx.lineTo(x - s.a * s.len, y + s.len); ctx.stroke();
  }
  ctx.globalAlpha = 1;
  ctx.save(); outline(front); close(); ctx.clip(); // body of the pool
  ctx.drawImage(texture, -60 + clamp((h[n - 1] - h[0]) * .25, -50, 50), H - level - 175, W + 120, level + 180);
  const shade = ctx.createLinearGradient(0, H - level - 40, 0, H);
  shade.addColorStop(0, "rgba(94,5,12,0)"); shade.addColorStop(1, "rgba(60,2,8,.6)");
  ctx.fillStyle = shade; ctx.fillRect(0, H - level - 180, W, level + 184);
  ctx.restore();
  outline(front); ctx.strokeStyle = "rgba(94,5,12,.75)"; ctx.lineWidth = 2; ctx.stroke(); // wet edge
  outline((i) => front(i) + 5); ctx.strokeStyle = "rgba(255,196,188,.32)"; ctx.lineWidth = 1.5; ctx.stroke();
  ctx.fillStyle = "#8E0B16";
  for (const d of drops) { // flung drops, as tapered streaks
    const s = Math.hypot(d.vx, d.vy) || 1, ux = d.vx / s, uy = d.vy / s, len = clamp(s * .05, 5, 46), a = Math.atan2(uy, ux);
    ctx.beginPath(); ctx.moveTo(d.x - ux * len, d.y - uy * len);
    ctx.arc(d.x, d.y, d.r, a - Math.PI / 2, a + Math.PI / 2); ctx.closePath(); ctx.fill();
  }
}

// Words in front of the pool turn ivory below the waterline, tilting with the wave.
const words = [...document.querySelectorAll(".hero h1, .hero .red, .sub, .guest-note, main > section > h2, .lead, .divider i")];
for (const el of words) el.style.setProperty("--dry", getComputedStyle(el).color);
function soak(t) {
  if (!app.hidden) return;
  const boxes = words.map((el) => el.getBoundingClientRect());
  words.forEach((el, k) => {
    const b = boxes[k], l = surface(column(b.left), t), c = surface(column((b.left + b.right) / 2), t), r = surface(column(b.right), t);
    const wet = b.width > 0 && b.top < H && b.bottom > Math.min(l, c, r) - 4;
    el.classList.toggle("wet", wet);
    if (!wet) return;
    const tilt = Math.atan2(r - l, b.width), line = (l + 2 * c + r) / 4;
    el.style.setProperty("--wa", `${(Math.PI + tilt).toFixed(4)}rad`);
    el.style.setProperty("--wd", `${((line - (b.top + b.bottom) / 2) * Math.cos(tilt)).toFixed(1)}px`);
  });
}

resize();
level = depth();
if (still) {
  const paint = () => { resize(); level = depth(); draw(0); soak(0); };
  paint();
  addEventListener("resize", paint);
  addEventListener("scroll", () => soak(0), { passive: true });
  new MutationObserver(paint).observe(app, { attributes: true, attributeFilter: ["hidden"] });
} else {
  let before = performance.now(), owed = 0, scrolled = scrollY;
  addEventListener("resize", resize);
  addEventListener("pointermove", stir, { passive: true });
  addEventListener("pointerdown", tap, { passive: true });
  addEventListener("scroll", () => {
    const d = clamp(scrollY - scrolled, -80, 80); scrolled = scrollY;
    for (let i = 0; i < n; i++) v[i] += d * .006 * Math.sin(i / n * Math.PI * 4);
  }, { passive: true });
  const frame = (now) => {
    requestAnimationFrame(frame);
    owed = Math.min(owed + (now - before) / 1000, .05); before = now;
    level += (depth() - level) * .06;
    const { classList } = document.body;
    if ((classList.contains("busy") || classList.contains("listening")) && Math.random() < .12) push(random(0, W), 40, () => random(-1.6, 1.6)); // it simmers while Genie works
    while (owed >= STEP) { step(); owed -= STEP; }
    draw(now / 1000); soak(now / 1000);
  };
  requestAnimationFrame(frame);

  // Cards tilt toward the mouse. The bill tilts less, because it holds buttons.
  for (const el of document.querySelectorAll("[data-tilt]")) {
    const most = el.id === "bill" ? 5 : 14;
    el.addEventListener("pointermove", (event) => {
      if (event.pointerType !== "mouse") return;
      const box = el.getBoundingClientRect();
      const x = (event.clientX - box.left) / box.width, y = (event.clientY - box.top) / box.height;
      const set = { "--ry": `${(x - .5) * most}deg`, "--rx": `${(.5 - y) * most}deg`, "--mx": `${x * 100}%`, "--my": `${y * 100}%` };
      for (const [name, value] of Object.entries(set)) el.style.setProperty(name, value);
    });
    el.addEventListener("pointerleave", () => { el.style.setProperty("--rx", "0deg"); el.style.setProperty("--ry", "0deg"); });
  }
  // Cards on the first page rise into place when they are scrolled to.
  const seen = new IntersectionObserver((entries) => entries.forEach(({ isIntersecting, target }) => {
    if (!isIntersecting) return;
    target.classList.replace("waiting-below", "arrived");
    seen.unobserve(target);
  }), { threshold: .15 });
  for (const el of document.querySelectorAll(".grid .card")) { el.classList.add("waiting-below"); seen.observe(el); }
}
