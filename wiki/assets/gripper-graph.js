// Relation graph of the gripper (page "夹爪关系图"). Data: window.GRIPPER_GRAPH from
// assets/data/gripper-graph.js, written by tools/gripper_graph.py. Draws the parts as nodes at a
// hand-placed schematic position, the relations as typed edges, and steps through the reference
// assembly order. Hover or tap a node or an edge for details.
(() => {
  const root = document.querySelector("[data-gripper-graph]");
  const data = window.GRIPPER_GRAPH;
  if (!root || !data) return;
  const NS = "http://www.w3.org/2000/svg";
  const TYPES = {
    fastened:  { name: "螺钉固定", cls: "e-fastened" },
    revolute:  { name: "转动副", cls: "e-revolute" },
    prismatic: { name: "移动副", cls: "e-prismatic" },
    bonded:    { name: "胶粘", cls: "e-bonded" },
    contact:   { name: "仅接触", cls: "e-contact" },
  };
  const KINDS = { base: "基件", made: "自制件", purchased: "外购件", pivot: "轴系" };
  const SOURCE = { geometry: "cad2mise 从几何自动识别（接触、螺钉轴线、同轴圆柱面、接触法向）", annotation: "项目标注：eval/gripper/config.yaml（CAD 里看不出来）", manual: "人工标注" };
  const byId = Object.fromEntries(data.nodes.map(n => [n.id, n]));
  const steps = data.reference.length;
  let step = steps, shown = { fastened: true, revolute: true, prismatic: true, bonded: true, contact: true }, pinned = null;

  // layout: viewBox in drawing units, nodes are placed by x (symmetric) and y (outward = up)
  const W = 900, H = 640, X = x => W / 2 + x, Y = y => H - 40 - y;
  root.innerHTML = `
    <div class="gg-bar">
      <div class="gg-layers" role="group" aria-label="显示的关系"></div>
      <label class="gg-step">标准答案 <input type="range" min="0" max="${steps}" value="${steps}"> <output></output></label>
    </div>
    <div class="gg-main"><svg viewBox="0 0 ${W} ${H}" role="img" aria-label="夹爪关系图"></svg><aside class="gg-info" aria-live="polite"></aside></div>`;
  const svg = root.querySelector("svg"), info = root.querySelector(".gg-info");
  const el = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); (parent || svg).append(e); return e; };

  // edges first (under the nodes); parallel edges between the same pair are bent apart
  const gE = el("g", { class: "gg-edges" }), gN = el("g", { class: "gg-nodes" });
  const pairCount = {};
  const edges = data.edges.map(e => {
    const key = [e.a, e.b].sort().join("|"); const i = (pairCount[key] = (pairCount[key] || 0) + 1) - 1;
    const a = byId[e.a], b = byId[e.b];
    const x1 = X(a.x), y1 = Y(a.y), x2 = X(b.x), y2 = Y(b.y), mx = (x1 + x2) / 2, my = (y1 + y2) / 2;
    const len = Math.hypot(x2 - x1, y2 - y1) || 1, nx = -(y2 - y1) / len, ny = (x2 - x1) / len;
    const bend = i === 0 ? 0 : (i % 2 ? 1 : -1) * 22 * Math.ceil(i / 2);
    const cx = mx + nx * bend, cy = my + ny * bend;
    const g = el("g", { class: "gg-edge " + TYPES[e.type].cls, tabindex: 0 }, gE);
    el("path", { d: `M${x1},${y1} Q${cx},${cy} ${x2},${y2}`, class: "gg-hit" }, g);
    el("path", { d: `M${x1},${y1} Q${cx},${cy} ${x2},${y2}`, class: "gg-line" }, g);
    if (e.type === "fastened") {
      const lx = (x1 + 2 * cx + x2) / 4, ly = (y1 + 2 * cy + y2) / 4;
      const t = el("text", { x: lx, y: ly + 3.5, class: "gg-count" }, g); t.textContent = "×" + e.count;
      const bb = { w: 8 + 6.5 * String(e.count).length + 8 };
      g.insertBefore(el("rect", { x: lx - bb.w / 2, y: ly - 8, width: bb.w, height: 15, rx: 7.5, class: "gg-chip" }, g), t);
    }
    const item = { e, g, a, b };
    g.addEventListener("mouseenter", () => show(item)); g.addEventListener("focus", () => show(item));
    g.addEventListener("click", ev => { ev.stopPropagation(); pinned = pinned === item ? null : item; show(item); });
    return item;
  });

  const nodes = data.nodes.map(n => {
    const g = el("g", { class: "gg-node k-" + n.kind, transform: `translate(${X(n.x)},${Y(n.y)})`, tabindex: 0 }, gN);
    const label = n.label.length > 21 ? n.label.slice(0, 20) + "…" : n.label;
    const w = Math.max(70, 12 + 7.2 * [...label].reduce((s, c) => s + (c.charCodeAt(0) > 255 ? 1.8 : 1), 0));
    if (n.kind === "pivot") el("rect", { x: -w / 2, y: -15, width: w, height: 30, rx: 15, class: "gg-box" }, g);
    else el("rect", { x: -w / 2, y: -16, width: w, height: 32, rx: 6, class: "gg-box" }, g);
    const t = el("text", { y: 4.5, class: "gg-label" }, g); t.textContent = label;
    const s = el("text", { x: w / 2 - 2, y: -19, class: "gg-stepno" }, g); s.textContent = n.step;
    const item = { n, g };
    g.addEventListener("mouseenter", () => show(item)); g.addEventListener("focus", () => show(item));
    g.addEventListener("click", ev => { ev.stopPropagation(); pinned = pinned === item ? null : item; show(item); });
    return item;
  });
  svg.addEventListener("click", () => { pinned = null; show(null); });
  svg.addEventListener("mouseleave", () => show(pinned));

  // layer toggles
  const layers = root.querySelector(".gg-layers");
  for (const [type, t] of Object.entries(TYPES)) {
    const b = document.createElement("button"); b.type = "button"; b.className = "gg-toggle " + t.cls; b.setAttribute("aria-pressed", "true");
    const n = data.edges.filter(e => e.type === type).length;
    b.innerHTML = `<i></i>${t.name}<small>${n}</small>`;
    b.onclick = () => { shown[type] = !shown[type]; b.setAttribute("aria-pressed", String(shown[type])); draw(); };
    layers.append(b);
  }
  const range = root.querySelector("input[type=range]"), out = root.querySelector("output");
  range.oninput = () => { step = +range.value; draw(); show(pinned); };

  function draw() {
    out.textContent = step === 0 ? "未开始" : `第 ${step} 步：${data.reference[step - 1][1]}`;
    for (const { n, g } of nodes) {
      g.classList.toggle("built", n.step < step);
      g.classList.toggle("current", n.step === step);
      g.classList.toggle("later", n.step > step);
    }
    for (const { e, g, a, b } of edges) {
      g.style.display = shown[e.type] ? "" : "none";
      g.classList.toggle("later", Math.max(a.step, b.step) > step);
    }
  }

  function edgeText(e) { return `${byId[e.a].label} — ${byId[e.b].label}`; }
  function show(item) {
    for (const x of [...nodes, ...edges]) x.g.classList.remove("focus", "near");
    if (!item) { info.innerHTML = idle(); return; }
    item.g.classList.add("focus");
    if (item.n) {
      const n = item.n, mine = edges.filter(x => x.e.a === n.id || x.e.b === n.id);
      mine.forEach(x => { x.g.classList.add("near"); nodes.find(y => y.n.id === (x.e.a === n.id ? x.e.b : x.e.a)).g.classList.add("near"); });
      const ref = data.reference[n.step - 1];
      info.innerHTML = `<p class="gg-kicker">${KINDS[n.kind] || n.kind} · 标准答案第 ${n.step} 步</p><h3>${n.label}</h3><p>${n.role || ""}</p>` +
        (n.members ? `<ul class="gg-members">${n.members.map(m => `<li><b>${m.label}</b>${m.role ? " · " + m.role : ""}</li>`).join("")}</ul>` : "") +
        `<p class="gg-sub">这一步：${ref[1]}${ref[2] ? "（" + ref[2] + "）" : ""}</p>` +
        `<p class="gg-kicker">关系 ${mine.length}</p><ul class="gg-rel">${mine.map(x => `<li><span class="gg-tag ${TYPES[x.e.type].cls}">${TYPES[x.e.type].name}</span>${byId[x.e.a === n.id ? x.e.b : x.e.a].label}<small>${x.e.label}</small></li>`).join("")}</ul>` +
        `<p class="gg-src">${SOURCE[n.source] || ""}</p>`;
    } else {
      const e = item.e; item.a && nodes.forEach(y => { if (y.n === item.a || y.n === item.b) y.g.classList.add("near"); });
      info.innerHTML = `<p class="gg-kicker"><span class="gg-tag ${TYPES[e.type].cls}">${TYPES[e.type].name}</span></p><h3>${edgeText(e)}</h3><p>${e.label}</p><p class="gg-src">${SOURCE[e.source] || ""}</p>`;
    }
  }
  function idle() {
    const c = t => data.edges.filter(e => e.type === t).length;
    return `<p class="gg-kicker">夹爪 · ${data.nodes.length} 个节点 · ${data.edges.length} 条关系</p><h3>把鼠标移到节点或连线上</h3>` +
      `<p>节点是人一次拿起的东西：零件、外购单元，或者一个轴系。紧固件不单独画，而是写在“螺钉固定”的连线上。拖动上方的滑块，按标准答案逐步看哪些零件已经装上。</p>` +
      `<ul class="gg-rel"><li><span class="gg-tag e-fastened">螺钉固定</span>${c("fastened")} 条</li><li><span class="gg-tag e-revolute">转动副</span>${c("revolute")} 条</li><li><span class="gg-tag e-prismatic">移动副</span>${c("prismatic")} 条</li><li><span class="gg-tag e-bonded">胶粘</span>${c("bonded")} 条</li><li><span class="gg-tag e-contact">仅接触</span>${c("contact")} 条</li></ul>` +
      `<p class="gg-src">右上角的数字是标准答案中的步骤。橙色是当前这一步，灰色是还没装的。</p>`;
  }
  draw(); show(null);
})();
