// Renders \( … \) and \[ … \] left by kramdown into MathML with Temml (self-hosted, no CDN).
(() => {
  const root = document.querySelector(".prose");
  if (!root || typeof temml === "undefined") return;
  temml.renderMathInElement(root, {
    delimiters: [
      { left: "\\[", right: "\\]", display: true },
      { left: "\\(", right: "\\)", display: false }
    ],
    ignoredTags: ["script", "noscript", "style", "textarea", "pre", "code", "option"],
    throwOnError: false,
    macros: { "\\vb": "\\boldsymbol{#1}", "\\T": "^{\\mathsf T}", "\\R": "\\mathbb{R}" }
  });
  // A display equation sits directly in .prose; wrap it so long ones scroll instead of overflowing.
  root.querySelectorAll("math[display=block]").forEach(m => {
    if (m.parentElement.classList.contains("eq")) return;
    const box = document.createElement("div");
    box.className = "eq";
    m.replaceWith(box);
    box.appendChild(m);
  });
})();
