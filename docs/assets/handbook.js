const sidebar = document.querySelector(".side");
const menu = sidebar.querySelector(".menu");
const chapterLinks = Array.from(sidebar.querySelectorAll("[data-chapter]"));

const chinese = document.documentElement.lang === "zh-CN";
const labels = chinese
  ? { fallback: "按章节名称搜索", empty: "没有匹配的章节", copy: "复制", block: "复制代码块", copied: "已复制", select: "请选择文字复制" }
  : { fallback: "Find a chapter by title", empty: "No matching guides", copy: "Copy", block: "Copy code block", copied: "Copied", select: "Select text to copy" };

function followOldLink() {
  if (document.body.dataset.home !== "true") return;
  const oldId = location.hash.slice(1);
  const chapter = chapterLinks.find(link => link.dataset.legacy === oldId);
  if (chapter) location.replace(chapter.href);
}
followOldLink();
window.addEventListener("hashchange", followOldLink);

function showMenu(open) {
  sidebar.classList.toggle("js-closed", !open);
  menu.setAttribute("aria-expanded", String(open));
}
menu.hidden = false;
showMenu(false);
menu.addEventListener("click", () => showMenu(menu.getAttribute("aria-expanded") !== "true"));

const search = sidebar.querySelector(".search");
const query = search.querySelector("input[type=search]");
const results = search.querySelector(".results");
const count = results.querySelector(".count");
const list = results.querySelector("ul");
const reportOption = results.querySelector("#include-report") || { checked: false, addEventListener() {} };
const language = document.documentElement.lang;
const local = (en, zh) => chinese ? zh : en;
const tidy = value => String(value || "").replace(/\s+/g, " ").trim();
const normal = value => tidy(value).normalize("NFKC").toLowerCase();
const segmenter = typeof Intl.Segmenter === "function" ? new Intl.Segmenter("zh", {granularity: "word"}) : null;

function record(page, id, title, body, suffix = "") {
  const text = tidy(body);
  return {id: page.key + "/" + id, title, text, name: page.title, lang: page.lang,
    url: page.url + suffix, heading: normal(title), body: normal(text), parent: normal(page.title)};
}

function pageRecords(page) {
  const rows = [record(page, "page", page.title, page.summary)];
  const template = document.createElement("template");
  template.innerHTML = page.html;
  const root = template.content.querySelector(".prose") || template.content;
  root.querySelectorAll("script,style,nav,button,form,.report-actions,.report-reader").forEach(el => el.remove());
  let part = { title: page.title, text: [], anchor: "", id: "intro" };
  let number = 0;
  function finish() {
    const text = tidy(part.text.join(" ").replace(/{[%{][\s\S]*?[%}]}/g, ""));
    if (part.anchor || text) rows.push(record(page, part.id, part.title, text, part.anchor));
  }
  const blocks = root.querySelectorAll("h2,h3,p,pre,tr,li,figcaption");
  for (const el of blocks) {
    if (el.matches("h2,h3")) {
      finish();
      number++;
      part = {title: tidy(el.textContent), text: [], anchor: "#" + encodeURIComponent(el.id || "section-" + number), id: "heading-" + number};
    } else if (!el.parentElement?.closest("p,pre,tr,li,figcaption")) {
      part.text.push(el.matches("tr") ? [...el.cells].map(cell => cell.textContent).join(" · ") : el.textContent);
    }
  }
  finish();
  return rows;
}

