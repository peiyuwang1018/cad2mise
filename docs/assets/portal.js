(() => {
  const toc = document.querySelector("#outline");
  if (!toc) return;
  const headings = [...document.querySelectorAll("article h2, article h3, .home-content h2")];
  if (!headings.length) return;
  const details = toc.querySelector("details");
  const nav = toc.querySelector("nav");
  nav.setAttribute("aria-label", details.querySelector("summary").textContent);
  const links = headings.map((h, i) => {
    if (!h.id) h.id = "section-" + (i + 1);
    const link = document.createElement("a");
    link.href = "#" + encodeURIComponent(h.id);
    link.textContent = h.textContent;
    link.classList.toggle("sub", h.tagName === "H3");
    nav.append(link);
    return link;
  });
  toc.hidden = false;
  details.open = window.matchMedia("(min-width: 1250px)").matches && !document.querySelector(".home-grid, .atlas-page, .board-page");
  const grid = toc.parentElement;
  function sync() { grid.classList.toggle("outlined", details.open); }
  sync(); details.addEventListener("toggle", sync);
  let queued = false;
  function mark() {
    queued = false;
    const active = headings.filter(h => h.getBoundingClientRect().top < innerHeight * .22).pop() || headings[0];
    links.forEach((link, i) => {
      if (headings[i] === active) link.setAttribute("aria-current", "location");
      else link.removeAttribute("aria-current");
    });
  }
  window.addEventListener("scroll", () => { if (!queued) { queued = true; requestAnimationFrame(mark); } }, {passive:true});
  mark();
})();
