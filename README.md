# viggyvenkat.github.io

My personal site, built by a small Python static-site generator (`build.py`).

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
.venv/bin/python build.py serve      # preview at http://localhost:8000 (auto-rebuilds, shows drafts)
```

| To change…            | Edit                                   |
|-----------------------|----------------------------------------|
| Bio, links, "Now", path | `content/site.yaml`                  |
| Papers, talks, projects | `content/research.yaml`              |
| Bookshelf             | `content/books.yaml`                   |
| New paper note        | copy `content/notes/_template.md` → `content/notes/YYYY-MM-DD-slug.md` |
| Look & feel           | `static/style.css`, `templates/*.html` |

Pushing to `main` builds and deploys via GitHub Actions (`.github/workflows/deploy.yml`).