function buildIndex(data) {
  const rows = data.pages.flatMap(page => {
    const langIndex = page.lang === "en" ? 0 : 1;
    if (page.key === "references") {
      return [record(page, "page", page.title, page.summary), ...data.references.map(card =>
        record(page, card.id, card.title, [card.credit, langIndex ? card.cn : card.en, ...card.links.map(link => link[langIndex])].join(" "), "#" + card.id))];
    }
    if (page.key === "project-board") {
      return [record(page, "page", page.title, page.summary), ...data.project.tasks.map(task =>
        record(page, task.id, task.title[langIndex], [task.detail[langIndex], task.branch, data.project.lanes[task.lane][langIndex]].join(" "),
          "?view=todo&task=" + encodeURIComponent(task.id))),
        ...data.project.log.map((event, i) => record(page, "log-" + i, event.title[langIndex],
          [event.date, event.note[langIndex], event.branch].join(" "), "?view=log"))];
    }
    if (page.key === "home") {
      const people = Object.values(data.contributors).flat().join(" · ");
      return [record(page, "page", page.title, page.summary),
        record(page, "credits", langIndex ? "贡献者" : "Contributors", people + " · E.G.O.", "#contributors")];
    }
    return pageRecords(page);
  });
  return rows;
}

let entries = chapterLinks.map(link => record({key: link.pathname, url: link.href, title: tidy(link.title || link.textContent), lang: language}, "page", tidy(link.title || link.textContent), ""));
let manifest, loading, reportLoading, reportRows = [], missingIndex = false, reportPartial = false;
search.hidden = false;

async function jsonAt(url) {
  const response = await fetch(url);
  if (!response.ok) throw Error("Search resource unavailable");
  return response.json();
}

function loadIndex() {
  if (loading) return loading;
  missingIndex = false;
  const root = document.body.dataset.root || "";
  const source = window.SEARCH_INDEX ? Promise.resolve(window.SEARCH_INDEX) : jsonAt(root + "assets/search.json");
  loading = source.then(data => {
    data.pages.forEach(p => { if (!p._rooted) { p.url = root + p.url; p._rooted = true; } });
    entries = buildIndex(data);
    manifest = data;
    if (reportOption.checked) loadReport();
  }).catch(() => { missingIndex = true; loading = null; }).finally(showMatches);
  return loading;
}

async function loadReport() {
  if (!manifest || reportLoading) return;
  const archive = manifest.pages.find(p => p.key === "semester-one" && p.lang === language);
  reportPartial = false;
  reportLoading = Promise.allSettled(manifest.transcripts.map(async (url, batch) => {
    const texts = await jsonAt(url);
    return texts.map((text, i) => {
      const pageNo = batch * 8 + i + 1;
      const label = local("Original report · PDF p. ", "英文原报告 · PDF 第 ") + pageNo + local("", " 页");
      return {...record(archive, "pdf-" + pageNo, label, text, "?page=" + pageNo + "#report-reader"), pdf: true};
    });
  }));
  showMatches();
  const batches = await reportLoading;
  reportRows = batches.flatMap(batch => batch.status === "fulfilled" ? batch.value : []);
  reportPartial = batches.some(batch => batch.status === "rejected");
  showMatches();
}

function termsFor(phrase) {
  const chunks = phrase.split(/\s+/);
  return [...new Set(chunks.flatMap(chunk => segmenter && /[\u3400-\u9fff]/.test(chunk)
    ? [...segmenter.segment(chunk)].filter(s => s.isWordLike).map(s => s.segment)
    : [chunk]))];
}

function score(row, phrase, terms) {
  const text = row.heading + " " + row.body;
  if (!terms.every(word => text.includes(word) || row.parent.includes(word))) return 0;
  if (!terms.some(word => text.includes(word))) return 0;
  let rank = row.heading === phrase ? 100 : row.heading.includes(phrase) ? 55 : 0;
  rank += terms.filter(word => row.heading.includes(word)).length * 12;
  if (row.body.includes(phrase)) rank += 10;
  if (!row.pdf && terms.every(word => row.parent.includes(word)) && row.heading !== row.parent && !terms.some(word => row.heading.includes(word))) return 0;
  return 1 + rank + (row.lang === language ? 4 : 0) + (row.pdf ? 0 : 4);
}

function excerpt(text, terms) {
  const lower = text.toLowerCase();
  const startAt = terms.map(word => lower.indexOf(word)).filter(i => i >= 0);
  const index = startAt.length ? Math.min(...startAt) : 0;
  const start = Math.max(0, index - 30);
  return (start ? "…" : "") + text.slice(start, start + 110) + (text.length > start + 110 ? "…" : "");
}

