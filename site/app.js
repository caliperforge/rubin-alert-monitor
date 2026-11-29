const THREE_URL = "https://cdnjs.cloudflare.com/ajax/libs/three.js/r128/three.min.js";
// Order and centres follow alert_monitor/fields.json.
const FIELDS = [
  { name: "COSMOS", ra: 150.66, dec: 0.85 },
  { name: "EDFS", ra: 61.96, dec: -48.71 },
  { name: "ELAIS-S1", ra: 9.45, dec: -44.0 },
  { name: "ECDFS", ra: 53.1, dec: -28.1 },
];
const SWITCHER = [1, 0, 3, 2];
const NAMES = {
  sn: "Supernova",
  agn: "AGN",
  variable: "Variable",
  nuclear: "Nuclear",
  moving: "Moving",
  unknown: "Unknown",
  unlabelled: "Unlabelled",
};
const TOKENS = {
  sn: "--sky-series-1",
  agn: "--sky-series-4",
  variable: "--sky-series-3",
  nuclear: "--sky-series-5",
  moving: "--sky-series-6",
  unlabelled: "--sky-text-muted",
  plane: "--sky-series-2",
  grid: "--sky-grid",
};
// Lower edges of the days-watched bins; 30, 100 and 200 follow alert_monitor/checks/labels.py.
const AGES = [0, 7, 14, 30, 60, 100, 150, 200, 300];
const GAP = 6;
const HEIGHT = 1.2;

async function load(name) {
  const response = await fetch(`data/${name}.json`);
  if (!response.ok) throw new Error(`data/${name}.json: ${response.status}`);
  return response.json();
}

const [views, points] = await Promise.all([load("views"), load("points")]);
const fink = points.fink.map((f) => (f === null || points.labels[f] === "unknown" ? "unlabelled" : points.labels[f]));
const lo = Math.min(...points.first);
const hi = Math.max(...points.first);
const CHIPS = {
  sn: (i) => fink[i] === "sn",
  agn: (i) => fink[i] === "agn",
  variable: (i) => fink[i] === "variable",
  sn200: (i) => fink[i] === "sn" && points.days[i] >= 200,
};
const state = { field: 1, view: "flat", chip: "all", height: "days", first: hi, unlabelled: false, pinned: null, hover: null };
const $ = (id) => document.getElementById(id);
const el = (tag, props) => Object.assign(document.createElement(tag), props);
const date = (mjd) => new Date((mjd - 40587) * 86400000).toISOString().slice(0, 10);
const view = $("view");
const flat = $("flat");
const slider = $("first");
let palette = {};
let three = null;
let loading = null;
let playing;
let down;

function visible() {
  return [...points.id.keys()].filter(
    (i) => points.field[i] === state.field && points.first[i] <= state.first && (state.unlabelled || fink[i] !== "unlabelled"),
  );
}

function look(i) {
  const big = state.chip === "all" ? fink[i] !== "sn" : CHIPS[state.chip](i);
  return { colour: palette[fink[i]], big, alpha: big ? 1 : 0.35 };
}

function flatXY(i, size) {
  return [size / 2 - (points.dx[i] * size) / 2, size / 2 - (points.dy[i] * size) / 2];
}

function xyz(i) {
  const h = state.height === "days" ? points.days[i] / 420 : (points.first[i] - lo) / (hi - lo || 1);
  return [-points.dx[i], h * HEIGHT, -points.dy[i]];
}

function screen(i, size) {
  if (state.view === "flat") return flatXY(i, size);
  const v = new THREE.Vector3(...xyz(i)).project(three.camera);
  return [((v.x + 1) / 2) * size, ((1 - v.y) / 2) * size];
}

