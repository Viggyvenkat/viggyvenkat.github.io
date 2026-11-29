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
import statistics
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
PALETTE = {"orange": "var(--orange)", "white": "var(--white)", "green": "var(--green)"}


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
    out = markdown.markdown(text, extensions=["extra", "smarty", "sane_lists", "toc"])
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


def parse_read(v) -> tuple[dt.date | None, str]:
    """Accept 2025, '2025-03' or 2025-03-14. Returns (sortable date, display label)."""
    if v is None:
        return None, ""
    if isinstance(v, dt.date):
        return v, v.strftime("%B %Y")
    s = str(v)
    if re.fullmatch(r"\d{4}", s):
        return dt.date(int(s), 1, 1), s
    if re.fullmatch(r"\d{4}-\d{2}", s):
        d = dt.date(int(s[:4]), int(s[5:]), 1)
        return d, d.strftime("%B %Y")
    d = dt.date.fromisoformat(s)
    return d, d.strftime("%B %Y")


# ----------------------------------------------------------------------------- Fig. 1: papers, clustered by lab

# Hand-placed "cell states" per lab so the plot reads like a real UMAP.
# blob = (cx, cy, sx, sy, angle°, n_dots)
LAB_SHAPES = {
    "tsankov": {
        "blobs": [(368, 125, 30, 14, -15, 150), (416, 165, 21, 15, 35, 105),
                  (340, 173, 18, 11, 15, 75), (394, 200, 12, 8, 0, 40),
                  (376, 158, 22, 14, 10, 110)],   # core that fills the centre
        "label": (372, 72),
    },
    "de": {
        "blobs": [(150, 196, 26, 14, 40, 115), (182, 230, 24, 13, 55, 100),
                  (150, 252, 18, 12, -10, 60), (204, 262, 20, 12, 70, 85),
                  (230, 290, 11, 8, 20, 30)],
        "label": (150, 128),
    },
    "ahmed": {
        "blobs": [(372, 262, 30, 17, -12, 105), (428, 290, 19, 12, 25, 60),
                  (326, 296, 13, 9, 0, 30)],
        "label": (400, 348),
    },
}