function highlight(el, text, terms) {
  const lower = text.toLowerCase();
  let pos = 0;
  while (pos < text.length) {
    const found = terms.map(word => ({word, i: lower.indexOf(word, pos)})).filter(hit => hit.i >= 0)
      .sort((a,b) => a.i - b.i || b.word.length - a.word.length)[0];
    if (!found) { el.append(text.slice(pos)); break; }
    const mark = document.createElement("mark");
    mark.textContent = text.slice(found.i, found.i + found.word.length);
    el.append(text.slice(pos, found.i), mark);
    pos = found.i + found.word.length;
  }
}

function showMatches() {
  const phrase = normal(query.value);
  results.hidden = !phrase;
  list.replaceChildren();
  if (!phrase) return;
  const terms = termsFor(phrase);
  const best = new Map();
  for (const row of reportOption.checked ? entries.concat(reportRows) : entries) {
    const rank = score(row, phrase, terms);
    if (rank && rank > (best.get(row.id)?.rank || 0)) best.set(row.id, {row, rank});
  }
  const unique = new Set();
  const matches = [...best.values()].sort((a,b) => b.rank-a.rank).filter(({row}) => {
    const key = row.url + "|" + row.title;
    if (unique.has(key)) return false;
    unique.add(key); return true;
  });
  const notice = [];
  if (!manifest) notice.push(missingIndex ? local("Index unavailable · titles only", "索引未载入，仅搜索目录") : local("Loading index…", "正在载入索引…"));
  if (reportOption.checked && manifest && !reportRows.length && !reportPartial) notice.push(local("Loading report…", "正在载入报告…"));
  if (reportOption.checked && reportPartial) notice.push(local("Some report pages unavailable", "部分报告页未载入"));
  count.textContent = [matches.length ? matches.length + local(" results", " 条结果") : local("No matches", "没有匹配结果"), ...notice].join(" · ");
  for (const {row} of matches) {
    const item = document.createElement("li"), link = document.createElement("a");
    const heading = document.createElement("strong"), meta = document.createElement("small"), snippet = document.createElement("span");
    link.href = row.url;
    highlight(heading, row.title, terms);
    meta.textContent = [row.title !== row.name ? row.name : "", row.lang !== language ? (row.lang === "en" ? "EN" : "中文") : ""].filter(Boolean).join(" · ");
    snippet.className = "excerpt";
    highlight(snippet, excerpt(row.text, terms), terms);
    link.append(heading, meta, snippet); item.append(link); list.append(item);
  }
}