function drawFlat(rows, size) {
  flat.width = flat.height = size * devicePixelRatio;
  const ctx = flat.getContext("2d");
  ctx.scale(devicePixelRatio, devicePixelRatio);
  ctx.strokeStyle = palette.grid;
  ctx.beginPath();
  ctx.arc(size / 2, size / 2, size / 2 - 1, 0, 2 * Math.PI);
  ctx.stroke();
  ctx.globalCompositeOperation = "lighter";
  for (const i of rows) {
    const { colour, big, alpha } = look(i);
    const [x, y] = flatXY(i, size);
    ctx.globalAlpha = alpha;
    ctx.fillStyle = colour;
    ctx.beginPath();
    ctx.arc(x, y, big ? 3 : 1.5, 0, 2 * Math.PI);
    ctx.fill();
  }
}

function draw3d(rows, size) {
  const { renderer, clouds, plane } = three;
  renderer.setSize(size, size);
  plane.visible = state.height === "days";
  plane.material.color.set(palette.plane);
  const parts = [0, 1].map(() => ({ position: [], color: [] }));
  for (const i of rows) {
    const { colour, big, alpha } = look(i);
    parts[Number(big)].position.push(...xyz(i));
    parts[Number(big)].color.push(...new THREE.Color(colour).multiplyScalar(alpha).toArray());
  }
  clouds.forEach((cloud, k) => {
    cloud.geometry.dispose();
    cloud.geometry = new THREE.BufferGeometry();
    for (const [name, array] of Object.entries(parts[k])) {
      cloud.geometry.setAttribute(name, new THREE.Float32BufferAttribute(array, 3));
    }
  });
}

function orbit({ renderer, scene, camera }) {
  const canvas = renderer.domElement;
  let angle = 0;
  let turning = !matchMedia("(prefers-reduced-motion: reduce)").matches;
  let drag = null;
  canvas.addEventListener("pointerdown", (e) => {
    turning = false;
    drag = e.clientX;
    canvas.setPointerCapture(e.pointerId);
  });
  canvas.addEventListener("pointermove", (e) => {
    if (drag === null) return;
    angle -= (e.clientX - drag) / 100;
    drag = e.clientX;
  });
  canvas.addEventListener("pointerup", () => {
    drag = null;
  });
  (function frame() {
    if (turning) angle += 0.002;
    camera.position.set(3 * Math.sin(angle), 2, 3 * Math.cos(angle));
    camera.lookAt(0, 0.4, 0);
    if (state.view === "3d") renderer.render(scene, camera);
    requestAnimationFrame(frame);
  })();
}

async function start3d() {
  const script = el("script", { src: THREE_URL });
  await new Promise((resolve, reject) => {
    script.onload = resolve;
    script.onerror = () => reject(new Error(`${THREE_URL}: failed to load`));
    document.head.append(script);
  });
  const renderer = new THREE.WebGLRenderer({ antialias: true, alpha: true });
  renderer.setPixelRatio(devicePixelRatio);
  view.prepend(renderer.domElement);
  const scene = new THREE.Scene();
  const camera = new THREE.PerspectiveCamera(45, 1, 0.1, 100);
  const plane = new THREE.Mesh(
    new THREE.PlaneGeometry(2, 2),
    new THREE.MeshBasicMaterial({ transparent: true, opacity: 0.2, side: THREE.DoubleSide }),
  );
  plane.rotation.x = -Math.PI / 2;
  plane.position.y = (200 / 420) * HEIGHT;
  const clouds = [0.03, 0.06].map(
    (size) =>
      new THREE.Points(
        new THREE.BufferGeometry(),
        new THREE.PointsMaterial({ size, vertexColors: true, transparent: true, opacity: 1, blending: THREE.AdditiveBlending, depthWrite: false }),
      ),
  );
  scene.add(plane, ...clouds);
  orbit({ renderer, scene, camera });
  return { renderer, camera, plane, clouds };
}

