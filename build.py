#!/usr/bin/env python3
"""
Tiny static-site generator for viggyvenkat.github.io.

    python build.py            # build into _site/
    python build.py serve      # build, serve on http://localhost:8000, rebuild on change
    python build.py --drafts   # include notes marked `draft: true` (serve does this by default)
    python build.py add-playlist <Apple Music link> [...]   # press a playlist into content/music/

Content lives in content/, HTML in templates/, CSS/JS in static/.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import html
import json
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


# ----------------------------------------------------------------------------- music: playlists pressed to vinyl

LABEL_COLORS = ["orange", "green", "white"]   # cycled by catalog number unless a playlist sets `color:`


def parse_time(v) -> int:
    """'3:29', '1:02:03' or plain seconds -> seconds. (Unquoted 3:29 already arrives as 209 from YAML.)"""
    if v in (None, ""):
        return 0
    if isinstance(v, (int, float)):
        return int(v)
    secs = 0
    for part in str(v).split(":"):
        secs = secs * 60 + int(part)
    return secs


def fmt_time(s: int) -> str:
    h, rem = divmod(int(s), 3600)
    m, sec = divmod(rem, 60)
    return f"{h}:{m:02d}:{sec:02d}" if h else f"{m}:{sec:02d}"


def fmt_runtime(s: int) -> str:
    h, m = divmod(round(s / 60), 60)
    return f"{h} h {m} min" if h else f"{m} min"


def join_artists(names: list[str]) -> str:
    """['A'] -> 'A', ['A', 'B', 'C'] -> 'A, B & C' (Apple's own style)."""
    if len(names) < 2:
        return "".join(names)
    return ", ".join(names[:-1]) + " & " + names[-1]


def record_svg(r: dict) -> Markup:
    """An LP for one playlist, read from the outside in. Each track is a band of grooves; a record's
    groove pitch is constant, so a band's width is proportional to the track's length, as on real vinyl.
    The glossy gaps between bands are the silences between tracks."""
    uid, tracks = r["slug"], r["tracks"]
    known = [t["seconds"] for t in tracks if t["seconds"]]
    fill = statistics.median(known) if known else 1
    secs = [t["seconds"] or fill for t in tracks]   # unknown lengths get a typical width
    R_OUT, R_IN, R_LABEL = 95.0, 37.0, 33.0
    n, span = len(secs), R_OUT - R_IN
    gap = min(0.9, 0.25 * span / (n - 1)) if n > 1 else 0   # gaps never take more than a quarter
    scale = (span - gap * (n - 1)) / (sum(secs) or 1)

    label = html.escape(f'{r["title"]}: a record of {n} tracks, {r["runtime"]}')
    p = [f'<svg class="vinyl" viewBox="-100 -100 200 200" role="img" aria-label="{label}">',
         '<circle class="base" r="99"/><circle class="rim" r="98.6"/>']
    bands, grooves, rr = [], [], R_OUT
    for i, s in enumerate(secs):
        w = s * scale
        bands.append(f'<circle class="band" data-i="{i}" r="{rr - w / 2:.2f}" stroke-width="{w:.2f}" '
                     f'style="--w:{w:.2f}px"/>')
        k = rr - 0.5
        while k > rr - w + 0.25:
            grooves.append(f'<circle r="{k:.2f}"/>')
            k -= 1.15
        rr -= w + gap
    p += bands
    p.append(f'<g class="grooves">{"".join(grooves)}</g>')

    # the paper label: title curved over the top, catalog details curved under, hole in the middle
    title = r["title"]
    fs = max(4.2, min(6.6, 52 / (0.5 * max(len(title), 1))))
    fit = ' textLength="52" lengthAdjust="spacingAndGlyphs"' if len(title) * 0.5 * fs > 52 else ""
    bottom = f'{r["catalog"]} · {n} TRACKS · {r["runtime"].upper()}'
    p += [f'<circle class="label" r="{R_LABEL}"/>',
          f'<circle class="label-ring" r="{R_LABEL - 2.2}"/>',
          f'<path id="lt-{uid}" d="M-23 0A23 23 0 0 1 23 0" fill="none"/>',
          f'<path id="lb-{uid}" d="M-27.6 0A27.6 27.6 0 0 0 27.6 0" fill="none"/>',
          f'<text class="lt" font-size="{fs:.1f}"><textPath href="#lt-{uid}" startOffset="50%" '
          f'text-anchor="middle"{fit}>{html.escape(title)}</textPath></text>',
          f'<text class="lm"><textPath href="#lb-{uid}" startOffset="50%" text-anchor="middle">'
          f'{html.escape(bottom)}</textPath></text>',
          f'<text class="lm" x="-12" y="1.3" text-anchor="middle">{r["date"].year if r["date"] else "—"}</text>',
          '<text class="lm" x="12" y="1.3" text-anchor="middle">33⅓</text>',
          '<circle class="spindle" r="4"/><circle class="hole" r="2.2"/>',
          "</svg>"]
    return Markup("".join(p))


def load_music(site: dict) -> dict:
    folder = CONTENT / "music"
    releases = []
    for path in sorted(folder.glob("*.yaml")) if folder.exists() else []:
        if path.name.startswith("_"):
            continue
        r = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if r.get("draft"):
            continue
        r["slug"] = path.stem
        r["title"] = str(r.get("title") or path.stem)
        r["date"] = as_date(r.get("date"))
        r["tracks"] = r.get("tracks") or []
        for t in r["tracks"]:
            t["title"] = str(t.get("title", ""))
            t["seconds"] = parse_time(t.get("time"))
            t["time_label"] = fmt_time(t["seconds"]) if t["seconds"] else ""
            t["artists"] = [str(a) for a in t["artist"]] if isinstance(t.get("artist"), list) \
                else [str(t["artist"])] if t.get("artist") else []
            t["artist_label"] = join_artists(t["artists"])
        r["seconds"] = sum(t["seconds"] for t in r["tracks"])
        r["runtime"] = fmt_runtime(r["seconds"])
        url = str(r.get("url") or "")
        r["url"] = url
        r["embed"] = (url.split("?")[0].replace("https://music.apple.com/", "https://embed.music.apple.com/")
                      if url.startswith("https://music.apple.com/") else "")
        releases.append(r)

    # catalog numbers follow release order; a number written in the file wins
    prefix = catalog_prefix(site)
    by_age = sorted(releases, key=lambda r: (r["date"] or dt.date.max, r["slug"]))
    for i, r in enumerate(by_age):
        r["catalog"] = str(r.get("catalog") or f"{prefix}-{i + 1:03d}")
        if r.get("color") not in LABEL_COLORS:
            r["color"] = LABEL_COLORS[i % len(LABEL_COLORS)]
    for r in releases:
        # sleeve title size, as a fraction of the sleeve: the longest word fits, and at most ~3 lines
        longest = max((len(w) for w in r["title"].split()), default=1)
        r["title_k"] = round(min(0.165, 0.87 / (0.56 * longest), 2.6 / (0.56 * max(len(r["title"]), 1))), 4)
        r["svg"] = record_svg(r)
    releases.sort(key=lambda r: (r["date"] or dt.date.min, r["catalog"]), reverse=True)

    # the same song on two playlists counts once
    songs = {(t["title"].lower(), t["artist_label"].lower()): t for r in releases for t in r["tracks"]}
    artists = Counter(a for t in songs.values() for a in t["artists"])
    total = sum(t["seconds"] for t in songs.values())
    return {
        "releases": releases,
        "stats": {
            "tracks": len(songs),
            "hours": total / 3600,
            "minutes": round(total / 60),
            "artists": len(artists),
            "top_artist": artists.most_common(1)[0] if artists else None,
        },
    }


def catalog_prefix(site: dict) -> str:
    """'V.V. Venkat' -> 'VV'."""
    return "".join(re.findall(r"[A-Za-z]", site.get("short_name", "VV").split()[0])).upper() or "VV"


# ----------------------------------------------------------------------------- add-playlist: Apple Music -> content/music/

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
APPLE_URL = re.compile(r"^https://music\.apple\.com/[a-z]{2}/playlist/(?:([^/?#]+)/)?(pl\.[\w.-]+)")


def fetch(url: str) -> str:
    # curl uses the system certificates; python.org builds of Python often ship without any
    if shutil.which("curl"):
        import subprocess
        out = subprocess.run(["curl", "-sSLf", "--max-time", "60", "-A", UA, url],
                             capture_output=True, check=True)
        return out.stdout.decode("utf-8")
    import urllib.request
    with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": UA}), timeout=60) as resp:
        return resp.read().decode("utf-8")


def clean_song_url(u: str) -> str:
    """Drop the display-language parameter (?l=en-GB) Apple tacks onto song links."""
    from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
    parts = urlsplit(u)
    q = [(k, v) for k, v in parse_qsl(parts.query) if k != "l"]
    return urlunsplit(parts._replace(query=urlencode(q)))


def scrape_playlist(url: str) -> dict:
    """Read a shared playlist's public page. Apple renders the whole tracklist into a JSON blob."""
    page = fetch(url)
    m = re.search(r'<script type="application/json" id="serialized-server-data">(.*?)</script>', page, re.S)
    if not m:
        raise ValueError("no playlist data on that page. Does the link open for someone who isn't signed in?")
    sections = json.loads(m.group(1))["data"][0]["data"]["sections"]
    head = next((s["items"][0] for s in sections
                 if s.get("itemKind") == "containerDetailHeaderLockup" and s.get("items")), {})
    items = [it for s in sections if s.get("itemKind") == "trackLockup" for it in s.get("items") or []]
    ld = re.search(r'<script[^>]*type="application/ld\+json">(.*?)</script>', page, re.S)
    meta = json.loads(ld.group(1)) if ld else {}

    tracks = []
    for it in items:
        artists = [link["title"].strip() for link in it.get("subtitleLinks") or [] if link.get("title")]
        album = next((link["title"].strip() for link in it.get("tertiaryLinks") or [] if link.get("title")), "")
        ms = it.get("duration") or 0
        tracks.append({
            "title": (it.get("title") or "").strip(),
            "artist": artists[0] if len(artists) == 1 else artists,
            "album": album,
            "time": fmt_time(ms // 1000) if ms else "",   # Apple rounds down
            "url": clean_song_url((it.get("contentDescriptor") or {}).get("url") or ""),
        })
    about = (head.get("modalPresentationDescriptor") or {}).get("paragraphText") or ""
    published = str(meta.get("datePublished") or "")[:10]
    return {
        "title": (head.get("title") or meta.get("name") or "").strip(),
        "note": html.unescape(re.sub(r"<[^>]+>", "", about)).strip(),
        "date": published or dt.date.today().isoformat(),
        "expected": head.get("trackCount") or meta.get("numTracks") or len(tracks),
        "tracks": tracks,
    }


def yq(v) -> str:
    """One YAML scalar, double-quoted and escaped by PyYAML itself."""
    if isinstance(v, list):
        return "[" + ", ".join(yq(x) for x in v) + "]"
    return yaml.safe_dump(str(v), allow_unicode=True, default_style='"', width=10**9).strip()


def write_playlist(path: Path, url: str, d: dict) -> None:
    secs = sum(parse_time(t["time"]) for t in d["tracks"])
    rows = [f'  - {{ title: {yq(t["title"])}, artist: {yq(t["artist"])}, album: {yq(t["album"])}, '
            f'time: {yq(t["time"])}, url: {yq(t["url"])} }}' for t in d["tracks"]]
    path.write_text("\n".join([
        f"# Pressed from Apple Music on {dt.date.today()} by `python build.py add-playlist`.",
        "# Run that again with the same link to refresh the tracks. The five fields under the",
        "# link are yours: edit them freely, a refresh keeps them.",
        "",
        f"title: {yq(d['title'])}",
        f"url: {yq(url)}",
        f"date: {d['date']}            # the year printed on the label; newest records list first",
        f"catalog: {d['catalog']}",
        f"color: {d['color']}             # sleeve and label: orange | green | white",
        f"note: {yq(d['note'])}   # liner notes, Markdown allowed",
        "",
        f"tracks:   # {len(rows)} tracks · {fmt_runtime(secs)}",
        *rows,
        "",
    ]), encoding="utf-8")


def add_playlists(links: list[str]) -> None:
    if not links:
        sys.exit("usage: python build.py add-playlist <Apple Music playlist link> [...]")
    folder = CONTENT / "music"
    folder.mkdir(exist_ok=True)
    prefix = catalog_prefix(load_yaml("site.yaml"))
    for link in links:
        m = APPLE_URL.match(link.strip())
        if not m:
            print(f"skipped {link!r}: expected a link like https://music.apple.com/us/playlist/<name>/pl.u-…")
            continue
        url, pid = m.group(0), m.group(2)
        existing = {}
        for f in folder.glob("*.yaml"):
            y = yaml.safe_load(f.read_text(encoding="utf-8")) or {}
            existing[f] = y
        mine = next((f for f, y in existing.items() if pid in str(y.get("url", ""))), None)
        try:
            d = scrape_playlist(url)
        except Exception as e:  # network, Apple changed the page, private playlist…
            print(f"couldn't read {url}: {e}")
            continue
        if mine:   # refresh: keep what was written by hand
            old = existing[mine]
            for k in ("title", "date", "catalog", "color", "note"):
                if old.get(k) not in (None, ""):
                    d[k] = old[k]
            path = mine
        else:
            nums = [int(x) for y in existing.values() for x in re.findall(r"-(\d+)$", str(y.get("catalog", "")))]
            nxt = max(nums, default=0) + 1
            d["catalog"] = f"{prefix}-{nxt:03d}"
            d["color"] = LABEL_COLORS[(nxt - 1) % len(LABEL_COLORS)]
            slug = re.sub(r"[^a-z0-9]+", "-", (m.group(1) or d["title"]).lower()).strip("-") or pid
            path = folder / f"{slug}.yaml"
            if path.exists():
                path = folder / f"{slug}-{re.sub(r'[^a-z0-9]', '', pid.lower())[-6:]}.yaml"
        write_playlist(path, url, d)
        got = len(d["tracks"])
        print(f"{'refreshed' if mine else 'pressed'} {path.relative_to(ROOT)}: {d['catalog']} · "
              f"{d['title']} · {got} tracks · {fmt_runtime(sum(parse_time(t['time']) for t in d['tracks']))}")
        if d["expected"] and got < d["expected"]:
            print(f"  note: Apple's page only listed {got} of {d['expected']} tracks")


# ----------------------------------------------------------------------------- build

def build(include_drafts: bool = False) -> None:
    t0 = time.time()
    site = load_yaml("site.yaml")
    research = load_research(site)
    notes = load_notes(include_drafts)
    books = load_books()
    music = load_music(site)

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
    page("music.html", "music/index.html", nav="music", music=music, title="Music")
    page("404.html", "404.html", nav=None, title="Not found")
    (OUT / ".nojekyll").touch()
    print(f"built {len(notes)} notes, {books['stats']['count']} books, {len(music['releases'])} records "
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
    if args[:1] == ["add-playlist"]:
        add_playlists(args[1:])
    elif "serve" in args:
        serve()
    else:
        build(include_drafts="--drafts" in args)
