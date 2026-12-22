#!/usr/bin/env python3
"""Build static RSS 2.0, Atom 1.0, and HTML changelog for AxxzyWasTaken's public Aurora work."""

from __future__ import annotations

import datetime as dt
import email.utils
import hashlib
import html
import json
import os
import pathlib
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parent.parent
DOCS_DIR = ROOT / "docs"
MILESTONES_PATH = ROOT / "milestones.json"

GITHUB_USER = "AxxzyWasTaken"
SITE_URL = "https://axxzywastaken.github.io/aurora-feed"
FEED_URL = f"{SITE_URL}/feed.xml"
ATOM_URL = f"{SITE_URL}/atom.xml"
SITE_TITLE = "AxxzyWasTaken // Aurora Apple Silicon Feed"
SITE_DESC = (
    "Live changelog and RSS/Atom feed for AxxzyWasTaken's public Aurora "
    "Apple Silicon Linux, Mesa, and Omarchy engineering work."
)

SEARCH_URL = (
    "https://api.github.com/search/issues"
    f"?q=is:pr+author:{GITHUB_USER}+is:public&sort=updated&order=desc&per_page=100"
)

# SHA-256 digests of non-public repository names as belt-and-suspenders denylist.
_DENYLIST_SHA256 = {
    "0a5a662cc27c78c830900d7ab351bebe572c2a0087c2a53f8ae5c9a8c1462f88",
    "06af01c95128b1b1dba92cf1d984d2eae131fb1f4d57f87c312a4edf66f3f549",
}


def _sha256_lower(value: str) -> str:
    return hashlib.sha256(value.strip().lower().encode("utf-8")).hexdigest()


def _is_denylisted(text: str) -> bool:
    if not text:
        return False
    for token in re.findall(r"[A-Za-z0-9_.-]+", text):
        if _sha256_lower(token) in _DENYLIST_SHA256:
            return True
    return False


def _github_get(url: str, token: str | None) -> dict:
    headers = {
        "Accept": "application/vnd.github+json",
        "User-Agent": "aurora-feed-builder/1.0",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def _parse_iso(ts: str) -> dt.datetime:
    if ts.endswith("Z"):
        ts = ts[:-1] + "+00:00"
    parsed = dt.datetime.fromisoformat(ts)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=dt.timezone.utc)
    return parsed.astimezone(dt.timezone.utc)