function legend(rows) {
  const counts = {};
  for (const i of rows) counts[fink[i]] = (counts[fink[i]] ?? 0) + 1;
  const labels = points.labels.filter((l) => l !== "unknown").concat(state.unlabelled ? ["unlabelled"] : []);
  $("legend").replaceChildren(
    ...labels.map((label) => {
      const li = el("li", { textContent: NAMES[label] });
      li.dataset.label = label;
      li.style.setProperty("--swatch", `var(${TOKENS[label]})`);
      li.append(el("span", { className: "count", textContent: counts[label] ?? 0 }));
      return li;
    }),
  );
}

function card() {
  const i = state.pinned ?? state.hover;
  const box = $("card");
  box.hidden = i === null;
  if (i === null) return;
  const [f, a] = [points.fink[i], points.alerce[i]].map((l) => (l === null ? null : points.labels[l]));
  const rows = [
    ["First seen", date(points.first[i])],
    ["Days watched", points.days[i]],
    ["Detections", points.n[i]],
    ["Fink", f === null ? "—" : `${NAMES[f]} ${points.score[i] ?? ""}`.trim()],
    ["ALeRCE", a === null ? "—" : NAMES[a]],
  ];
  const dl = el("dl");
  dl.append(...rows.flatMap(([k, v]) => [el("dt", { textContent: k }), el("dd", { textContent: v })]));
  box.replaceChildren(el("strong", { textContent: points.id[i] }), dl);
  if (f !== null && a !== null) box.append(el("p", { textContent: f === a ? "agree" : "disagree" }));
}

function ages() {
  const labels = points.labels.filter((l) => l !== "unknown");
  $("ages").replaceChildren(
    ...AGES.map((from, b) => {
      const to = AGES[b + 1] ?? Infinity;
      const name = to === Infinity ? `${from}+` : `${from}–${to - 1}`;
      const rows = fink.filter((f, i) => f !== "unlabelled" && points.days[i] >= from && points.days[i] < to);
      const bar = el("div", { className: "bar" });
      if (rows.length) {
        bar.append(
          ...labels.map((label) => {
            const segment = el("div");
            segment.dataset.label = label;
            const share = (100 * rows.filter((f) => f === label).length) / rows.length;
            Object.assign(segment.style, { height: `${share}%`, background: `var(${TOKENS[label]})` });
            return segment;
          }),
        );
      }
      const column = el("div", { className: "column" });
      Object.assign(column.dataset, { bin: name, n: rows.length });
      column.append(bar, el("span", { textContent: name }));
      return column;
    }),
  );
}

function svg(tag, attrs, text = "") {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  node.textContent = text;
  return node;
}

function nodes(rows, side, scale) {
  const [x, tx, anchor] = side ? [302, 316, "start"] : [90, 84, "end"];
  const tops = {};
  let y = 0;
  for (const label of points.labels.filter((l) => l !== "unknown")) {
    const h = rows.filter((r) => r[side] === label).length * scale;
    if (!h) continue;
    tops[label] = y;
    $("flow").append(
      svg("rect", { x, y, width: 8, height: h, style: `fill: var(${TOKENS[label]})` }),
      svg("text", { x: tx, y: y + h / 2, "text-anchor": anchor }, NAMES[label]),
    );
    y += h + GAP;
  }
  return tops;
}

function flow() {
  const alerce = points.alerce.map((a) => (a === null || points.labels[a] === "unknown" ? "unlabelled" : points.labels[a]));
  const rows = fink.map((f, i) => [f, alerce[i]]).filter((pair) => !pair.includes("unlabelled"));
  const labels = points.labels.filter((l) => l !== "unknown");
  const scale = (200 - GAP * (labels.length - 1)) / rows.length;
  const [left, right] = [0, 1].map((side) => nodes(rows, side, scale));
  for (const f of labels) {
    for (const a of labels) {
      const n = rows.filter(([x, y]) => x === f && y === a).length;
      if (!n) continue;
      const [y0, y1, h] = [left[f], right[a], n * scale];
      left[f] += h;
      right[a] += h;
      const g = svg("g", { "data-from": f, "data-to": a, "data-n": n });
      const d = `M98 ${y0}C200 ${y0} 200 ${y1} 302 ${y1}V${y1 + h}C200 ${y1 + h} 200 ${y0 + h} 98 ${y0 + h}Z`;
      g.append(svg("path", { d, style: `fill: var(${TOKENS[f]})` }));
      if (f === "sn" && a === "sn") g.append(svg("text", { x: 200, y: (y0 + y1 + h) / 2, "text-anchor": "middle" }, n));
      $("flow").append(g);
    }
  }
}

