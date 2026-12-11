// Flowcharts written as HTML. A figure is
//
//   <div class="flow" style="--cols:4" data-edges="a -> b; b => c | 通过; c ~> a | 不通过 | right">
//     <div class="fzone" style="grid-area:1/2/3/4"><span>zone label</span></div>
//     <div class="fnode" data-id="a" style="grid-area:1/1" data-note="shown on hover"><b>Title</b><span>text</span><code>file.py</code></div>
//     ...
//     <p class="flow-note">text shown when nothing is hovered</p>
//   </div>
//
// Nodes are placed with CSS grid (grid-area: row / column [/ row-end / column-end]). Edges:
// "->" plain, "=>" accepted (teal), "~>" rejected or feedback (orange, dashed); after "|" a label,
// after a second "|" a route: right / left (go around that side) or down (leave from the bottom).
// Lines are drawn from the boxes' real positions and redrawn on resize.
(() => {
  const NS = "http://www.w3.org/2000/svg";
  const make = (tag, attrs, parent) => { const e = document.createElementNS(NS, tag); for (const k in attrs) e.setAttribute(k, attrs[k]); parent && parent.append(e); return e; };

  document.querySelectorAll(".flow").forEach((flow, index) => {
    const nodes = Object.fromEntries([...flow.querySelectorAll(".fnode[data-id]")].map(n => [n.dataset.id, n]));
    const edges = (flow.dataset.edges || "").split(";").map(s => s.trim()).filter(Boolean).map(s => {
      const [path, label = "", route = ""] = s.split("|").map(t => t.trim());
      const kind = path.includes("~>") ? "fail" : path.includes("=>") ? "ok" : "plain";
      const [a, b] = path.split(/~>|=>|->/).map(t => t.trim());
      return { a, b, label, route, kind };
    }).filter(e => nodes[e.a] && nodes[e.b]);
    const note = flow.querySelector(".flow-note");
    const idle = note ? note.innerHTML : "";

    const svg = make("svg", { class: "flow-wires", "aria-hidden": "true" });
    flow.prepend(svg);
    const defs = make("defs", {}, svg);
    for (const kind of ["plain", "ok", "fail"]) {
      const m = make("marker", { id: `fa-${index}-${kind}`, viewBox: "0 0 10 10", refX: 9, refY: 5, markerWidth: 7, markerHeight: 7, orient: "auto-start-reverse" }, defs);
      make("path", { d: "M0 0 L10 5 L0 10 z", class: "fw-head fw-" + kind }, m);
    }
    const layer = make("g", {}, svg);

    function box(el) {
      const f = flow.getBoundingClientRect(), r = el.getBoundingClientRect();
      return { l: r.left - f.left, r: r.right - f.left, t: r.top - f.top, b: r.bottom - f.top, cx: (r.left + r.right) / 2 - f.left, cy: (r.top + r.bottom) / 2 - f.top };
    }
    function route(e) {
      const A = box(nodes[e.a]), B = box(nodes[e.b]), gap = 22;
      if (e.route === "right" || e.route === "left") {
        const side = e.route === "right";
        const x = side ? Math.max(A.r, B.r) + gap : Math.min(A.l, B.l) - gap;
        const x1 = side ? A.r : A.l, x2 = side ? B.r : B.l;
        return { d: `M${x1},${A.cy} H${x} V${B.cy} H${x2}`, lx: x, ly: (A.cy + B.cy) / 2, anchor: side ? "start" : "end" };
      }
      if (e.route === "down" || (B.t >= A.b - 1 && !(B.l >= A.r || B.r <= A.l) && e.route !== "side")) {  // below
        const x1 = e.route === "down" && (B.r <= A.l || B.l >= A.r) ? A.cx : Math.max(Math.max(A.l, B.l) + 12, Math.min((Math.max(A.l, B.l) + Math.min(A.r, B.r)) / 2, Math.min(A.r, B.r) - 12));
        if (e.route === "down" && (B.r <= A.l || B.l >= A.r)) {
          return { d: `M${A.cx},${A.b} V${B.cy} H${B.cx > A.cx ? B.l : B.r}`, lx: A.cx + 6, ly: (A.b + B.cy) / 2, anchor: "start" };
        }
        return { d: `M${x1},${A.b} V${B.t}`, lx: x1 + 6, ly: (A.b + B.t) / 2, anchor: "start" };
      }
      if (B.b <= A.t + 1 && !(B.l >= A.r || B.r <= A.l)) {  // above
        const x1 = Math.max(Math.max(A.l, B.l) + 12, Math.min((Math.max(A.l, B.l) + Math.min(A.r, B.r)) / 2, Math.min(A.r, B.r) - 12));
        return { d: `M${x1},${A.t} V${B.b}`, lx: x1 + 6, ly: (A.t + B.b) / 2, anchor: "start" };
      }
      const right = B.l >= A.r - 1;
      const x1 = right ? A.r : A.l, x2 = right ? B.l : B.r, xm = (x1 + x2) / 2;
      const y1 = Math.abs(A.cy - B.cy) < Math.min(A.b - A.t, B.b - B.t) / 2 ? (Math.max(A.t, B.t) + Math.min(A.b, B.b)) / 2 : A.cy;
      const y2 = y1 === A.cy ? B.cy : y1;
      return { d: y1 === y2 ? `M${x1},${y1} H${x2}` : `M${x1},${y1} H${xm} V${y2} H${x2}`, lx: xm, ly: Math.min(y1, y2) - 6, anchor: "middle" };
    }
    function draw() {
      svg.setAttribute("width", flow.clientWidth); svg.setAttribute("height", flow.clientHeight);
      layer.replaceChildren();
      for (const e of edges) {
        const r = route(e);
        const g = make("g", { class: `fw fw-${e.kind}`, "data-a": e.a, "data-b": e.b }, layer);
        make("path", { d: r.d, "marker-end": `url(#fa-${index}-${e.kind})` }, g);
        if (e.label) {
          const t = make("text", { x: r.lx + (r.anchor === "start" ? 6 : r.anchor === "end" ? -6 : 0), y: r.ly, "text-anchor": r.anchor }, g);
          t.textContent = e.label;
        }
        e.g = g;
      }
    }
    function focus(id) {
      flow.classList.toggle("focused", !!id);
      for (const [k, n] of Object.entries(nodes)) n.classList.toggle("on", k === id || edges.some(e => (e.a === id && e.b === k) || (e.b === id && e.a === k)));
      for (const e of edges) e.g && e.g.classList.toggle("on", e.a === id || e.b === id);
      if (note) note.innerHTML = id && nodes[id].dataset.note ? `<b>${nodes[id].querySelector("b")?.textContent || ""}</b>　${nodes[id].dataset.note}` : idle;
    }
    for (const [id, n] of Object.entries(nodes)) {
      n.tabIndex = 0;
      n.addEventListener("mouseenter", () => focus(id)); n.addEventListener("focus", () => focus(id));
      n.addEventListener("mouseleave", () => focus(null)); n.addEventListener("blur", () => focus(null));
    }
    new ResizeObserver(draw).observe(flow);
    draw();
  });
})();
