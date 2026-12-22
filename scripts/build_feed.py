#!/usr/bin/env python3
"""Build static RSS 2.0, Atom 1.0, and interactive HTML silicon report for AxxzyWasTaken's public Aurora work."""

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
SITE_TITLE = "M4 Max on Linux: 15.5 W -> 2.54 W | AxxzyWasTaken Aurora Feed"
FEED_TITLE = "AxxzyWasTaken // Aurora Apple Silicon Feed"
SITE_DESC = (
    "Real-silicon Apple M4 Max (J616C) Linux power efficiency report, SMC rail telemetry, "
    "and live auto-updating RSS/Atom ledger of public Aurora Linux, Mesa, and Omarchy PRs."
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
        "User-Agent": "aurora-feed-builder/2.0",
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


def _fmt_ymd(d: dt.datetime) -> str:
    return d.astimezone(dt.timezone.utc).strftime("%Y-%m-%d")


def _clean_summary(body: str | None, max_len: int = 210) -> str:
    if not body:
        return ""
    text = re.sub(r"<!--.*?-->", " ", body, flags=re.DOTALL)
    text = re.sub(r"<details>.*?</details>", " ", text, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
    text = re.sub(r"`([^`]+)`", r"\1", text)
    text = re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", text)
    text = re.sub(r"[*#>]+", " ", text)
    text = re.sub(r"(?<!\w)_+|_+(?!\w)", " ", text)
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    joined = " ".join(lines)
    joined = re.sub(r"\s+", " ", joined).strip()
    joined = re.sub(r"^What:\s*", "", joined, flags=re.IGNORECASE)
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

        status_label = (
            "MERGED"
            if status == "merged"
            else ("DRAFT" if is_draft and status == "open" else status.upper())
        )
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

    ET.SubElement(channel, "title").text = FEED_TITLE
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

    ET.SubElement(feed, f"{{{atom_ns}}}title").text = FEED_TITLE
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


def _render_ledger_row(item: dict) -> str:
    tags_attr = " ".join(html.escape(t) for t in item["tags"])
    status = item["status"]
    if item["kind"] == "milestone":
        pill_cls = "pill pill-milestone"
        pill_txt = "MILESTONE"
    elif status == "merged":
        pill_cls = "pill pill-merged"
        pill_txt = "MERGED"
    elif status == "open":
        pill_cls = "pill pill-draft" if item.get("draft") else "pill pill-open"
        pill_txt = "DRAFT" if item.get("draft") else "OPEN"
    else:
        pill_cls = "pill pill-closed"
        pill_txt = "CLOSED"

    repo_label = item["repo"]
    if item["number"] is not None:
        repo_label = f"{repo_label}#{item['number']}"

    title_html = html.escape(item["title"])
    repo_html = html.escape(repo_label)
    url_html = html.escape(item["url"])
    date_ymd = html.escape(_fmt_ymd(item["date"]))
    date_full = html.escape(_fmt_short_date(item["date"]))
    summary_html = html.escape(item["summary"])

    search_blob = " ".join(
        [
            repo_label,
            item["title"],
            item["summary"],
            " ".join(item["details"]),
            " ".join(item["tags"]),
        ]
    ).lower()
    search_attr = html.escape(search_blob, quote=True)

    details_html = ""
    if item["details"]:
        chips = "".join(f"<li>{html.escape(d)}</li>" for d in item["details"])
        details_html = f'<ul class="ledger-details">{chips}</ul>'

    row_cls = "ledger-row is-milestone" if item["kind"] == "milestone" else "ledger-row"
    target_attr = "" if item["kind"] == "milestone" else ' target="_blank" rel="noopener noreferrer"'

    return (
        f'      <article class="{row_cls}" id="{html.escape(item["anchor"])}" '
        f'data-tags="{tags_attr}" data-search="{search_attr}">\n'
        f'        <div class="ledger-status"><span class="{pill_cls}">{pill_txt}</span></div>\n'
        f'        <div class="ledger-main">\n'
        f'          <div class="ledger-head">\n'
        f'            <span class="ledger-repo">{repo_html}</span>\n'
        f'            <a class="ledger-title" href="{url_html}"{target_attr}>{title_html}</a>\n'
        f'          </div>\n'
        f'          <p class="ledger-summary">{summary_html}</p>\n'
        f'          {details_html}\n'
        f'        </div>\n'
        f'        <time class="ledger-date" datetime="{_fmt_iso(item["date"])}" title="{date_full}">{date_ymd}</time>\n'
        f'      </article>'
    )


HTML_CSS = """
    :root {
      color-scheme: dark;
      --bg: #090908;
      --surface: #13110d;
      --surface-hi: #1b1711;
      --amber: #ffaa00;
      --amber-mid: #c8850a;
      --amber-soft: rgba(255, 170, 0, 0.13);
      --ice: #6bd6cf;
      --ice-mid: #3a7573;
      --ice-soft: rgba(107, 214, 207, 0.12);
      --ink: #f2ece1;
      --dim: #9e9585;
      --edge: #2a241a;
      --edge-soft: rgba(42, 36, 26, 0.65);
      --mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      --sans: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
    }

    * { box-sizing: border-box; }
    html { scroll-behavior: smooth; scroll-padding-top: 24px; }

    body {
      margin: 0;
      padding: 0;
      background:
        radial-gradient(ellipse 68% 340px at 80% -40px, rgba(255, 170, 0, 0.065), transparent 72%),
        var(--bg);
      color: var(--ink);
      font-family: var(--sans);
      font-variant-numeric: tabular-nums;
      line-height: 1.55;
      -webkit-font-smoothing: antialiased;
    }

    ::selection { background: rgba(255, 170, 0, 0.28); color: var(--ink); }

    a { color: var(--ice); text-decoration: none; transition: color 140ms ease; }
    a:hover { color: var(--amber); }

    code {
      font-family: var(--mono);
      font-size: 0.88em;
      color: var(--ink);
      background: rgba(255, 170, 0, 0.07);
      border: 1px solid rgba(42, 36, 26, 0.9);
      padding: 0.06em 0.34em;
      border-radius: 3px;
      overflow-wrap: anywhere;
    }

    .wrap {
      max-width: 1120px;
      margin: 0 auto;
      padding: 0 clamp(16px, 4.5vw, 52px) 60px;
    }

    /* ── Top Editorial Bar ── */
    .topbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px 18px;
      padding: 20px 0 14px;
      border-bottom: 2px solid var(--amber);
      font: 600 12px/1.4 var(--mono);
      letter-spacing: 0.07em;
    }

    .brand {
      display: inline-flex;
      align-items: center;
      gap: 10px;
      color: var(--ink);
      text-transform: uppercase;
    }
    .brand svg { width: 16px; height: 16px; flex: none; }

    .top-nav {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px 14px;
      color: var(--dim);
      letter-spacing: 0.03em;
    }
    .top-nav a { color: var(--dim); }
    .top-nav a:hover { color: var(--amber); }
    .top-sep { color: var(--edge); user-select: none; }

    .copy-btn {
      font: 600 11.5px/1.2 var(--mono);
      letter-spacing: 0.04em;
      padding: 5px 10px;
      border: 1px solid var(--amber);
      background: transparent;
      color: var(--amber);
      border-radius: 4px;
      cursor: pointer;
      transition: background 140ms ease, color 140ms ease;
    }
    .copy-btn:hover, .copy-btn.copied {
      background: var(--amber);
      color: #090908;
    }

    /* ── Hero Masthead ── */
    .mast {
      padding: clamp(32px, 5vw, 52px) 0 32px;
    }

    .mast-meta {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px 16px;
      margin-bottom: 14px;
    }

    .eyebrow {
      font: 600 11.5px/1.4 var(--mono);
      letter-spacing: 0.1em;
      text-transform: uppercase;
      color: var(--ice);
    }

    .sync-stamp {
      font: 600 11px/1.4 var(--mono);
      letter-spacing: 0.05em;
      text-transform: uppercase;
      color: var(--dim);
    }

    h1 {
      margin: 0 0 18px;
      font-size: clamp(36px, 6.5vw, 72px);
      font-weight: 750;
      line-height: 0.98;
      letter-spacing: -0.055em;
      color: var(--ink);
    }
    h1 .after { color: var(--amber); }
    h1 .arrow { color: var(--ice); font-weight: 600; }
    h1 .nowrap { white-space: nowrap; }

    .deck {
      margin: 0 0 22px;
      max-width: 74ch;
      font-size: clamp(15px, 1.55vw, 17px);
      line-height: 1.6;
      color: var(--dim);
    }
    .deck strong { color: var(--ink); font-weight: 600; }

    .dateline {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px 0;
      font: 600 11.5px/1.4 var(--mono);
      letter-spacing: 0.04em;
      color: var(--ink);
    }
    .dateline span {
      padding-right: 12px;
    }
    .dateline span + span {
      border-left: 1px solid var(--edge);
      padding-left: 12px;
    }
    .dateline .hl { color: var(--amber); }

    /* ── 4-Column Hero Stat Strip ── */
    .hero-stats {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      margin: 0;
      padding: 22px 0;
      border-top: 1px solid var(--edge);
      border-bottom: 1px solid var(--edge);
      gap: 18px 0;
    }
    .hero-stat {
      padding-right: 18px;
    }
    .hero-stat + .hero-stat {
      border-left: 1px solid var(--edge);
      padding-left: clamp(16px, 2.2vw, 28px);
    }
    .hero-num {
      font-size: clamp(28px, 3.8vw, 44px);
      font-weight: 750;
      line-height: 1.02;
      letter-spacing: -0.048em;
      color: var(--amber);
    }
    .hero-stat.accent-ice .hero-num { color: var(--ice); }
    .hero-stat.accent-ink .hero-num { color: var(--ink); }
    .hero-lbl {
      margin: 7px 0 0;
      font: 600 11.5px/1.45 var(--mono);
      color: var(--dim);
      letter-spacing: 0.02em;
    }
    .hero-lbl b { color: var(--ink); font-weight: 600; }

    /* ── Section Rhythm ── */
    section.block {
      padding: 36px 0 38px;
      border-top: 1px solid var(--edge);
    }
    section.block.no-top {
      border-top: none;
    }

    .flexhead {
      display: flex;
      justify-content: space-between;
      align-items: flex-end;
      flex-wrap: wrap;
      gap: 14px 20px;
      margin-bottom: 12px;
    }

    h2 {
      margin: 0;
      font-size: clamp(23px, 3.2vw, 34px);
      font-weight: 700;
      line-height: 1.08;
      letter-spacing: -0.042em;
      color: var(--ink);
    }

    .section-lead {
      margin: 0 0 18px;
      max-width: 78ch;
      font-size: 14.5px;
      line-height: 1.6;
      color: var(--dim);
    }
    .section-lead b { color: var(--amber); font-weight: 600; }

    /* ── Segmented Toggle (.mode) ── */
    .mode {
      display: inline-flex;
      align-items: center;
      gap: 2px;
      padding: 3px;
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 6px;
    }
    .mode label {
      position: relative;
      cursor: pointer;
      padding: 7px 13px;
      border-radius: 4px;
      font: 600 12px/1.2 var(--mono);
      letter-spacing: 0.02em;
      color: var(--dim);
      transition: background 150ms ease, color 150ms ease;
      user-select: none;
    }
    .mode input {
      position: absolute;
      inset: 0;
      margin: 0;
      opacity: 0;
      cursor: pointer;
    }
    .mode label:has(:checked),
    .mode label.is-checked {
      background: var(--amber);
      color: #090908;
    }
    .mode label:focus-within {
      outline: 2px solid var(--ice);
      outline-offset: 1px;
    }

    /* ── Dumbbell Chart (Interactive Watts ⇄ Hours) ── */
    #workloads {
      --ref-x: 29.88%;
    }
    #workloads:has(#unit-hours:checked),
    #workloads.is-hours {
      --ref-x: 52.10%;
    }
    #workloads:not(:has(#unit-hours:checked)):not(.is-hours) .u-h { display: none; }
    #workloads:has(#unit-hours:checked) .u-w,
    #workloads.is-hours .u-w { display: none; }

    .db-box {
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 6px;
      padding: 18px 22px 16px;
    }

    .db-box-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px 18px;
      padding-bottom: 14px;
      border-bottom: 1px solid var(--edge-soft);
    }

    .db-box-sub {
      font: 600 11.5px/1.4 var(--mono);
      letter-spacing: 0.04em;
      color: var(--dim);
    }
    .db-box-sub strong { color: var(--ink); }

    .legend {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px 18px;
      font: 600 11px/1.4 var(--mono);
      color: var(--dim);
    }
    .legend span {
      display: inline-flex;
      align-items: center;
      gap: 7px;
    }
    .dot-swatch {
      display: inline-block;
      width: 9px;
      height: 9px;
      border-radius: 50%;
    }
    .dot-swatch.before {
      background: var(--bg);
      border: 2px solid var(--ice);
    }
    .dot-swatch.after {
      background: var(--amber);
    }
    .ref-swatch {
      display: inline-block;
      width: 0;
      height: 11px;
      border-left: 1.5px dashed var(--ice);
    }

    .db-grid-cols {
      display: grid;
      grid-template-columns: 16.5em 1fr 16em;
      align-items: center;
      gap: 16px;
    }

    .db-ref-bar {
      padding: 10px 0 4px;
      font: 600 10.5px/1.2 var(--mono);
      color: var(--ice);
    }
    .db-ref-slot {
      position: relative;
      height: 18px;
    }
    .db-ref-tag {
      position: absolute;
      left: var(--ref-x);
      top: 0;
      transform: translateX(-50%);
      white-space: nowrap;
      padding: 2px 6px;
      border-radius: 3px;
      background: rgba(107, 214, 207, 0.11);
      border: 1px solid rgba(107, 214, 207, 0.35);
      transition: left 340ms cubic-bezier(0.22, 1, 0.36, 1);
    }

    .db-row {
      --dot-b: var(--w-b);
      --dot-a: var(--w-a);
      --stem-l: var(--w-l);
      --stem-w: var(--w-w);
      padding: 12px 0;
      border-top: 1px solid var(--edge-soft);
    }
    .db-row:first-of-type { border-top: none; }

    #workloads:has(#unit-hours:checked) .db-row,
    #workloads.is-hours .db-row {
      --dot-b: var(--h-b);
      --dot-a: var(--h-a);
      --stem-l: var(--h-l);
      --stem-w: var(--h-w);
    }

    .db-name strong {
      display: block;
      font-size: 14px;
      font-weight: 650;
      color: var(--ink);
      letter-spacing: -0.01em;
    }
    .db-name small {
      display: block;
      margin-top: 2px;
      font: 500 11px/1.35 var(--mono);
      color: var(--dim);
    }

    .db-track {
      position: relative;
      align-self: stretch;
      min-height: 36px;
      display: flex;
      align-items: center;
      background: repeating-linear-gradient(
        to right,
        rgba(42, 36, 26, 0.75) 0 1px,
        transparent 1px 25%
      );
      border-right: 1px solid rgba(42, 36, 26, 0.75);
    }
    .db-rail {
      position: absolute;
      left: 0;
      right: 0;
      height: 2px;
      background: var(--edge);
    }
    .db-ref {
      position: absolute;
      top: -13px;
      bottom: -13px;
      left: var(--ref-x);
      width: 0;
      border-left: 1.5px dashed rgba(107, 214, 207, 0.62);
      pointer-events: none;
      z-index: 1;
      transition: left 340ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    .db-row:first-of-type .db-ref { top: -8px; }
    .db-row:last-of-type .db-ref { bottom: -12px; }
    .db-stem {
      position: absolute;
      left: var(--stem-l);
      width: var(--stem-w);
      height: 3.5px;
      background: var(--amber);
      border-radius: 2px;
      z-index: 2;
      transition: left 340ms cubic-bezier(0.22, 1, 0.36, 1), width 340ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    .db-dot {
      position: absolute;
      top: 50%;
      transform: translate(-50%, -50%);
      border-radius: 50%;
      transition: left 340ms cubic-bezier(0.22, 1, 0.36, 1);
    }
    .db-dot.before {
      left: var(--dot-b);
      width: 10px;
      height: 10px;
      background: var(--surface);
      border: 2px solid var(--ice);
      z-index: 3;
    }
    .db-dot.after {
      left: var(--dot-a);
      width: 11px;
      height: 11px;
      background: var(--amber);
      box-shadow: 0 0 0 2.5px var(--surface);
      z-index: 4;
    }

    .db-val {
      text-align: right;
      white-space: nowrap;
      font: 600 12.5px/1.4 var(--mono);
      color: var(--dim);
    }
    .db-val .before-v { color: var(--ice); }
    .db-val b { color: var(--amber); font-weight: 700; }
    .db-val .save {
      display: inline-block;
      min-width: 4.4em;
      margin-left: 6px;
      padding: 1px 5px;
      border-radius: 3px;
      background: var(--amber-soft);
      color: var(--amber);
      font-size: 11px;
      text-align: center;
    }

    .db-axis {
      padding-top: 8px;
      border-top: 1px solid var(--edge-soft);
      font: 600 10.5px/1.3 var(--mono);
      color: var(--dim);
    }
    .db-axis-ticks {
      position: relative;
      height: 16px;
    }
    .db-axis-ticks span {
      position: absolute;
      transform: translateX(-50%);
      white-space: nowrap;
    }
    .db-axis-ticks span:first-child { transform: none; }
    .db-axis-ticks span:last-child { transform: translateX(-100%); }

    /* ── SMC Power Rail Anatomy ── */
    #rails:not(:has(#rail-delta:checked)):not(.is-delta) .r-d { display: none; }
    #rails:has(#rail-delta:checked) .r-a,
    #rails.is-delta .r-a { display: none; }

    .rail-box {
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 6px;
      padding: 20px 22px 16px;
      margin-bottom: 18px;
    }

    .rail-row {
      display: grid;
      grid-template-columns: 14.5em 1fr 7.8em;
      align-items: center;
      gap: 14px;
      padding: 10px 0;
    }
    .rail-row + .rail-row {
      border-top: 1px solid var(--edge-soft);
    }

    .rail-label strong {
      display: block;
      font-size: 13.5px;
      color: var(--ink);
    }
    .rail-label small {
      display: block;
      font: 500 11px/1.35 var(--mono);
      color: var(--dim);
      margin-top: 2px;
    }

    .rail-track {
      position: relative;
      height: 22px;
      display: flex;
      align-items: stretch;
      background: repeating-linear-gradient(
        to right,
        rgba(42, 36, 26, 0.7) 0 1px,
        transparent 1px 33.333%
      );
      border-right: 1px solid rgba(42, 36, 26, 0.7);
      border-radius: 2px;
      overflow: hidden;
    }

    .rail-seg {
      height: 100%;
      width: var(--w);
      position: relative;
      display: flex;
      align-items: center;
      justify-content: center;
      overflow: hidden;
      cursor: pointer;
      border-right: 1px solid var(--bg);
      font: 700 10px/1 var(--mono);
      color: #090908;
      letter-spacing: -0.02em;
      user-select: none;
      transition: opacity 150ms ease, filter 150ms ease;
    }
    .rail-seg.c-panel { color: var(--ink); }
    .rail-seg:last-child { border-right: none; }
    .rail-seg.c-psvr { background: #ffaa00; }
    .rail-seg.c-soc { background: #a86b14; }
    .rail-seg.c-dram { background: #6bd6cf; }
    .rail-seg.c-panel { background: #316466; }
    .rail-seg.c-pdbr { background: #d4c5ab; }
    .rail-seg.c-aux { background: #665d4f; }

    .rail-box[data-active-rail] .rail-seg { opacity: 0.28; }
    .rail-box[data-active-rail="psvr"] .rail-seg.c-psvr,
    .rail-box[data-active-rail="soc"] .rail-seg.c-soc,
    .rail-box[data-active-rail="dram"] .rail-seg.c-dram,
    .rail-box[data-active-rail="panel"] .rail-seg.c-panel,
    .rail-box[data-active-rail="pdbr"] .rail-seg.c-pdbr,
    .rail-box[data-active-rail="aux"] .rail-seg.c-aux {
      opacity: 1;
      filter: brightness(1.12);
    }

    .rail-total {
      text-align: right;
      font: 700 13px/1.3 var(--mono);
      color: var(--amber);
      white-space: nowrap;
    }
    .rail-total small {
      display: block;
      font: 500 10.5px/1.3 var(--mono);
      color: var(--dim);
    }

    .rail-scale {
      display: grid;
      grid-template-columns: 14.5em 1fr 7.8em;
      gap: 14px;
      padding-top: 6px;
      font: 600 10.5px/1.2 var(--mono);
      color: var(--dim);
    }
    .rail-scale-ticks {
      position: relative;
      height: 14px;
    }
    .rail-scale-ticks span {
      position: absolute;
      transform: translateX(-50%);
    }
    .rail-scale-ticks span:first-child { transform: none; }
    .rail-scale-ticks span:last-child { transform: translateX(-100%); }

    .rail-legend {
      display: flex;
      flex-wrap: wrap;
      gap: 6px 12px;
      margin-top: 14px;
      padding-top: 12px;
      border-top: 1px solid var(--edge-soft);
    }
    .rail-chip {
      display: inline-flex;
      align-items: center;
      gap: 7px;
      padding: 4px 8px;
      border-radius: 4px;
      border: 1px solid transparent;
      background: transparent;
      color: var(--dim);
      font: 600 11px/1.3 var(--mono);
      cursor: pointer;
      transition: border-color 140ms ease, color 140ms ease, background 140ms ease;
    }
    .rail-chip:hover, .rail-chip.active {
      border-color: var(--edge);
      background: var(--surface-hi);
      color: var(--ink);
    }
    .swatch {
      display: inline-block;
      width: 10px;
      height: 10px;
      border-radius: 2px;
    }

    .rail-readout {
      margin-top: 10px;
      padding: 9px 12px;
      border-left: 2px solid var(--amber);
      background: rgba(9, 9, 8, 0.55);
      font: 500 12px/1.5 var(--mono);
      color: var(--ink);
    }
    .rail-readout span { color: var(--dim); }

    .table-wrap { overflow-x: auto; }
    table.rail-table {
      width: 100%;
      border-collapse: collapse;
      font-size: 13px;
    }
    .rail-table th, .rail-table td {
      padding: 10px 8px;
      border-bottom: 1px solid var(--edge);
      text-align: right;
      white-space: nowrap;
    }
    .rail-table th:first-child, .rail-table td:first-child,
    .rail-table th:nth-child(2), .rail-table td:nth-child(2) {
      text-align: left;
    }
    .rail-table th {
      font: 600 11px/1.3 var(--mono);
      letter-spacing: 0.06em;
      text-transform: uppercase;
      color: var(--ice);
    }
    .rail-table td:first-child {
      font: 700 12.5px/1.3 var(--mono);
      color: var(--ink);
    }
    .rail-table td:nth-child(2) {
      color: var(--dim);
      white-space: normal;
      min-width: 14em;
    }
    .rail-table td:nth-child(n+3) {
      font: 600 12.5px/1.3 var(--mono);
      color: var(--ink);
    }
    .rail-table tr.nested td:first-child {
      padding-left: 20px;
      color: var(--dim);
      font-weight: 600;
    }
    .rail-table tr.hi td { background: rgba(255, 170, 0, 0.045); }
    .rail-table .win { color: var(--amber); font-weight: 700; }
    .rail-table .cool { color: var(--ice); }
    .rail-table .muted { color: var(--dim); }

    .chart-note {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 24px;
      margin-top: 18px;
      padding-top: 18px;
      border-top: 1px solid var(--edge);
    }
    .chart-note h3 {
      margin: 0 0 6px;
      font: 700 13.5px/1.35 var(--mono);
      color: var(--amber);
      letter-spacing: 0.01em;
    }
    .chart-note p {
      margin: 0;
      font-size: 13.5px;
      line-height: 1.6;
      color: var(--dim);
    }
    .chart-note strong { color: var(--ink); }

    /* ── 2x2 Engineering Deep-Dive Grid ── */
    .grid {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 14px;
    }

    .panel {
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 6px;
      padding: 18px 20px 18px;
      display: flex;
      flex-direction: column;
    }
    .panel-head {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 6px 12px;
      padding-bottom: 10px;
      border-bottom: 1px solid var(--edge-soft);
    }
    .panel-title {
      font-size: 16px;
      font-weight: 700;
      letter-spacing: -0.02em;
      color: var(--ink);
    }
    .panel-scope {
      font: 600 11px/1.3 var(--mono);
      color: var(--amber);
      letter-spacing: 0.03em;
    }

    .card-db {
      margin: 12px 0 12px;
      padding: 8px 0;
      border-bottom: 1px solid var(--edge-soft);
    }
    .micro-row {
      display: grid;
      grid-template-columns: 8.6em 1fr 10.6em;
      align-items: center;
      gap: 10px;
      margin: 6px 0;
    }
    .micro-name {
      font: 600 10.8px/1.3 var(--mono);
      color: var(--dim);
      white-space: nowrap;
    }
    .micro-track {
      position: relative;
      height: 14px;
      display: flex;
      align-items: center;
    }
    .micro-rail {
      position: absolute;
      left: 0;
      right: 0;
      height: 2px;
      background: var(--edge);
    }
    .micro-stem {
      position: absolute;
      left: var(--l);
      width: var(--w);
      height: 3px;
      background: var(--amber);
      border-radius: 2px;
    }
    .micro-dot {
      position: absolute;
      top: 50%;
      transform: translate(-50%, -50%);
      border-radius: 50%;
    }
    .micro-dot.before {
      left: var(--b);
      width: 8px;
      height: 8px;
      background: var(--surface);
      border: 2px solid var(--ice);
      z-index: 2;
    }
    .micro-dot.after {
      left: var(--a);
      width: 9px;
      height: 9px;
      background: var(--amber);
      box-shadow: 0 0 0 2px var(--surface);
      z-index: 3;
    }
    .micro-row.is-parity .micro-dot.before {
      width: 15px;
      height: 15px;
      background: transparent;
      border: 1.5px solid var(--ice);
    }
    .micro-val {
      text-align: right;
      white-space: nowrap;
      font: 600 11px/1.3 var(--mono);
      color: var(--dim);
    }
    .micro-val .before-v { color: var(--ice); }
    .micro-val b { color: var(--amber); }

    .panel ul {
      margin: 2px 0 0;
      padding-left: 16px;
      font-size: 13.2px;
      line-height: 1.56;
      color: var(--dim);
    }
    .panel li { margin: 5px 0; }
    .panel li strong { color: var(--ink); font-weight: 600; }

    /* ── Collapsible Methodology Accordions ── */
    .method-list {
      margin-top: 8px;
    }
    details.method {
      border-top: 1px solid var(--edge);
    }
    details.method:last-child {
      border-bottom: 1px solid var(--edge);
    }
    details.method summary {
      list-style: none;
      cursor: pointer;
      display: flex;
      align-items: center;
      gap: 14px;
      padding: 15px 0;
      font-size: 15.5px;
      font-weight: 650;
      letter-spacing: -0.015em;
      color: var(--ink);
      transition: color 140ms ease;
    }
    details.method summary::-webkit-details-marker { display: none; }
    details.method summary::after {
      content: "+";
      margin-left: auto;
      font: 600 18px/1 var(--mono);
      color: var(--amber);
    }
    details.method[open] summary::after { content: "−"; }
    details.method summary:hover { color: var(--amber); }
    details.method .m-tag {
      font: 600 10.5px/1.2 var(--mono);
      letter-spacing: 0.08em;
      text-transform: uppercase;
      color: var(--ice);
    }
    details.method .m-body {
      padding: 0 0 18px;
      max-width: 82ch;
      font-size: 14px;
      line-height: 1.62;
      color: var(--dim);
    }
    details.method .m-body p { margin: 0 0 10px; }
    details.method .m-body p:last-child { margin-bottom: 0; }
    details.method .m-body strong { color: var(--ink); }

    /* ── Live Public Engineering Ledger ── */
    .ledger-tally {
      font: 600 11.5px/1.4 var(--mono);
      color: var(--dim);
      letter-spacing: 0.03em;
    }
    .ledger-tally b { color: var(--amber); }

    .ledger-controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 8px 10px;
      padding: 12px 0 14px;
      border-bottom: 1px solid var(--edge);
    }

    .filter-group {
      display: flex;
      flex-wrap: wrap;
      gap: 5px;
    }

    .filter-btn {
      font: 600 11.5px/1.2 var(--mono);
      padding: 6px 10px;
      border: 1px solid var(--edge);
      border-radius: 4px;
      background: var(--surface);
      color: var(--dim);
      cursor: pointer;
      transition: border-color 140ms ease, color 140ms ease, background 140ms ease;
    }
    .filter-btn:hover {
      border-color: var(--amber);
      color: var(--amber);
    }
    .filter-btn.active {
      border-color: var(--amber);
      background: var(--amber);
      color: #090908;
    }

    .ledger-search {
      flex: 1 1 210px;
      min-width: 170px;
      max-width: 300px;
      margin-left: auto;
      padding: 6px 10px;
      font: 500 12px/1.3 var(--mono);
      background: var(--surface);
      color: var(--ink);
      border: 1px solid var(--edge);
      border-radius: 4px;
    }
    .ledger-search::placeholder { color: var(--dim); }
    .ledger-search:focus {
      outline: none;
      border-color: var(--amber);
    }

    .count-note {
      font: 600 11px/1.3 var(--mono);
      color: var(--dim);
      white-space: nowrap;
    }

    .ledger {
      display: flex;
      flex-direction: column;
    }

    .ledger-row {
      display: grid;
      grid-template-columns: 88px 1fr 84px;
      align-items: start;
      gap: 12px;
      padding: 11px 8px;
      border-bottom: 1px solid var(--edge-soft);
      transition: background 120ms ease;
    }
    .ledger-row:hover { background: var(--surface); }
    .ledger-row.is-milestone {
      border-left: 2px solid var(--amber);
      padding-left: 10px;
      background: rgba(255, 170, 0, 0.03);
    }
    .ledger-row.is-milestone:hover {
      background: rgba(255, 170, 0, 0.065);
    }

    .pill {
      display: inline-block;
      font: 700 10px/1.2 var(--mono);
      letter-spacing: 0.06em;
      padding: 3px 6px;
      border-radius: 3px;
      border: 1px solid transparent;
      text-align: center;
      min-width: 74px;
    }
    .pill-milestone {
      background: var(--amber);
      color: #090908;
      border-color: var(--amber);
    }
    .pill-merged {
      background: var(--amber-soft);
      color: var(--amber);
      border-color: rgba(255, 170, 0, 0.45);
    }
    .pill-open {
      background: var(--ice-soft);
      color: var(--ice);
      border-color: rgba(107, 214, 207, 0.45);
    }
    .pill-draft, .pill-closed {
      background: transparent;
      color: var(--dim);
      border-color: var(--edge);
    }

    .ledger-main { min-width: 0; }
    .ledger-head {
      display: flex;
      flex-wrap: wrap;
      align-items: baseline;
      gap: 4px 10px;
      line-height: 1.35;
    }
    .ledger-repo {
      font: 600 11.5px/1.3 var(--mono);
      color: var(--amber);
      white-space: nowrap;
    }
    .ledger-title {
      font-size: 14px;
      font-weight: 600;
      color: var(--ink);
      overflow-wrap: anywhere;
    }
    .ledger-title:hover { color: var(--amber); }

    .ledger-summary {
      margin: 3px 0 0;
      font-size: 12.6px;
      line-height: 1.45;
      color: var(--dim);
      overflow: hidden;
      text-overflow: ellipsis;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
    }

    .ledger-details {
      margin: 6px 0 2px;
      padding: 0;
      list-style: none;
      display: grid;
      gap: 3px;
      font: 500 11.2px/1.48 var(--mono);
      color: var(--ink);
    }
    .ledger-details li::before {
      content: "› ";
      color: var(--amber);
      font-weight: 700;
    }

    .ledger-date {
      text-align: right;
      font: 600 11.5px/1.4 var(--mono);
      color: var(--dim);
      white-space: nowrap;
      padding-top: 2px;
    }

    .ledger-empty {
      padding: 28px 12px;
      text-align: center;
      font: 600 12.5px/1.5 var(--mono);
      color: var(--dim);
      border-bottom: 1px solid var(--edge);
    }

    .hidden { display: none !important; }

    /* ── Footer ── */
    footer {
      margin-top: 32px;
      padding-top: 16px;
      border-top: 1px solid var(--edge);
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px 18px;
      font: 600 11.5px/1.5 var(--mono);
      color: var(--dim);
    }
    footer a { color: var(--dim); }
    footer a:hover { color: var(--amber); }

    /* ── Responsive ── */
    @media (max-width: 900px) {
      .db-grid-cols { grid-template-columns: 13.5em 1fr 13.5em; gap: 12px; }
      .rail-row, .rail-scale { grid-template-columns: 11.5em 1fr 6.6em; gap: 10px; }
      .chart-note { grid-template-columns: 1fr; gap: 16px; }
    }

    @media (max-width: 760px) {
      .hero-stats {
        grid-template-columns: repeat(2, minmax(0, 1fr));
        gap: 18px 0;
      }
      .hero-stat:nth-child(3) {
        border-left: none;
        padding-left: 0;
      }
      .hero-stat:nth-child(3), .hero-stat:nth-child(4) {
        border-top: 1px solid var(--edge);
        padding-top: 16px;
      }
      .grid { grid-template-columns: 1fr; }
      .ledger-search { max-width: none; margin-left: 0; width: 100%; }
    }

    @media (max-width: 640px) {
      .db-grid-cols { grid-template-columns: 1fr auto; gap: 6px 10px; }
      .db-row .db-track { grid-column: 1 / -1; grid-row: 2; }
      .db-row .db-val { grid-column: 2; grid-row: 1; font-size: 11.5px; }
      .db-ref-bar { grid-template-columns: 1fr; }
      .db-ref-bar > span:first-child, .db-ref-bar > span:last-child { display: none; }
      .db-axis { grid-template-columns: 1fr; }
      .db-axis > span:first-child, .db-axis > span:last-child { display: none; }
      .rail-row { grid-template-columns: 1fr auto; gap: 6px 10px; }
      .rail-row .rail-track { grid-column: 1 / -1; grid-row: 2; }
      .rail-scale { display: none; }
      .micro-row { grid-template-columns: 7.4em 1fr 9.4em; gap: 7px; }
      .ledger-row { grid-template-columns: 76px 1fr; gap: 6px 10px; }
      .ledger-date { grid-column: 1; grid-row: 2; text-align: left; font-size: 10.5px; }
      .ledger-main { grid-column: 2; grid-row: 1 / span 2; }
      .dateline span + span { border-left: none; padding-left: 0; }
      .dateline { gap: 4px 12px; }
      .db-row .db-ref { top: -6px; bottom: -6px; }
    }
    @media (max-width: 480px) {
      h1 .nowrap { white-space: normal; }
    }
"""


HTML_JS = r"""
    (function () {
      var copyBtn = document.getElementById("copy-rss");
      if (copyBtn) {
        copyBtn.addEventListener("click", async function () {
          var url = copyBtn.getAttribute("data-url");
          try {
            await navigator.clipboard.writeText(url);
            copyBtn.textContent = "Copied RSS";
            copyBtn.classList.add("copied");
          } catch (_) {
            window.prompt("Copy RSS feed URL:", url);
          }
          window.setTimeout(function () {
            copyBtn.textContent = "Copy RSS";
            copyBtn.classList.remove("copied");
          }, 1800);
        });
      }

      /* Sync segmented radio toggles for browsers without :has() */
      function bindSegmented(sectionId, checkId, className) {
        var section = document.getElementById(sectionId);
        var target = document.getElementById(checkId);
        if (!section || !target) return;
        var radios = Array.from(section.querySelectorAll('.mode input[type="radio"]'));
        function sync() {
          section.classList.toggle(className, target.checked);
          radios.forEach(function (r) {
            if (r.parentElement) {
              r.parentElement.classList.toggle("is-checked", r.checked);
            }
          });
        }
        radios.forEach(function (r) { r.addEventListener("change", sync); });
        sync();
      }
      bindSegmented("workloads", "unit-hours", "is-hours");
      bindSegmented("rails", "rail-delta", "is-delta");

      /* Interactive SMC rail inspector */
      var railBox = document.getElementById("rail-box");
      var railReadout = document.getElementById("rail-readout");
      if (railBox && railReadout) {
        var railNotes = {
          psvr: "PSVR (GPU / P-cluster / Fabric, nested in PHPC) — Static Idle: 0.73 W · mpv underlay: 0.77 W (+0.04 W vs +1.93 W composited) · 120fps Scroll: 2.72 W (+1.99 W).",
          soc: "PHPC non-PSVR (E-cores / DCP / AVD / SLC) — Static Idle: 0.40 W · mpv underlay: 0.49 W (+0.09 W for AVD decode) · 120fps Scroll: 0.72 W (+0.32 W).",
          dram: "PPMC + PPSC (24-ch LPDDR5X DRAM, nested in PMVC) — Static Idle: 0.54 W (DCS 0) · mpv underlay: 0.67 W (+0.13 W) · 120fps Scroll: 1.18 W (+0.64 W).",
          panel: "PMVC Panel TCON & 3.8V Board (PMVC minus DRAM) — Static Idle: 0.73 W (24 Hz idle_cache) · mpv underlay: 0.91 W (60 Hz scanout) · 120fps Scroll: 1.98 W (120 Hz scanout).",
          pdbr: "PDBR (3456x2234 Mini-LED Backlight @ bl=30/1000) — Static Idle: 0.36 W (dark desktop) · mpv underlay: 0.57 W · 120fps Scroll: 0.65 W (bright page zones).",
          aux: "P5SR (5V Aux / USB / Keyboard @ kbd=0) — Static Idle: 0.09 W · mpv underlay: 0.09 W · 120fps Scroll: 0.15 W."
        };
        var defaultMsg = railReadout.innerHTML;
        var chips = Array.from(railBox.querySelectorAll(".rail-chip"));
        var segs = Array.from(railBox.querySelectorAll(".rail-seg"));
        var pinned = null;

        function setRail(key) {
          if (!key || !railNotes[key]) {
            railBox.removeAttribute("data-active-rail");
            chips.forEach(function (c) { c.classList.remove("active"); });
            railReadout.innerHTML = defaultMsg;
            return;
          }
          railBox.setAttribute("data-active-rail", key);
          chips.forEach(function (c) {
            c.classList.toggle("active", c.getAttribute("data-rail") === key);
          });
          railReadout.textContent = railNotes[key];
        }

        chips.forEach(function (chip) {
          var key = chip.getAttribute("data-rail");
          chip.addEventListener("mouseenter", function () { if (!pinned) setRail(key); });
          chip.addEventListener("mouseleave", function () { if (!pinned) setRail(null); });
          chip.addEventListener("focus", function () { if (!pinned) setRail(key); });
          chip.addEventListener("blur", function () { if (!pinned) setRail(null); });
          chip.addEventListener("click", function () {
            pinned = pinned === key ? null : key;
            setRail(pinned);
          });
        });

        segs.forEach(function (seg) {
          var key = seg.getAttribute("data-rail");
          seg.addEventListener("mouseenter", function () { if (!pinned) setRail(key); });
          seg.addEventListener("mouseleave", function () { if (!pinned) setRail(null); });
          seg.addEventListener("click", function () {
            pinned = pinned === key ? null : key;
            setRail(pinned);
          });
        });
      }

      /* Live Public Engineering Ledger filtering + search */
      var buttons = Array.from(document.querySelectorAll(".filter-btn"));
      var rows = Array.from(document.querySelectorAll("#feed .ledger-row"));
      var searchInput = document.getElementById("feed-search");
      var countEl = document.getElementById("visible-count");
      var emptyEl = document.getElementById("ledger-empty");
      var total = rows.length;
      var activeFilter = "all";

      function applyLedgerFilters() {
        var q = searchInput ? searchInput.value.trim().toLowerCase() : "";
        var shown = 0;
        rows.forEach(function (row) {
          var tags = (row.getAttribute("data-tags") || "").split(/\s+/);
          var hay = row.getAttribute("data-search") || "";
          var matchTag = activeFilter === "all" || tags.includes(activeFilter);
          var matchQuery = !q || hay.indexOf(q) !== -1;
          var visible = matchTag && matchQuery;
          row.classList.toggle("hidden", !visible);
          if (visible) shown += 1;
        });
        if (countEl) {
          countEl.textContent = "Showing " + shown + " of " + total;
        }
        if (emptyEl) {
          emptyEl.classList.toggle("hidden", shown !== 0);
        }
      }

      buttons.forEach(function (btn) {
        btn.addEventListener("click", function () {
          activeFilter = btn.getAttribute("data-filter") || "all";
          buttons.forEach(function (b) { b.classList.remove("active"); });
          btn.classList.add("active");
          applyLedgerFilters();
        });
      });

      if (searchInput) {
        searchInput.addEventListener("input", applyLedgerFilters);
      }
    })();
"""


REPORT_BODY = """
    <section class="mast" aria-label="Report summary">
      <div class="mast-meta">
        <span class="eyebrow">Real-Silicon Power Efficiency Report · Public Telemetry</span>
        <span class="sync-stamp">Synced __UPDATED_STR__</span>
      </div>
      <h1>M4 Max on Linux: <span class="nowrap">15.5 W <span class="arrow">→</span> <span class="after">2.54 W</span></span></h1>
      <p class="deck">
        End-to-end power engineering across <strong>Linux 7.3</strong>, <code>drm/apple</code>, <code>drm/aurora</code>,
        <strong>Mesa</strong>, and <strong>Hyprland</strong> on a 16-inch Apple M4 Max. Static desktop idle now lands
        within <strong>~100 mW</strong> of the lit mini-LED hardware floor (<strong>-47%</strong> under macOS), zero-GPU
        hardware underlay slashes windowed 1080p60 playback by <strong>-64%</strong>, and continuous 120fps scrolling
        drops <strong>-60%</strong> — with zero peak 3D throughput regression.
      </p>
      <div class="dateline" aria-label="Hardware test parameters">
        <span>Apple M4 Max (J616C · T6041)</span>
        <span>Linux 7.3</span>
        <span>Balanced · bl=30/1000</span>
        <span>99.6 Wh Battery</span>
        <span class="hl">0% FPS Loss</span>
      </div>
    </section>

    <div class="hero-stats" role="list" aria-label="Headline measurements">
      <div class="hero-stat" role="listitem">
        <div class="hero-num">2.54 W</div>
        <div class="hero-lbl"><b>Static Idle min</b> · -47% vs macOS 4.78 W</div>
      </div>
      <div class="hero-stat accent-ice" role="listitem">
        <div class="hero-num">39.0 h</div>
        <div class="hero-lbl"><b>Idle Battery Runtime</b> · 99.6 Wh</div>
      </div>
      <div class="hero-stat" role="listitem">
        <div class="hero-num">-60%</div>
        <div class="hero-lbl"><b>120fps Scroll</b> · 15.5 W → 6.2 W</div>
      </div>
      <div class="hero-stat accent-ink" role="listitem">
        <div class="hero-num">4962</div>
        <div class="hero-lbl"><b>glmark2-wayland Score</b> · 0 GPU Faults</div>
      </div>
    </div>

    <section class="block no-top" id="workloads" aria-labelledby="h-workloads">
      <div class="flexhead">
        <h2 id="h-workloads">Before → After Workload Power</h2>
        <div class="mode" role="radiogroup" aria-label="Switch chart units">
          <label class="is-checked"><input type="radio" name="unit" id="unit-watts" checked>Watts (W)</label>
          <label><input type="radio" name="unit" id="unit-hours">Battery Hours</label>
        </div>
      </div>
      <p class="section-lead">
        Same-machine J616C battery telemetry at <code>bl=30/1000</code>, keyboard backlight off, <code>Balanced</code>
        profile on a <code>99.6 Wh</code> pack. Toggle between <b>Watts</b> and projected <b>Battery Runtime</b> — every
        dumbbell and the dashed macOS idle reference line rescale live.
      </p>

      <div class="db-box">
        <div class="db-box-head">
          <div class="db-box-sub">
            <span class="u-w"><strong>Power Draw (W)</strong> · lower is better · 0–16 W scale</span>
            <span class="u-h"><strong>Projected Runtime (h)</strong> · higher is better · 0–40 h on 99.6 Wh</span>
          </div>
          <div class="legend" aria-label="Chart legend">
            <span><i class="dot-swatch before"></i>Before</span>
            <span><i class="dot-swatch after"></i>After (Linux Now)</span>
            <span><i class="ref-swatch"></i>macOS Idle Ref (<span class="u-w">4.78 W</span><span class="u-h">20.8 h</span>)</span>
          </div>
        </div>

        <div class="db-grid-cols db-ref-bar" aria-hidden="true">
          <span></span>
          <div class="db-ref-slot">
            <span class="db-ref-tag"><span class="u-w">macOS 4.78 W</span><span class="u-h">macOS 20.8 h</span></span>
          </div>
          <span></span>
        </div>

        <div class="db-row db-grid-cols" style="--w-b:21.81%;--w-a:16.00%;--w-l:16.00%;--w-w:5.81%;--h-b:71.25%;--h-a:97.25%;--h-l:71.25%;--h-w:26.00%">
          <div class="db-name">
            <strong>Static Idle (bl=30)</strong>
            <small>min 2.54 W · -47% vs macOS 4.78 W</small>
          </div>
          <div class="db-track" aria-hidden="true">
            <i class="db-rail"></i><i class="db-ref"></i><i class="db-stem"></i>
            <i class="db-dot before"></i><i class="db-dot after"></i>
          </div>
          <div class="db-val">
            <span class="u-w"><span class="before-v">3.49</span> → <b>2.56 W</b><span class="save">-27%</span></span>
            <span class="u-h"><span class="before-v">28.5</span> → <b>38.9 h</b><span class="save">+10.4 h</span></span>
          </div>
        </div>

        <div class="db-row db-grid-cols" style="--w-b:55.19%;--w-a:20.06%;--w-l:20.06%;--w-w:35.13%;--h-b:28.25%;--h-a:77.50%;--h-l:28.25%;--h-w:49.25%">
          <div class="db-name">
            <strong>Windowed mpv 1080p60</strong>
            <small>plane[45] HW underlay · 0.9 GPU IRQ/s</small>
          </div>
          <div class="db-track" aria-hidden="true">
            <i class="db-rail"></i><i class="db-ref"></i><i class="db-stem"></i>
            <i class="db-dot before"></i><i class="db-dot after"></i>
          </div>
          <div class="db-val">
            <span class="u-w"><span class="before-v">8.83</span> → <b>3.21 W</b><span class="save">-64%</span></span>
            <span class="u-h"><span class="before-v">11.3</span> → <b>31.0 h</b><span class="save">+19.7 h</span></span>
          </div>
        </div>

        <div class="db-row db-grid-cols" style="--w-b:53.13%;--w-a:24.31%;--w-l:24.31%;--w-w:28.82%;--h-b:29.25%;--h-a:64.00%;--h-l:29.25%;--h-w:34.75%">
          <div class="db-name">
            <strong>Browser Video 1080p60</strong>
            <small>Helium VA-API HW decode · min 3.76 W</small>
          </div>
          <div class="db-track" aria-hidden="true">
            <i class="db-rail"></i><i class="db-ref"></i><i class="db-stem"></i>
            <i class="db-dot before"></i><i class="db-dot after"></i>
          </div>
          <div class="db-val">
            <span class="u-w"><span class="before-v">8.50</span> → <b>3.89 W</b><span class="save">-54%</span></span>
            <span class="u-h"><span class="before-v">11.7</span> → <b>25.6 h</b><span class="save">+13.9 h</span></span>
          </div>
        </div>

        <div class="db-row db-grid-cols" style="--w-b:96.88%;--w-a:38.75%;--w-l:38.75%;--w-w:58.13%;--h-b:16.00%;--h-a:40.25%;--h-l:16.00%;--h-w:24.25%">
          <div class="db-name">
            <strong>120fps Nonstop Scroll</strong>
            <small>min 6.07 W · host_gpu 30‰ · DCS 0 / SOC 0</small>
          </div>
          <div class="db-track" aria-hidden="true">
            <i class="db-rail"></i><i class="db-ref"></i><i class="db-stem"></i>
            <i class="db-dot before"></i><i class="db-dot after"></i>
          </div>
          <div class="db-val">
            <span class="u-w"><span class="before-v">15.50</span> → <b>6.20 W</b><span class="save">-60%</span></span>
            <span class="u-h"><span class="before-v">6.4</span> → <b>16.1 h</b><span class="save">+9.7 h</span></span>
          </div>
        </div>

        <div class="db-grid-cols db-axis" aria-hidden="true">
          <span></span>
          <div class="db-axis-ticks">
            <span class="u-w" style="left:0%">0 W</span>
            <span class="u-w" style="left:25%">4 W</span>
            <span class="u-w" style="left:50%">8 W</span>
            <span class="u-w" style="left:75%">12 W</span>
            <span class="u-w" style="left:100%">16 W</span>
            <span class="u-h" style="left:0%">0 h</span>
            <span class="u-h" style="left:25%">10 h</span>
            <span class="u-h" style="left:50%">20 h</span>
            <span class="u-h" style="left:75%">30 h</span>
            <span class="u-h" style="left:100%">40 h</span>
          </div>
          <span></span>
        </div>
      </div>
    </section>

    <section class="block" id="rails" aria-labelledby="h-rails">
      <div class="flexhead">
        <h2 id="h-rails">SMC Power Rail Anatomy</h2>
        <div class="mode" role="radiogroup" aria-label="Switch rail table display">
          <label class="is-checked"><input type="radio" name="railmode" id="rail-abs" checked>Absolute (W)</label>
          <label><input type="radio" name="railmode" id="rail-delta">+Δ vs Idle</label>
        </div>
      </div>
      <p class="section-lead">
        Apple SMC rails on J616C are nested: <code>PSVR</code> (GPU/fabric) sits inside <code>PHPC</code> (SoC),
        and <code>PPMC+PPSC</code> (24-ch LPDDR5X) sits inside <code>PMVC</code> (3.8 V panel TCON + DRAM). Decomposing
        those non-overlapping slices exposes exactly where every watt goes — hover or click any rail to inspect.
      </p>

      <div class="rail-box" id="rail-box">
        <div class="rail-row">
          <div class="rail-label">
            <strong>Static Idle</strong>
            <small>PSTR 2.62 W · Batt 2.56 W</small>
          </div>
          <div class="rail-track" aria-label="Static Idle rail breakdown">
            <div class="rail-seg c-psvr" data-rail="psvr" style="--w:9.73%" title="PSVR GPU/Fabric: 0.73 W"></div>
            <div class="rail-seg c-soc" data-rail="soc" style="--w:5.33%" title="PHPC non-PSVR: 0.40 W"></div>
            <div class="rail-seg c-dram" data-rail="dram" style="--w:7.20%" title="PPMC+PPSC DRAM: 0.54 W"></div>
            <div class="rail-seg c-panel" data-rail="panel" style="--w:9.73%" title="PMVC Panel/3.8V: 0.73 W"></div>
            <div class="rail-seg c-pdbr" data-rail="pdbr" style="--w:4.80%" title="PDBR Backlight: 0.36 W"></div>
            <div class="rail-seg c-aux" data-rail="aux" style="--w:1.20%" title="P5SR 5V Aux: 0.09 W"></div>
          </div>
          <div class="rail-total">2.62 W<small>0.0 IRQ/s</small></div>
        </div>

        <div class="rail-row">
          <div class="rail-label">
            <strong>Windowed mpv 1080p60</strong>
            <small>Batt 3.21 W · PSTR 3.43 W</small>
          </div>
          <div class="rail-track" aria-label="mpv underlay rail breakdown">
            <div class="rail-seg c-psvr" data-rail="psvr" style="--w:10.27%" title="PSVR GPU/Fabric: 0.77 W (+0.04 W)"></div>
            <div class="rail-seg c-soc" data-rail="soc" style="--w:6.53%" title="PHPC non-PSVR: 0.49 W"></div>
            <div class="rail-seg c-dram" data-rail="dram" style="--w:8.93%" title="PPMC+PPSC DRAM: 0.67 W"></div>
            <div class="rail-seg c-panel" data-rail="panel" style="--w:12.13%" title="PMVC Panel/3.8V: 0.91 W"></div>
            <div class="rail-seg c-pdbr" data-rail="pdbr" style="--w:7.60%" title="PDBR Backlight: 0.57 W"></div>
            <div class="rail-seg c-aux" data-rail="aux" style="--w:1.20%" title="P5SR 5V Aux: 0.09 W"></div>
          </div>
          <div class="rail-total">3.21 W<small>0.9 IRQ/s</small></div>
        </div>

        <div class="rail-row">
          <div class="rail-label">
            <strong>120fps Nonstop Scroll</strong>
            <small>PSTR 6.20 W · min 6.07 W</small>
          </div>
          <div class="rail-track" aria-label="120fps scroll rail breakdown">
            <div class="rail-seg c-psvr" data-rail="psvr" style="--w:24.80%" title="PSVR GPU/Fabric: 1.86 W">1.86 W</div>
            <div class="rail-seg c-soc" data-rail="soc" style="--w:11.33%" title="PHPC non-PSVR: 0.85 W"></div>
            <div class="rail-seg c-dram" data-rail="dram" style="--w:16.13%" title="PPMC+PPSC DRAM: 1.21 W">1.21 W</div>
            <div class="rail-seg c-panel" data-rail="panel" style="--w:28.27%" title="PMVC Panel/3.8V: 2.12 W">2.12 W</div>
            <div class="rail-seg c-pdbr" data-rail="pdbr" style="--w:8.53%" title="PDBR Backlight: 0.64 W"></div>
            <div class="rail-seg c-aux" data-rail="aux" style="--w:4.53%" title="P5SR 5V Aux: 0.34 W"></div>
          </div>
          <div class="rail-total">6.20 W<small>484.0 IRQ/s</small></div>
        </div>

        <div class="rail-scale" aria-hidden="true">
          <span></span>
          <div class="rail-scale-ticks">
            <span style="left:0%">0 W</span>
            <span style="left:33.33%">2.5 W</span>
            <span style="left:66.67%">5.0 W</span>
            <span style="left:100%">7.5 W</span>
          </div>
          <span></span>
        </div>

        <div class="rail-legend" role="group" aria-label="Filter SMC rail highlight">
          <button class="rail-chip" type="button" data-rail="psvr"><i class="swatch" style="background:#ffaa00"></i>PSVR GPU/Fabric</button>
          <button class="rail-chip" type="button" data-rail="soc"><i class="swatch" style="background:#a86b14"></i>PHPC Other SoC</button>
          <button class="rail-chip" type="button" data-rail="dram"><i class="swatch" style="background:#6bd6cf"></i>PPMC+PPSC DRAM</button>
          <button class="rail-chip" type="button" data-rail="panel"><i class="swatch" style="background:#316466"></i>PMVC Panel/3.8V</button>
          <button class="rail-chip" type="button" data-rail="pdbr"><i class="swatch" style="background:#d4c5ab"></i>PDBR Backlight</button>
          <button class="rail-chip" type="button" data-rail="aux"><i class="swatch" style="background:#665d4f"></i>P5SR 5V Aux</button>
        </div>

        <div class="rail-readout" id="rail-readout">
          <span>Hover or click any segment above to isolate its rail across Static Idle, mpv underlay, and 120fps Scroll.</span>
        </div>
      </div>

      <div class="table-wrap">
        <table class="rail-table">
          <thead>
            <tr>
              <th>SMC Rail</th>
              <th>Hardware Domain (J616C)</th>
              <th>Static Idle</th>
              <th>mpv 1080p60</th>
              <th>Browser Video</th>
              <th>120fps Scroll</th>
            </tr>
          </thead>
          <tbody>
            <tr class="hi">
              <td>PSTR</td>
              <td>Total System Power (SMC board sensor)</td>
              <td><span class="r-a win">2.62 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a">3.43 W</span><span class="r-d">+0.81 W</span></td>
              <td><span class="r-a">3.81 W</span><span class="r-d">+1.19 W</span></td>
              <td><span class="r-a win">6.20 W</span><span class="r-d">+3.58 W</span></td>
            </tr>
            <tr>
              <td>Battery</td>
              <td>Pack discharge (<code>power_now</code>, 99.6 Wh)</td>
              <td><span class="r-a win">2.56 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a win">3.21 W</span><span class="r-d win">+0.65 W</span></td>
              <td><span class="r-a">3.89 W</span><span class="r-d">+1.33 W</span></td>
              <td><span class="r-a win">6.20 W</span><span class="r-d">+3.64 W</span></td>
            </tr>
            <tr>
              <td>PHPC</td>
              <td>SoC Package (contains <code>PSVR</code>)</td>
              <td><span class="r-a">1.13 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a">1.26 W</span><span class="r-d cool">+0.13 W</span></td>
              <td><span class="r-a">1.78 W</span><span class="r-d">+0.65 W</span></td>
              <td><span class="r-a">2.71 W</span><span class="r-d">+1.58 W</span></td>
            </tr>
            <tr class="nested">
              <td>↳ PSVR</td>
              <td>GPU / P-cluster / Fabric (nested in <code>PHPC</code>)</td>
              <td><span class="r-a">0.73 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a win">0.77 W</span><span class="r-d win">+0.04 W</span></td>
              <td><span class="r-a">1.31 W</span><span class="r-d">+0.58 W</span></td>
              <td><span class="r-a">1.86 W</span><span class="r-d">+1.13 W</span></td>
            </tr>
            <tr>
              <td>PMVC</td>
              <td>3.8 V Main: 3456×2234 Panel TCON + DRAM</td>
              <td><span class="r-a">1.27 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a">1.58 W</span><span class="r-d">+0.31 W</span></td>
              <td><span class="r-a">1.60 W</span><span class="r-d">+0.33 W</span></td>
              <td><span class="r-a">3.33 W</span><span class="r-d">+2.06 W</span></td>
            </tr>
            <tr class="nested">
              <td>↳ PPMC+PPSC</td>
              <td>24-ch LPDDR5X Memory (nested in <code>PMVC</code>)</td>
              <td><span class="r-a">0.54 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a">0.67 W</span><span class="r-d">+0.13 W</span></td>
              <td><span class="r-a">0.71 W</span><span class="r-d">+0.17 W</span></td>
              <td><span class="r-a">1.21 W</span><span class="r-d">+0.67 W</span></td>
            </tr>
            <tr>
              <td>PDBR</td>
              <td>Mini-LED Backlight (<code>bl=30/1000</code>, local dim)</td>
              <td><span class="r-a">0.36 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a">0.57 W</span><span class="r-d">+0.21 W</span></td>
              <td><span class="r-a">0.57 W</span><span class="r-d">+0.21 W</span></td>
              <td><span class="r-a">0.64 W</span><span class="r-d">+0.28 W</span></td>
            </tr>
            <tr>
              <td>P5SR</td>
              <td>5 V Aux / USB / Keyboard (<code>kbd=0</code>)</td>
              <td><span class="r-a">0.09 W</span><span class="r-d muted">base</span></td>
              <td><span class="r-a">0.09 W</span><span class="r-d muted">0.00 W</span></td>
              <td><span class="r-a">0.09 W</span><span class="r-d muted">0.00 W</span></td>
              <td><span class="r-a">0.34 W</span><span class="r-d">+0.25 W</span></td>
            </tr>
            <tr>
              <td>GPU IRQ/s</td>
              <td><code>28a600000.mailbox-recv</code> wake rate</td>
              <td class="cool">0.0 /s</td>
              <td class="win">0.9 /s</td>
              <td>178.8 /s</td>
              <td>484.0 /s</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="chart-note">
        <div>
          <h3>Why Static Idle Hits a ~2.45 W Lit-Panel Floor</h3>
          <p>
            With DPMS off (awake, Wi-Fi connected), the entire laptop draws <strong>1.05 W</strong>. Lighting the
            3456×2234 mini-LED display adds <strong>~1.35 W</strong> across <code>PMVC</code> panel timing electronics,
            <code>PDBR</code> backlight zones, and the 24 Hz DCP pipeline — placing measured Linux idle
            (<strong>2.54–2.57 W</strong>) within ~100 mW of the physical lit-panel floor.
          </p>
        </div>
        <div>
          <h3>Why plane[45] Underlay Cuts mpv GPU Power: +1.93 W → +0.04 W</h3>
          <p>
            Composited 1080p60 playback woke the GPU 242×/s to blit every frame (<strong>+1.93 W</strong> on
            <code>PSVR</code>, 8.83 W total). Punching a transparent <code>AR24</code> hole in <code>plane[35]</code>
            and flipping decoded <code>NV12</code> onto <code>plane[45]</code> lets DCP scale in hardware — cutting
            <code>PSVR</code> delta to <strong>+0.04 W</strong> at <strong>0.9 GPU IRQ/s</strong>.
          </p>
        </div>
      </div>
    </section>

    <section class="block" id="architecture" aria-labelledby="h-arch">
      <div class="flexhead">
        <h2 id="h-arch">Engineering Deep Dive</h2>
      </div>
      <p class="section-lead">
        Four subsystems moved the battery needle without compromising peak throughput, frame pacing, or ABI compatibility.
      </p>

      <div class="grid">
        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">Display &amp; Mini-LED</span>
            <span class="panel-scope">drm/apple</span>
          </div>
          <div class="card-db" aria-label="Display improvements">
            <div class="micro-row" style="--b:96%;--a:2%;--l:2%;--w:94%">
              <span class="micro-name">mpv GPU IRQ</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">242</span> → <b>0.9/s</b></span>
            </div>
            <div class="micro-row" style="--b:88%;--a:4%;--l:4%;--w:84%">
              <span class="micro-name">HDMI idle rail</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">150.5</span> → <b>0 mW</b></span>
            </div>
          </div>
          <ul>
            <li><strong>FW27 idle cache (<code>state=4</code>):</strong> Locks static frames into 24 Hz hardware standing-frame replay with zero GPU wakes.</li>
            <li><strong><code>plane[45]</code> HW underlay:</strong> Linear <code>NV12</code>/<code>P010</code> hardware-scaled underlay beneath <code>AR24</code>/<code>AB4H</code> primary plane (<code>48/48</code> KUnit PASS).</li>
            <li><strong>300 ms BLM settle &amp; <code>FB_DAMAGE_CLIPS</code>:</strong> Decoupled mini-LED settle skips 9-swap synthetic re-settles on compact sub-zone edits (<code>&lt;= 128×64</code>, <code>&lt;= 3072 px</code>).</li>
            <li><strong>Opt-in <code>t6041_ext_idle_hdmi_rail</code>:</strong> Gates the unplugged DP2HDMI converter rail for <strong>-150.5 mW</strong> while keeping hotplug IRQ live.</li>
          </ul>
        </div>

        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">Idle Floor &amp; Silicon Fabric</span>
            <span class="panel-scope">pcie · pmgr · nvme · sdhci</span>
          </div>
          <div class="card-db" aria-label="Idle floor improvements">
            <div class="micro-row" style="--b:86%;--a:63%;--l:63%;--w:23%">
              <span class="micro-name">Static Idle</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">3.49</span> → <b>2.56 W</b></span>
            </div>
            <div class="micro-row" style="--b:82%;--a:8%;--l:8%;--w:74%">
              <span class="micro-name">GL9755 SDXC</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">D0</span> → <b>D3hot (-0.19 W)</b></span>
            </div>
          </div>
          <ul>
            <li><strong>Cold-boot T6041 <code>axi2af</code> gating:</strong> Enables PCIe and NVMe fabric auto-gating from boot rather than waiting for a suspend cycle.</li>
            <li><strong>8 unused boot-<code>CLKGATE→PWRGATE</code> domains:</strong> Safely lowers audited idle PMGR domains on T6041 (<code>52/52</code> KUnit PASS).</li>
            <li><strong>GL9755 SDXC <code>D3hot</code> &amp; <code>SN012776</code>:</strong> Runtime-suspends the card reader (<strong>-0.19 W</strong>) and completes amp <code>shutdown-dance</code> cleanly.</li>
            <li><strong>Scheduler wake hygiene:</strong> <code>psimon</code> E-core pinning and EAS zero-util wake steering keep background housekeeping off P-clusters.</li>
          </ul>
        </div>

        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">GPU &amp; Compositor</span>
            <span class="panel-scope">drm/aurora · Mesa · Hyprland</span>
          </div>
          <div class="card-db" aria-label="GPU and compositor improvements">
            <div class="micro-row" style="--b:96%;--a:38%;--l:38%;--w:58%">
              <span class="micro-name">120fps Scroll</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">15.5</span> → <b>6.2 W</b></span>
            </div>
            <div class="micro-row is-parity" style="--b:88%;--a:88%;--l:88%;--w:0%">
              <span class="micro-name">glmark2 3D</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">0% loss</span> · <b>4962</b></span>
            </div>
          </div>
          <ul>
            <li><strong>Continuous &amp; graded CLPC effort:</strong> Smooth <code>schedutil</code> GPU effort + stepped T6041 <code>DCS 0 / SOC 0</code> decay cut light-load voltage while keeping <code>q=3</code> peak hold intact.</li>
            <li><strong>ABI-safe Hyprland <code>23.10</code> (0 header changes):</strong> 32 px TBDR damage snap, opaque rounded interior blend skip, 0 Hz idle timers, and paused underlay demotion.</li>
            <li><strong>Honest rejection of <code>LINEAR</code> RGB underlay:</strong> Uncompressed full-window scroll surfaces added <strong>+0.65 W</strong> DRAM bandwidth and broke <code>dp3</code>/sRGB color parity — dropped cleanly.</li>
            <li><strong>Hyprland layer <code>xray</code> blur fix (<code>omarchy-pkgs#6340</code>):</strong> Fixed missing <code>hasValue()</code> on layer <code>xray</code> rules, cutting compositor passes <strong>9 → 1/frame</strong> (22× less GPU time, <code>host_gpu 103‰ → 30‰</code>, <strong>-1.0 W</strong> on scroll).</li>
          </ul>
        </div>

        <div class="panel">
          <div class="panel-head">
            <span class="panel-title">CPU Scheduler, CLPC &amp; Daemons</span>
            <span class="panel-scope">cpufreq · EAS · clpc · userspace</span>
          </div>
          <div class="card-db" aria-label="CPU scheduler and daemon idle wakeups">
            <div class="micro-row" style="--b:90%;--a:8%;--l:8%;--w:82%">
              <span class="micro-name">Idle daemon sw/s</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">8.7</span> → <b>0.0 sw/s</b></span>
            </div>
            <div class="micro-row" style="--b:84%;--a:30%;--l:30%;--w:54%">
              <span class="micro-name">CLPC idle DCS</span>
              <span class="micro-track"><i class="micro-rail"></i><i class="micro-stem"></i><i class="micro-dot before"></i><i class="micro-dot after"></i></span>
              <span class="micro-val"><span class="before-v">DCS 2</span> → <b>DCS 0</b></span>
            </div>
          </div>
          <ul>
            <li><strong>Cluster-park <code>verify_timer</code> &amp; deferred unpark (<code>#7641</code>):</strong> Cancels stale DVFS timers before idle-park gates so P-clusters sleep cleanly across WFI/retention windows.</li>
            <li><strong>E-core steering (<code>#7638</code>–<code>#7640</code>):</strong> Routes <code>apple-aic</code> IRQs, <code>psimon</code> RT workers (<code>kthread_affine_preferred</code>), and zero-util EAS wakes away from idle big cores.</li>
            <li><strong>T6041 CLPC <code>min_freq → DCS 0</code> (<code>#7645</code>):</strong> Lowers idle memory-fabric floor on T6041 while preserving peak boost and BORE <code>7.0.2</code> interactive latency.</li>
            <li><strong>0 Hz idle daemons &amp; unbound workqueues:</strong> Restored <code>workqueue/cpumask=3fff</code> on <code>drm_aurora</code> and silenced idle polling in <code>ane-spotlightd</code> (<code>ane-apps#1</code>) and <code>aurora-settingsd</code>.</li>
          </ul>
        </div>
      </div>
    </section>

    <section class="block" id="methodology" aria-labelledby="h-method">
      <div class="flexhead">
        <h2 id="h-method">Methodology &amp; Hardware Notes</h2>
      </div>
      <div class="method-list">
        <details class="method">
          <summary><span class="m-tag">Setup</span>Test Hardware, Brightness &amp; Sampling Protocol</summary>
          <div class="m-body">
            <p>
              All numbers were recorded on a 16-inch <strong>Apple M4 Max (J616C · T6041)</strong> running
              <strong>Linux 7.3</strong>, <code>Balanced</code> power profile (<code>schedutil</code>), internal
              3456×2234 mini-LED display at <code>bl=30/1000</code> (<code>apple-panel-bl</code>), keyboard backlight
              off (<code>0</code>), and Wi-Fi connected on a <strong>99.6 Wh</strong> battery pack.
            </p>
            <p>
              Each workload settled before sampling <code>macsmc-battery/power_now</code> and Apple SMC
              <code>macsmc-hwmon</code> rails at 2 Hz over 12-second windows alongside
              <code>28a600000.mailbox-recv</code> GPU IRQ counters. Runtime projections divide <code>99.6 Wh</code>
              by steady-state mean battery draw. Static idle macOS reference (<code>4.78 W</code>, 20.8 h) is shown
              at matched display brightness for context.
            </p>
          </div>
        </details>
        <details class="method">
          <summary><span class="m-tag">Rails</span>SMC Power Rail Nesting Formula</summary>
          <div class="m-body">
            <p>
              J616C SMC keys expose nested voltage-regulator domains rather than disjoint buckets:
              <strong><code>PSVR</code> ⊂ <code>PHPC</code></strong> (GPU/P-cluster/fabric rail nested inside total SoC
              package) and <strong><code>PPMC + PPSC</code> ⊂ <code>PMVC</code></strong> (24-channel LPDDR5X DRAM
              nested inside the 3.8 V main rail that also feeds panel TCON electronics).
            </p>
            <p>
              In the stacked bar chart above, nested child rails are subtracted from their parent
              (<code>PHPC − PSVR</code> and <code>PMVC − PPMC − PPSC</code>) so no watts are double-counted. The
              combined sum of individual point-of-load VR sensors sits ~6–8% above board-level <code>PSTR</code> due
              to regulator conversion and sensor placement offsets; both <code>PSTR</code> and pack-level
              <code>power_now</code> are reported explicitly in the table.
            </p>
          </div>
        </details>
        <details class="method">
          <summary><span class="m-tag">3D Proof</span>Zero-Regression Peak Throughput Verification</summary>
          <div class="m-body">
            <p>
              Power optimizations strictly preserve uncapped peak 3D and gaming throughput under <code>Balanced</code>:
              <code>glmark2-wayland</code> scored <strong>4962</strong> (<code>build 6185</code>,
              <code>shading 6861</code>, <code>terrain 1843</code>) with <strong>0 GPU faults</strong> and
              <strong>0 kernel errors</strong>.
            </p>
            <p>
              CLPC <code>q=3</code> (<code>&gt;= 75%</code>) workloads keep full <code>DCS 5 / SOC 3</code> and full
              32 ms hold, and the 1.6 ms <code>opp01</code> (338 MHz) duration guard prevents CPU-bound 100+ fps games
              from downclocking prematurely.
            </p>
          </div>
        </details>
      </div>
    </section>

    <section class="block" id="feed-section" aria-labelledby="h-ledger">
      <div class="flexhead">
        <h2 id="h-ledger">Public Engineering Ledger</h2>
        <div class="ledger-tally">
          <b>__MILESTONE_COUNT__</b> milestones · <b>__MERGED_COUNT__</b> merged · <b>__OPEN_COUNT__</b> open · __TOTAL_COUNT__ entries
        </div>
      </div>
      <p class="section-lead">
        Auto-updated every 30 minutes from public GitHub PRs by <code>AxxzyWasTaken</code> and real-silicon milestones.
        Subscribe via <a href="feed.xml">RSS 2.0</a> or <a href="atom.xml">Atom 1.0</a>.
      </p>

      <div class="ledger-controls" aria-label="Filter public engineering entries">
        <div class="filter-group" role="group" aria-label="Category filters">
          <button class="filter-btn active" data-filter="all" type="button">All</button>
          <button class="filter-btn" data-filter="milestone" type="button">Milestones</button>
          <button class="filter-btn" data-filter="linux" type="button">Linux</button>
          <button class="filter-btn" data-filter="mesa" type="button">Mesa</button>
          <button class="filter-btn" data-filter="omarchy" type="button">Omarchy</button>
          <button class="filter-btn" data-filter="open" type="button">Open</button>
          <button class="filter-btn" data-filter="merged" type="button">Merged</button>
        </div>
        <input class="ledger-search" id="feed-search" type="search" placeholder="Search PR #, repo, keyword…" aria-label="Search engineering ledger">
        <span class="count-note" id="visible-count">Showing __TOTAL_COUNT__ of __TOTAL_COUNT__</span>
      </div>

      <div class="ledger" id="feed">
__LEDGER_ROWS__
      </div>
      <div class="ledger-empty hidden" id="ledger-empty">No matching entries.</div>
    </section>
"""


def build_html(items: list[dict], now: dt.datetime) -> str:
    milestone_count = sum(1 for i in items if i["kind"] == "milestone")
    merged_count = sum(1 for i in items if i["status"] == "merged")
    open_count = sum(1 for i in items if i["status"] == "open")
    total_count = len(items)
    updated_str = _fmt_short_date(now)

    rows_html = "\n".join(_render_ledger_row(i) for i in items)

    body_html = (
        REPORT_BODY.replace("__UPDATED_STR__", html.escape(updated_str))
        .replace("__MILESTONE_COUNT__", str(milestone_count))
        .replace("__MERGED_COUNT__", str(merged_count))
        .replace("__OPEN_COUNT__", str(open_count))
        .replace("__TOTAL_COUNT__", str(total_count))
        .replace("__LEDGER_ROWS__", rows_html)
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{html.escape(SITE_TITLE)}</title>
  <meta name="description" content="{html.escape(SITE_DESC)}">
  <meta name="theme-color" content="#090908">
  <link rel="alternate" type="application/rss+xml" title="{html.escape(FEED_TITLE)} (RSS 2.0)" href="{FEED_URL}">
  <link rel="alternate" type="application/atom+xml" title="{html.escape(FEED_TITLE)} (Atom 1.0)" href="{ATOM_URL}">
  <style>{HTML_CSS}  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div class="brand">
        <svg viewBox="0 0 16 16" fill="none" aria-hidden="true">
          <rect x="1.5" y="1.5" width="13" height="13" stroke="#ffaa00" stroke-width="1.5"/>
          <rect x="4.5" y="4.5" width="7" height="7" fill="#ffaa00"/>
        </svg>
        <span>AXXZYWASTAKEN · M4 MAX LINUX LAB</span>
      </div>
      <nav class="top-nav" aria-label="Feed and repository links">
        <a href="feed.xml">RSS 2.0 (/feed.xml)</a>
        <span class="top-sep" aria-hidden="true">·</span>
        <a href="atom.xml">Atom (/atom.xml)</a>
        <span class="top-sep" aria-hidden="true">·</span>
        <a href="https://github.com/{GITHUB_USER}" target="_blank" rel="noopener noreferrer">GitHub</a>
        <button class="copy-btn" id="copy-rss" type="button" data-url="{FEED_URL}">Copy RSS</button>
      </nav>
    </header>
    <main>
{body_html}    </main>
    <footer>
      <span>Public GitHub activity &amp; measured J616C telemetry · Auto-rebuilt every 30 min</span>
      <span><a href="feed.xml">feed.xml</a> · <a href="atom.xml">atom.xml</a> · <a href="https://github.com/{GITHUB_USER}" target="_blank" rel="noopener noreferrer">github.com/{GITHUB_USER}</a></span>
    </footer>
  </div>
  <script>{HTML_JS}  </script>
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
