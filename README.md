# aurora-feed

Plain-English battery report for a 16-inch Apple M4 Max MacBook Pro running Linux: before and after results, where the gains come from, what still uses power, and a live changelog (RSS 2.0 / Atom 1.0) of the public Aurora Linux, Mesa, and Omarchy work by AxxzyWasTaken.

- **Web:** https://axxzywastaken.github.io/aurora-feed/
- **RSS 2.0:** https://axxzywastaken.github.io/aurora-feed/feed.xml
- **Atom 1.0:** https://axxzywastaken.github.io/aurora-feed/atom.xml

## How it works

`scripts/build_feed.py` (Python 3 stdlib only, zero external assets) fetches public pull requests authored by `AxxzyWasTaken` via the GitHub Search API, verifies each repository is public, merges them with `milestones.json`, and generates `docs/feed.xml`, `docs/atom.xml`, and `docs/index.html`. A GitHub Actions workflow refreshes the feeds and ledger every 30 minutes.

Every number on the page is rendered from the tables in `scripts/build_feed.py` (`WORKLOADS`, `SMC`, `LAYERS`). In `milestones.json`, `plain_title` and `plain_summary` are the reader-friendly texts shown on the page; `title`, `summary` and `details` go to the feeds and the page's technical details.
