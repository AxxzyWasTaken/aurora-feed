# aurora-feed

Live changelog and RSS 2.0 / Atom 1.0 feed for AxxzyWasTaken's public Aurora Apple Silicon Linux, Mesa, and Omarchy work.

- **Web:** https://axxzywastaken.github.io/aurora-feed/
- **RSS 2.0:** https://axxzywastaken.github.io/aurora-feed/feed.xml
- **Atom 1.0:** https://axxzywastaken.github.io/aurora-feed/atom.xml

## How it works

`scripts/build_feed.py` (Python 3 stdlib only) fetches public pull requests authored by `AxxzyWasTaken` via the GitHub Search API, verifies each repository is public, merges them with `milestones.json`, and generates `docs/feed.xml`, `docs/atom.xml`, and `docs/index.html`. A GitHub Actions workflow refreshes the feed every 30 minutes.