def _fmt_iso(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _fmt_rfc2822(d: dt.datetime) -> str:
    return email.utils.format_datetime(d.astimezone(dt.timezone.utc), usegmt=True)


def _fmt_short_date(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")


def _clean_summary(body: str | None, max_len: int = 280) -> str:
    if not body:
        return ""
    text = re.sub(r"<!--.*?-->", " ", body, flags=re.DOTALL)
    text = re.sub(r"<details>.*?</details>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*_#>]+", " ", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = " ".join(lines)
    joined = re.sub(r"\s+", " ", joined).strip()
    if len(joined) > max_len:
        joined = joined[: max_len - 1].rstrip(" ,;:-") + "…"
    return joined


def _repo_from_api_url(repo_url: str) -> str:
    parts = urllib.parse.urlparse(repo_url).path.strip("/").split("/")
    if len(parts) >= 3 and parts[0] == "repos":
        return f"{parts[1]}/{parts[2]}"
    return ""


def _infer_project_tags(repo: str, title: str = "") -> list[str]:
    tags: list[str] = []
    low = f"{repo} {title}".lower()
    if any(k in low for k in ("/linux", "m1n1", "kernel", "linux-")):
        tags.append("linux")
    if "mesa" in low:
        tags.append("mesa")
    if "omarchy" in low or "hyprland" in low:
        tags.append("omarchy")
    return tags


def load_milestones() -> list[dict]:
    if not MILESTONES_PATH.exists():
        return []
    raw = json.loads(MILESTONES_PATH.read_text(encoding="utf-8"))
    items: list[dict] = []
    for entry in raw:
        published = _parse_iso(entry["date"])
        anchor = entry.get("anchor") or re.sub(r"[^a-z0-9-]+", "-", entry["id"].lower())
        url = entry.get("url") or f"{SITE_URL}/#{anchor}"
        tags = sorted(set(["milestone"] + [t.lower() for t in entry.get("tags", [])]))
        details = entry.get("details", [])
        full_desc = entry["summary"]
        if details:
            full_desc = full_desc + "\n" + "\n".join(f"- {d}" for d in details)
        items.append(
            {
                "id": entry["id"],
                "anchor": anchor,
                "kind": "milestone",
                "status": "milestone",
                "title": entry["title"],
                "repo": entry.get("repo", "aurora-silicon"),
                "number": None,
                "url": url,
                "date": published,
                "updated": published,
                "summary": entry["summary"],
                "details": details,
                "rss_description": full_desc,
                "tags": tags,
            }
        )
    return items


def fetch_public_prs(token: str | None) -> list[dict]:
    data = _github_get(SEARCH_URL, token)
    raw_items = data.get("items", [])
    repo_visibility_cache: dict[str, bool] = {}
    items: list[dict] = []

    for pr in raw_items:
        repo_url = pr.get("repository_url", "")
        repo = _repo_from_api_url(repo_url)
        if not repo:
            continue
        repo_name = repo.split("/", 1)[-1]
        if _is_denylisted(repo_name) or _is_denylisted(repo):
            continue

        if repo not in repo_visibility_cache:
            try:
                repo_meta = _github_get(f"https://api.github.com/repos/{repo}", token)
                is_public = (
                    repo_meta.get("private") is False
                    and repo_meta.get("visibility", "public") == "public"
                )
            except urllib.error.HTTPError:
                is_public = False
            repo_visibility_cache[repo] = is_public

        if not repo_visibility_cache[repo]:
            continue

        title = pr.get("title", "").strip()
        body = pr.get("body") or ""
        if _is_denylisted(title) or _is_denylisted(body):
            continue

        pr_info = pr.get("pull_request") or {}
        merged_at = pr_info.get("merged_at")
        state = pr.get("state", "open").lower()
        is_draft = bool(pr.get("draft"))

        if merged_at:
            status = "merged"
            sort_date = _parse_iso(merged_at)
        elif state == "open":
            status = "open"
            sort_date = _parse_iso(pr.get("updated_at") or pr["created_at"])
        else:
            status = "closed"
            sort_date = _parse_iso(pr.get("closed_at") or pr.get("updated_at") or pr["created_at"])

        created_dt = _parse_iso(pr["created_at"])
        updated_dt = _parse_iso(pr.get("updated_at") or pr["created_at"])
        number = pr.get("number")
        html_url = pr.get("html_url", "")
        summary = _clean_summary(body) or f"Pull request #{number} in {repo}."

        tags = [status]
        if is_draft and status == "open":
            tags.append("draft")
        tags.extend(_infer_project_tags(repo, title))
        tags = sorted(set(tags))

        status_label = "MERGED" if status == "merged" else ("DRAFT" if is_draft and status == "open" else status.upper())
        rss_title = f"[{status_label}] {repo}#{number}: {title}"
        rss_desc = f"{repo}#{number} ({status_label})\n\n{summary}"

        items.append(
            {
                "id": f"pr:{repo}#{number}",
                "anchor": f"pr-{re.sub(r'[^a-z0-9]+', '-', repo.lower())}-{number}",
                "kind": "pr",
                "status": status,
                "draft": is_draft,
                "title": title,
                "rss_title": rss_title,
                "repo": repo,
                "number": number,
                "url": html_url,
                "date": sort_date,
                "created": created_dt,
                "updated": updated_dt,
                "summary": summary,
                "details": [],
                "rss_description": rss_desc,
                "tags": tags,
            }
        )

    return items


def build_rss(items: list[dict], now: dt.datetime) -> str:
    ET.register_namespace("atom", "http://www.w3.org/2005/Atom")
    rss = ET.Element("rss", {"version": "2.0"})
    channel = ET.SubElement(rss, "channel")

    ET.SubElement(channel, "title").text = SITE_TITLE
    ET.SubElement(channel, "link").text = f"{SITE_URL}/"
    ET.SubElement(channel, "description").text = SITE_DESC
    ET.SubElement(channel, "language").text = "en-us"
    ET.SubElement(channel, "lastBuildDate").text = _fmt_rfc2822(now)
    ET.SubElement(
        channel,
        "{http://www.w3.org/2005/Atom}link",
        {"href": FEED_URL, "rel": "self", "type": "application/rss+xml"},
    )

    for item in items:
        el = ET.SubElement(channel, "item")
        ET.SubElement(el, "title").text = item.get("rss_title") or item["title"]
        ET.SubElement(el, "link").text = item["url"]
        guid = ET.SubElement(el, "guid", {"isPermaLink": "false"})
        guid.text = item["id"]
        ET.SubElement(el, "pubDate").text = _fmt_rfc2822(item["date"])
        for tag in item["tags"]:
            ET.SubElement(el, "category").text = tag
        ET.SubElement(el, "description").text = item["rss_description"]

    ET.indent(rss, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(rss, encoding="unicode") + "\n"


def build_atom(items: list[dict], now: dt.datetime) -> str:
    atom_ns = "http://www.w3.org/2005/Atom"
    ET.register_namespace("", atom_ns)
    feed = ET.Element(f"{{{atom_ns}}}feed")

    ET.SubElement(feed, f"{{{atom_ns}}}title").text = SITE_TITLE
    ET.SubElement(feed, f"{{{atom_ns}}}subtitle").text = SITE_DESC
    ET.SubElement(feed, f"{{{atom_ns}}}id").text = f"{SITE_URL}/"
    ET.SubElement(feed, f"{{{atom_ns}}}updated").text = _fmt_iso(now)
    ET.SubElement(
        feed,
        f"{{{atom_ns}}}link",
        {"href": ATOM_URL, "rel": "self", "type": "application/atom+xml"},
    )
    ET.SubElement(
        feed,
        f"{{{atom_ns}}}link",
        {"href": f"{SITE_URL}/", "rel": "alternate", "type": "text/html"},
    )
    author = ET.SubElement(feed, f"{{{atom_ns}}}author")
    ET.SubElement(author, f"{{{atom_ns}}}name").text = GITHUB_USER

    for item in items:
        entry = ET.SubElement(feed, f"{{{atom_ns}}}entry")
        ET.SubElement(entry, f"{{{atom_ns}}}title").text = item.get("rss_title") or item["title"]
        ET.SubElement(entry, f"{{{atom_ns}}}id").text = f"tag:axxzywastaken.github.io,2026:{item['id']}"
        ET.SubElement(
            entry,
            f"{{{atom_ns}}}link",
            {"href": item["url"], "rel": "alternate", "type": "text/html"},
        )
        ET.SubElement(entry, f"{{{atom_ns}}}updated").text = _fmt_iso(item["updated"])
        ET.SubElement(entry, f"{{{atom_ns}}}published").text = _fmt_iso(item["date"])
        for tag in item["tags"]:
            ET.SubElement(entry, f"{{{atom_ns}}}category", {"term": tag})
        ET.SubElement(entry, f"{{{atom_ns}}}summary", {"type": "text"}).text = item["rss_description"]

    ET.indent(feed, space="  ")
    return '<?xml version="1.0" encoding="UTF-8"?>\n' + ET.tostring(feed, encoding="unicode") + "\n"


def _render_card(item: dict) -> str:
    tags_attr = " ".join(html.escape(t) for t in item["tags"])
    status = item["status"]
    if item["kind"] == "milestone":
        badge_cls = "badge badge-milestone"
        badge_txt = "MILESTONE"
    elif status == "merged":
        badge_cls = "badge badge-merged"
        badge_txt = "MERGED"
    elif status == "open":
        badge_cls = "badge badge-open"
        badge_txt = "DRAFT" if item.get("draft") else "OPEN"
    else:
        badge_cls = "badge badge-closed"
        badge_txt = "CLOSED"

    repo_label = html.escape(item["repo"])
    if item["number"] is not None:
        repo_label = f"{repo_label}#{item['number']}"

    title_html = html.escape(item["title"])
    url_html = html.escape(item["url"])
    date_html = html.escape(_fmt_short_date(item["date"]))
    summary_html = html.escape(item["summary"])

    details_html = ""
    if item["details"]:
        lis = "".join(f"<li>{html.escape(d)}</li>" for d in item["details"])
        details_html = f'<ul class="details">{lis}</ul>'

    extra_tags = [
        t for t in item["tags"] if t not in ("milestone", "merged", "open", "closed", "draft")
    ]
    tag_pills = "".join(f'<span class="tag">{html.escape(t)}</span>' for t in extra_tags)

    card_cls = "card card-milestone" if item["kind"] == "milestone" else "card"
    target_attr = "" if item["kind"] == "milestone" else ' target="_blank" rel="noopener noreferrer"'

    return f"""      <article class="{card_cls}" id="{html.escape(item['anchor'])}" data-tags="{tags_attr}">
        <div class="card-meta">
          <span class="{badge_cls}">{badge_txt}</span>
          <span class="repo">{repo_label}</span>
          <span class="spacer"></span>
          <time datetime="{_fmt_iso(item['date'])}">{date_html}</time>
        </div>
        <h2 class="card-title"><a href="{url_html}"{target_attr}>{title_html}</a></h2>
        <p class="card-summary">{summary_html}</p>
        {details_html}
        <div class="card-footer">
          <div class="tags">{tag_pills}</div>
          <a class="ext-link" href="{url_html}"{target_attr}>{"permalink" if item["kind"] == "milestone" else "view pr →"}</a>
        </div>
      </article>"""


def build_html(items: list[dict], now: dt.datetime) -> str:
    milestone_count = sum(1 for i in items if i["kind"] == "milestone")
    merged_count = sum(1 for i in items if i["status"] == "merged")
    open_count = sum(1 for i in items if i["status"] == "open")
    total_count = len(items)
    updated_str = _fmt_short_date(now)

    cards_html = "\n".join(_render_card(i) for i in items)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(SITE_TITLE)}</title>
  <meta name="description" content="{html.escape(SITE_DESC)}">
  <meta name="theme-color" content="#000000">
  <link rel="alternate" type="application/rss+xml" title="{html.escape(SITE_TITLE)} (RSS 2.0)" href="{FEED_URL}">
  <link rel="alternate" type="application/atom+xml" title="{html.escape(SITE_TITLE)} (Atom 1.0)" href="{ATOM_URL}">
  <style>
    :root {{
      --bg: #000000;
      --surface: #0a0804;
      --surface-hi: #120d05;
      --border: #2a1d06;
      --border-hi: #ffaa00;
      --amber: #ffaa00;
      --amber-dim: #996600;
      --amber-glow: rgba(255, 170, 0, 0.14);
      --text: #e8dcc8;
      --muted: #9a8d78;
      --mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      --sans: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    }}
    * {{ box-sizing: border-box; }}
    html, body {{
      margin: 0;
      padding: 0;
      background: var(--bg);
      color: var(--text);
      font-family: var(--sans);
      line-height: 1.55;
      -webkit-font-smoothing: antialiased;
    }}
    a {{ color: var(--amber); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .wrap {{
      max-width: 960px;
      margin: 0 auto;
      padding: 2rem 1.25rem 4rem;
    }}
    header {{
      border: 1px solid var(--border);
      background: var(--surface);
      padding: 1.5rem;
      margin-bottom: 1.25rem;
    }}
    .eyebrow {{
      font-family: var(--mono);
      font-size: 0.75rem;
      letter-spacing: 0.12em;
      text-transform: uppercase;
      color: var(--amber);
      margin-bottom: 0.4rem;
    }}
    h1 {{
      font-family: var(--mono);
      font-size: clamp(1.35rem, 3vw, 1.9rem);
      font-weight: 700;
      margin: 0 0 0.5rem;
      color: var(--text);
      letter-spacing: -0.01em;
    }}
    .subtitle {{
      color: var(--muted);
      margin: 0 0 1.2rem;
      font-size: 0.95rem;
    }}
    .actions {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.6rem;
      align-items: center;
    }}
    .btn {{
      display: inline-flex;
      align-items: center;
      gap: 0.4rem;
      font-family: var(--mono);
      font-size: 0.8rem;
      padding: 0.45rem 0.85rem;
      border: 1px solid var(--amber);
      background: transparent;
      color: var(--amber);
      cursor: pointer;
      transition: background 120ms ease, color 120ms ease;
    }}
    .btn:hover, .btn-primary {{
      background: var(--amber);
      color: #000000;
      text-decoration: none;
    }}
    .btn-primary:hover {{
      background: #ffbe3b;
      color: #000000;
    }}
    .updated {{
      margin-left: auto;
      font-family: var(--mono);
      font-size: 0.75rem;
      color: var(--muted);
    }}
    .stats {{
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      gap: 0.75rem;
      margin-bottom: 1.25rem;
    }}
    .stat {{
      border: 1px solid var(--border);
      background: var(--surface);
      padding: 0.85rem 1rem;
    }}
    .stat-num {{
      font-family: var(--mono);
      font-size: 1.5rem;
      font-weight: 700;
      color: var(--amber);
      line-height: 1.1;
    }}
    .stat-label {{
      font-family: var(--mono);
      font-size: 0.72rem;
      text-transform: uppercase;
      letter-spacing: 0.08em;
      color: var(--muted);
      margin-top: 0.25rem;
    }}
    .toolbar {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.45rem;
      align-items: center;
      margin-bottom: 1.25rem;
      padding-bottom: 0.9rem;
      border-bottom: 1px solid var(--border);
    }}
    .filter-btn {{
      font-family: var(--mono);
      font-size: 0.78rem;
      padding: 0.35rem 0.75rem;
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--text);
      cursor: pointer;
    }}
    .filter-btn:hover {{
      border-color: var(--amber);
      color: var(--amber);
    }}
    .filter-btn.active {{
      border-color: var(--amber);
      background: var(--amber);
      color: #000000;
      font-weight: 700;
    }}
    .count-note {{
      margin-left: auto;
      font-family: var(--mono);
      font-size: 0.75rem;
      color: var(--muted);
    }}
    .feed {{
      display: flex;
      flex-direction: column;
      gap: 0.85rem;
    }}
    .card {{
      border: 1px solid var(--border);
      background: var(--surface);
      padding: 1.15rem 1.25rem;
      transition: border-color 120ms ease, background 120ms ease;
    }}
    .card:hover {{
      border-color: var(--amber);
      background: var(--surface-hi);
    }}
    .card-milestone {{
      border-color: var(--amber-dim);
      box-shadow: inset 3px 0 0 var(--amber);
    }}
    .card-meta {{
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 0.55rem;
      font-family: var(--mono);
      font-size: 0.75rem;
      color: var(--muted);
      margin-bottom: 0.55rem;
    }}
    .spacer {{ flex: 1; }}
    .repo {{ color: var(--amber); }}
    .badge {{
      font-family: var(--mono);
      font-size: 0.68rem;
      font-weight: 700;
      letter-spacing: 0.06em;
      padding: 0.14rem 0.48rem;
      border: 1px solid var(--amber);
    }}
    .badge-milestone {{
      background: var(--amber);
      color: #000000;
    }}
    .badge-merged {{
      background: var(--amber-glow);
      color: var(--amber);
    }}
    .badge-open {{
      border-color: var(--text);
      color: var(--text);
    }}
    .badge-closed {{
      border-color: var(--muted);
      color: var(--muted);
    }}
    .card-title {{
      font-family: var(--mono);
      font-size: 1.02rem;
      font-weight: 600;
      margin: 0 0 0.45rem;
      line-height: 1.35;
    }}
    .card-title a {{ color: var(--text); }}
    .card-title a:hover {{ color: var(--amber); }}
    .card-summary {{
      margin: 0;
      color: var(--muted);
      font-size: 0.92rem;
    }}
    .details {{
      margin: 0.65rem 0 0;
      padding-left: 1.2rem;
      color: var(--text);
      font-family: var(--mono);
      font-size: 0.82rem;
    }}
    .details li {{ margin: 0.25rem 0; }}
    .card-footer {{
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 0.75rem;
      margin-top: 0.8rem;
      padding-top: 0.6rem;
      border-top: 1px solid #1a1204;
    }}
    .tags {{
      display: flex;
      flex-wrap: wrap;
      gap: 0.35rem;
    }}
    .tag {{
      font-family: var(--mono);
      font-size: 0.68rem;
      color: var(--muted);
      border: 1px solid var(--border);
      padding: 0.08rem 0.4rem;
      text-transform: lowercase;
    }}
    .ext-link {{
      font-family: var(--mono);
      font-size: 0.76rem;
      white-space: nowrap;
    }}
    footer {{
      margin-top: 2.5rem;
      padding-top: 1rem;
      border-top: 1px solid var(--border);
      font-family: var(--mono);
      font-size: 0.75rem;
      color: var(--muted);
      display: flex;
      flex-wrap: wrap;
      justify-content: space-between;
      gap: 0.5rem;
    }}
    .hidden {{ display: none !important; }}
    @media (max-width: 680px) {{
      .stats {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
      .updated, .count-note {{ margin-left: 0; width: 100%; }}
    }}
  </style>
</head>
<body>
  <div class="wrap">
    <header>
      <div class="eyebrow">AxxzyWasTaken // Apple Silicon Linux</div>
      <h1>Aurora Engineering Feed</h1>
      <p class="subtitle">Public pull requests and real-silicon milestones across Aurora Linux, Mesa, and Omarchy. Auto-updated every 30 minutes from public GitHub data.</p>
      <div class="actions">
        <button class="btn btn-primary" id="copy-rss" type="button" data-url="{FEED_URL}">Copy RSS URL</button>
        <a class="btn" href="feed.xml">RSS 2.0 (feed.xml)</a>
        <a class="btn" href="atom.xml">Atom 1.0 (atom.xml)</a>
        <a class="btn" href="https://github.com/{GITHUB_USER}" target="_blank" rel="noopener noreferrer">GitHub</a>
        <span class="updated">Updated {html.escape(updated_str)}</span>
      </div>
    </header>

    <section class="stats" aria-label="Feed statistics">
      <div class="stat">
        <div class="stat-num">{milestone_count}</div>
        <div class="stat-label">Milestones</div>
      </div>
      <div class="stat">
        <div class="stat-num">{merged_count}</div>
        <div class="stat-label">Merged PRs</div>
      </div>
      <div class="stat">
        <div class="stat-num">{open_count}</div>
        <div class="stat-label">Open PRs</div>
      </div>
      <div class="stat">
        <div class="stat-num">{total_count}</div>
        <div class="stat-label">Total Entries</div>
      </div>
    </section>

    <nav class="toolbar" aria-label="Filter entries">
      <button class="filter-btn active" data-filter="all" type="button">All</button>
      <button class="filter-btn" data-filter="milestone" type="button">Milestones</button>
      <button class="filter-btn" data-filter="merged" type="button">Merged</button>
      <button class="filter-btn" data-filter="open" type="button">Open</button>
      <button class="filter-btn" data-filter="linux" type="button">Linux</button>
      <button class="filter-btn" data-filter="mesa" type="button">Mesa</button>
      <button class="filter-btn" data-filter="omarchy" type="button">Omarchy</button>
      <span class="count-note" id="visible-count">Showing {total_count} of {total_count}</span>
    </nav>

    <main class="feed" id="feed">
{cards_html}
    </main>

    <footer>
      <span>Public GitHub activity only · <a href="feed.xml">feed.xml</a> · <a href="atom.xml">atom.xml</a></span>
      <span>amber-monochrome // zero external assets</span>
    </footer>
  </div>

  <script>
    (function () {{
      const copyBtn = document.getElementById("copy-rss");
      if (copyBtn) {{
        copyBtn.addEventListener("click", async function () {{
          const url = copyBtn.getAttribute("data-url");
          try {{
            await navigator.clipboard.writeText(url);
            copyBtn.textContent = "Copied RSS URL!";
          }} catch (_) {{
            prompt("Copy RSS feed URL:", url);
          }}
          setTimeout(function () {{ copyBtn.textContent = "Copy RSS URL"; }}, 1800);
        }});
      }}

      const buttons = Array.from(document.querySelectorAll(".filter-btn"));
      const cards = Array.from(document.querySelectorAll("#feed .card"));
      const countEl = document.getElementById("visible-count");
      const total = cards.length;

      function applyFilter(filter) {{
        let shown = 0;
        cards.forEach(function (card) {{
          const tags = (card.getAttribute("data-tags") || "").split(/\\s+/);
          const match = filter === "all" || tags.includes(filter);
          card.classList.toggle("hidden", !match);
          if (match) shown += 1;
        }});
        if (countEl) {{
          countEl.textContent = "Showing " + shown + " of " + total;
        }}
      }}

      buttons.forEach(function (btn) {{
        btn.addEventListener("click", function () {{
          buttons.forEach(function (b) {{ b.classList.remove("active"); }});
          btn.classList.add("active");
          applyFilter(btn.getAttribute("data-filter"));
        }});
      }});
    }})();
  </script>
</body>
</html>
"""


def main() -> int:
    token = os.environ.get("GITHUB_TOKEN") or None
    now = dt.datetime.now(dt.timezone.utc)

    milestones = load_milestones()
    prs = fetch_public_prs(token)

    items = milestones + prs
    items.sort(key=lambda x: x["date"], reverse=True)

    DOCS_DIR.mkdir(parents=True, exist_ok=True)
    (DOCS_DIR / ".nojekyll").write_text("", encoding="utf-8")
    (DOCS_DIR / "feed.xml").write_text(build_rss(items, now), encoding="utf-8")
    (DOCS_DIR / "atom.xml").write_text(build_atom(items, now), encoding="utf-8")
    (DOCS_DIR / "index.html").write_text(build_html(items, now), encoding="utf-8")

    print(
        f"Generated feed: {len(items)} total "
        f"({len(milestones)} milestones, {len(prs)} public PRs)"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
