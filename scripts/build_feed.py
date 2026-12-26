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
SITE_TITLE = "M4 Max on Linux: power before and after | AxxzyWasTaken Aurora Feed"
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
        pill_txt = "Milestone"
    elif status == "merged":
        pill_cls = "pill pill-merged"
        pill_txt = "Merged"
    elif status == "open":
        pill_cls = "pill pill-draft" if item.get("draft") else "pill pill-open"
        pill_txt = "Draft" if item.get("draft") else "Open"
    else:
        pill_cls = "pill pill-closed"
        pill_txt = "Closed"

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
      --bg: #0b0d11;
      --surface: #11141b;
      --raised: #191e28;
      --edge: #222836;
      --edge-hi: #364056;
      --ink: #edf2f7;
      --dim: #9aa5b8;
      --before: #5f6b80;
      --after: #10b981;
      --after-ink: #5fe3b4;
      --after-soft: rgba(16, 185, 129, 0.14);
      --link: #7cc4f8;
      --warm: #f0b429;
      --rail-psvr: #338ced;
      --rail-soc: #e76624;
      --rail-dram: #9887ef;
      --rail-panel: #d28e05;
      --rail-pdbr: #e24d8b;
      --rail-aux: #7f8ba0;
      --mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      --sans: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
      --ease: 320ms cubic-bezier(0.22, 1, 0.36, 1);
    }

    * { box-sizing: border-box; }
    html { scroll-behavior: smooth; scroll-padding-top: 24px; }

    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font: 400 16px/1.6 var(--sans);
      -webkit-font-smoothing: antialiased;
    }

    ::selection { background: rgba(16, 185, 129, 0.35); }
    :focus-visible { outline: 2px solid var(--link); outline-offset: 2px; }

    a { color: var(--link); text-decoration: none; }
    a:hover { text-decoration: underline; text-underline-offset: 3px; }

    code {
      font-family: var(--mono);
      font-size: 0.88em;
      color: var(--ink);
      background: var(--raised);
      padding: 0.1em 0.36em;
      border-radius: 4px;
      overflow-wrap: anywhere;
    }

    .wrap {
      max-width: 1160px;
      margin: 0 auto;
      padding: 0 clamp(16px, 4vw, 40px) 64px;
    }
    .hidden { display: none !important; }
    .sr-only {
      position: absolute;
      width: 1px;
      height: 1px;
      overflow: hidden;
      clip-path: inset(50%);
      white-space: nowrap;
    }

    /* Top bar */
    .topbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px 24px;
      padding: 18px 0;
      border-bottom: 1px solid var(--edge);
      font-size: 14px;
    }
    .brand {
      display: inline-flex;
      align-items: center;
      gap: 10px;
      font-weight: 650;
    }
    .brand svg { width: 18px; height: 18px; flex: none; }
    .top-nav {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 8px 20px;
    }
    .top-nav a { color: var(--dim); }
    .top-nav a:hover { color: var(--ink); }

    .copy-btn, .filter-btn, .rail-chip {
      font: 550 13.5px/1.2 var(--sans);
      padding: 8px 12px;
      border: 1px solid var(--edge);
      border-radius: 6px;
      background: var(--surface);
      color: var(--dim);
      cursor: pointer;
      transition: border-color 140ms ease, color 140ms ease, background 140ms ease;
    }
    .copy-btn:hover, .filter-btn:hover, .rail-chip:hover {
      border-color: var(--edge-hi);
      color: var(--ink);
    }
    .copy-btn.copied { color: var(--after-ink); border-color: var(--after); }

    /* Masthead */
    .mast { padding: clamp(36px, 5vw, 60px) 0 32px; }
    h1 {
      margin: 0 0 16px;
      max-width: 20ch;
      font-size: clamp(34px, 5.2vw, 56px);
      font-weight: 720;
      line-height: 1.06;
      letter-spacing: -0.032em;
      text-wrap: balance;
    }
    .deck {
      margin: 0 0 18px;
      max-width: 70ch;
      font-size: clamp(16px, 1.6vw, 18px);
      color: var(--dim);
    }
    .deck strong { color: var(--ink); font-weight: 600; }
    .dateline {
      display: flex;
      flex-wrap: wrap;
      gap: 4px 22px;
      font-size: 14px;
      color: var(--dim);
    }

    /* At a glance: one column per workload */
    .glance {
      display: grid;
      grid-template-columns: repeat(4, minmax(0, 1fr));
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 10px;
    }
    .glance-item { padding: 20px 22px 18px; }
    .glance-item + .glance-item { border-left: 1px solid var(--edge); }
    .glance-name { margin: 0 0 12px; font-size: 15px; font-weight: 600; }
    .glance-flow { display: flex; align-items: flex-end; gap: 10px; white-space: nowrap; }
    .glance-flow small {
      display: block;
      font-size: 12.5px;
      line-height: 1.3;
      font-weight: 500;
      letter-spacing: 0;
      color: var(--dim);
    }
    .glance-b { font-size: 20px; font-weight: 550; line-height: 36px; color: var(--dim); }
    .glance-arrow { font-size: 18px; line-height: 36px; color: var(--dim); }
    .glance-a { font-size: clamp(27px, 2.9vw, 34px); font-weight: 720; line-height: 36px; letter-spacing: -0.025em; }
    .glance-foot {
      display: flex;
      align-items: center;
      flex-wrap: wrap;
      gap: 6px 10px;
      margin-top: 14px;
      font-size: 14px;
      color: var(--dim);
      white-space: nowrap;
    }
    .delta {
      display: inline-block;
      padding: 3px 8px;
      border-radius: 5px;
      background: var(--after-soft);
      color: var(--after-ink);
      font: 700 14px/1.3 var(--mono);
      white-space: nowrap;
    }

    .facts {
      display: flex;
      flex-wrap: wrap;
      gap: 8px 32px;
      margin: 16px 0 0;
      padding: 0;
      list-style: none;
      font-size: 14.5px;
      color: var(--dim);
    }
    .facts b { color: var(--ink); font-weight: 650; }

    /* Section rhythm */
    section.block { padding: 64px 0 0; }
    .flexhead {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 12px 24px;
      margin-bottom: 8px;
    }
    h2 {
      margin: 0;
      font-size: clamp(24px, 2.8vw, 31px);
      font-weight: 690;
      line-height: 1.2;
      letter-spacing: -0.022em;
    }
    .section-lead {
      margin: 0 0 22px;
      max-width: 74ch;
      color: var(--dim);
    }

    /* Segmented toggle */
    .mode {
      display: inline-flex;
      gap: 2px;
      padding: 3px;
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 8px;
    }
    .mode label {
      position: relative;
      padding: 8px 14px;
      border-radius: 6px;
      font-size: 14px;
      font-weight: 600;
      line-height: 1.2;
      color: var(--dim);
      user-select: none;
      transition: background 150ms ease, color 150ms ease;
    }
    .mode input {
      position: absolute;
      inset: 0;
      width: 100%;
      height: 100%;
      margin: 0;
      opacity: 0;
      cursor: pointer;
    }
    .mode label:hover { color: var(--ink); }
    .mode label.is-checked { background: var(--ink); color: var(--bg); }
    .mode:has(:checked) label:not(:has(:checked)) { background: transparent; color: var(--dim); }
    .mode label:has(:checked) { background: var(--ink); color: var(--bg); }
    .mode label:focus-within { outline: 2px solid var(--link); outline-offset: 1px; }

    /* Unit switching. The class is set by script; :has() covers script-off.
       Kept as separate rules so an unsupported :has() cannot void the class rule. */
    .u-h, .r-d { display: none; }
    .is-hours .u-h, .is-delta .r-d { display: revert; }
    .is-hours .u-w, .is-delta .r-a { display: none; }
    #workloads:has(#unit-hours:checked) .u-h { display: revert; }
    #workloads:has(#unit-hours:checked) .u-w { display: none; }
    #rails:has(#rail-delta:checked) .r-d { display: revert; }
    #rails:has(#rail-delta:checked) .r-a { display: none; }

    /* Before / After paired bars */
    .chart {
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 10px;
      padding: 20px 24px 18px;
    }
    .chart-head {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px 24px;
      margin-bottom: 14px;
      font-size: 14.5px;
      color: var(--dim);
    }
    .chart-head strong { color: var(--ink); font-weight: 650; }
    .legend { display: flex; flex-wrap: wrap; gap: 6px 20px; }
    .legend > span { display: inline-flex; align-items: center; gap: 8px; }
    .swatch { display: inline-block; flex: none; width: 12px; height: 12px; border-radius: 3px; }
    .swatch.before { background: var(--before); }
    .swatch.after { background: var(--after); }
    .swatch.ref { width: 0; height: 15px; border-radius: 0; border-left: 2px dashed var(--ink); }

    .cmp-line {
      display: grid;
      grid-template-columns: 208px minmax(0, 1fr) 118px;
      column-gap: 22px;
    }
    .cmp-line.cmp-row { align-items: center; }
    .cmp-plot {
      --ref: var(--ref-w);
      position: relative;
      background-image: linear-gradient(to right, var(--edge) 1px, transparent 1px);
      background-size: 25% 100%;
      border-right: 1px solid var(--edge);
    }
    .is-hours .cmp-plot { --ref: var(--ref-h); }
    #workloads:has(#unit-hours:checked) .cmp-plot { --ref: var(--ref-h); }
    .cmp-plot::before {
      content: "";
      position: absolute;
      top: 0;
      bottom: 0;
      left: var(--ref);
      border-left: 2px dashed var(--ink);
      opacity: 0.7;
      transition: left var(--ease);
    }
    .cmp-plot.is-cap { height: 32px; background: none; border-right-color: transparent; }
    .cmp-plot.is-cap::before { top: 25px; }
    .ref-tag {
      position: absolute;
      top: 0;
      left: var(--ref);
      transform: translateX(-50%);
      font-size: 13px;
      font-weight: 600;
      line-height: 24px;
      white-space: nowrap;
      transition: left var(--ease);
    }
    .cmp-row .cmp-plot { padding: 15px 0; }
    .cmp-row > .cmp-name, .rail-row > .cmp-name { padding: 7px 0; }

    .cmp-name strong { display: block; font-size: 16px; font-weight: 650; line-height: 1.35; }
    .cmp-name small { display: block; margin-top: 3px; font-size: 13.5px; line-height: 1.4; color: var(--dim); }

    .bar {
      --v: var(--w);
      position: relative;
      width: var(--v);
      height: 26px;
      display: flex;
      align-items: center;
      justify-content: flex-end;
      padding-right: 8px;
      border-radius: 0 4px 4px 0;
      font: 700 14px/1 var(--mono);
      font-variant-numeric: tabular-nums;
      white-space: nowrap;
      transition: width var(--ease);
    }
    .is-hours .bar { --v: var(--h); }
    #workloads:has(#unit-hours:checked) .bar { --v: var(--h); }
    .bar + .bar { margin-top: 3px; }
    .bar.before { background: var(--before); color: #fff; }
    .bar.after { background: var(--after); color: #04150f; }

    .cmp-delta { text-align: right; font: 600 13.5px/1.4 var(--mono); color: var(--dim); }
    .cmp-delta .delta { display: inline-block; margin-bottom: 4px; padding: 5px 9px; font-size: 17px; line-height: 1.2; }
    .cmp-delta .sub { display: block; }

    .ticks { position: relative; height: 24px; font: 500 13px/24px var(--mono); color: var(--dim); }
    .ticks span { position: absolute; left: var(--x); transform: translateX(-50%); white-space: nowrap; }
    .ticks span.first { transform: none; }
    .ticks span.last { transform: translateX(-100%); }

    /* SMC rail stacks */
    .rail-line {
      display: grid;
      grid-template-columns: 208px minmax(0, 1fr) 118px;
      column-gap: 22px;
      align-items: center;
    }
    .rail-plot {
      padding: 13px 0;
      background-image: linear-gradient(to right, var(--edge) 1px, transparent 1px);
      background-size: 33.3333% 100%;
      border-right: 1px solid var(--edge);
    }
    .rail-track { display: flex; height: 28px; }
    .rail-seg {
      container-type: inline-size;
      width: var(--a);
      height: 100%;
      border-right: 2px solid var(--surface);
      background: var(--c);
      background-clip: padding-box;
      color: #0b0d11;
      cursor: pointer;
      transition: width var(--ease), opacity 150ms ease;
    }
    .is-delta .rail-seg { width: var(--d); }
    #rails:has(#rail-delta:checked) .rail-seg { width: var(--d); }
    .is-delta .rail-seg.is-zero { border-right: 0; }
    .rail-seg b {
      display: none;
      height: 100%;
      align-items: center;
      justify-content: center;
      font: 700 13px/1 var(--mono);
    }
    @container (min-width: 36px) { .rail-seg b { display: flex; } }
    .rail-base { align-self: center; padding-left: 10px; font-size: 14px; color: var(--dim); white-space: nowrap; }
    .rail-total { text-align: right; font: 700 16px/1.35 var(--mono); white-space: nowrap; }
    .rail-total small { display: block; font-size: 13px; font-weight: 500; color: var(--dim); }

    .rail-legend { display: flex; flex-wrap: wrap; gap: 8px; margin-top: 16px; }
    .rail-chip { display: inline-flex; align-items: center; gap: 8px; }
    .rail-chip.active { border-color: var(--ink); color: var(--ink); background: var(--raised); }
    .rail-readout {
      margin: 12px 0 0;
      min-height: 3.1em;
      font-size: 14.5px;
      line-height: 1.55;
      color: var(--dim);
    }
    .rail-readout strong { color: var(--ink); }

    [data-active-rail] .rail-seg { opacity: 0.2; }
    [data-active-rail] .rail-seg.is-on { opacity: 1; }
    .rail-table tr.is-on > *, .rail-table tr.is-on > th:first-child { background: var(--raised); }

    .table-wrap {
      margin-top: 18px;
      overflow-x: auto;
      border: 1px solid var(--edge);
      border-radius: 10px;
      background: var(--surface);
    }
    .rail-table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 15px; }
    .rail-table th, .rail-table td {
      padding: 11px 16px;
      border-bottom: 1px solid var(--edge);
      text-align: right;
      white-space: nowrap;
    }
    .rail-table tbody:last-child tr:last-child > * { border-bottom: 0; }
    .rail-table thead th { font-size: 14px; font-weight: 600; line-height: 1.35; color: var(--ink); vertical-align: bottom; }
    .rail-table thead small { display: block; font-size: 12.5px; font-weight: 500; color: var(--dim); }
    .rail-table th:first-child {
      position: sticky;
      left: 0;
      z-index: 1;
      background: var(--surface);
      text-align: left;
      font-weight: 600;
    }
    .rail-table tbody th small {
      display: block;
      font-size: 13px;
      font-weight: 400;
      line-height: 1.4;
      color: var(--dim);
      white-space: normal;
      min-width: 17em;
    }
    .rail-table tbody th .swatch { margin-right: 8px; vertical-align: -1px; }
    .rail-table td { font: 600 14.5px/1.4 var(--mono); font-variant-numeric: tabular-nums; }
    .rail-table .col-base { border-right: 1px solid var(--edge-hi); color: var(--dim); }
    .rail-table tr.nested th:first-child { padding-left: 36px; }
    .rail-table tr.is-before td { color: var(--dim); }
    .rail-table tr.is-after > *, .rail-table tr.is-after > th:first-child { background: #12241f; }
    .rail-table tr.is-after td { color: var(--ink); font-weight: 700; }
    .rail-table tbody + tbody tr:first-child > * { border-top: 1px solid var(--edge-hi); }

    .notes { display: grid; grid-template-columns: 1fr 1fr; gap: 24px 40px; margin-top: 30px; }
    .notes h3 { margin: 0 0 6px; font-size: 17px; font-weight: 650; line-height: 1.35; }
    .notes p { margin: 0; font-size: 15px; color: var(--dim); }
    .notes strong { color: var(--ink); font-weight: 600; }

    /* Deep-dive panels */
    .grid { display: grid; grid-template-columns: 1fr 1fr; gap: 18px; }
    .panel {
      background: var(--surface);
      border: 1px solid var(--edge);
      border-radius: 10px;
      padding: 22px 24px;
    }
    .panel h3 { margin: 0; font-size: 19px; font-weight: 670; line-height: 1.3; letter-spacing: -0.012em; }
    .panel-scope { margin: 2px 0 0; font-size: 14px; color: var(--dim); }
    .mini { margin: 16px 0 18px; padding: 0; list-style: none; border-top: 1px solid var(--edge); }
    .mini li {
      display: grid;
      grid-template-columns: minmax(0, 1fr) auto auto;
      align-items: center;
      gap: 0 14px;
      padding: 10px 0 11px;
      border-bottom: 1px solid var(--edge);
    }
    .mini-name { font-size: 14.5px; font-weight: 550; line-height: 1.35; }
    .mini-flow { font: 700 16px/1.3 var(--mono); white-space: nowrap; }
    .mini-flow i { font-style: normal; font-weight: 500; color: var(--dim); }
    .mini .delta { min-width: 84px; text-align: center; font-size: 13px; }
    .mini-bars { grid-column: 1 / -1; margin-top: 8px; }
    .mini-bars i { display: block; height: 6px; width: var(--v); border-radius: 0 3px 3px 0; }
    .mini-bars i + i { margin-top: 2px; }
    .mini-bars .before { background: var(--before); }
    .mini-bars .after { background: var(--after); }
    .points { margin: 0; padding-left: 18px; font-size: 15px; line-height: 1.58; color: var(--dim); }
    .points li + li { margin-top: 9px; }
    .points li::marker { color: var(--edge-hi); }
    .points strong { color: var(--ink); font-weight: 600; }

    /* Methodology */
    .method-list { margin-top: 16px; border-top: 1px solid var(--edge); }
    details.method { border-bottom: 1px solid var(--edge); }
    details.method summary {
      list-style: none;
      cursor: pointer;
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 16px 4px;
      font-size: 16.5px;
      font-weight: 600;
    }
    details.method summary::-webkit-details-marker { display: none; }
    details.method summary::after { content: "+"; font: 500 20px/1 var(--mono); color: var(--dim); }
    details.method[open] summary::after { content: "−"; }
    details.method summary:hover { background: var(--surface); }
    .m-body { padding: 0 4px 20px; max-width: 76ch; font-size: 15.5px; color: var(--dim); }
    .m-body p { margin: 0 0 12px; }
    .m-body p:last-child { margin-bottom: 0; }
    .m-body strong { color: var(--ink); font-weight: 600; }

    /* Ledger */
    .ledger-tally { font-size: 14.5px; color: var(--dim); }
    .ledger-tally b { color: var(--ink); }
    .ledger-controls {
      display: flex;
      flex-wrap: wrap;
      align-items: center;
      gap: 10px 14px;
      padding-bottom: 16px;
      border-bottom: 1px solid var(--edge);
    }
    .filter-group { display: flex; flex-wrap: wrap; gap: 6px; }
    .filter-btn.active { background: var(--ink); border-color: var(--ink); color: var(--bg); }
    .ledger-search {
      flex: 1 1 220px;
      max-width: 320px;
      margin-left: auto;
      padding: 8px 12px;
      font: 400 14.5px/1.3 var(--sans);
      background: var(--surface);
      color: var(--ink);
      border: 1px solid var(--edge-hi);
      border-radius: 6px;
    }
    .ledger-search::placeholder { color: var(--dim); opacity: 1; }
    .count-note { font-size: 14px; color: var(--dim); white-space: nowrap; font-variant-numeric: tabular-nums; }

    .ledger-row {
      display: grid;
      grid-template-columns: 92px minmax(0, 1fr) 92px;
      align-items: start;
      gap: 16px;
      padding: 15px 8px;
      border-bottom: 1px solid var(--edge);
    }
    .ledger-row:hover { background: var(--surface); }
    .pill {
      display: inline-block;
      min-width: 82px;
      padding: 4px 8px;
      border-radius: 5px;
      font-size: 12.5px;
      font-weight: 650;
      line-height: 1.3;
      text-align: center;
    }
    .pill-milestone { background: rgba(240, 180, 41, 0.15); color: #f7cb63; }
    .pill-merged { background: rgba(152, 135, 239, 0.17); color: #c0b4fa; }
    .pill-open { background: var(--after-soft); color: var(--after-ink); }
    .pill-draft, .pill-closed { background: var(--raised); color: var(--dim); }
    .ledger-repo { display: block; font: 500 13.5px/1.4 var(--mono); color: var(--dim); overflow-wrap: anywhere; }
    .ledger-title { font-size: 16px; font-weight: 600; line-height: 1.4; color: var(--ink); overflow-wrap: anywhere; }
    .ledger-summary {
      margin: 4px 0 0;
      max-width: 88ch;
      font-size: 14.5px;
      line-height: 1.5;
      color: var(--dim);
      overflow: hidden;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
    }
    .ledger-details { margin: 8px 0 0; padding-left: 18px; font-size: 14.5px; line-height: 1.5; }
    .ledger-details li + li { margin-top: 3px; }
    .ledger-details li::marker { color: var(--dim); }
    .ledger-date { text-align: right; font: 500 13.5px/1.7 var(--mono); color: var(--dim); white-space: nowrap; }
    .ledger-empty { padding: 32px 12px; text-align: center; color: var(--dim); }

    footer {
      margin-top: 48px;
      padding-top: 20px;
      border-top: 1px solid var(--edge);
      display: flex;
      justify-content: space-between;
      flex-wrap: wrap;
      gap: 8px 24px;
      font-size: 14px;
      color: var(--dim);
    }

    /* Responsive */
    @media (max-width: 1060px) {
      .glance { grid-template-columns: 1fr 1fr; }
      .glance-item:nth-child(3) { border-left: 0; }
      .glance-item:nth-child(n+3) { border-top: 1px solid var(--edge); }
    }
    @media (max-width: 960px) {
      .cmp-line, .rail-line { grid-template-columns: 168px minmax(0, 1fr) 104px; column-gap: 16px; }
      .grid, .notes { grid-template-columns: 1fr; }
    }
    @media (max-width: 800px) {
      section.block { padding-top: 48px; }
      .chart { padding: 16px 14px; }
      .cmp-line, .rail-line { grid-template-columns: minmax(0, 1fr) auto; column-gap: 12px; }
      .cmp-line > .cmp-plot, .rail-line > .rail-plot, .cmp-line > .ticks, .rail-line > .ticks { grid-column: 1 / -1; }
      .cmp-line > .spacer, .rail-line > .spacer { display: none; }
      .cmp-row > .cmp-delta, .rail-row > .rail-total { grid-column: 2; grid-row: 1; }
      .cmp-row > .cmp-plot, .rail-row > .rail-plot { grid-row: 2; }
      .cmp-row, .rail-row { padding-top: 14px; }
      .cmp-row .cmp-plot { margin-top: 8px; padding: 6px 0; }
      .rail-plot { margin-top: 6px; padding: 6px 0; }
      .bar { padding-right: 5px; font-size: 13px; }
      .panel { padding: 18px 16px; }
      .rail-table th, .rail-table td { padding: 10px 12px; }
      .rail-table tbody th small { min-width: 0; max-width: 150px; font-size: 12.5px; }
      .rail-table tr.nested th:first-child { padding-left: 24px; }
      .ledger-search { max-width: none; margin-left: 0; }
      .ledger-row { grid-template-columns: minmax(0, 1fr) auto; gap: 8px 12px; padding: 16px 0; }
      .ledger-main { grid-column: 1 / -1; grid-row: 2; }
    }
    @media (max-width: 440px) {
      .glance-item { padding: 16px 14px; }
      .glance-flow { gap: 6px; }
      .glance-b { font-size: 16px; }
      .glance-a { font-size: 21px; }
      .bar { padding-right: 3px; font-size: 12px; }
      .mini li { grid-template-columns: minmax(0, 1fr) auto; gap: 2px 10px; }
      .mini-name { grid-column: 1 / -1; }
      .mini-flow { font-size: 14.5px; }
      .mini .delta { min-width: 74px; padding: 3px 5px; font-size: 12.5px; }
    }
    @media (max-width: 374px) {
      .glance { grid-template-columns: 1fr; }
      .bar { padding-right: 2px; font-size: 11px; letter-spacing: -0.03em; }
      .glance-item + .glance-item { border-left: 0; border-top: 1px solid var(--edge); }
    }
    @media (prefers-reduced-motion: reduce) {
      *, *::before, *::after { transition: none !important; scroll-behavior: auto !important; }
    }
    @media (forced-colors: active) {
      .bar, .rail-seg, .swatch, .mini-bars i { forced-color-adjust: none; }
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
        window.addEventListener("pageshow", sync);
        sync();
      }
      bindSegmented("workloads", "unit-hours", "is-hours");
      bindSegmented("rails", "rail-delta", "is-delta");

      /* SMC rail spotlight: chips, segments and table rows share one selection */
      var rails = document.getElementById("rails");
      var railReadout = document.getElementById("rail-readout");
      var railData = document.getElementById("rail-notes");
      if (rails && railReadout && railData) {
        var railNotes = JSON.parse(railData.textContent);
        var defaultMsg = railReadout.textContent;
        var marks = Array.from(rails.querySelectorAll("[data-rail]"));
        var pinned = null;

        var setRail = function (key) {
          var note = key ? railNotes[key] : null;
          if (note) {
            rails.setAttribute("data-active-rail", key);
            var name = document.createElement("strong");
            name.textContent = note.label;
            railReadout.replaceChildren(name, " " + note.text);
          } else {
            rails.removeAttribute("data-active-rail");
            railReadout.textContent = defaultMsg;
          }
          marks.forEach(function (el) {
            var on = !!note && el.getAttribute("data-rail") === key;
            el.classList.toggle("is-on", on);
            if (el.classList.contains("rail-chip")) {
              el.classList.toggle("active", on);
              el.setAttribute("aria-pressed", String(on && pinned === key));
            }
          });
        };

        marks.forEach(function (el) {
          if (el.tagName === "TR") return;
          var key = el.getAttribute("data-rail");
          var preview = function () { if (!pinned) setRail(key); };
          var restore = function () { if (!pinned) setRail(null); };
          el.addEventListener("mouseenter", preview);
          el.addEventListener("mouseleave", restore);
          el.addEventListener("focus", preview);
          el.addEventListener("blur", restore);
          el.addEventListener("click", function () {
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
          buttons.forEach(function (b) {
            b.classList.toggle("active", b === btn);
            b.setAttribute("aria-pressed", String(b === btn));
          });
          applyLedgerFilters();
        });
      });

      if (searchInput) {
        searchInput.addEventListener("input", applyLedgerFilters);
      }
    })();
"""


# ── Measured J616C numbers. Every bar, badge, table cell and hover note below is
#    rendered from these tables, so a value only ever has to be edited once. ──
MACOS_IDLE = (4.78, 20.8)  # W, h
WATT_AXIS = 16
HOUR_AXIS = 44

# name, short name, before W, after W, before h, after h, note
WORKLOADS = [
    ("Static idle", 3.49, 2.38, 28.5, 41.9, "bl=30, min 2.34\u00a0W (Linux 7.4 k304)"),
    ("Windowed mpv 1080p60", 8.83, 3.16, 11.3, 31.6, "HW underlay, 0.6 GPU IRQ/s"),
    ("Browser video 1080p60", 8.50, 3.56, 11.7, 28.0, "VA-API HW decode, min 3.31\u00a0W"),
    ("120fps nonstop scroll", 15.50, 5.71, 6.4, 17.5, "min 5.64 W, host_gpu 31‰, DCS 0 / SOC 0"),
]

# SMC sensors per workload, in WORKLOADS order.
SMC = {
    "PSTR": (2.62, 3.16, 3.50, 5.90),
    "PHPC": (1.00, 1.23, 1.59, 2.45),
    "PSVR": (0.63, 0.70, 1.09, 1.75),
    "PMVC": (1.23, 2.05, 1.65, 3.01),
    "DRAM": (0.51, 0.70, 0.66, 1.03),
    "PDBR": (0.34, 0.63, 0.48, 0.64),
    "P5SR": (0.09, 0.10, 0.10, 0.14),
}
GPU_IRQ = ("0.0", "0.6", "120.7", "483.1")
RAIL_AXIS_ABS = 7.5
RAIL_AXIS_DELTA = 4.5

# Non-overlapping slices: key, legend label, watts per workload, explanation.
RAIL_SLICES = [
    ("psvr", "PSVR GPU/fabric", SMC["PSVR"], "GPU, P-cluster and fabric; nested in PHPC."),
    (
        "soc",
        "PHPC other SoC",
        tuple(p - c for p, c in zip(SMC["PHPC"], SMC["PSVR"])),
        "PHPC minus PSVR: E-cores, DCP, AVD and SLC.",
    ),
    ("dram", "PPMC+PPSC DRAM", SMC["DRAM"], "24-channel LPDDR5X; nested in PMVC."),
    (
        "panel",
        "PMVC panel/3.8 V",
        tuple(p - c for p, c in zip(SMC["PMVC"], SMC["DRAM"])),
        "PMVC minus DRAM: panel TCON and 3.8 V board.",
    ),
    ("pdbr", "PDBR backlight", SMC["PDBR"], "3456×2234 mini-LED backlight at bl=30/1000."),
    ("aux", "P5SR 5 V aux", SMC["P5SR"], "5 V aux, USB and keyboard at kbd=0."),
]


def _pct(before: float, after: float) -> str:
    return f"{(after - before) / before * 100:+.0f}%"


def _signed(value: float) -> str:
    return f"{value:+.2f} W" if abs(value) >= 0.005 else "0.00 W"


def _render_glance() -> str:
    out = []
    for name, wb, wa, hb, ha, _note in WORKLOADS:
        out.append(
            f"""      <div class="glance-item" role="listitem">
        <p class="glance-name">{name}</p>
        <div class="glance-flow">
          <span class="glance-b"><small>Before</small>{wb:.2f}</span>
          <span class="glance-arrow" aria-hidden="true">→</span>
          <span class="glance-a"><small>After</small>{wa:.2f} W</span>
        </div>
        <div class="glance-foot"><span class="delta">{_pct(wb, wa)}</span><span>{hb:.1f} → {ha:.1f} h</span></div>
      </div>"""
        )
    return "\n".join(out)


def _render_workload_rows() -> str:
    out = []
    for name, wb, wa, hb, ha, note in WORKLOADS:
        out.append(
            f"""        <div class="cmp-line cmp-row">
          <div class="cmp-name"><strong>{name}</strong><small>{note}</small></div>
          <div class="cmp-plot">
            <div class="bar before" style="--w:{wb / WATT_AXIS * 100:.2f}%;--h:{hb / HOUR_AXIS * 100:.2f}%"><span class="sr-only">Before </span><span class="u-w">{wb:.2f} W</span><span class="u-h">{hb:.1f} h</span></div>
            <div class="bar after" style="--w:{wa / WATT_AXIS * 100:.2f}%;--h:{ha / HOUR_AXIS * 100:.2f}%"><span class="sr-only">After </span><span class="u-w">{wa:.2f} W</span><span class="u-h">{ha:.1f} h</span></div>
          </div>
          <div class="cmp-delta">
            <span class="u-w"><span class="delta">{_pct(wb, wa)}</span><span class="sub">{wa - wb:+.2f} W</span></span>
            <span class="u-h"><span class="delta">{ha - hb:+.1f} h</span><span class="sub">{ha / hb:.1f}× runtime</span></span>
          </div>
        </div>"""
        )
    return "\n".join(out)


def _render_ticks(top: float, steps: int, unit: str, cls: str, fmt: str = "g") -> str:
    out = []
    for i in range(steps + 1):
        edge = " first" if i == 0 else (" last" if i == steps else "")
        out.append(
            f'<span class="{cls}{edge}" style="--x:{i / steps * 100:.2f}%">'
            f"{format(top * i / steps, fmt)} {unit}</span>"
        )
    return "".join(out)


def _render_rail_rows() -> str:
    out = []
    for i, (name, _wb, wa, _hb, _ha, _note) in enumerate(WORKLOADS):
        segs = []
        for key, label, watts, _why in RAIL_SLICES:
            delta = watts[i] - watts[0]
            zero = " is-zero" if abs(delta) < 0.005 else ""
            segs.append(
                f'<div class="rail-seg{zero}" data-rail="{key}" title="{label}: {watts[i]:.2f} W ({_signed(delta)} vs idle)" '
                f'style="--c:var(--rail-{key});--a:{watts[i] / RAIL_AXIS_ABS * 100:.2f}%;--d:{max(delta, 0) / RAIL_AXIS_DELTA * 100:.2f}%">'
                f'<b><span class="r-a">{watts[i]:.2f}</span><span class="r-d">{max(delta, 0):.2f}</span></b></div>'
            )
        base = '<span class="rail-base r-d">Baseline for the rows below</span>' if i == 0 else ""
        delta_total = "base" if i == 0 else _signed(wa - WORKLOADS[0][2])
        out.append(
            f"""        <div class="rail-line rail-row">
          <div class="cmp-name"><strong>{name}</strong><small>PSTR {SMC["PSTR"][i]:.2f} W, {GPU_IRQ[i]} GPU IRQ/s</small></div>
          <div class="rail-plot"><div class="rail-track">{"".join(segs)}{base}</div></div>
          <div class="rail-total"><span class="r-a">{wa:.2f} W</span><span class="r-d">{delta_total}</span><small>battery</small></div>
        </div>"""
        )
    return "\n".join(out)


def _render_rail_chips() -> str:
    return "\n".join(
        f'          <button class="rail-chip" type="button" aria-pressed="false" data-rail="{key}">'
        f'<i class="swatch" style="background:var(--rail-{key})"></i>{label}</button>'
        for key, label, _watts, _why in RAIL_SLICES
    )


def _render_rail_notes() -> str:
    notes = {}
    for key, label, watts, why in RAIL_SLICES:
        parts = [f"{WORKLOADS[0][0]} {watts[0]:.2f} W"]
        for i in range(1, len(WORKLOADS)):
            parts.append(f"{WORKLOADS[i][0]} {watts[i]:.2f} W ({_signed(watts[i] - watts[0])})")
        notes[key] = {"label": label, "text": f"{why} {' · '.join(parts)}."}
    return json.dumps(notes, ensure_ascii=False, indent=2).replace("<", "\\u003c")


def _render_rail_table() -> str:
    def row(label: str, desc: str, values: tuple, cls: str = "", rail: str = "", swatch: bool = False) -> str:
        cells = []
        for i, value in enumerate(values):
            col = ' class="col-base"' if i == 0 else ""
            delta = "base" if i == 0 else _signed(value - values[0])
            cells.append(f'<td{col}><span class="r-a">{value:.2f} W</span><span class="r-d">{delta}</span></td>')
        dot = f'<i class="swatch" style="background:var(--rail-{rail})"></i>' if swatch else ""
        attrs = (f' class="{cls}"' if cls else "") + (f' data-rail="{rail}"' if rail else "")
        return f'            <tr{attrs}><th scope="row">{dot}{label}<small>{desc}</small></th>{"".join(cells)}</tr>'

    irq = "".join(
        f'<td{" class=" + chr(34) + "col-base" + chr(34) if i == 0 else ""}>{v} /s</td>' for i, v in enumerate(GPU_IRQ)
    )
    change = "".join(
        f'<td{" class=" + chr(34) + "col-base" + chr(34) if i == 0 else ""}><span class="delta">{_pct(w[1], w[2])}</span></td>'
        for i, w in enumerate(WORKLOADS)
    )
    pack = [
        row("Battery, before", "Pack discharge before this work", tuple(w[1] for w in WORKLOADS), "is-before"),
        row("Battery, after", "<code>power_now</code>, 99.6 Wh pack", tuple(w[2] for w in WORKLOADS), "is-after"),
        f'            <tr><th scope="row">Change<small>After relative to before</small></th>{change}</tr>',
    ]
    rails = [
        row("PSTR", "Total system power, SMC board sensor", SMC["PSTR"]),
        row("PHPC", "SoC package, contains <code>PSVR</code>", SMC["PHPC"], "", "soc"),
        row("PSVR", "GPU, P-cluster, fabric; nested in <code>PHPC</code>", SMC["PSVR"], "nested", "psvr", True),
        row("PMVC", "3.8 V main: 3456×2234 panel TCON + DRAM", SMC["PMVC"], "", "panel"),
        row("PPMC+PPSC", "24-ch LPDDR5X; nested in <code>PMVC</code>", SMC["DRAM"], "nested", "dram", True),
        row("PDBR", "Mini-LED backlight, <code>bl=30/1000</code>, local dimming", SMC["PDBR"], "", "pdbr", True),
        row("P5SR", "5 V aux, USB, keyboard (<code>kbd=0</code>)", SMC["P5SR"], "", "aux", True),
        '            <tr><th scope="row">GPU IRQ/s<small><code>28a600000.mailbox-recv</code> wake rate</small></th>'
        + irq
        + "</tr>",
    ]
    return (
        "          <tbody>\n" + "\n".join(pack) + "\n          </tbody>\n"
        "          <tbody>\n" + "\n".join(rails) + "\n          </tbody>"
    )


def _mini(name: str, before: str, after: str, delta: str, ratio: float | None = None) -> str:
    """One Before → After line. ratio (after / before) adds true-to-scale mini bars."""
    bars = ""
    if ratio is not None:
        bars = (
            '<span class="mini-bars" aria-hidden="true"><i class="before" style="--v:100%"></i>'
            f'<i class="after" style="--v:{ratio * 100:.2f}%"></i></span>'
        )
    flow = f"<i>{before} →</i> {after}" if before else after
    return (
        f'            <li><span class="mini-name">{name}</span><span class="mini-flow">{flow}</span>'
        f'<span class="delta">{delta}</span>{bars}</li>'
    )


MINIS = {
    "__MINI_DISPLAY__": [
        _mini("GPU wakes during mpv", "242", "0.6 /s", "-99.8%", 0.6 / 242),
        _mini("mpv PSVR power over idle", "+1.93", "+0.07 W", "-1.86 W", 0.07 / 1.93),
        _mini("Unplugged HDMI rail", "150.5", "0 mW", "-150.5 mW", 0.0),
    ],
    "__MINI_IDLE__": [
        _mini("Static idle, battery", "3.49", "2.38 W", "-32%", 2.38 / 3.49),
        _mini("GL9755 SDXC reader state", "D0", "D3hot", "-0.19 W"),
    ],
    "__MINI_GPU__": [
        _mini("120fps scroll, battery", "15.50", "5.71 W", "-63%", 5.71 / 15.50),
        _mini("Hyprland passes per frame", "9", "1", "-8", 1 / 9),
        _mini("host_gpu load on scroll", "103", "31‰", "-70%", 31 / 103),
        _mini("Peak 3D, glmark2-wayland", "", "4962", "0% loss"),
    ],
    "__MINI_CPU__": [
        _mini("Idle daemon switches", "8.7", "0.0 /s", "-8.7 /s", 0.0),
        _mini("CLPC idle memory-fabric floor", "DCS 2", "DCS 0", "-2 steps"),
    ],
}


REPORT_BODY = """
    <section class="mast" aria-label="Report summary">
      <h1>M4 Max on Linux now uses up to 64% less power</h1>
      <p class="deck">
        Battery draw before and after a round of work across <strong>Linux 7.4 (k304)</strong>, <code>drm/apple</code>,
        <code>drm/aurora</code>, <strong>Mesa w77</strong>, <strong>Hyprland</strong>, <strong>ClearStem</strong>, and
        <strong>WKDM zswap</strong> on a 16-inch Apple M4 Max.
        Static idle lands at <strong>2.38 W</strong> (min <strong>2.34 W</strong>), breaking the 2.4 W barrier,
        with EL2 deep sleep working and peak 3D throughput unchanged.
      </p>
      <div class="dateline" aria-label="Hardware test parameters">
        <span>J616C · T6041</span>
        <span>Balanced profile</span>
        <span>Brightness bl=30/1000</span>
        <span>99.6 Wh battery</span>
        <span>Updated __UPDATED_STR__</span>
      </div>
    </section>

    <div class="glance" role="list" aria-label="Battery draw before and after, per workload">
__GLANCE__
    </div>
    <ul class="facts" aria-label="Other headline measurements">
      <li><b>2.34 W</b> lowest static idle, <b>-51%</b> vs macOS 4.78 W</li>
      <li><b>41.9 h</b> idle runtime, macOS 20.8 h</li>
      <li><b>4962</b> glmark2-wayland, <b>0% FPS loss</b></li>
      <li><b>0</b> GPU faults</li>
    </ul>

    <section class="block" id="workloads" aria-labelledby="h-workloads">
      <div class="flexhead">
        <h2 id="h-workloads">Before and after, by workload</h2>
        <div class="mode" role="radiogroup" aria-label="Switch chart units">
          <label class="is-checked"><input type="radio" name="unit" id="unit-watts" checked>Watts (W)</label>
          <label><input type="radio" name="unit" id="unit-hours">Battery Hours</label>
        </div>
      </div>
      <p class="section-lead">
        Same machine, same settings, keyboard backlight off. Switch to hours to see the same draw as projected runtime
        on a full <code>99.6 Wh</code> pack.
      </p>

      <div class="chart">
        <div class="chart-head">
          <div>
            <span class="u-w"><strong>Battery draw</strong>, lower is better</span>
            <span class="u-h"><strong>Projected runtime</strong>, higher is better</span>
          </div>
          <div class="legend" aria-label="Chart legend">
            <span><i class="swatch before"></i>Before</span>
            <span><i class="swatch after"></i>After</span>
            <span><i class="swatch ref"></i>macOS idle</span>
          </div>
        </div>
        <div class="cmp-body" style="--ref-w:__REF_W__%;--ref-h:__REF_H__%">
        <div class="cmp-line">
          <span class="spacer"></span>
          <div class="cmp-plot is-cap"><span class="ref-tag"><span class="u-w">macOS idle 4.78 W (20.8 h)</span><span class="u-h">macOS idle 20.8 h (4.78 W)</span></span></div>
          <span class="spacer"></span>
        </div>
__WORKLOAD_ROWS__
        <div class="cmp-line" aria-hidden="true">
          <span class="spacer"></span>
          <div class="ticks">__WORKLOAD_TICKS__</div>
          <span class="spacer"></span>
        </div>
        </div>
      </div>
    </section>

    <section class="block" id="rails" aria-labelledby="h-rails">
      <div class="flexhead">
        <h2 id="h-rails">Where the remaining watts go</h2>
        <div class="mode" role="radiogroup" aria-label="Switch rail display">
          <label class="is-checked"><input type="radio" name="railmode" id="rail-abs" checked>Absolute (W)</label>
          <label><input type="radio" name="railmode" id="rail-delta">+Δ vs Idle</label>
        </div>
      </div>
      <p class="section-lead">
        Current SMC power rails, split into slices that do not overlap. <code>PSVR</code> sits inside <code>PHPC</code>,
        and <code>PPMC+PPSC</code> sits inside <code>PMVC</code>, so each parent shows only its remainder.
      </p>

      <div class="chart" id="rail-box">
__RAIL_ROWS__
        <div class="rail-line" aria-hidden="true">
          <span class="spacer"></span>
          <div class="ticks">__RAIL_TICKS__</div>
          <span class="spacer"></span>
        </div>
        <div class="rail-legend" role="group" aria-label="Highlight one SMC rail">
__RAIL_CHIPS__
        </div>
        <p class="rail-readout" id="rail-readout" aria-live="polite">Hover a segment or pick a rail to follow it across every workload and the table below. Slices add up to more than battery draw because each regulator is measured at its own sensor.</p>
        <script type="application/json" id="rail-notes">__RAIL_NOTES__</script>
      </div>

      <div class="table-wrap" tabindex="0" role="region" aria-label="SMC rail table">
        <table class="rail-table">
          <thead>
            <tr>
              <th scope="col">Rail</th>
              <th scope="col" class="col-base">Static idle<small>baseline</small></th>
              <th scope="col">mpv<small>1080p60</small></th>
              <th scope="col">Browser video<small>1080p60</small></th>
              <th scope="col">Scroll<small>120fps</small></th>
            </tr>
          </thead>
__RAIL_TABLE__
        </table>
      </div>

      <div class="notes">
        <div>
          <h3>Why static idle hits a ~2.45 W lit-panel floor</h3>
          <p>
            With DPMS off (awake, Wi-Fi connected), the entire laptop draws <strong>1.05 W</strong>. Lighting the
            3456×2234 mini-LED display adds <strong>~1.35 W</strong> across <code>PMVC</code> panel timing electronics,
            <code>PDBR</code> backlight zones, and the 24 Hz DCP pipeline — placing measured Linux idle
            (<strong>2.38 W</strong> med, <strong>2.34 W</strong> min) right at the physical lit-panel floor.
          </p>
        </div>
        <div>
          <h3>Why the plane[45] underlay cuts mpv GPU power from +1.93&nbsp;W to +0.07&nbsp;W</h3>
          <p>
            Composited 1080p60 playback woke the GPU 242×/s to blit every frame (<strong>+1.93 W</strong> on
            <code>PSVR</code>, 8.83 W total). Punching a transparent <code>AR24</code> hole in <code>plane[35]</code>
            and flipping decoded <code>NV12</code> onto <code>plane[45]</code> lets DCP scale in hardware — cutting
            <code>PSVR</code> delta to <strong>+0.07 W</strong> at <strong>0.6 GPU IRQ/s</strong>.
          </p>
        </div>
      </div>
    </section>

    <section class="block" id="architecture" aria-labelledby="h-arch">
      <div class="flexhead">
        <h2 id="h-arch">What changed in each subsystem</h2>
      </div>
      <p class="section-lead">
        Each card starts with its measured before and after. Mini bars are drawn to scale within each line.
      </p>

      <div class="grid">
        <div class="panel">
          <h3>Display &amp; Mini-LED</h3>
          <p class="panel-scope">drm/apple</p>
          <ul class="mini" aria-label="Display improvements, before and after">
__MINI_DISPLAY__
          </ul>
          <ul class="points">
            <li><strong>FW27 idle cache (<code>state=4</code>):</strong> Locks static frames into 24 Hz hardware standing-frame replay with zero GPU wakes.</li>
            <li><strong><code>plane[45]</code> HW underlay:</strong> Linear <code>NV12</code>/<code>P010</code> hardware-scaled underlay beneath <code>AR24</code>/<code>AB4H</code> primary plane (<code>48/48</code> KUnit PASS).</li>
            <li><strong>300 ms BLM settle &amp; <code>FB_DAMAGE_CLIPS</code>:</strong> Decoupled mini-LED settle skips 9-swap synthetic re-settles on compact sub-zone edits (<code>&lt;= 128×64</code>, <code>&lt;= 3072 px</code>).</li>
            <li><strong>Opt-in <code>t6041_ext_idle_hdmi_rail</code>:</strong> Gates the unplugged DP2HDMI converter rail for <strong>-150.5 mW</strong> while keeping hotplug IRQ live.</li>
          </ul>
        </div>

        <div class="panel">
          <h3>Idle Floor &amp; Silicon Fabric</h3>
          <p class="panel-scope">pcie · pmgr · nvme · sdhci</p>
          <ul class="mini" aria-label="Idle floor improvements, before and after">
__MINI_IDLE__
          </ul>
          <ul class="points">
            <li><strong>Cold-boot T6041 <code>axi2af</code> gating:</strong> Enables PCIe and NVMe fabric auto-gating from boot rather than waiting for a suspend cycle.</li>
            <li><strong>8 unused boot-<code>CLKGATE→PWRGATE</code> domains:</strong> Safely lowers audited idle PMGR domains on T6041 (<code>52/52</code> KUnit PASS).</li>
            <li><strong>GL9755 SDXC <code>D3hot</code> &amp; <code>SN012776</code>:</strong> Runtime-suspends the card reader (<strong>-0.19 W</strong>) and completes amp <code>shutdown-dance</code> cleanly.</li>
            <li><strong>Scheduler wake hygiene:</strong> <code>psimon</code> E-core pinning and EAS zero-util wake steering keep background housekeeping off P-clusters.</li>
          </ul>
        </div>

        <div class="panel">
          <h3>GPU &amp; Compositor</h3>
          <p class="panel-scope">drm/aurora · Mesa · Hyprland</p>
          <ul class="mini" aria-label="GPU and compositor improvements, before and after">
__MINI_GPU__
          </ul>
          <ul class="points">
            <li><strong>Continuous &amp; graded CLPC effort:</strong> Smooth <code>schedutil</code> GPU effort + stepped T6041 <code>DCS 0 / SOC 0</code> decay cut light-load voltage while keeping <code>q=3</code> peak hold intact.</li>
            <li><strong>ABI-safe Hyprland <code>23.10</code> (0 header changes):</strong> 32 px TBDR damage snap, opaque rounded interior blend skip, 0 Hz idle timers, and paused underlay demotion.</li>
            <li><strong>Honest rejection of <code>LINEAR</code> RGB underlay:</strong> Uncompressed full-window scroll surfaces added <strong>+0.65 W</strong> DRAM bandwidth and broke <code>dp3</code>/sRGB color parity — dropped cleanly.</li>
            <li><strong>Hyprland layer <code>xray</code> blur fix (<code>omarchy-pkgs#6340</code>):</strong> Fixed missing <code>hasValue()</code> on layer <code>xray</code> rules, cutting compositor passes <strong>9 → 1/frame</strong> (22× less GPU time, <code>host_gpu 103‰ → 30‰</code>, <strong>-1.0 W</strong> on scroll).</li>
          </ul>
        </div>

        <div class="panel">
          <h3>CPU Scheduler, CLPC &amp; Daemons</h3>
          <p class="panel-scope">cpufreq · EAS · clpc · userspace</p>
          <ul class="mini" aria-label="CPU scheduler and daemon idle wakeups, before and after">
__MINI_CPU__
          </ul>
          <ul class="points">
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
        <h2 id="h-method">Methodology and hardware notes</h2>
      </div>
      <div class="method-list">
        <details class="method">
          <summary>Test hardware, brightness and sampling protocol</summary>
          <div class="m-body">
            <p>
              All numbers were recorded on a 16-inch <strong>Apple M4 Max (J616C · T6041, 32-core GPU / 14-core CPU)</strong> running
              <strong>Linux 7.4 (k304)</strong>, <code>Balanced</code> power profile (<code>schedutil</code>), internal
              3456×2234 mini-LED display at <code>bl=30/1000</code> (<code>apple-panel-bl</code>), keyboard backlight
              off (<code>0</code>), and Wi-Fi connected on a <strong>99.6 Wh</strong> battery pack.
            </p>
            <p>
              Each workload settled before sampling <code>macsmc-battery/power_now</code> and Apple SMC
              <code>macsmc-hwmon</code> rails at 2 Hz over 12-second windows alongside
              <code>28a600000.mailbox-recv</code> GPU IRQ counters. Runtime projections divide <code>99.6 Wh</code>
              by steady-state mean battery draw,
              so the last digit can differ by 0.1 h from dividing the rounded watts shown here. Static idle macOS reference (<code>4.78 W</code>, 20.8 h) is shown
              at matched display brightness for context.
            </p>
          </div>
        </details>
        <details class="method">
          <summary>SMC power rail nesting formula</summary>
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
              combined sum of individual point-of-load VR sensors sits __VR_LO__–__VR_HI__% above board-level <code>PSTR</code> due
              to regulator conversion and sensor placement offsets; both <code>PSTR</code> and pack-level
              <code>power_now</code> are reported explicitly in the table.
            </p>
          </div>
        </details>
        <details class="method">
          <summary>Peak 3D throughput check</summary>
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
        <h2 id="h-ledger">Public PR ledger</h2>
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
          <button class="filter-btn active" data-filter="all" type="button" aria-pressed="true">All</button>
          <button class="filter-btn" data-filter="milestone" type="button" aria-pressed="false">Milestones</button>
          <button class="filter-btn" data-filter="linux" type="button" aria-pressed="false">Linux</button>
          <button class="filter-btn" data-filter="mesa" type="button" aria-pressed="false">Mesa</button>
          <button class="filter-btn" data-filter="omarchy" type="button" aria-pressed="false">Omarchy</button>
          <button class="filter-btn" data-filter="open" type="button" aria-pressed="false">Open</button>
          <button class="filter-btn" data-filter="merged" type="button" aria-pressed="false">Merged</button>
        </div>
        <input class="ledger-search" id="feed-search" type="search" placeholder="Search PR #, repo, keyword…" aria-label="Search engineering ledger">
        <span class="count-note" id="visible-count" role="status">Showing __TOTAL_COUNT__ of __TOTAL_COUNT__</span>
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

    vr_over = [
        (sum(watts[i] for _k, _l, watts, _w in RAIL_SLICES) / pstr - 1) * 100 for i, pstr in enumerate(SMC["PSTR"])
    ]
    body = REPORT_BODY
    for key, lines in MINIS.items():
        body = body.replace(key, "\n".join(lines))

    body_html = (
        body.replace("__UPDATED_STR__", html.escape(updated_str))
        .replace("__GLANCE__", _render_glance())
        .replace("__REF_W__", f"{MACOS_IDLE[0] / WATT_AXIS * 100:.2f}")
        .replace("__REF_H__", f"{MACOS_IDLE[1] / HOUR_AXIS * 100:.2f}")
        .replace("__WORKLOAD_ROWS__", _render_workload_rows())
        .replace(
            "__WORKLOAD_TICKS__",
            _render_ticks(WATT_AXIS, 4, "W", "u-w") + _render_ticks(HOUR_AXIS, 4, "h", "u-h"),
        )
        .replace("__RAIL_ROWS__", _render_rail_rows())
        .replace(
            "__RAIL_TICKS__",
            _render_ticks(RAIL_AXIS_ABS, 3, "W", "r-a", ".1f") + _render_ticks(RAIL_AXIS_DELTA, 3, "W", "r-d", "+.1f"),
        )
        .replace("__RAIL_CHIPS__", _render_rail_chips())
        .replace("__RAIL_NOTES__", _render_rail_notes())
        .replace("__RAIL_TABLE__", _render_rail_table())
        .replace("__VR_LO__", f"{min(vr_over):.0f}")
        .replace("__VR_HI__", f"{max(vr_over):.0f}")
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
  <meta name="theme-color" content="#0b0d11">
  <link rel="alternate" type="application/rss+xml" title="{html.escape(FEED_TITLE)} (RSS 2.0)" href="{FEED_URL}">
  <link rel="alternate" type="application/atom+xml" title="{html.escape(FEED_TITLE)} (Atom 1.0)" href="{ATOM_URL}">
  <style>{HTML_CSS}  </style>
</head>
<body>
  <div class="wrap">
    <header class="topbar">
      <div class="brand">
        <svg viewBox="0 0 18 18" aria-hidden="true">
          <rect x="1" y="3" width="16" height="5" rx="1" fill="#5f6b80"/>
          <rect x="1" y="10" width="7" height="5" rx="1" fill="#10b981"/>
        </svg>
        <span>AxxzyWasTaken / M4 Max Linux lab</span>
      </div>
      <nav class="top-nav" aria-label="Feed and repository links">
        <a href="feed.xml">RSS 2.0</a>
        <a href="atom.xml">Atom 1.0</a>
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
