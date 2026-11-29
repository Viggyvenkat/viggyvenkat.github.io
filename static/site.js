// Small progressive enhancements. Content is readable without JS.
(function () {
  const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);

  // ---- Fig. 1: pick a lab cluster (or legend button) to list its papers
  const embed = document.querySelector(".embed");
  if (embed) {
    const groups = [...embed.querySelectorAll("g.cl")];
    const buttons = [...document.querySelectorAll(".lab-legend button")];
    const panels = [...document.querySelectorAll(".lab-panel")];
    const select = (id) => {
      const next = embed.dataset.active === id ? "" : id; // click again to close
      if (next) embed.dataset.active = next; else delete embed.dataset.active;
      groups.forEach((g) => g.classList.toggle("active", g.dataset.lab === next));
      buttons.forEach((b) => b.setAttribute("aria-pressed", String(b.dataset.lab === next)));
      panels.forEach((p) => (p.hidden = p.dataset.lab !== next));
    };
    groups.forEach((g) => {
      g.addEventListener("click", () => select(g.dataset.lab));
      g.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") { e.preventDefault(); select(g.dataset.lab); }
      });
    });
    buttons.forEach((b) => b.addEventListener("click", () => select(b.dataset.lab)));
  }

  // ---- bookshelf: hover / tap a spine to see details
  const card = document.querySelector(".book-card");
  if (card) {
    const show = (b) => {
      document.querySelectorAll(".spine.active").forEach((s) => s.classList.remove("active"));
      b.classList.add("active");
      const d = b.dataset;
      const r = +d.rating || 0;
      const stars = r
        ? `<span class="stars">${'<span class="on">★</span>'.repeat(r)}${'<span class="off">★</span>'.repeat(5 - r)}</span>`
        : "not rated yet";
      const bits = [d.genre, d.series, d.read ? "read " + d.read : ""].filter(Boolean).map(esc);
      card.innerHTML =
        `<h3>${esc(d.title)} <span class="by">· ${esc(d.author)}</span></h3>` +
        `<p class="meta">${stars} · ${bits.join(" · ")}</p>` +
        (d.note ? `<p class="note">“${esc(d.note)}”</p>` : "");
    };
    document.querySelectorAll(".spine").forEach((b) => {
      b.addEventListener("mouseenter", () => show(b));
      b.addEventListener("focus", () => show(b));
      b.addEventListener("click", () => show(b));
    });
  }

  // ---- notes: tag filter (also reads #tag from the URL)
  const filter = document.querySelector(".tag-filter");
  if (filter) {
    const apply = (tag) => {
      filter.querySelectorAll("button").forEach((b) => b.classList.toggle("on", b.dataset.tag === tag));
      document.querySelectorAll(".note-item").forEach((n) => {
        n.hidden = tag && !n.dataset.tags.split(" ").includes(tag);
      });
    };
    filter.addEventListener("click", (e) => {
      const b = e.target.closest("button");
      if (!b) return;
      apply(b.dataset.tag);
      history.replaceState(null, "", b.dataset.tag ? "#" + b.dataset.tag : location.pathname);
    });
    if (location.hash) apply(decodeURIComponent(location.hash.slice(1)));
  }
})();