query.addEventListener("focus", loadIndex);
query.addEventListener("input", () => { loadIndex(); showMatches(); });
reportOption.addEventListener("change", () => {
  if (reportOption.checked) { if (reportPartial) reportLoading = null; loadReport(); }
  showMatches();
});
search.addEventListener("keydown", event => {
  if (event.isComposing || !query.value.trim()) return;
  const links = [...list.querySelectorAll("a")], i = links.indexOf(document.activeElement);
  if (event.key === "Enter" && document.activeElement === query && links.length) {
    event.preventDefault(); links[0].click();
  } else if (event.key === "ArrowDown" && links.length) {
    event.preventDefault(); links[Math.min(i + 1, links.length - 1)].focus();
  } else if (event.key === "ArrowUp" && i >= 0) {
    event.preventDefault(); (links[i - 1] || query).focus();
  }
});
document.addEventListener("keydown", event => {
  if (event.key === "Escape" && sidebar.contains(document.activeElement)) {
    query.value = ""; showMatches();
    if (matchMedia("(max-width:760px)").matches) { showMenu(false); menu.focus(); }
    else query.blur();
  }
  if (event.key === "/" && !event.metaKey && !event.ctrlKey && !event.altKey && !event.target.closest("input, textarea, [contenteditable=true]")) {
    event.preventDefault();
    if (matchMedia("(max-width:760px)").matches) showMenu(true);
    query.focus();
  }
});
if (navigator.clipboard) {
  for (const block of document.querySelectorAll(".prose div.highlighter-rouge")) {
    const code = block.querySelector("pre code");
    if (!code) continue;
    block.classList.add("with-copy");
    const button = document.createElement("button");
    button.type = "button";
    button.className = "copy";
    button.setAttribute("aria-label", labels.block);
    button.title = labels.block;
    const ICON_COPY = '<svg viewBox="0 0 16 16" aria-hidden="true"><rect x="5.5" y="5.5" width="8" height="8" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.4"/><path d="M10.5 3.6V3.2c0-.9-.7-1.6-1.6-1.6H3.2c-.9 0-1.6.7-1.6 1.6v5.7c0 .9.7 1.6 1.6 1.6h.4" fill="none" stroke="currentColor" stroke-width="1.4" stroke-linecap="round"/></svg>';
    const ICON_DONE = '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="M3.2 8.4l3 3 6.6-6.8" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const show = (icon, text, done) => {
      button.innerHTML = icon + '<span class="copy-text" aria-live="polite"></span>';
      button.querySelector(".copy-text").textContent = text;
      button.classList.toggle("done", done);
    };
    show(ICON_COPY, labels.copy, false);
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(code.textContent);
        show(ICON_DONE, labels.copied, true);
      } catch { show(ICON_COPY, labels.select, false); }
      clearTimeout(button._reset);
      button._reset = setTimeout(() => show(ICON_COPY, labels.copy, false), 1600);
    });
    block.prepend(button);
  }
}

/* Looping clips: a <video data-loop> plays muted on a loop while it is in view, without
   controls. Double-click it (or press the button under it) for normal playback with
   controls and no loop; the button switches back. */
(() => {
  const clips = document.querySelectorAll("video[data-loop]");
  if (!clips.length) return;
  const cn = document.documentElement.lang === "zh-CN";
  const text = cn ? { normal: "⏯ 暂停 / 拖动进度", loop: "↻ 循环播放", hint: "双击：暂停并显示进度条" }
                  : { normal: "⏯ Pause / seek", loop: "↻ Loop", hint: "Double-click to pause and seek" };
  const view = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      const video = entry.target;
      if (video.dataset.mode !== "loop") continue;
      if (entry.isIntersecting) video.play().catch(() => {});
      else video.pause();
    }
  }, { threshold: 0.3 });
  for (const video of clips) {
    video.muted = true;
    video.playsInline = true;
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "clip-toggle";
    const loop = () => {
      video.dataset.mode = "loop";
      video.loop = true;
      video.controls = false;
      video.title = text.hint;
      toggle.textContent = text.normal;
      video.play().catch(() => {});
    };
    const normal = () => {
      video.dataset.mode = "normal";
      video.loop = false;
      video.controls = true;
      video.title = "";
      toggle.textContent = text.loop;
    };
    toggle.addEventListener("click", () => (video.dataset.mode === "loop" ? normal() : loop()));
    video.addEventListener("dblclick", (event) => {
      if (video.dataset.mode !== "loop") return;
      event.preventDefault();
      normal();
    });
    video.after(toggle);
    loop();
    view.observe(video);
  }
})();