def lab_embedding_svg(labs: list[dict], seed: int = 11) -> Markup:
    rnd = random.Random(seed)
    out = []
    xs, ys = [], []   # everything drawn, so the viewBox can hug the content
    for i, lab in enumerate(labs):
        shape = LAB_SHAPES.get(lab["id"]) or {
            "blobs": [(80 + 140 * i, 220, 30, 18, 0, 120)], "label": (80 + 140 * i, 170)}
        n_papers = len(lab["papers"])
        plural = "s" if n_papers != 1 else ""
        out.append(
            f'<g class="cl" data-lab="{lab["id"]}" style="--c:{lab["css_color"]};--i:{i}" '
            f'tabindex="0" role="button" aria-label="{html.escape(lab["name"])}: {n_papers} paper{plural}">'
        )
        # cluster area ∝ median impact factor: scale the blobs about their centroid
        blobs = shape["blobs"]
        tot = sum(b[5] for b in blobs)
        gx = sum(b[0] * b[5] for b in blobs) / tot
        gy = sum(b[1] * b[5] for b in blobs) / tot
        k = lab.get("scale", 1.0)
        blobs = [(gx + k * (cx - gx), gy + k * (cy - gy), k * sx, k * sy, ang, max(8, round(n * k)))
                 for cx, cy, sx, sy, ang, n in blobs]
        for cx, cy, sx, sy, ang, n in blobs:
            # invisible hit area so hovering between dots doesn't flicker
            out.append(f'<ellipse class="hit" cx="{cx:.0f}" cy="{cy:.0f}" rx="{max(sx * 1.9, 18):.0f}" '
                       f'ry="{max(sy * 1.9, 14):.0f}" transform="rotate({ang} {cx:.0f} {cy:.0f})"/>')
            a = math.radians(ang)
            for _ in range(n):
                u, v = rnd.gauss(0, 0.7), rnd.gauss(0, 0.7)
                u += 0.16 * v * v  # slight banana bend, like real embeddings
                x = cx + u * sx * math.cos(a) - v * sy * math.sin(a)
                y = cy + u * sx * math.sin(a) + v * sy * math.cos(a)
                out.append(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{rnd.uniform(1.3, 2.4):.1f}"/>')
                xs.append(x); ys.append(y)
        lx, ly = shape["label"]
        lx, ly = gx + k * (lx - gx), gy + k * (ly - gy)
        ly += -12 if ly < gy else 12   # keep a little air between label and dots
        out.append(f'<text class="lab-name" x="{lx:.0f}" y="{ly:.0f}" text-anchor="middle">'
                   f'{html.escape(lab["name"])}</text>')
        sub = f'{n_papers} paper{plural}'
        half = 4 * max(len(lab["name"]), len(sub))   # rough half-width of the label text
        xs += [lx - half, lx + half]; ys += [ly - 12, ly + 18]
        out.append(f'<text class="lab-sub" x="{lx:.0f}" y="{ly + 15:.0f}" text-anchor="middle">'
                   f'{sub}</text>')
        out.append("</g>")
    pad, gutter = 8, 22   # gutter leaves room for the axis labels
    x0, y0 = min(xs) - pad - gutter, min(ys) - pad
    x1, y1 = max(xs) + pad, max(ys) + pad + gutter
    ax, ay = x0 + 10, y1 - 6
    out.append(f'<text class="axis" x="{ax + 12:.0f}" y="{ay:.0f}">UMAP 1 →</text>'
               f'<text class="axis" x="{ax:.0f}" y="{ay - 12:.0f}" '
               f'transform="rotate(-90 {ax:.0f} {ay - 12:.0f})">UMAP 2 →</text>')
    out.insert(0, f'<svg class="embed" viewBox="{x0:.0f} {y0:.0f} {x1 - x0:.0f} {y1 - y0:.0f}" role="group" '
                  f'aria-label="Scatter plot in the style of a single-cell UMAP. Each cluster is a lab; '
                  f'select one to list its papers.">')
    out.append("</svg>")
    return Markup("".join(out))


# ----------------------------------------------------------------------------- book spines (SVG)

SPINE_W, SPINE_H = 46, 220


def _star(cx: float, cy: float, r: float) -> str:
    pts = []
    for k in range(10):
        rad = r if k % 2 == 0 else r * 0.45
        a = math.radians(-90 + k * 36)
        pts.append(f"{cx + rad * math.cos(a):.1f},{cy + rad * math.sin(a):.1f}")
    return f'<polygon class="orn" points="{" ".join(pts)}"/>'


def _split_title(t: str, one_line_max: int = 17) -> list[str]:
    if len(t) <= one_line_max or " " not in t:
        return [t]
    mid = len(t) / 2
    i = min((i for i, c in enumerate(t) if c == " "), key=lambda i: abs(i - mid))
    return [t[:i], t[i + 1:]]


def spine_svg(b: dict) -> Markup:
    """One book spine. Look depends on genre; all spines share size and palette."""
    W, H, cx = SPINE_W, SPINE_H, SPINE_W / 2
    genre = b.get("genre", "literary")
    five = b.get("rating") == 5
    p = [f'<svg class="spine-art" viewBox="0 0 {W} {H}" aria-hidden="true">',
         f'<rect class="base" width="{W}" height="{H}" rx="2"/>',
         f'<rect width="{W}" height="{H}" rx="2" fill="url(#cloth)"/>']

    def rules(*ys):
        for y in ys:
            p.append(f'<rect class="orn" x="3" y="{y}" width="{W - 6}" height="1.3"/>')

    if genre == "fantasy":          # green cloth, orange double rules + emblem
        rules(11, 15, 199, 203)
        p.append(_star(cx, 29, 6) if five else f'<path class="orn" d="M{cx} 23l5 6-5 6-5-6z"/>')
        region = (42, 190)
    elif genre == "scifi":          # black, solid orange caps
        p.append(f'<rect class="orn" width="{W}" height="26" rx="2"/>')
        p.append(f'<rect class="orn" y="196" width="{W}" height="24" rx="2"/>')
        if five:
            p.append(f'<g class="on-orn">{_star(cx, 13, 6)}</g>')
        else:
            p.append(f'<circle class="ring" cx="{cx}" cy="13" r="4.5"/>')
        region = (32, 190)
    elif genre == "philosophy":     # orange leather, raised bands
        for y in (16, 40, 176, 198):
            p.append(f'<rect x="0" y="{y}" width="{W}" height="6" fill="url(#ridge)"/>')
        if five:
            p.append(f'<g class="on-orn">{_star(cx, 31, 5)}</g>')
        region = (50, 172)
    else:                           # literary: white, black title, orange rules
        rules(11, 15, 199, 203)
        if five:
            p.append(_star(cx, 27, 5.5))
        region = (38, 192)

    lines = _split_title(b["title"])
    a, z = region
    avail = z - a - 4
    mid = (a + z) / 2
    longest = max(len(line) for line in lines)
    fs = max(7.0, min(12.5, avail / (longest * 0.5)))
    xs = [cx] if len(lines) == 1 else [cx + fs * 0.6, cx - fs * 0.6]
    for line, x in zip(lines, xs):
        fit = (f' textLength="{avail}" lengthAdjust="spacingAndGlyphs"'
               if len(line) * 0.52 * fs > avail else "")
        # rotate(90): screen x = -Y, screen y = X  → text reads top-to-bottom
        p.append(f'<text class="t" x="{mid:.1f}" y="{-x:.1f}" transform="rotate(90)" '
                 f'text-anchor="middle" dominant-baseline="central" font-size="{fs:.1f}"{fit}>'
                 f'{html.escape(line)}</text>')

    surname = b["author"].split()[-1].upper()
    p.append(f'<text class="au" x="{cx}" y="211.5" text-anchor="middle">{html.escape(surname)}</text>')
    p.append(f'<rect width="{W}" height="{H}" rx="2" fill="url(#round)"/>')
    p.append("</svg>")
    return Markup("".join(p))


def bookend_svg(label: str) -> Markup:
    return Markup(
        '<svg class="bookend-art" viewBox="0 0 26 120" aria-hidden="true">'
        '<rect x="1" y="1" width="24" height="118" rx="2" class="be-body"/>'
        f'<text x="60" y="-13" transform="rotate(90)" text-anchor="middle" '
        f'dominant-baseline="central" class="be-text">{html.escape(label)}</text>'
        "</svg>"
    )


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
        notes.append({
            **fm,
            "slug": slug,
            "url": f"/notes/{slug}/",
            "date": as_date(fm.get("date")) or dt.date.today(),
            "tags": fm.get("tags") or [],
            "paper": fm.get("paper") or {},
            "html": render_md(body),
            "minutes": max(1, round(len(re.findall(r"\w+", body)) / 220)),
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
    for i, b in enumerate(books):
        b["read_date"], b["read_label"] = parse_read(b.get("read"))
        b["order"] = i
        b["genre"] = b.get("genre", "literary")
        b["genre_label"] = GENRES.get(b["genre"], "Other")
        b["svg"] = spine_svg(b)
    by_year = defaultdict(list)
    for b in books:
        by_year[b["read_date"].year if b["read_date"] else None].append(b)
    shelves = [
        (str(y), sorted(by_year[y], key=lambda b: (b["read_date"], b["order"])), bookend_svg(str(y)))
        for y in sorted((k for k in by_year if k), reverse=True)
    ]
    if None in by_year:
        shelves.append(("Undated", by_year[None], bookend_svg("—")))

    rated = [b for b in books if b.get("rating")]
    authors = Counter(b["author"] for b in books)
    genre_counts = Counter(b["genre"] for b in books)
    return {
        "all": books,
        "shelves": shelves,
        "stats": {
            "count": len(books),
            "five_star": sum(1 for b in rated if b["rating"] == 5),
            "avg": sum(b["rating"] for b in rated) / len(rated) if rated else 0,
            "top_author": authors.most_common(1)[0] if authors else None,
            "genres": [(k, GENRES.get(k, k), c, c / len(books) * 100)
                       for k, c in genre_counts.most_common()],
        },
    }


def load_research(site: dict) -> dict:
    research = load_yaml("research.yaml")
    me = research.get("me", site["name"])
    labs = research.get("labs") or []
    for lab in labs:
        lab["css_color"] = PALETTE.get(lab.get("color"), "var(--white)")
        lab["papers"] = []
    by_id = {lab["id"]: lab for lab in labs}
    for section in ("publications", "preprints", "talks", "posters"):
        for item in research.get(section) or []:
            item["authors_html"] = format_authors(item.get("authors", ""), me)
            item["lab_info"] = by_id.get(item.get("lab"))
            if section in ("publications", "preprints") and item["lab_info"]:
                item["lab_info"]["papers"].append(item)
    ifs = research.get("impact_factors") or {}
    for lab in labs:
        lab["papers"].sort(key=lambda p: p["year"], reverse=True)
        vals = [ifs[p["venue"]] for p in lab["papers"] if p.get("venue") in ifs]
        lab["median_if"] = round(statistics.median(vals), 1) if vals else None
    # area ∝ median IF, so linear scale ∝ sqrt; the biggest cluster gets 1.1×
    top = max((lab["median_if"] or 0 for lab in labs), default=0)
    for lab in labs:
        lab["scale"] = 1.1 * math.sqrt(lab["median_if"] / top) if top and lab["median_if"] else 0.6
    research["labs_by_id"] = by_id
    return research


# ----------------------------------------------------------------------------- build

def build(include_drafts: bool = False) -> None:
    t0 = time.time()
    site = load_yaml("site.yaml")
    research = load_research(site)
    notes = load_notes(include_drafts)
    books = load_books()

    env = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=select_autoescape(["html"]),
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters["md"] = render_md
    # inline Markdown (no wrapping <p>), e.g. *gene names* in short fields
    env.filters["mdi"] = lambda t: Markup(re.sub(r"^<p>(.*)</p>$", r"\1", str(render_md(t)), flags=re.S))
    env.filters["date"] = lambda d, f="%b %-d, %Y": d.strftime(f) if d else ""
    pubs_by_title = {p["title"].strip().lower(): p
                     for sec in ("publications", "preprints") for p in research.get(sec) or []}
    env.globals.update(site=site, year=dt.date.today().year, build_id=str(int(t0)),
                       labs_by_id=research["labs_by_id"], pubs_by_title=pubs_by_title)

    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    for d in COPY_DIRS:
        if (ROOT / d).exists():
            shutil.copytree(ROOT / d, OUT / d, ignore=shutil.ignore_patterns("download.*"))

    def page(template: str, dest: str, **ctx):
        path = OUT / dest
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(env.get_template(template).render(**ctx), encoding="utf-8")

    page("index.html", "index.html", nav="home", research=research,
         embed=lab_embedding_svg(research.get("labs") or []))
    page("research.html", "research/index.html", nav="research", research=research,
         title="Research")
    page("notes.html", "notes/index.html", nav="notes", notes=notes,
         tags=sorted({t for n in notes for t in n["tags"]}), title="Paper notes")
    for n in notes:
        page("note.html", f"notes/{n['slug']}/index.html", nav="notes", note=n, title=n["title"])
    page("books.html", "books/index.html", nav="books", books=books, title="Bookshelf")
    page("404.html", "404.html", nav=None, title="Not found")
    (OUT / ".nojekyll").touch()
    print(f"built {len(notes)} notes, {books['stats']['count']} books "
          f"→ {OUT.relative_to(ROOT)}/  ({(time.time() - t0) * 1000:.0f} ms)", flush=True)


def serve(port: int = 8000) -> None:
    import functools
    import http.server

    build(include_drafts=True)
    watched = [ROOT / d for d in ("content", "templates", "static", "images", "cv")] + [Path(__file__)]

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
                    print(f"build failed: {e!r}", flush=True)

    threading.Thread(target=watch, daemon=True).start()

    class Quiet(http.server.SimpleHTTPRequestHandler):
        def log_message(self, format, *args):  # noqa: A002 - silence request logs
            pass

    handler = functools.partial(Quiet, directory=str(OUT))
    http.server.ThreadingHTTPServer.allow_reuse_address = True
    with http.server.ThreadingHTTPServer(("127.0.0.1", port), handler) as httpd:
        print(f"serving http://localhost:{port}  (drafts shown, Ctrl+C to stop)", flush=True)
        httpd.serve_forever()


if __name__ == "__main__":
    args = sys.argv[1:]
    if "serve" in args:
        serve()
    else:
        build(include_drafts="--drafts" in args)
