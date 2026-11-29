// Small progressive enhancements. Everything works without JS.
(function () {
  const root = document.documentElement;

  // ---- theme toggle (respects OS preference until you click)
  document.querySelector(".theme-toggle")?.addEventListener("click", () => {
    const next = root.dataset.theme === "dark" ? "light" : "dark";
    root.dataset.theme = next;
    localStorage.setItem("theme", next);
  });

  // ---- UMAP: show a cluster's label while hovering it
  const embed = document.querySelector(".embed");
  if (embed) {
    const groups = [...embed.querySelectorAll("g.cl:not(.stray)")];
    const labels = [...embed.querySelectorAll("text:not(.axis)")];
    groups.forEach((g, i) => {
      g.addEventListener("mouseenter", () => labels[i]?.classList.add("show"));
      g.addEventListener("mouseleave", () => labels[i]?.classList.remove("show"));
    });
    // briefly reveal all labels once the dots have landed
    setTimeout(() => labels.forEach((l) => l.classList.add("show")), 1100);
    setTimeout(() => labels.forEach((l) => l.classList.remove("show")), 3600);
  }

  // ---- bookshelf: hover / tap a spine to see details
  const card = document.querySelector(".book-card");
  if (card) {
    const esc = (s) => s.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" })[c]);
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