// Image carousels: arrows, dots, swipe (scroll snap); advances on its own while in view until the reader takes over.
document.querySelectorAll("[data-carousel]").forEach(box => {
  const track = box.querySelector(".carousel-track");
  const slides = Array.from(track.children);
  if (slides.length < 2) return;
  const make = (cls, label) => { const b = document.createElement("button"); b.type = "button"; b.className = "carousel-btn " + cls; b.setAttribute("aria-label", label); box.append(b); return b; };
  const prev = make("prev", local("Previous picture", "上一张")), next = make("next", local("Next picture", "下一张"));
  const dots = document.createElement("div"); dots.className = "carousel-dots";
  const count = document.createElement("span"); count.className = "carousel-count";
  const dotButtons = slides.map((_, i) => { const b = document.createElement("button"); b.type = "button"; b.setAttribute("aria-label", local("Picture ", "第 ") + (i + 1) + local("", " 张")); b.addEventListener("click", () => { stop(); go(i); }); dots.append(b); return b; });
  dots.append(count);
  track.after(dots);
  let index = 0, timer = null, visible = false, stopped = matchMedia("(prefers-reduced-motion: reduce)").matches;
  const go = i => { index = (i + slides.length) % slides.length; track.scrollTo({ left: slides[index].offsetLeft - track.offsetLeft, behavior: "smooth" }); };
  function show() {
    index = Math.round(track.scrollLeft / track.clientWidth);
    dotButtons.forEach((b, i) => b.setAttribute("aria-current", String(i === index)));
    count.textContent = (index + 1) + " / " + slides.length;
    prev.disabled = index === 0; next.disabled = index === slides.length - 1;
  }
  function stop() { stopped = true; clearInterval(timer); }
  function run() { clearInterval(timer); if (!stopped && visible) timer = setInterval(() => go(index + 1), 5500); }
  prev.addEventListener("click", () => { stop(); go(index - 1); });
  next.addEventListener("click", () => { stop(); go(index + 1); });
  track.addEventListener("scroll", () => requestAnimationFrame(show), { passive: true });
  ["pointerdown", "wheel", "touchstart", "keydown"].forEach(e => track.addEventListener(e, stop, { passive: true }));
  box.addEventListener("mouseenter", () => clearInterval(timer)); box.addEventListener("mouseleave", run);
  new IntersectionObserver(en => { visible = en[0].isIntersecting; run(); }, { threshold: 0.5 }).observe(track);
  track.tabIndex = 0;
  track.addEventListener("keydown", e => { if (e.key === "ArrowRight") go(index + 1); if (e.key === "ArrowLeft") go(index - 1); });
  show();
});

// Lightbox: a link from a picture to its own file opens the file over the page instead of
// leaving it. Click anywhere, press Esc or the close button to come back.
(() => {
  const IMAGE = /\.(jpe?g|png|webp|gif|svg)(\?.*)?$/i;
  let box = null, lastFocus = null;
  function close() {
    if (!box) return;
    box.remove(); box = null;
    document.documentElement.classList.remove("lightbox-open");
    if (lastFocus) lastFocus.focus({ preventScroll: true });
  }
  function open(href, alt) {
    close();
    lastFocus = document.activeElement;
    box = document.createElement("div");
    box.className = "lightbox";
    box.setAttribute("role", "dialog");
    box.setAttribute("aria-modal", "true");
    box.setAttribute("aria-label", alt || local("Picture", "图片"));
    const img = document.createElement("img");
    img.src = href; img.alt = alt || "";
    const btn = document.createElement("button");
    btn.type = "button"; btn.className = "lightbox-close"; btn.setAttribute("aria-label", local("Close", "关闭")); btn.textContent = "×";
    const hint = document.createElement("p");
    hint.className = "lightbox-hint";
    hint.textContent = (alt ? alt + " · " : "") + local("click anywhere or press Esc to close", "点击任意处或按 Esc 关闭");
    box.append(img, btn, hint);
    box.addEventListener("click", close);
    document.body.append(box);
    document.documentElement.classList.add("lightbox-open");
    btn.focus({ preventScroll: true });
  }
  document.addEventListener("click", e => {
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const link = e.target.closest("a[href]");
    if (!link || !link.querySelector("img") || !IMAGE.test(link.getAttribute("href"))) return;
    if (!link.closest(".prose, article, main")) return;
    e.preventDefault();
    open(link.href, link.querySelector("img").getAttribute("alt"));
  });
  document.addEventListener("keydown", e => { if (box && e.key === "Escape") close(); });
})();