function render() {
  const css = getComputedStyle(document.documentElement);
  palette = Object.fromEntries(Object.entries(TOKENS).map(([k, t]) => [k, css.getPropertyValue(t).trim()]));
  for (const key of ["field", "view", "chip"]) {
    document.querySelectorAll(`[data-${key}]`).forEach((b) => b.setAttribute("aria-pressed", b.dataset[key] === String(state[key])));
  }
  const { name, ra, dec } = FIELDS[state.field];
  $("name").textContent = name;
  $("centre").textContent = `RA ${ra}°, Dec ${String(dec).replace("-", "−")}°`;
  $("first-date").textContent = date(state.first);
  const rows = visible();
  flat.hidden = state.view !== "flat";
  if (three) three.renderer.domElement.hidden = state.view !== "3d";
  if (state.view === "flat") drawFlat(rows, view.clientWidth);
  else draw3d(rows, view.clientWidth);
  legend(rows);
  card();
}

function set(patch) {
  Object.assign(state, patch);
  render();
}

function seek(v) {
  slider.value = v;
  set({ first: v });
}

function nearest(e) {
  const box = view.getBoundingClientRect();
  let best = null;
  let reach = 6;
  for (const i of visible()) {
    const [x, y] = screen(i, box.width);
    const d = Math.hypot(x - (e.clientX - box.left), y - (e.clientY - box.top));
    if (d <= reach) [best, reach] = [i, d];
  }
  return best;
}

$("fields").append(
  ...SWITCHER.map((f) => {
    const b = el("button", { textContent: FIELDS[f].name });
    b.dataset.field = f;
    b.append(el("span", { className: "count", textContent: points.field.filter((x) => x === f).length }));
    b.addEventListener("click", () => set({ field: f, pinned: null, hover: null }));
    return b;
  }),
);
document.querySelectorAll("[data-chip]").forEach((b) => b.addEventListener("click", () => set({ chip: b.dataset.chip })));
document.querySelectorAll("[data-view]").forEach((b) =>
  b.addEventListener("click", async () => {
    if (b.dataset.view === "3d") three = await (loading ??= start3d());
    set({ view: b.dataset.view });
  }),
);
Object.assign(slider, { min: lo, max: hi, value: hi });
slider.addEventListener("input", () => set({ first: Number(slider.value) }));
$("play").addEventListener("click", () => {
  clearInterval(playing);
  seek(lo);
  playing = setInterval(() => {
    seek(Math.min(state.first + (hi - lo) / 50, hi));
    if (state.first === hi) clearInterval(playing);
  }, 80);
});
$("height").addEventListener("change", (e) => set({ height: e.target.value }));
$("unlabelled").addEventListener("change", (e) => set({ unlabelled: e.target.checked }));
view.addEventListener("pointermove", (e) => {
  state.hover = nearest(e);
  card();
});
view.addEventListener("pointerleave", () => {
  state.hover = null;
  card();
});
view.addEventListener("pointerdown", (e) => {
  down = [e.clientX, e.clientY];
});
view.addEventListener("click", (e) => {
  if (Math.hypot(e.clientX - down[0], e.clientY - down[1]) > 6) return;
  state.pinned = nearest(e);
  card();
});
addEventListener("resize", render);

render();
ages();
flow();
document.getElementById("date").textContent = views.date;
document.getElementById("objects").textContent = points.id.length;
