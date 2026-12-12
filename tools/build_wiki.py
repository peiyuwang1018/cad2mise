#!/usr/bin/env python3
"""Build the cad2mise wiki: wiki/pages/*.md -> site/*.html.

The pages share the layout and styles of the Remibot handbook (sidebar, section tabs, outline,
search, copy buttons, Temml maths), rebuilt without Jekyll so the site also opens straight from
disk. Every link is relative, so site/index.html works on file:// and on GitHub Pages alike.

    python tools/build_wiki.py          # writes site/ (not committed on main)
    open site/index.html                # or: python -m http.server -d site 8001
    tools/publish_wiki.sh               # builds and commits site/ to the gh-pages branch

Page front matter (YAML between --- lines):
    key        translation key, also the file name (key.html); `home` for the start page
    lang       zh-CN (default) or en
    title      page title; nav_title is an optional shorter sidebar label (one line)
    section    one of the keys under `sections` in wiki/data/labels.yml
    nav_order  order in the sidebar
    summary    one sentence under the title, also used by search and the home cards
    math       true to load Temml for $$ … $$
    The 3D step player is embedded with an iframe (see main()); it needs http, not file://.
    Figures are HTML: flowcharts with <div class="flow"> (see assets/flow.js), drawings with
    <!-- include: assets/tutorials/x.svg --> which inlines the SVG markup into the page.
    widget     list of extra scripts under assets/ to load (e.g. a data file and an interactive figure)
A display equation has its opening and closing $$ on lines of their own; anything else is inline.
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
import sys
from pathlib import Path

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader
from pygments import highlight
from pygments.formatters import HtmlFormatter
from pygments.lexers import TextLexer, get_lexer_by_name

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "wiki"
OUT = ROOT / "site"
REPO = "https://github.com/peiyuwang1018/cad2mise"

FENCE = re.compile(r"^(?P<indent>[ \t]*)```(?P<lang>[\w+-]*)[^\n]*\n(?P<code>.*?)^(?P=indent)```[ \t]*$", re.M | re.S)
DISPLAY = re.compile(r"^[ \t]*\$\$[ \t]*\n(?P<tex>.+?)\n[ \t]*\$\$[ \t]*$", re.M | re.S)
INLINE = re.compile(r"\$\$(?P<tex>.+?)\$\$", re.S)


def slugify(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def read_page(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    _, front, body = text.split("---", 2)
    page = yaml.safe_load(front) | {"body": body, "source": path.relative_to(ROOT).as_posix()}
    page.setdefault("lang", "zh-CN")
    page["file"] = "index.html" if page["key"] == "home" else page["key"] + ".html"
    if page["lang"] == "en":
        page["file"] = "en/" + page["file"]
    page["depth"] = page["file"].count("/")
    return page


def render_markdown(body: str) -> str:
    """Markdown with fenced code in the Rouge markup the handbook styles expect, and $$ maths kept
    away from the Markdown parser until the end."""
    keep: list[str] = []

    def stash(fragment: str) -> str:
        keep.append(fragment)
        return f"\x00{len(keep) - 1}\x00"

    def code(m: re.Match) -> str:
        lang = m.group("lang") or "text"
        src = re.sub(rf"^{m.group('indent')}", "", m.group("code"), flags=re.M)
        try:
            lexer = get_lexer_by_name(lang)
        except Exception:
            lexer = TextLexer()
        inner = highlight(src, lexer, HtmlFormatter(nowrap=True))
        return m.group("indent") + stash(f'<div class="language-{lang} highlighter-rouge"><div class="highlight">'
                                         f'<pre class="highlight"><code>{inner}</code></pre></div></div>')

    body = FENCE.sub(code, body)
    # <!-- include: assets/x.svg --> puts the file's markup into the page (figures stay HTML/SVG, not images)
    body = re.sub(r"<!-- include: (\S+) -->", lambda m: stash(re.sub(r"<\?xml[^>]*\?>\s*", "", (SRC / m.group(1)).read_text(encoding="utf-8")).strip()), body)
    body = DISPLAY.sub(lambda m: "\n" + stash("\\[" + html.escape(m.group("tex").strip(), quote=False) + "\\]") + "\n", body)
    body = INLINE.sub(lambda m: stash("\\(" + html.escape(m.group("tex").strip(), quote=False) + "\\)"), body)
    out = markdown.markdown(body, extensions=["extra", "sane_lists", "smarty"],
                            extension_configs={"smarty": {"smart_quotes": False}}, output_format="html5")
    for _ in range(2):  # a stashed fragment can sit inside another (maths in raw HTML)
        out = re.sub(r"<p>\x00(\d+)\x00</p>", lambda m: keep[int(m.group(1))], out)
        out = re.sub(r"\x00(\d+)\x00", lambda m: keep[int(m.group(1))], out)
    return out


def main() -> int:
    global OUT
    if len(sys.argv) > 2 and sys.argv[1] == "--out":
        OUT = Path(sys.argv[2]).resolve()
    labels = yaml.safe_load((SRC / "data/labels.yml").read_text(encoding="utf-8"))
    icons = yaml.safe_load((SRC / "data/icons.yml").read_text(encoding="utf-8"))
    pages = [read_page(p) for p in sorted((SRC / "pages").glob("*.md"))]
    for p in pages:
        p["html"] = render_markdown(p["body"])

    if OUT.exists():
        shutil.rmtree(OUT)
    shutil.copytree(SRC / "assets", OUT / "assets")
    # the step player from viewer/ (single source), embedded in pages with
    # <iframe class="viewer-embed" src="assets/viewer/index.html?dir=../plans/NAME/">; plans live in wiki/assets/plans/
    (OUT / "assets/viewer").mkdir(parents=True, exist_ok=True)
    shutil.copy2(ROOT / "viewer/index.html", OUT / "assets/viewer/index.html")
    # the viewer's plan picker: every plan published with the handbook
    plan_names = {"housing_example": "箱体例子", "motor_bracket": "电机支架", "gripper-v01": "夹爪 · 0.1 计划",
              "gripper-ref": "夹爪 · 标准答案", "gripper-m3": "夹爪 · M3 规划"}
    shared_model = {"gripper-ref": "../gripper-v01/model.glb", "gripper-m3": "../gripper-v01/model.glb"}
    plans = []
    for d in sorted((ROOT / "wiki/assets/plans").iterdir()):
        if (d / "assembly_plan.json").exists():
            e = {"label": plan_names.get(d.name, d.name), "dir": f"../plans/{d.name}/", "group": "手册"}
            if d.name in shared_model:
                e["model"] = shared_model[d.name]
            plans.append(e)
    order = list(plan_names)
    plans.sort(key=lambda e: order.index(e["dir"].split("/")[-2]) if e["dir"].split("/")[-2] in order else 99)
    (OUT / "assets/viewer/plans.json").write_text(json.dumps(plans, ensure_ascii=False, indent=1), encoding="utf-8")
    (OUT / ".nojekyll").write_text("")

    env = Environment(loader=FileSystemLoader(SRC / "templates"), autoescape=False, trim_blocks=True, lstrip_blocks=True)
    env.filters["slugify"] = slugify
    template = env.get_template("page.html")
    built = dt.date.today().isoformat()

    index = {"pages": [], "contributors": {}, "references": [], "project": {"tasks": [], "lanes": [], "log": []}, "transcripts": []}
    for page in pages:
        lang = page["lang"]
        ui = labels[lang]
        edition = [p for p in pages if p["lang"] == lang]
        guides = sorted([p for p in edition if p.get("nav_order") is not None], key=lambda p: p["nav_order"])
        sections = []
        for key, name in ui["sections"].items():
            members = [g for g in guides if g.get("section") == key]
            if members:
                sections.append({"key": key, "name": name, "tab": ui.get("tabs", {}).get(key, name),
                                 "icon": icons["sections"].get(key, "compass"), "members": members,
                                 "blurb": ui.get("blurbs", {}).get(key, "")})
        same = [g for g in guides if g.get("section") == page.get("section")]
        nxt = next((same[i + 1] for i, g in enumerate(same[:-1]) if g is page), None)
        root = "../" * page["depth"]
        context = dict(page=page, ui=ui, sections=sections, guides=guides, icons=icons, root=root, built=built, repo=REPO,
                       home=next(p for p in edition if p["key"] == "home"), next=nxt,
                       translations=sorted([p for p in pages if p["key"] == page["key"]], key=lambda p: p["lang"]),
                       by_key={p["key"]: p for p in edition})
        target = OUT / page["file"]
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(template.render(**context), encoding="utf-8")
        index["pages"].append({"key": page["key"], "lang": lang, "title": page["title"], "url": page["file"],
                               "summary": ui["lead"] if page["key"] == "home" else page.get("summary", ""),
                               "html": "" if page["key"] == "home" else page["html"]})

    (OUT / "assets/search-index.js").write_text("window.SEARCH_INDEX = " + json.dumps(index, ensure_ascii=False) + ";\n", encoding="utf-8")
    print(f"built {len(pages)} pages -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
