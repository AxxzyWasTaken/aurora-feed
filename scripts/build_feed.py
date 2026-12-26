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
SITE_TITLE = "M4 Max on Linux: up to 2.8× the battery life"
FEED_TITLE = "AxxzyWasTaken // Aurora Apple Silicon Feed"
SITE_DESC = (
    "Measured battery life of a 16-inch M4 Max MacBook Pro running Linux, before and after: 32% to 64% less power. "
    "Where the gains come from in plain English, plus a live changelog of the public Linux, Mesa and Omarchy work."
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
                "plain_title": entry.get("plain_title"),
                "plain_summary": entry.get("plain_summary"),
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

    plain_title = item.get("plain_title")
    plain_summary = item.get("plain_summary")
    title_html = html.escape(plain_title or item["title"])
    repo_html = html.escape(repo_label)
    url_html = html.escape(item["url"])
    date_ymd = html.escape(_fmt_ymd(item["date"]))
    date_full = html.escape(_fmt_short_date(item["date"]))
    summary_html = html.escape(plain_summary or item["summary"])

    search_blob = " ".join(
        [
            repo_label,
            item["title"],
            plain_title or "",
            item["summary"],
            plain_summary or "",
            " ".join(item["details"]),
            " ".join(item["tags"]),
        ]
    ).lower()
    search_attr = html.escape(search_blob, quote=True)

    details_html = ""
    if item["details"]:
        points = [item["title"], item["summary"]] if plain_summary else []
        chips = "".join(f"<li>{html.escape(d)}</li>" for d in points + item["details"])
        details_html = (
            f'<details class="more"><summary>Technical details</summary><ul class="tech">{chips}</ul></details>'
        )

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
      --bg: #0b1726;
      --surface: #12243a;
      --raised: #1b324d;
      --edge: #24405c;
      --edge-hi: #46678a;
      --ink: #eef5f6;
      --dim: #abbdce;
      --before: #64809e;
      --after: #8be585;
      --after-ink: #a8f69b;
      --after-soft: rgba(168, 246, 155, 0.13);
      --link: #e6b0e5;
      --rail-psvr: #338ced;
      --rail-soc: #e76624;
      --rail-dram: #9887ef;
      --rail-panel: #d28e05;
      --rail-pdbr: #e24d8b;
      --rail-aux: #c3d0dd;
      --mono: ui-monospace, "SFMono-Regular", Menlo, Monaco, Consolas, "Liberation Mono", monospace;
      --sans: Inter, -apple-system, BlinkMacSystemFont, "Segoe UI", "Helvetica Neue", Arial, sans-serif;
      --ease: 320ms cubic-bezier(0.22, 1, 0.36, 1);
    }

    * { box-sizing: border-box; }
    html { scroll-behavior: smooth; scroll-padding-top: 24px; -webkit-text-size-adjust: 100%; }

    body {
      margin: 0;
      background: var(--bg);
      color: var(--ink);
      font: 400 17px/1.65 var(--sans);
      -webkit-font-smoothing: antialiased;
    }

    ::selection { background: rgba(163, 62, 162, 0.55); }
    :focus-visible { outline: 2px solid var(--link); outline-offset: 3px; border-radius: 3px; }

    a { color: var(--link); text-decoration: underline; text-decoration-thickness: 1px; text-underline-offset: 3px; }
    a:hover { text-decoration-thickness: 2px; }
    strong { font-weight: 650; }

    code {
      font-family: var(--mono);
      font-size: 0.87em;
      color: var(--ink);
      background: var(--raised);
      padding: 0.1em 0.36em;
      border-radius: 4px;
      overflow-wrap: anywhere;
    }

    .wrap {
      position: relative;
      max-width: 1080px;
      margin: 0 auto;
      padding: 0 clamp(18px, 4vw, 40px) 64px;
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

    /* Fluted-glass aurora behind the masthead. Pure CSS, fades out before the text column. */
    .aurora {
      position: absolute;
      inset: 0 0 auto 0;
      height: 560px;
      pointer-events: none;
      background:
        repeating-linear-gradient(90deg, rgba(255, 255, 255, 0.10) 0 1px, rgba(255, 255, 255, 0.02) 2px, rgba(11, 23, 38, 0.42) 34px),
        radial-gradient(46% 62% at 74% 16%, rgba(130, 179, 103, 0.85), transparent 72%),
        radial-gradient(34% 58% at 96% 34%, rgba(163, 62, 162, 0.85), transparent 74%),
        radial-gradient(52% 78% at 56% 0%, rgba(11, 96, 71, 0.95), transparent 76%);
      -webkit-mask-image: linear-gradient(100deg, transparent 38%, #000 88%), linear-gradient(#000 20%, transparent 96%);
      mask-image: linear-gradient(100deg, transparent 38%, #000 88%), linear-gradient(#000 20%, transparent 96%);
      -webkit-mask-composite: source-in;
      mask-composite: intersect;
      opacity: 0.8;
    }

    /* Top bar */
    .topbar {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 10px 28px;
      padding: 22px 0;
      font-size: 15px;
    }
    .brand { font-weight: 650; }
    .top-nav { display: flex; align-items: center; flex-wrap: wrap; gap: 6px 24px; }
    .top-nav a { color: var(--ink); text-decoration: none; }
    .top-nav a:hover { text-decoration: underline; }

    .copy-btn, .filter-btn, .rail-chip, .more-btn {
      font: 550 15px/1.2 var(--sans);
      padding: 9px 13px;
      border: 1px solid var(--edge-hi);
      border-radius: 7px;
      background: transparent;
      color: var(--ink);
      cursor: pointer;
      transition: border-color 140ms ease, background 140ms ease;
    }
    .copy-btn:hover, .filter-btn:hover, .rail-chip:hover, .more-btn:hover { background: var(--raised); border-color: var(--dim); }
    .copy-btn.copied { color: var(--after-ink); border-color: var(--after); }

    /* Masthead */
    .mast { position: relative; padding: clamp(40px, 7vw, 84px) 0 clamp(36px, 5vw, 56px); }
    h1 {
      margin: 0 0 22px;
      font-size: clamp(38px, 6.2vw, 66px);
      font-weight: 700;
      line-height: 1.06;
      letter-spacing: -0.03em;
      text-wrap: balance;
    }
    .deck { margin: 0; max-width: 58ch; font-size: clamp(18px, 1.9vw, 20px); line-height: 1.6; }
    .deck + .deck { margin-top: 14px; }

    /* Section rhythm */
    section.block { padding-top: clamp(64px, 9vw, 104px); }
    section#workloads { padding-top: 0; }
    .flexhead {
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 14px 24px;
      margin-bottom: 12px;
    }
    h2 {
      margin: 0;
      font-size: clamp(27px, 3.4vw, 38px);
      font-weight: 690;
      line-height: 1.18;
      letter-spacing: -0.022em;
      text-wrap: balance;
    }
    .section-lead { margin: 0 0 28px; max-width: 64ch; color: var(--dim); }
    .section-lead strong { color: var(--ink); }
    .section-lead.is-answer { font-size: clamp(18px, 1.9vw, 20px); color: var(--ink); margin-bottom: 14px; }

    /* Segmented toggle */
    .mode {
      display: inline-flex;
      gap: 2px;
      padding: 3px;
      background: var(--surface);
      border: 1px solid var(--edge-hi);
      border-radius: 9px;
    }
    .mode label {
      position: relative;
      padding: 9px 15px;
      border-radius: 6px;
      font-size: 15px;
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
    .u-w, .r-d { display: none; }
    .is-watts .u-w, .is-delta .r-d { display: revert; }
    .is-watts .u-h, .is-delta .r-a { display: none; }
    #workloads:has(#unit-watts:checked) .u-w { display: revert; }
    #workloads:has(#unit-watts:checked) .u-h { display: none; }
    #rails:has(#rail-delta:checked) .r-d { display: revert; }
    #rails:has(#rail-delta:checked) .r-a { display: none; }

    /* Before / After paired bars */
    .chart {
      background: var(--surface);
      border-radius: 14px;
      padding: 26px 30px 12px;
    }
    .chart-head {
      display: flex;
      justify-content: space-between;
      align-items: baseline;
      flex-wrap: wrap;
      gap: 8px 24px;
      margin-bottom: 10px;
      font-size: 15.5px;
      color: var(--dim);
    }
    .chart-head strong { color: var(--ink); }
    .legend { display: flex; flex-wrap: wrap; gap: 6px 20px; }
    .legend > span { display: inline-flex; align-items: center; gap: 8px; }
    .swatch { display: inline-block; flex: none; width: 13px; height: 13px; border-radius: 3px; }
    .swatch.before { background: var(--before); }
    .swatch.after { background: var(--after); }
    .swatch.ref { border: 2px solid var(--dim); }

    .cmp-row {
      display: grid;
      grid-template-columns: 218px minmax(0, 1fr) 142px;
      column-gap: 26px;
      align-items: center;
      padding: 18px 0;
      border-top: 1px solid var(--edge);
    }
    .cmp-name strong { display: block; font-size: 17.5px; line-height: 1.35; }
    .cmp-name small { display: block; margin-top: 3px; font-size: 15px; line-height: 1.45; color: var(--dim); }

    .bar-line { --v: var(--h); display: flex; align-items: center; gap: 10px; height: 28px; }
    .is-watts .bar-line { --v: var(--w); }
    #workloads:has(#unit-watts:checked) .bar-line { --v: var(--w); }
    .bar-line + .bar-line { margin-top: 3px; }
    .bar {
      flex: none;
      width: calc((100% - 74px) * var(--v));
      height: 100%;
      border-radius: 0 4px 4px 0;
      transition: width var(--ease);
    }
    .before > .bar { background: var(--before); }
    .after > .bar { background: var(--after); }
    .ref > .bar { border: 2px solid var(--dim); border-left: 0; }
    .bar-val { font-size: 15.5px; font-weight: 550; font-variant-numeric: tabular-nums; white-space: nowrap; color: var(--dim); }
    .after > .bar-val { font-size: 18px; font-weight: 700; color: var(--ink); }

    .cmp-result { text-align: right; line-height: 1.35; }
    .cmp-result b { display: block; font-size: 23px; font-weight: 700; letter-spacing: -0.015em; color: var(--after-ink); white-space: nowrap; }
    .cmp-result span { font-size: 15px; color: var(--dim); white-space: nowrap; }

    /* Three plain statements under the chart */
    .takeaways { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 24px 40px; margin: 34px 0 0; }
    .takeaways dt { font-size: 18px; font-weight: 650; line-height: 1.35; }
    .takeaways dd { margin: 5px 0 0; font-size: 16px; line-height: 1.55; color: var(--dim); }

    /* Expandable technical detail */
    details.more > summary, details.method > summary { cursor: pointer; list-style: none; }
    details.more > summary::-webkit-details-marker, details.method > summary::-webkit-details-marker { display: none; }
    details.more > summary {
      display: inline-flex;
      align-items: center;
      gap: 9px;
      padding: 6px 0;
      font-size: 15.5px;
      font-weight: 550;
      color: var(--link);
    }
    details.more > summary::before { content: "+"; font: 500 18px/1 var(--mono); }
    details.more[open] > summary::before { content: "−"; }
    details.more > summary:hover { text-decoration: underline; text-underline-offset: 3px; }
    .chart-more { margin-top: 26px; }

    /* Four layers */
    .layer {
      display: grid;
      grid-template-columns: 300px minmax(0, 1fr);
      grid-template-areas: "head body" "nums body";
      grid-template-rows: auto 1fr;
      gap: 18px 52px;
      padding: 38px 0 34px;
      border-top: 1px solid var(--edge);
    }
    .layers { margin-top: 36px; }
    .layer:last-child { border-bottom: 1px solid var(--edge); }
    .layer-head { grid-area: head; }
    .layer-head h3 { margin: 0; font-size: 23px; font-weight: 670; line-height: 1.25; letter-spacing: -0.014em; }
    .layer-head p { margin: 7px 0 0; font-size: 15.5px; line-height: 1.5; color: var(--dim); }
    .layer-body { grid-area: body; max-width: 62ch; }
    .layer-sum { margin: 0 0 14px; font-size: 20px; font-weight: 600; line-height: 1.42; letter-spacing: -0.008em; }
    .plain { margin: 0 0 14px; padding-left: 20px; }
    .plain li + li { margin-top: 8px; }
    .plain li::marker { color: var(--edge-hi); }
    .nums { grid-area: nums; margin: 0; padding: 0; list-style: none; }
    .nums li { padding: 9px 0; }
    .nums .n-name { display: block; font-size: 15px; line-height: 1.4; color: var(--dim); }
    .nums .n-flow { display: block; font-size: 19px; font-weight: 680; line-height: 1.35; font-variant-numeric: tabular-nums; }
    .nums .n-flow i { font-style: normal; font-weight: 500; color: var(--dim); }
    .nums .n-flow em { margin-left: 8px; font-style: normal; font-size: 15px; font-weight: 600; color: var(--after-ink); white-space: nowrap; }

    .tech { margin: 6px 0 4px; padding: 18px 20px 18px 38px; border-radius: 10px; background: var(--surface); font-size: 15.5px; line-height: 1.6; color: var(--dim); }
    .tech li + li { margin-top: 10px; }
    .tech li::marker { color: var(--edge-hi); }
    .tech strong { color: var(--ink); }

    /* Power rail stacks */
    .rail-legend { display: flex; flex-wrap: wrap; gap: 8px; margin: 0 0 6px; }
    .rail-chip { display: inline-flex; align-items: center; gap: 9px; padding: 8px 12px; border-color: var(--edge); }
    .rail-chip .code { font: 500 13px/1.2 var(--mono); color: var(--dim); }
    .rail-chip.active { border-color: var(--ink); background: var(--raised); }
    .rail-readout { margin: 12px 0 16px; min-height: 5em; max-width: 78ch; font-size: 16px; line-height: 1.6; color: var(--dim); }
    .rail-readout { text-wrap: pretty; }
    .rail-readout strong { color: var(--ink); }

    .rail-row {
      display: grid;
      grid-template-columns: 218px minmax(0, 1fr) 84px;
      column-gap: 26px;
      align-items: center;
      padding: 14px 0;
      border-top: 1px solid var(--edge);
    }
    .rail-track { display: flex; height: 34px; }
    .rail-seg {
      container-type: inline-size;
      width: var(--a);
      height: 100%;
      border-right: 2px solid var(--surface);
      background: var(--c);
      background-clip: padding-box;
      color: #08111c;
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
      font-size: 14px;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }
    @container (min-width: 36px) { .rail-seg b { display: flex; } }
    .rail-base { align-self: center; font-size: 15px; color: var(--dim); }
    .rail-total { text-align: right; font-size: 18px; font-weight: 700; line-height: 1.3; white-space: nowrap; font-variant-numeric: tabular-nums; }
    .rail-total small { display: block; font-size: 14px; font-weight: 500; color: var(--dim); }

    [data-active-rail] .rail-seg { opacity: 0.22; }
    [data-active-rail] .rail-seg.is-on { opacity: 1; }
    .data-table tr.is-on > *, .data-table tr.is-on > th:first-child { background: var(--raised); }

    .table-wrap { margin-top: 12px; overflow-x: auto; border-radius: 12px; background: var(--surface); }
    .data-table { width: 100%; border-collapse: separate; border-spacing: 0; font-size: 16px; }
    .data-table th, .data-table td {
      padding: 12px 16px;
      border-bottom: 1px solid var(--edge);
      text-align: right;
      white-space: nowrap;
    }
    .data-table tbody:last-child tr:last-child > * { border-bottom: 0; }
    .data-table thead th { font-size: 15px; font-weight: 600; line-height: 1.35; vertical-align: bottom; }
    .data-table thead small { display: block; font-size: 13.5px; font-weight: 500; color: var(--dim); }
    .data-table th:first-child { position: sticky; left: 0; z-index: 1; background: var(--surface); text-align: left; font-weight: 600; }
    .data-table tbody th small {
      display: block;
      min-width: 11em;
      font-size: 14.5px;
      font-weight: 400;
      line-height: 1.5;
      color: var(--dim);
      white-space: normal;
    }
    .data-table tbody th .swatch { margin-right: 9px; vertical-align: -1px; }
    .data-table td { font-weight: 550; font-variant-numeric: tabular-nums; }
    .data-table td.note { text-align: left; font-weight: 400; font-size: 15px; color: var(--dim); white-space: normal; min-width: 14em; }
    .data-table th.note { text-align: left; }
    .data-table tr.nested th:first-child { padding-left: 40px; }
    .data-table tr.is-before td { color: var(--dim); }
    .data-table tr.is-after td { font-weight: 700; }
    .data-table td small { display: block; font-size: 14.5px; font-weight: 400; line-height: 1.5; color: var(--dim); }
    .data-table .down { color: var(--after-ink); }
    .data-table tbody + tbody tr:first-child > * { border-top: 1px solid var(--edge-hi); }

    .notes { display: grid; grid-template-columns: 1fr 1fr; gap: 32px 52px; margin-top: 44px; }
    .notes h3 { margin: 0 0 8px; font-size: 20px; font-weight: 660; line-height: 1.35; letter-spacing: -0.01em; text-wrap: balance; }
    .notes p { margin: 0 0 8px; font-size: 16.5px; color: var(--dim); }
    .notes strong { color: var(--ink); }
    .notes .tech { padding-left: 20px; }

    /* Method */
    .method-list { border-top: 1px solid var(--edge); }
    details.method { border-bottom: 1px solid var(--edge); }
    details.method > summary {
      display: flex;
      align-items: center;
      justify-content: space-between;
      gap: 16px;
      padding: 18px 0;
      font-size: 18px;
      font-weight: 600;
      line-height: 1.4;
    }
    details.method > summary::after { content: "+"; font: 500 22px/1 var(--mono); color: var(--dim); }
    details.method[open] > summary::after { content: "−"; }
    details.method > summary:hover { color: var(--link); }
    .m-body { padding: 0 0 24px; max-width: 70ch; font-size: 16.5px; color: var(--dim); }
    .m-body p { margin: 0 0 14px; }
    .m-body p:last-child { margin-bottom: 0; }
    .m-body strong { color: var(--ink); }
    .names { display: grid; grid-template-columns: max-content minmax(0, 1fr); gap: 10px 26px; margin: 0; }
    .names dt { font-weight: 600; color: var(--ink); }
    .names dd { margin: 0; }

    /* Changelog */
    .ledger-tools { display: flex; flex-wrap: wrap; align-items: center; gap: 12px 14px; padding-bottom: 18px; }
    .filter-group { display: flex; flex-wrap: wrap; gap: 7px; }
    .filter-btn { border-color: var(--edge); }
    .filter-btn.active { background: var(--ink); border-color: var(--ink); color: var(--bg); }
    .ledger-search {
      flex: 1 1 220px;
      max-width: 300px;
      margin-left: auto;
      padding: 9px 13px;
      font: 400 16px/1.3 var(--sans);
      background: var(--surface);
      color: var(--ink);
      border: 1px solid var(--edge-hi);
      border-radius: 7px;
    }
    .ledger-search::placeholder { color: var(--dim); opacity: 1; }

    .ledger-row {
      display: grid;
      grid-template-columns: 96px minmax(0, 1fr) 96px;
      align-items: start;
      gap: 18px;
      padding: 19px 0;
      border-top: 1px solid var(--edge);
    }
    .pill {
      display: inline-block;
      min-width: 86px;
      padding: 4px 9px;
      border-radius: 6px;
      font-size: 14px;
      font-weight: 600;
      line-height: 1.35;
      text-align: center;
    }
    .pill-milestone { background: rgba(163, 62, 162, 0.34); color: #f4cdf3; }
    .pill-merged { background: rgba(152, 135, 239, 0.22); color: #d0c7fc; }
    .pill-open { background: var(--after-soft); color: var(--after-ink); }
    .pill-draft, .pill-closed { background: var(--raised); color: var(--dim); }
    .ledger-repo { display: block; font-size: 14.5px; line-height: 1.45; color: var(--dim); overflow-wrap: anywhere; }
    .ledger-title { font-size: 17px; font-weight: 600; line-height: 1.42; color: var(--ink); text-decoration: none; overflow-wrap: anywhere; }
    .ledger-title:hover { text-decoration: underline; }
    .ledger-summary { margin: 5px 0 0; max-width: 74ch; font-size: 15.5px; line-height: 1.55; color: var(--dim); }
    .ledger-row:not(.is-milestone) .ledger-summary {
      overflow: hidden;
      display: -webkit-box;
      -webkit-line-clamp: 2;
      -webkit-box-orient: vertical;
    }
    .ledger-row .more { margin-top: 4px; }
    .ledger-date { text-align: right; font-size: 14.5px; line-height: 1.8; color: var(--dim); white-space: nowrap; font-variant-numeric: tabular-nums; }
    .ledger-foot { display: flex; align-items: center; flex-wrap: wrap; gap: 12px 20px; padding-top: 20px; border-top: 1px solid var(--edge); }
    .count-note { font-size: 15px; color: var(--dim); font-variant-numeric: tabular-nums; }
    .ledger-empty { padding: 34px 0; border-top: 1px solid var(--edge); color: var(--dim); }

    footer {
      margin-top: 72px;
      display: flex;
      justify-content: space-between;
      align-items: center;
      flex-wrap: wrap;
      gap: 14px 28px;
      font-size: 15px;
      color: var(--dim);
    }
    .foot-links { display: flex; align-items: center; flex-wrap: wrap; gap: 10px 20px; }

    /* Responsive */
    @media (max-width: 940px) {
      .cmp-row { grid-template-columns: 180px minmax(0, 1fr) 128px; column-gap: 20px; }
      .rail-row { grid-template-columns: 180px minmax(0, 1fr) 76px; column-gap: 20px; }
      .layer { grid-template-columns: 240px minmax(0, 1fr); column-gap: 36px; }
    }
    @media (max-width: 760px) {
      .top-nav { gap: 4px 18px; }
      .aurora { height: 420px; opacity: 0.5; }
      .chart { padding: 20px 18px 6px; margin-inline: -6px; }
      .cmp-row, .rail-row { grid-template-columns: minmax(0, 1fr) auto; gap: 12px 16px; }
      .cmp-plot, .rail-plot { grid-column: 1 / -1; grid-row: 2; }
      .cmp-result, .rail-total { grid-column: 2; grid-row: 1; }
      .cmp-result b { font-size: 20px; }
      .takeaways, .notes { grid-template-columns: 1fr; }
      .layer { grid-template-columns: minmax(0, 1fr); grid-template-areas: "head" "body" "nums"; grid-template-rows: none; padding: 30px 0 26px; }
      .tech { padding: 16px 16px 16px 32px; }
      .notes .tech { padding-left: 16px; }
      .data-table th, .data-table td { padding: 11px 13px; }
      .data-table tbody th small { min-width: 0; max-width: 170px; }
      .data-table tr.nested th:first-child { padding-left: 26px; }
      .rail-readout { min-height: 9em; }
      .rail-chip .code { display: none; }
      .names { grid-template-columns: 1fr; gap: 2px; }
      .names dd { margin-bottom: 12px; }
      .ledger-search { max-width: none; margin-left: 0; }
      .ledger-row { grid-template-columns: minmax(0, 1fr) auto; gap: 9px 12px; }
      .ledger-main { grid-column: 1 / -1; grid-row: 2; }
    }
    @media (prefers-reduced-motion: reduce) {
      html { scroll-behavior: auto; }
      *, *::before, *::after { transition: none !important; }
    }
    @media (forced-colors: active) {
      .bar, .rail-seg, .swatch { forced-color-adjust: none; }
      .aurora { display: none; }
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
      bindSegmented("workloads", "unit-watts", "is-watts");
      bindSegmented("rails", "rail-delta", "is-delta");

      /* Power sensor spotlight: chips, segments and table rows share one selection */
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

      /* Changelog filtering, search and the short first view */
      var buttons = Array.from(document.querySelectorAll(".filter-btn"));
      var rows = Array.from(document.querySelectorAll("#feed .ledger-row"));
      var searchInput = document.getElementById("feed-search");
      var countEl = document.getElementById("visible-count");
      var emptyEl = document.getElementById("ledger-empty");
      var total = rows.length;
      var moreBtn = document.getElementById("ledger-more");
      var FIRST_VIEW = 12;
      var expanded = false;
      var activeFilter = "all";

      function applyLedgerFilters() {
        var q = searchInput ? searchInput.value.trim().toLowerCase() : "";
        var matched = 0;
        var shown = 0;
        rows.forEach(function (row) {
          var tags = (row.getAttribute("data-tags") || "").split(/\s+/);
          var hay = row.getAttribute("data-search") || "";
          var match = (activeFilter === "all" || tags.includes(activeFilter)) && (!q || hay.indexOf(q) !== -1);
          if (match) matched += 1;
          var visible = match && (expanded || q || matched <= FIRST_VIEW);
          row.classList.toggle("hidden", !visible);
          if (visible) shown += 1;
        });
        if (countEl) {
          countEl.textContent = "Showing " + shown + " of " + (matched === total ? total : matched + " matching");
        }
        if (moreBtn) {
          moreBtn.textContent = "Show all " + matched;
          moreBtn.classList.toggle("hidden", shown === matched);
        }
        if (emptyEl) {
          emptyEl.classList.toggle("hidden", shown !== 0);
        }
      }

      /* Feed readers link straight to a row: make sure it is visible first */
      function revealHashRow() {
        var id = decodeURIComponent(window.location.hash.slice(1));
        var row = id ? document.getElementById(id) : null;
        if (!row || rows.indexOf(row) === -1 || !row.classList.contains("hidden")) return;
        expanded = true;
        activeFilter = "all";
        if (searchInput) searchInput.value = "";
        buttons.forEach(function (b) {
          var on = b.getAttribute("data-filter") === "all";
          b.classList.toggle("active", on);
          b.setAttribute("aria-pressed", String(on));
        });
        applyLedgerFilters();
        row.scrollIntoView();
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
      if (moreBtn) {
        moreBtn.addEventListener("click", function () {
          var firstHidden = rows.find(function (row) { return row.classList.contains("hidden"); });
          expanded = true;
          applyLedgerFilters();
          var link = firstHidden && firstHidden.querySelector(".ledger-title");
          if (link) link.focus({ preventScroll: true });
        });
      }
      window.addEventListener("hashchange", revealHashRow);
      window.addEventListener("pageshow", applyLedgerFilters);
      applyLedgerFilters();
      revealHashRow();
    })();
"""


# ── Measured J616C numbers. Every bar, result, table cell and hover note below is
#    rendered from these tables, so a value only ever has to be edited once. ──
MACOS_IDLE = (4.78, 20.8)  # W, h
WATT_AXIS = 15.5
HOUR_AXIS = 41.9

# Watts are battery-draw medians; hours are 99.6 Wh / mean draw. smc: column in SMC / GPU_IRQ.
WORKLOADS = [
    {
        "name": "Screen on, doing nothing",
        "plain": "The desktop is just sitting there",
        "tech_name": "Static idle",
        "w": (3.49, 2.38), "min": 2.34, "h": (28.5, 41.9), "smc": 0,
        "tech": "Linux 7.4 k304, <code>bl=30</code>",
    },
    {
        "name": "Light desktop use",
        "plain": "Windows and menus updating",
        "tech_name": "Active desktop",
        "w": (5.50, 3.04), "min": 2.91, "h": (18.1, 32.7), "smc": None,
        "tech": "60 Hz UI compositing, <code>DCS 0 / SOC 0</code>",
    },
    {
        "name": "Video in a window",
        "plain": "1080p at 60 fps in a video player",
        "tech_name": "Windowed mpv 1080p60",
        "w": (8.83, 3.16), "min": 3.07, "h": (11.3, 31.6), "smc": 1,
        "tech": "<code>plane[45]</code> NV12 hardware underlay, 0.6 GPU IRQ/s",
    },
    {
        "name": "Video in the browser",
        "plain": "1080p at 60 fps on a web page",
        "tech_name": "Browser video 1080p60",
        "w": (8.50, 3.56), "min": 3.31, "h": (11.7, 28.0), "smc": 2,
        "tech": "Helium, VP9, VA-API hardware decode, 120.7 GPU IRQ/s",
    },
    {
        "name": "Nonstop scrolling",
        "plain": "A page moving constantly at 120 fps",
        "tech_name": "120fps nonstop scroll",
        "w": (15.50, 5.71), "min": 5.64, "h": (6.4, 17.5), "smc": 3,
        "tech": "<code>fps=120 long=0</code>, <code>host_gpu 31‰</code>, <code>DCS 0 / SOC 0</code>, 483.1 GPU IRQ/s",
    },
]
RAIL_WORKLOADS = [w for w in WORKLOADS if w["smc"] is not None]

# SMC sensors per workload, in RAIL_WORKLOADS order.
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
RAIL_AXIS_ABS = 6.3
RAIL_AXIS_DELTA = 3.7

# Non-overlapping slices: key, plain name, sensor name, watts per workload, explanation.
RAIL_SLICES = [
    (
        "psvr",
        "GPU & big CPU cores",
        "PSVR",
        SMC["PSVR"],
        "The graphics processor, the fast CPU cores and the links between them.",
    ),
    (
        "soc",
        "Rest of the chip",
        "PHPC − PSVR",
        tuple(p - c for p, c in zip(SMC["PHPC"], SMC["PSVR"])),
        "Everything else on the M4 Max: small CPU cores, display engine, video decoder and cache.",
    ),
    ("dram", "Memory", "PPMC + PPSC", SMC["DRAM"], "The 36 GB of RAM (24-channel LPDDR5X)."),
    (
        "panel",
        "Screen electronics",
        "PMVC − memory",
        tuple(p - c for p, c in zip(SMC["PMVC"], SMC["DRAM"])),
        "The circuits that drive the display's pixels, plus other parts on the same 3.8 V supply.",
    ),
    ("pdbr", "Screen backlight", "PDBR", SMC["PDBR"], "The mini-LED lights behind the picture, at brightness 30 of 1000."),
    ("aux", "USB & keyboard", "P5SR", SMC["P5SR"], "The 5 V supply for ports and accessories, with the keyboard light off."),
]


def _signed(value: float) -> str:
    return f"{value:+.2f} W" if abs(value) >= 0.005 else "0.00 W"


def _less(before: float, after: float) -> str:
    return f"{(before - after) / before * 100:.0f}%"


def _bar(cls: str, label: str, watts: float, hours: float) -> str:
    return (
        f'<div class="bar-line {cls}" style="--w:{watts / WATT_AXIS:.4f};--h:{hours / HOUR_AXIS:.4f}">'
        f'<span class="bar"></span><span class="bar-val"><span class="sr-only">{label} </span>'
        f'<span class="u-h">{hours:.1f} h</span><span class="u-w">{watts:.2f} W</span></span></div>'
    )


def _render_workload_rows() -> str:
    out = []
    for i, w in enumerate(WORKLOADS):
        wb, wa = w["w"]
        hb, ha = w["h"]
        bars = [_bar("before", "Before", wb, hb), _bar("after", "After", wa, ha)]
        if i == 0:
            bars.append(_bar("ref", "macOS", *MACOS_IDLE))
        plot = "\n            ".join(bars)
        out.append(
            f"""        <div class="cmp-row">
          <div class="cmp-name"><strong>{w["name"]}</strong><small>{w["plain"]}</small></div>
          <div class="cmp-plot">
            {plot}
          </div>
          <div class="cmp-result u-h"><b>{ha / hb:.1f}× longer</b><span>{_less(wb, wa)} less power</span></div>
          <div class="cmp-result u-w"><b>{_less(wb, wa)} less</b><span>{wb - wa:.2f} W saved</span></div>
        </div>"""
        )
    return "\n".join(out)


def _render_workload_table() -> str:
    rows = []
    for w in WORKLOADS:
        wb, wa = w["w"]
        hb, ha = w["h"]
        rows.append(
            f'            <tr><th scope="row">{w["name"]}<small>{w["tech_name"]}</small></th>'
            f"<td>{wb:.2f} W</td><td>{wa:.2f} W</td><td>{w['min']:.2f} W</td>"
            f'<td class="down">-{_less(wb, wa)}<small>{wa - wb:+.2f} W</small></td><td>{hb:.1f} → {ha:.1f} h</td>'
            f'<td class="note">{w["tech"]}</td></tr>'
        )
    return "\n".join(rows)


def _render_rail_rows() -> str:
    out = []
    for i, w in enumerate(RAIL_WORKLOADS):
        segs = []
        for key, label, code, watts, _why in RAIL_SLICES:
            delta = watts[i] - watts[0]
            zero = " is-zero" if abs(delta) < 0.005 else ""
            title = html.escape(f"{label} ({code}): {watts[i]:.2f} W, {_signed(delta)} vs idle")
            segs.append(
                f'<div class="rail-seg{zero}" data-rail="{key}" title="{title}" '
                f'style="--c:var(--rail-{key});--a:{watts[i] / RAIL_AXIS_ABS * 100:.2f}%;--d:{max(delta, 0) / RAIL_AXIS_DELTA * 100:.2f}%">'
                f'<b><span class="r-a">{watts[i]:.2f}</span><span class="r-d">{max(delta, 0):.2f}</span></b></div>'
            )
        base = '<span class="rail-base r-d">Starting point for the rows below</span>' if i == 0 else ""
        after = w["w"][1]
        delta_total = "0.00 W" if i == 0 else _signed(after - RAIL_WORKLOADS[0]["w"][1])
        out.append(
            f"""        <div class="rail-row">
          <div class="cmp-name"><strong>{w["name"]}</strong></div>
          <div class="rail-plot"><div class="rail-track">{"".join(segs)}{base}</div></div>
          <div class="rail-total"><span class="r-a">{after:.2f} W</span><span class="r-d">{delta_total}</span><small>from battery</small></div>
        </div>"""
        )
    return "\n".join(out)


def _render_rail_chips() -> str:
    return "\n".join(
        f'          <button class="rail-chip" type="button" aria-pressed="false" data-rail="{key}">'
        f'<i class="swatch" style="background:var(--rail-{key})"></i>{html.escape(label)} <span class="code">{html.escape(code)}</span></button>'
        for key, label, code, _watts, _why in RAIL_SLICES
    )


def _render_rail_notes() -> str:
    notes = {}
    for key, label, code, watts, why in RAIL_SLICES:
        parts = [f"{RAIL_WORKLOADS[0]['name']}: {watts[0]:.2f} W"]
        for i in range(1, len(RAIL_WORKLOADS)):
            parts.append(f"{RAIL_WORKLOADS[i]['name'].lower()}: {watts[i]:.2f} W ({_signed(watts[i] - watts[0])})")
        notes[key] = {"label": f"{label}.", "text": f"{why} {', '.join(parts)}. Sensor: {code}."}
    return json.dumps(notes, ensure_ascii=False, indent=2).replace("<", "\\u003c")


def _render_rail_table() -> str:
    def row(label: str, desc: str, values: tuple, cls: str = "", rail: str = "", swatch: bool = False) -> str:
        cells = []
        for value in values:
            delta = _signed(value - values[0])
            cells.append(f'<td><span class="r-a">{value:.2f} W</span><span class="r-d">{delta}</span></td>')
        dot = f'<i class="swatch" style="background:var(--rail-{rail})"></i>' if swatch else ""
        attrs = (f' class="{cls}"' if cls else "") + (f' data-rail="{rail}"' if rail else "")
        return f'            <tr{attrs}><th scope="row">{dot}{label}<small>{desc}</small></th>{"".join(cells)}</tr>'

    irq = "".join(f"<td>{v} /s</td>" for v in GPU_IRQ)
    change = "".join(f'<td class="down">-{_less(*w["w"])}</td>' for w in RAIL_WORKLOADS)
    pack = [
        row("Battery, before", "Power leaving the battery before this work", tuple(w["w"][0] for w in RAIL_WORKLOADS), "is-before"),
        row("Battery, after", "Power leaving the battery now. <code>power_now</code>", tuple(w["w"][1] for w in RAIL_WORKLOADS), "is-after"),
        f'            <tr><th scope="row">Change<small>After compared with before</small></th>{change}</tr>',
    ]
    rails = [
        row("Whole laptop", "Measured on the main board. <code>PSTR</code>", SMC["PSTR"]),
        row("Whole M4 Max chip", "CPU, GPU and everything else on it. <code>PHPC</code>", SMC["PHPC"], "", "soc"),
        row("GPU &amp; big CPU cores", "Part of the chip total. <code>PSVR</code>", SMC["PSVR"], "nested", "psvr", True),
        row("Screen electronics + memory", "Main 3.8 V supply: panel <code>TCON</code> and RAM. <code>PMVC</code>", SMC["PMVC"], "", "panel"),
        row("Memory", "Part of the 3.8 V total. <code>PPMC + PPSC</code>", SMC["DRAM"], "nested", "dram", True),
        row("Screen backlight", "Mini-LED, <code>bl=30/1000</code>, local dimming. <code>PDBR</code>", SMC["PDBR"], "", "pdbr", True),
        row("USB &amp; keyboard", "5 V supply, keyboard light off. <code>P5SR</code>", SMC["P5SR"], "", "aux", True),
        '            <tr><th scope="row">GPU wake-ups<small>How often the GPU interrupts the CPU each second. '
        "<code>28a600000.mailbox-recv</code></small></th>" + irq + "</tr>",
    ]
    return (
        "          <tbody>\n" + "\n".join(pack) + "\n          </tbody>\n"
        "          <tbody>\n" + "\n".join(rails) + "\n          </tbody>"
    )


# Four layers: plain explanation first, exact identifiers and PR numbers in "tech".
# nums: name, before, after, note.
LAYERS = [
    {
        "id": "layer-display",
        "name": "Display and screen",
        "role": "The part of the chip that sends the picture to the screen, and the mini-LED lights behind it.",
        "sum": "The display hardware now handles still pictures and video by itself, so the GPU can stay asleep.",
        "plain": [
            "<strong>Still pictures cost less.</strong> When nothing moves, the display repeats the last picture on its own, at a slower 24 times a second.",
            "<strong>Video in a window skips the GPU.</strong> The GPU used to redraw every video frame. Now the display hardware resizes the video and shows it directly.",
            "<strong>Small changes stay small.</strong> A tiny update on screen no longer sets off a full round of backlight adjustments.",
            "<strong>An empty HDMI port can be switched off.</strong> It still notices when you plug something in.",
        ],
        "nums": [
            ("GPU wake-ups per second, video in a window", "242", "0.6", "-99.8%"),
            ("Extra GPU and big-core power, same video", "1.93", "0.07 W", "-1.86 W"),
            ("Empty HDMI port", "150.5", "0 mW", "-150.5 mW"),
        ],
        "tech_label": "Technical details: drm/apple",
        "tech": [
            "<strong>FW27 idle cache (<code>state=4</code>):</strong> locks static frames into 24 Hz hardware standing-frame replay with zero GPU wakes.",
            "<strong><code>plane[45]</code> hardware underlay (<code>#7426</code>):</strong> linear <code>NV12</code>/<code>P010</code> scaled in hardware beneath an <code>AR24</code>/<code>AB4H</code> primary plane (<code>48/48</code> KUnit PASS).",
            "<strong>300 ms BLM settle and <code>FB_DAMAGE_CLIPS</code> (<code>#7637</code>):</strong> decoupled mini-LED settle skips 9-swap synthetic re-settles on compact sub-zone edits (<code>&lt;= 128×64</code>, <code>&lt;= 3072 px</code>).",
            "<strong>Opt-in <code>t6041_ext_idle_hdmi_rail</code> (<code>#7628</code>):</strong> gates the unplugged DP2HDMI converter rail for <strong>-150.5 mW</strong> while keeping the hotplug IRQ live.",
        ],
    },
    {
        "id": "layer-idle",
        "name": "Idle hardware",
        "role": "The SSD, Wi-Fi and SD card connections, and the parts of the chip you are not using.",
        "sum": "Parts that nobody is using now switch off, where before they sat waiting with the power on.",
        "plain": [
            "<strong>Connections save power from startup.</strong> The links to the SSD and other devices used to need one sleep and wake before their power saving began.",
            "<strong>Eight unused blocks of the chip are fully off.</strong> They were only paused before, which still uses some power.",
            "<strong>The SD card reader sleeps</strong> when it is not in use.",
            "<strong>The speaker amplifier shuts down cleanly</strong> when it is done.",
        ],
        "nums": [
            ("SD card reader asleep", "", "0.19 W saved", ""),
            ("Unused chip blocks powered off", "", "8", ""),
        ],
        "tech_label": "Technical details: pcie, pmgr, nvme, sdhci",
        "tech": [
            "<strong>Cold-boot T6041 <code>axi2af</code> gating (<code>#7632</code>, <code>#7634</code>):</strong> enables PCIe and NVMe fabric auto-gating from boot rather than waiting for a suspend cycle.",
            "<strong>8 unused boot-<code>CLKGATE→PWRGATE</code> domains (<code>#7633</code>):</strong> safely lowers audited idle PMGR domains on T6041 (<code>52/52</code> KUnit PASS).",
            "<strong>GL9755 SDXC <code>D0 → D3hot</code>:</strong> runtime-suspends the card reader (<strong>-0.19 W</strong>).",
            "<strong><code>SN012776</code> amplifier (<code>#7631</code>):</strong> completes the amp <code>shutdown-dance</code> cleanly.",
        ],
    },
    {
        "id": "layer-gpu",
        "name": "GPU driver and window manager",
        "role": "The driver runs the graphics processor. The window manager draws your desktop with it.",
        "sum": "This is the GPU driver part, plus the desktop itself. The GPU has less to draw and stays in a low gear when the work is light.",
        "plain": [
            "<strong>Speed matches the work.</strong> Light jobs like scrolling run at low voltage. Games and heavy 3D still get full speed.",
            "<strong>Each frame is drawn once, not nine times.</strong> A blur bug made the window manager go over every scrolling frame in nine passes. Fixing that one bug saved 1.0 W.",
            "<strong>Less is redrawn.</strong> The desktop skips blending work in places where a window is solid.",
        ],
        "nums": [
            ("Drawing passes per frame", "9", "1", ""),
            ("How busy the GPU is while scrolling", "10.3", "3.1%", "-70%"),
            ("Peak 3D score (glmark2)", "", "4962", "0% loss"),
        ],
        "tech_label": "Technical details: drm/aurora, Mesa, Hyprland",
        "tech": [
            "<strong>Continuous and graded CLPC effort:</strong> smooth <code>schedutil</code> GPU effort plus stepped T6041 <code>DCS 0 / SOC 0</code> decay cut light-load voltage while keeping the <code>q=3</code> peak hold intact. <code>host_gpu</code> on scroll: <code>103‰ → 31‰</code>.",
            "<strong>Hyprland layer <code>xray</code> blur fix (<code>omarchy-pkgs#6340</code>):</strong> fixed a missing <code>hasValue()</code> on layer <code>xray</code> rules, cutting compositor passes <strong>9 → 1 per frame</strong> (22× less GPU time, <code>host_gpu 103‰ → 30‰</code>, <strong>-1.0 W</strong> on scroll).",
            "<strong>ABI-safe Hyprland <code>23.10</code> (0 header changes):</strong> 32 px TBDR damage snap, opaque rounded interior blend skip, 0 Hz idle timers, and paused underlay demotion.",
            "<strong>Tried and dropped, <code>LINEAR</code> RGB underlay:</strong> uncompressed full-window scroll surfaces added <strong>+0.65 W</strong> of DRAM bandwidth and broke <code>dp3</code>/sRGB color parity.",
        ],
    },
    {
        "id": "layer-cpu",
        "name": "CPU and background apps",
        "role": "What the processor does while you are not asking it to do anything.",
        "sum": "Small background chores now stay on the small, efficient cores, so the big cores can sleep.",
        "plain": [
            "<strong>Chores go to the efficient cores.</strong> Routine system work no longer wakes a big core for a tiny job.",
            "<strong>Big cores stay asleep.</strong> Leftover timers used to disturb them. Those are now cancelled first.",
            "<strong>Background apps stop checking in.</strong> Search and settings helpers now wait until something actually happens.",
            "<strong>The memory link rests at its lowest speed</strong> when the laptop is idle.",
        ],
        "nums": [
            ("Background app wake-ups at idle, per second", "8.7", "0.0", ""),
            ("Idle speed step of the memory link", "2", "0", "lowest"),
        ],
        "tech_label": "Technical details: cpufreq, EAS, CLPC, userspace",
        "tech": [
            "<strong>Cluster-park <code>verify_timer</code> and deferred unpark (<code>#7641</code>):</strong> cancels stale DVFS timers before idle-park gates so P-clusters sleep cleanly across WFI/retention windows.",
            "<strong>E-core steering (<code>#7638</code>–<code>#7640</code>):</strong> routes <code>apple-aic</code> IRQs, <code>psimon</code> RT workers (<code>kthread_affine_preferred</code>), and zero-util EAS wakes away from idle big cores.",
            "<strong>T6041 CLPC <code>min_freq → DCS 0</code> (<code>#7645</code>):</strong> lowers the idle memory-fabric floor from <code>DCS 2</code> to <code>DCS 0</code> while preserving peak boost and BORE <code>7.0.2</code> interactive latency.",
            "<strong>0 Hz idle daemons and unbound workqueues:</strong> restored <code>workqueue/cpumask=3fff</code> on <code>drm_aurora</code> and silenced idle polling in <code>ane-spotlightd</code> (<code>ane-apps#1</code>) and <code>aurora-settingsd</code>.",
        ],
    },
]


def _render_layers() -> str:
    out = []
    for layer in LAYERS:
        nums = []
        for name, before, after, note in layer["nums"]:
            was = f'<i><span class="sr-only">from </span>{before} →</i> ' if before else ""
            extra = f"<em>{note}</em>" if note else ""
            nums.append(
                f'            <li><span class="n-name">{name}</span><span class="n-flow">{was}{after}{extra}</span></li>'
            )
        plain = "\n".join(f"              <li>{p}</li>" for p in layer["plain"])
        tech = "\n".join(f"                <li>{t}</li>" for t in layer["tech"])
        nums_html = "\n".join(nums)
        out.append(
            f"""        <article class="layer" id="{layer["id"]}">
          <div class="layer-head"><h3>{layer["name"]}</h3><p>{layer["role"]}</p></div>
          <div class="layer-body">
            <p class="layer-sum">{layer["sum"]}</p>
            <ul class="plain">
{plain}
            </ul>
            <details class="more">
              <summary>{layer["tech_label"]}</summary>
              <ul class="tech">
{tech}
              </ul>
            </details>
          </div>
          <ul class="nums" aria-label="{layer["name"]}: measured">
{nums_html}
          </ul>
        </article>"""
        )
    return "\n".join(out)


REPORT_BODY = """
    <section class="mast" aria-label="Summary">
      <h1>M4 Max on Linux:<br>up to 2.8× the battery life</h1>
      <p class="deck">
        This is one 16-inch MacBook Pro, measured before and after 18 battery fixes to Linux, plus work on the
        graphics driver and the desktop. It now uses <strong>32% to 64% less power</strong>, depending on what
        you are doing.
      </p>
      <p class="deck">
        Was it just the GPU driver? <strong>No.</strong> <a href="#architecture">See where the gains come from</a>.
      </p>
    </section>

    <section class="block" id="workloads" aria-labelledby="h-workloads">
      <div class="flexhead">
        <h2 id="h-workloads">Battery life, before and after</h2>
        <div class="mode" role="radiogroup" aria-label="Show results as">
          <label class="is-checked"><input type="radio" name="unit" id="unit-hours" checked>Battery hours</label>
          <label><input type="radio" name="unit" id="unit-watts">Watts</label>
        </div>
      </div>
      <p class="section-lead">
        Hours show how long a full battery would last if you did only that one thing, calculated from the measured
        power draw. The screen was very dim (30 out of 1000), so expect less at higher brightness.
      </p>

      <div class="chart">
        <div class="chart-head">
          <div>
            <span class="u-h"><strong>Hours on a full battery.</strong> Longer is better.</span>
            <span class="u-w"><strong>Power draw in watts.</strong> Shorter is better.</span>
          </div>
          <div class="legend" aria-label="Chart legend">
            <span><i class="swatch before"></i>Before</span>
            <span><i class="swatch after"></i>After</span>
            <span><i class="swatch ref"></i>macOS, idle only</span>
          </div>
        </div>
__WORKLOAD_ROWS__
      </div>

      <details class="more chart-more">
        <summary>Exact measurements for each test</summary>
        <div class="table-wrap" tabindex="0" role="region" aria-label="Exact measurements">
          <table class="data-table">
            <thead>
              <tr>
                <th scope="col">Test</th>
                <th scope="col">Before</th>
                <th scope="col">After<small>median</small></th>
                <th scope="col">After<small>lowest</small></th>
                <th scope="col">Change</th>
                <th scope="col">Full battery</th>
                <th scope="col" class="note">Technical notes</th>
              </tr>
            </thead>
            <tbody>
__WORKLOAD_TABLE__
            </tbody>
          </table>
        </div>
      </details>

      <dl class="takeaways">
        <div>
          <dt>Half the idle power of macOS</dt>
          <dd>2.38 W here, 4.78 W on macOS at matching screen brightness. The lowest reading, 2.34 W, is 51% below macOS.</dd>
        </div>
        <div>
          <dt>No speed given up</dt>
          <dd>Peak 3D performance is unchanged: 4962 in glmark2, 0% frame rate loss and 0 GPU faults.</dd>
        </div>
        <div>
          <dt>Deep sleep works</dt>
          <dd>The laptop can sleep fully, and the GPU restarts in 0.68 ms when it wakes up.</dd>
        </div>
      </dl>
    </section>

    <section class="block" id="architecture" aria-labelledby="h-arch">
      <h2 id="h-arch">Where do the gains actually come from?</h2>
      <p class="section-lead is-answer" style="margin-top:14px">
        <strong>Not just the GPU driver.</strong> The savings come from four places: the display, idle hardware, the GPU
        and window manager, and the CPU with its background apps. For video in a
        window, a big part of the win was <strong>barely using the GPU at all</strong>.
      </p>
      <p class="section-lead">
        There is no exact percentage per layer, because the fixes work together. Where one was measured by itself,
        you will see its number.
      </p>

      <div class="layers">
__LAYERS__
      </div>
    </section>

    <section class="block" id="rails" aria-labelledby="h-rails">
      <div class="flexhead">
        <h2 id="h-rails">What still uses power</h2>
        <div class="mode" role="radiogroup" aria-label="Show power as">
          <label class="is-checked"><input type="radio" name="railmode" id="rail-abs" checked>Total</label>
          <label><input type="radio" name="railmode" id="rail-delta">Extra vs idle</label>
        </div>
      </div>
      <p class="section-lead">
        The laptop has built-in power sensors with names like <code>PSVR</code>. Here is what they measure after the
        fixes, in plain words. Choose a part to follow it through each test.
      </p>

      <div class="chart" id="rail-box">
        <div class="rail-legend" role="group" aria-label="Highlight one part">
__RAIL_CHIPS__
        </div>
        <p class="rail-readout" id="rail-readout" aria-live="polite">Numbers in the bars are watts. The parts add up to a little more than the battery figure because each one is measured by its own sensor. Light desktop use is not shown because it has no full set of sensor readings.</p>
__RAIL_ROWS__
        <script type="application/json" id="rail-notes">__RAIL_NOTES__</script>
      </div>

      <details class="more chart-more">
        <summary>All sensor readings, with their technical names</summary>
        <div class="table-wrap" tabindex="0" role="region" aria-label="Sensor readings">
          <table class="data-table">
            <thead>
              <tr>
                <th scope="col">What is measured</th>
                <th scope="col">Doing nothing<small>static idle</small></th>
                <th scope="col">Video, window<small>mpv 1080p60</small></th>
                <th scope="col">Video, browser<small>1080p60</small></th>
                <th scope="col">Scrolling<small>120 fps</small></th>
              </tr>
            </thead>
__RAIL_TABLE__
          </table>
        </div>
      </details>

      <div class="notes">
        <div>
          <h3>At idle, the screen is now the biggest cost</h3>
          <p>
            With the screen off but the laptop awake and on Wi-Fi, everything together uses <strong>1.05 W</strong>.
            Turning the screen on adds about <strong>1.35 W</strong>. That is more than half of the 2.38 W total, so
            there is little left to save without a dimmer or slower screen.
          </p>
          <details class="more">
            <summary>Technical details</summary>
            <p class="tech">
              DPMS off, awake, Wi-Fi connected: 1.05 W. Lighting the 3456×2234 mini-LED panel adds ~1.35 W across
              <code>PMVC</code> panel timing electronics, <code>PDBR</code> backlight zones and the 24 Hz DCP pipeline.
              Measured idle (2.38 W median, 2.34 W lowest) sits right at that lit-panel floor.
            </p>
          </details>
        </div>
        <div>
          <h3>Video in a window barely wakes the GPU</h3>
          <p>
            The GPU used to wake up <strong>242 times a second</strong> to copy each video frame into its window. Now the
            window has a see-through hole and the display hardware shows the video behind it. The GPU wakes
            <strong>0.6 times a second</strong>.
          </p>
          <details class="more">
            <summary>Technical details</summary>
            <p class="tech">
              Composited 1080p60 playback cost +1.93 W on <code>PSVR</code> (8.83 W total). Punching a transparent
              <code>AR24</code> hole in <code>plane[35]</code> and flipping decoded <code>NV12</code> onto
              <code>plane[45]</code> lets DCP scale in hardware, cutting the <code>PSVR</code> delta to +0.07 W at
              0.6 GPU IRQ/s.
            </p>
          </details>
        </div>
      </div>
    </section>

    <section class="block" id="methodology" aria-labelledby="h-method">
      <h2 id="h-method">How this was measured</h2>
      <p class="section-lead" style="margin-top:14px">
        Same laptop, running on battery, with Wi-Fi on, a very dim screen and the keyboard light off. Power was read from the
        laptop's own battery sensor once each test had settled.
      </p>
      <div class="method-list">
        <details class="method">
          <summary>Test laptop, settings and sampling</summary>
          <div class="m-body">
            <p>
              All numbers were recorded on a 16-inch MacBook Pro with <strong>Apple M4 Max (J616C · T6041, 32-core GPU / 14-core CPU)</strong>
              running <strong>Linux 7.4 (k304)</strong> and <strong>Mesa w77</strong> with <code>drm/apple</code>,
              <code>drm/aurora</code>, Hyprland, ClearStem and WKDM zswap. Power profile <code>Balanced</code>
              (<code>schedutil</code>), internal 3456×2234 mini-LED display at <code>bl=30/1000</code>
              (<code>apple-panel-bl</code>), keyboard backlight <code>0</code>, Wi-Fi connected,
              <strong>99.6 Wh</strong> battery.
            </p>
            <p>
              Each workload settled before sampling <code>macsmc-battery/power_now</code> and Apple SMC
              <code>macsmc-hwmon</code> rails at 2 Hz over 12-second windows, alongside
              <code>28a600000.mailbox-recv</code> GPU IRQ counters.
            </p>
            <p>
              Hours are <code>99.6 Wh</code> divided by steady-state mean battery draw, so the last digit can differ by
              0.1 h from dividing the rounded watts shown here. The macOS idle reference (<code>4.78 W</code>, 20.8 h)
              was taken at matched display brightness.
            </p>
          </div>
        </details>
        <details class="method">
          <summary>Why the sensor numbers overlap</summary>
          <div class="m-body">
            <p>
              Some sensors sit inside others. The GPU and big-core sensor is part of the whole-chip sensor
              (<strong><code>PSVR</code> ⊂ <code>PHPC</code></strong>), and memory is part of the 3.8 V supply that also feeds the
              screen electronics (<strong><code>PPMC + PPSC</code> ⊂ <code>PMVC</code></strong>).
            </p>
            <p>
              In the chart, the inner reading is subtracted from the outer one (<code>PHPC − PSVR</code> and
              <code>PMVC − PPMC − PPSC</code>), so no watts are counted twice. The sum still lands __VR_LO__–__VR_HI__% above the
              board total (<code>PSTR</code>) because of regulator conversion and sensor placement. The table
              lists both <code>PSTR</code> and the battery's own <code>power_now</code>.
            </p>
          </div>
        </details>
        <details class="method">
          <summary>How we know it is not slower</summary>
          <div class="m-body">
            <p>
              Peak 3D speed was tested in the same <code>Balanced</code> profile. <code>glmark2-wayland</code> scored
              <strong>4962</strong> (<code>build 6185</code>, <code>shading 6861</code>, <code>terrain 1843</code>) with
              <strong>0 GPU faults</strong> and <strong>0 kernel errors</strong>.
            </p>
            <p>
              Heavy work is left alone: CLPC <code>q=3</code> (<code>&gt;= 75%</code>) workloads keep full
              <code>DCS 5 / SOC 3</code> and the full 32 ms hold. A 1.6 ms <code>opp01</code> (338 MHz) duration guard
              keeps CPU-bound 100+ fps games from slowing the GPU down too early.
            </p>
          </div>
        </details>
        <details class="method">
          <summary>What the names mean</summary>
          <div class="m-body">
            <dl class="names">
              <dt>Kernel</dt><dd>The core of Linux. It controls the hardware.</dd>
              <dt>drm/apple</dt><dd>The kernel driver for the screen.</dd>
              <dt>drm/aurora, Mesa</dt><dd>The two halves of the GPU driver: one in the kernel, one used by apps.</dd>
              <dt>Hyprland</dt><dd>The window manager. It draws and arranges the desktop.</dd>
              <dt>CLPC</dt><dd>The controller that decides how fast the chip should run.</dd>
              <dt>DCS / SOC steps</dt><dd>Speed steps for memory and the chip's internal links. 0 is the lowest.</dd>
              <dt>SMC</dt><dd>The small controller that runs the laptop's power sensors.</dd>
              <dt>J616C, T6041</dt><dd>Apple's internal names for this MacBook Pro and its M4 Max chip.</dd>
            </dl>
          </div>
        </details>
      </div>
    </section>

    <section class="block" id="feed-section" aria-labelledby="h-ledger">
      <h2 id="h-ledger">Changelog</h2>
      <p class="section-lead" style="margin-top:14px">
        Public code changes by AxxzyWasTaken, updated from GitHub every 30 minutes. Milestones are written for
        everyone; the other titles are written for developers. So far: __MILESTONE_COUNT__ milestones, __MERGED_COUNT__ merged
        changes and __OPEN_COUNT__ open ones. Follow along by <a href="feed.xml">RSS</a> or <a href="atom.xml">Atom</a>.
      </p>

      <div class="ledger-tools" aria-label="Filter the changelog">
        <div class="filter-group" role="group" aria-label="Category filters">
          <button class="filter-btn active" data-filter="all" type="button" aria-pressed="true">All</button>
          <button class="filter-btn" data-filter="milestone" type="button" aria-pressed="false">Milestones</button>
          <button class="filter-btn" data-filter="linux" type="button" aria-pressed="false">Linux</button>
          <button class="filter-btn" data-filter="mesa" type="button" aria-pressed="false">Mesa</button>
          <button class="filter-btn" data-filter="omarchy" type="button" aria-pressed="false">Omarchy</button>
          <button class="filter-btn" data-filter="open" type="button" aria-pressed="false">Open</button>
          <button class="filter-btn" data-filter="merged" type="button" aria-pressed="false">Merged</button>
        </div>
        <input class="ledger-search" id="feed-search" type="search" placeholder="Search changes" aria-label="Search the changelog">
      </div>

      <div class="ledger" id="feed">
__LEDGER_ROWS__
      </div>
      <div class="ledger-empty hidden" id="ledger-empty">Nothing matches. Try another word or pick All.</div>
      <div class="ledger-foot">
        <button class="more-btn hidden" id="ledger-more" type="button">Show all</button>
        <span class="count-note" id="visible-count" role="status">Showing __TOTAL_COUNT__ of __TOTAL_COUNT__</span>
      </div>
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
        (sum(watts[i] for _k, _l, _c, watts, _w in RAIL_SLICES) / pstr - 1) * 100 for i, pstr in enumerate(SMC["PSTR"])
    ]
    body = REPORT_BODY
    body_html = (
        body.replace("__WORKLOAD_ROWS__", _render_workload_rows())
        .replace("__WORKLOAD_TABLE__", _render_workload_table())
        .replace("__LAYERS__", _render_layers())
        .replace("__RAIL_ROWS__", _render_rail_rows())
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
  <meta name="theme-color" content="#0b1726">
  <meta property="og:type" content="website">
  <meta property="og:url" content="{SITE_URL}/">
  <meta property="og:title" content="{html.escape(SITE_TITLE)}">
  <meta property="og:description" content="{html.escape(SITE_DESC)}">
  <link rel="alternate" type="application/rss+xml" title="{html.escape(FEED_TITLE)} (RSS 2.0)" href="{FEED_URL}">
  <link rel="alternate" type="application/atom+xml" title="{html.escape(FEED_TITLE)} (Atom 1.0)" href="{ATOM_URL}">
  <style>{HTML_CSS}  </style>
</head>
<body>
  <div class="aurora" aria-hidden="true"></div>
  <div class="wrap">
    <header class="topbar">
      <span class="brand">Aurora Feed</span>
      <nav class="top-nav" aria-label="On this page">
        <a href="#workloads">Results</a>
        <a href="#architecture">Where gains come from</a>
        <a href="#rails">What uses power</a>
        <a href="#feed-section">Changelog</a>
      </nav>
    </header>
    <main>
{body_html}    </main>
    <footer>
      <span>By {GITHUB_USER}. Updated {html.escape(updated_str)}.</span>
      <span class="foot-links">
        <a href="https://github.com/{GITHUB_USER}" target="_blank" rel="noopener noreferrer">GitHub</a>
        <a href="feed.xml">RSS</a>
        <a href="atom.xml">Atom</a>
        <button class="copy-btn" id="copy-rss" type="button" data-url="{FEED_URL}">Copy RSS</button>
      </span>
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
