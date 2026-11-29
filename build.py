#!/usr/bin/env python3
"""
Tiny static-site generator for viggyvenkat.github.io.

    python build.py            # build into _site/
    python build.py serve      # build, serve on http://localhost:8000, rebuild on change
    python build.py --drafts   # include notes marked `draft: true` (serve does this by default)

Content lives in content/, HTML in templates/, CSS/JS in static/.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import math
import random
import re
import shutil
import sys
import threading
import time
from collections import Counter, defaultdict
from pathlib import Path

import markdown
import yaml
from jinja2 import Environment, FileSystemLoader, select_autoescape
from markupsafe import Markup

ROOT = Path(__file__).parent
CONTENT = ROOT / "content"
OUT = ROOT / "_site"
COPY_DIRS = ["static", "images", "cv"]


# ----------------------------------------------------------------------------- helpers

def load_yaml(name: str):
    return yaml.safe_load((CONTENT / name).read_text(encoding="utf-8"))


def stable_hash(s: str) -> int:
    return int(hashlib.md5(s.encode()).hexdigest(), 16)


MATH_RE = re.compile(r"(\$\$.+?\$\$|\$[^\s$][^$\n]*?\$)", re.S)


def render_md(text: str) -> Markup:
    """Markdown -> HTML, protecting $math$ from the Markdown parser (KaTeX renders it)."""
    stash: list[str] = []

    def keep(m):
        stash.append(html.escape(m.group(0)))
        return f"\x00MATH{len(stash) - 1}\x00"

    text = MATH_RE.sub(keep, text)
    out = markdown.markdown(
        text,
        extensions=["extra", "smarty", "sane_lists", "toc"],
        output_format="html",
    )
    out = re.sub(r"\x00MATH(\d+)\x00", lambda m: stash[int(m.group(1))], out)
    return Markup(out)


def parse_front_matter(path: Path) -> tuple[dict, str]:
    raw = path.read_text(encoding="utf-8")
    if raw.startswith("---"):
        _, fm, body = raw.split("---", 2)
        return yaml.safe_load(fm) or {}, body.strip()
    return {}, raw


def format_authors(authors: str, me: str) -> Markup:
    """Escape, bold my name, and superscript the * / † markers."""
    s = html.escape(authors)
    s = s.replace(html.escape(me), f'<strong class="me">{html.escape(me)}</strong>')
    s = re.sub(r"([*†]+)", r"<sup>\1</sup>", s)
    return Markup(s)


def as_date(v) -> dt.date | None:
    if v is None:
        return None
    if isinstance(v, dt.date):
        return v
    return dt.date.fromisoformat(str(v))


# ----------------------------------------------------------------------------- the "UMAP of me"

EMBED_CLUSTERS = [
    # label,                    centre (x,y), spread (sx,sy), angle, n, colour var
    ("senescence",              (300, 150), (46, 22), 25, 70, "c1"),
    ("aging lung",              (395, 210), (40, 26), -10, 64, "c2"),
    ("tumor microenvironment",  (170, 250), (52, 28), 40, 78, "c3"),
    ("spatial (Xenium)",        (250, 330), (34, 20), -30, 48, "c4"),
    ("single-cell",             (110, 140), (40, 30), 0, 60, "c5"),
    ("deep learning",           (420, 345), (36, 22), 15, 52, "c6"),
    ("computer vision",         (335, 400), (30, 16), -20, 36, "c7"),
    ("books",                   (75, 375),  (22, 16), 0, 26, "c8"),
]


def embedding_svg(seed: int = 7) -> Markup:
    """A fake, deterministic UMAP whose 'cell types' are my research interests."""
    rnd = random.Random(seed)
    w, h = 500, 460
    parts = [
        f'<svg class="embed" viewBox="0 0 {w} {h}" role="img" '
        f'aria-label="A playful scatter plot in the style of a single-cell UMAP, '
        f'with clusters labelled by research interests.">'
    ]
    labels = []
    for ci, (label, (cx, cy), (sx, sy), ang, n, col) in enumerate(EMBED_CLUSTERS):
        a = math.radians(ang)
        parts.append(f'<g class="cl" style="--c:var(--{col});--i:{ci}">')
        for _ in range(n):
            # gaussian blob with a slight banana bend, like real embeddings
            u, v = rnd.gauss(0, 0.72), rnd.gauss(0, 0.72)
            u += 0.18 * v * v
            x = cx + (u * sx) * math.cos(a) - (v * sy) * math.sin(a)
            y = cy + (u * sx) * math.sin(a) + (v * sy) * math.cos(a)
            r = rnd.uniform(1.6, 3.0)
            parts.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{r:.1f}"/>')
        parts.append("</g>")
        labels.append((label, cx, cy - sy * 1.5 - 4, col))
    # stragglers / doublets
    parts.append('<g class="cl stray" style="--c:var(--muted);--i:8">')
    for _ in range(40):
        parts.append(
            f'<circle cx="{rnd.uniform(30, w - 30):.1f}" cy="{rnd.uniform(40, h - 30):.1f}" '
            f'r="{rnd.uniform(1.2, 2.2):.1f}"/>'
        )
    parts.append("</g>")
    for label, x, y, col in labels:
        parts.append(
            f'<text x="{x:.0f}" y="{y:.0f}" text-anchor="middle" '
            f'style="--c:var(--{col})">{html.escape(label)}</text>'
        )
    parts.append(
        f'<text class="axis" x="14" y="{h - 10}">UMAP 1 →</text>'
        f'<text class="axis" x="14" y="{h - 26}" transform="rotate(-90 14 {h - 26})">UMAP 2 →</text>'
    )
    parts.append("</svg>")
    return Markup("".join(parts))


# ----------------------------------------------------------------------------- content loaders

def load_notes(include_drafts: bool) -> list[dict]:
    notes = []
    for p in sorted((CONTENT / "notes").glob("*.md")):
        if p.name.startswith("_"):
            continue
        fm, body = parse_front_matter(p)
        if fm.get("draft") and not include_drafts:
            continue
        slug = re.sub(r"^\d{4}-\d{2}-\d{2}-", "", p.stem)
        words = len(re.findall(r"\w+", body))
        notes.append({
            **fm,
            "slug": slug,
            "url": f"/notes/{slug}/",
            "date": as_date(fm.get("date")) or dt.date.today(),
            "tags": fm.get("tags") or [],
            "paper": fm.get("paper") or {},
            "html": render_md(body),
            "minutes": max(1, round(words / 220)),
        })
    notes.sort(key=lambda n: n["date"], reverse=True)
    for i, n in enumerate(notes):
        n["newer"] = notes[i - 1] if i > 0 else None
        n["older"] = notes[i + 1] if i + 1 < len(notes) else None
    return notes


GENRES = {
    "fantasy": "Fantasy",
    "scifi": "Science fiction",
    "literary": "Literary fiction",
    "philosophy": "Philosophy",
}


def load_books() -> dict:
    books = load_yaml("books.yaml") or []
    for b in books:
        b["read"] = as_date(b.get("read"))
        h = stable_hash(b["title"])
        b["height"] = 150 + h % 60                                 # px
        b["width"] = max(30, min(52, 18 + len(b["title"]) * 0.9))  # px
        b["shade"] = (h >> 8) % 5                                  # 0-4 tonal variation
        b["genre_label"] = GENRES.get(b.get("genre"), "Other")
    shelves = defaultdict(list)
    for b in books:
        shelves[b["read"].year if b["read"] else None].append(b)
    ordered = sorted((k for k in shelves if k), reverse=True)
    shelf_list = [(str(y), sorted(shelves[y], key=lambda b: b["read"])) for y in ordered]
    if None in shelves:
        shelf_list.append(("Somewhere along the way", shelves[None]))

    rated = [b for b in books if b.get("rating")]
    authors = Counter(b["author"] for b in books)
    genre_counts = Counter(b.get("genre", "other") for b in books)
    recent = sorted((b for b in books if b["read"]), key=lambda b: b["read"], reverse=True)
    return {
        "all": books,
        "shelves": shelf_list,
        "recent": recent[:3],
        "stats": {
            "count": len(books),
            "five_star": sum(1 for b in rated if b["rating"] == 5),
            "avg": sum(b["rating"] for b in rated) / len(rated) if rated else 0,
            "top_author": authors.most_common(1)[0] if authors else None,
            "genres": [
                (k, GENRES.get(k, k), c, c / len(books) * 100)
                for k, c in genre_counts.most_common()
            ],
        },
    }


# ----------------------------------------------------------------------------- feed

def atom_feed(site: dict, notes: list[dict]) -> str:
    now = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
    entries = []
    for n in notes[:20]:
        link = site["url"] + n["url"]
        updated = dt.datetime.combine(n["date"], dt.time(12), dt.timezone.utc).isoformat()
        entries.append(
            f"<entry><title>{html.escape(n['title'])}</title>"
            f'<link href="{link}"/><id>{link}</id><updated>{updated}</updated>'
            f"<summary>{html.escape(n.get('tldr', ''))}</summary></entry>"
        )
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f"<title>{html.escape(site['name'])} — Paper notes</title>"
        f'<link href="{site["url"]}/notes/"/><link rel="self" href="{site["url"]}/feed.xml"/>'
        f"<id>{site['url']}/</id><updated>{now}</updated>"
        f"<author><name>{html.escape(site['name'])}</name></author>"
        + "".join(entries)
        + "</feed>\n"
    )


# ----------------------------------------------------------------------------- build

def build(include_drafts: bool = False) -> None:
    t0 = time.time()
    site = load_yaml("site.yaml")
    research = load_yaml("research.yaml")
    me = research.get("me", site["name"])
    for section in ("publications", "preprints", "talks", "posters"):
        for item in research.get(section) or []:
            item["authors_html"] = format_authors(item.get("authors", ""), me)
    notes = load_notes(include_drafts)
    books = load_books()

    env = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=select_autoescape(["html"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["md"] = render_md
    env.filters["date"] = lambda d, f="%b %-d, %Y": d.strftime(f) if d else ""
    env.globals.update(
        site=site,
        year=dt.date.today().year,
        build_id=str(int(t0)),
        drafts=include_drafts,
    )

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for d in COPY_DIRS:
        if (ROOT / d).exists():
            shutil.copytree(ROOT / d, OUT / d)

    def page(template: str, dest: str, **ctx):
        path = OUT / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(env.get_template(template).render(**ctx), encoding="utf-8")

    all_tags = sorted({t for n in notes for t in n["tags"]})
    page("index.html", "index.html", nav="home", research=research,
         notes=notes[:3], books=books, embed=embedding_svg())
    page("research.html", "research/index.html", nav="research", research=research,
         title="Research")
    page("notes.html", "notes/index.html", nav="notes", notes=notes, tags=all_tags,
         title="Paper notes")
    for n in notes:
        page("note.html", f"notes/{n['slug']}/index.html", nav="notes", note=n,
             title=n["title"])
    page("books.html", "books/index.html", nav="books", books=books, genres=GENRES,
         title="Bookshelf")
    page("404.html", "404.html", nav=None, title="Not found")
    (OUT / "feed.xml").write_text(atom_feed(site, [n for n in notes if not n.get("draft")]),
                                  encoding="utf-8")
    (OUT / ".nojekyll").touch()
    print(f"built {len(notes)} notes, {books['stats']['count']} books "
          f"→ {OUT.relative_to(ROOT)}/  ({(time.time() - t0) * 1000:.0f} ms)")


def serve(port: int = 8000) -> None:
    import functools
    import http.server

    build(include_drafts=True)
    watched = [ROOT / d for d in ("content", "templates", "static", "images", "cv")] + [
        Path(__file__)
    ]

    def snapshot():
        files = []
        for w in watched:
            files += [w] if w.is_file() else [p for p in w.rglob("*") if p.is_file()]
        return {p: p.stat().st_mtime for p in files}

    def watch():
        last = snapshot()
        while True:
            time.sleep(0.8)
            cur = snapshot()
            if cur != last:
                last = cur
                try:
                    build(include_drafts=True)
                except Exception as e:  # keep serving on template typos
                    print(f"build failed: {e!r}")

    threading.Thread(target=watch, daemon=True).start()
    handler = functools.partial(http.server.SimpleHTTPRequestHandler, directory=str(OUT))
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving http://localhost:{port}  (drafts shown, Ctrl+C to stop)")
        httpd.serve_forever()


if __name__ == "__main__":
    args = sys.argv[1:]
    if "serve" in args:
        serve()
    else:
        build(include_drafts="--drafts" in args)
