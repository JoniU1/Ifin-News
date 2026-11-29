#!/usr/bin/env python3
"""
English finance news aggregator — WSJ + MarketWatch, both via official
Dow Jones RSS feeds. No scraping, no browser, nothing to block.

Barron's was dropped in Nov 2026: it began serving datacenter IPs blank pages
(direct and via proxy), has no public RSS, and returns nothing via Google News.

Writes en-feed.xml and en.html. Times shown in US Eastern.
"""


import re
import sys
import html
import datetime as dt
from zoneinfo import ZoneInfo

# Display timezone for the English page. US Eastern matches the markets these
# sources cover (a 16:00 stamp = US market close). ZoneInfo handles EST/EDT
# automatically. The Hebrew page is unaffected and stays on Israel time.
DISPLAY_TZ = ZoneInfo("America/New_York")
TZ_LABEL = "ET"

import feedparser
from feedgen.feed import FeedGenerator

# ---- WSJ official RSS feeds (section -> URL) ----
WSJ_FEEDS = {
    "Markets":     "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",
    "Business":    "https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness",
    "Real Estate": "https://feeds.content.dowjones.io/public/rss/latestnewsrealestate",
}

# MarketWatch (Dow Jones, same feed host as WSJ). Barron's was dropped: it now
# blocks datacenter IPs outright (blank pages) and has no public RSS.
MW_FEEDS = {
    "Top Stories": "https://feeds.content.dowjones.io/public/rss/mw_topstories",
}

# Barron's blocks datacenter IPs on its own site and publishes no RSS, so we
# reach it through news-search feeds instead. These fetch from Bing/Google,
# never from barrons.com, so Barron's own blocking does not apply.
BARRONS_FEEDS = {
    "Bing": ("https://www.bing.com/news/search?q=site%3Abarrons.com"
             "&qft=sortbydate%3d%221%22&format=rss"),
    "Google": ("https://news.google.com/rss/search?q=site:barrons.com+when:2d"
               "&hl=en-US&gl=US&ceid=US:en"),
}

# ---- Google News RSS: gets recent articles from sites with no own feed ----
# Technique: news.google.com/rss/search?q=when:24h+allinurl:<domain>
# Returns real RSS with timestamps. Used because Barron's publishes no feed
# and its own pages only expose ~20 links to a scraper.
# Google News returned 0 items for Barron's in testing, so it's disabled.
GNEWS_FEEDS = {}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def clean(t):
    if not t:
        return ""
    return html.unescape(" ".join(t.split())).strip()


def fetch_feeds(feeds, source):
    """Pull all WSJ section feeds via RSS. Returns list of item dicts."""
    items, seen = [], set()
    for section, url in feeds.items():
        print(f"[{source}/{section}] fetching {url}", file=sys.stderr)
        try:
            # feedparser fetches and parses; set a UA to be safe
            fp = feedparser.parse(url, request_headers={"User-Agent": UA})
            n = 0
            for e in fp.entries:
                title = clean(e.get("title"))
                link = (e.get("link") or "").split("#")[0]
                if len(title) < 12 or not link or link in seen:
                    continue
                seen.add(link)
                ts = None
                if e.get("published_parsed"):
                    try:
                        ts = dt.datetime(*e.published_parsed[:6],
                                         tzinfo=dt.timezone.utc)
                    except Exception:
                        ts = None
                items.append({"title": title, "link": link, "source": source,
                              "section": section, "ts": ts,
                              "precise": True, "order": len(items)})
                n += 1
            print(f"[{source}/{section}] {n} items", file=sys.stderr)
        except Exception as ex:
            print(f"[{source}/{section}] error: {ex}", file=sys.stderr)
    print(f"[{source}] total {len(items)} items", file=sys.stderr)
    return items


def fetch_gnews():
    """
    Pull recent articles via Google News RSS for sources with no own feed.
    Gives real publish timestamps. Titles arrive as "Headline - Barron's",
    so we strip the trailing source name.
    """
    items = []
    for source, url in GNEWS_FEEDS.items():
        print(f"[GNews/{source}] fetching {url}", file=sys.stderr)
        try:
            fp = feedparser.parse(url, request_headers={"User-Agent": UA})
            seen = set()
            n = 0
            for e in fp.entries:
                title = clean(e.get("title"))
                # strip trailing " - Barron's" / " - Barrons" style suffix
                title = re.sub(r"\s+-\s+[^-]{2,30}$", "", title).strip()
                link = (e.get("link") or "").split("#")[0]
                if len(title) < 12 or not link or link in seen:
                    continue
                seen.add(link)
                ts = None
                if e.get("published_parsed"):
                    try:
                        ts = dt.datetime(*e.published_parsed[:6],
                                         tzinfo=dt.timezone.utc)
                    except Exception:
                        ts = None
                items.append({"title": title, "link": link, "source": source,
                              "section": "", "ts": ts, "order": len(items)})
                n += 1
            print(f"[GNews/{source}] {n} items", file=sys.stderr)
        except Exception as ex:
            print(f"[GNews/{source}] error: {ex}", file=sys.stderr)
    return items


def fetch_news_search(feeds, source):
    """
    Pull a publisher's recent articles via news-search RSS (Bing / Google News)
    for sites that block scrapers and publish no feed of their own.
    Titles come back as "Headline - Barron's", so the trailing source is
    stripped. Results are deduped across engines by normalised title.
    """
    items = []
    seen_links, seen_titles = set(), set()
    for engine, url in feeds.items():
        print(f"[{source}/{engine}] fetching {url}", file=sys.stderr)
        try:
            fp = feedparser.parse(url, request_headers={"User-Agent": UA})
            n = 0
            for e in fp.entries:
                title = clean(e.get("title"))
                title = re.sub(r"\s+[-–|]\s+[^-–|]{2,40}$", "", title).strip()
                link = (e.get("link") or "").split("#")[0]
                if len(title) < 15 or not link:
                    continue
                key = re.sub(r"[^a-z0-9]+", "", title.lower())[:60]
                if link in seen_links or (key and key in seen_titles):
                    continue
                seen_links.add(link)
                if key:
                    seen_titles.add(key)
                ts = None
                if e.get("published_parsed"):
                    try:
                        ts = dt.datetime(*e.published_parsed[:6],
                                         tzinfo=dt.timezone.utc)
                    except Exception:
                        ts = None
                items.append({"title": title, "link": link, "source": source,
                              "section": "", "ts": ts, "precise": True,
                              "order": len(items)})
                n += 1
            print(f"[{source}/{engine}] {n} items", file=sys.stderr)
        except Exception as ex:
            print(f"[{source}/{engine}] error: {ex}", file=sys.stderr)
    print(f"[{source}] total {len(items)} items", file=sys.stderr)
    return items


def assign_ranks(items):
    now = dt.datetime.now(dt.timezone.utc)
    counts = {}
    for it in items:
        counts[it["source"]] = max(counts.get(it["source"], 0), it["order"] + 1)
    for it in items:
        if it.get("ts"):
            it["sort_dt"] = it["ts"]
        else:
            n = counts.get(it["source"], 1)
            frac = 1 - (it["order"] / max(n, 1))
            it["sort_dt"] = now - dt.timedelta(hours=12 * (1 - frac))


def main():
    all_items = []
    # Everything is official RSS now: no browser, no scraping, no blocking.
    all_items.extend(fetch_feeds(WSJ_FEEDS, "WSJ"))
    all_items.extend(fetch_feeds(MW_FEEDS, "MarketWatch"))
    all_items.extend(fetch_news_search(BARRONS_FEEDS, "Barron's"))

    # Dedup by link AND by normalized title (Google News links differ from
    # direct barrons.com links for the same article)
    seen, seen_titles, deduped = set(), set(), []
    for it in all_items:
        key_t = re.sub(r"[^a-z0-9]+", "", it["title"].lower())[:60]
        if it["link"] in seen or (key_t and key_t in seen_titles):
            continue
        seen.add(it["link"])
        if key_t:
            seen_titles.add(key_t)
        deduped.append(it)

    assign_ranks(deduped)
    deduped.sort(key=lambda it: it["sort_dt"], reverse=True)
    print(f"TOTAL: {len(deduped)} unique headlines")

    now = dt.datetime.now(dt.timezone.utc)
    fg = FeedGenerator()
    fg.title("English Finance Aggregator — WSJ & MarketWatch")
    fg.link(href="https://example.github.io/Ifin-News/en/feed.xml", rel="self")
    fg.description("Combined: WSJ (Markets, Business, Real Estate) + MarketWatch")
    fg.language("en")
    fg.lastBuildDate(now)
    for it in reversed(deduped):
        fe = fg.add_entry()
        label = it["source"] + (f"/{it['section']}" if it.get("section") else "")
        fe.title(f"[{label}] {it['title']}")
        fe.link(href=it["link"])
        fe.guid(it["link"], permalink=True)
        fe.description(it["title"])
        fe.pubDate(it["sort_dt"])
    fg.rss_file("en-feed.xml", pretty=True)
    print("Wrote en-feed.xml")

    write_html(deduped, now)
    print("Wrote en.html")

    from collections import Counter
    c = Counter(it["source"] for it in deduped)
    for s in ["WSJ", "MarketWatch", "Barron's"]:
        print(f"  {s}: {c.get(s,0)}")


SITE_COLORS = {"WSJ": "#0080c6", "MarketWatch": "#00805f", "Barron's": "#00625b"}


def write_html(items, now):
    # Work in the display timezone so "today" and the clock times agree.
    today = now.astimezone(DISPLAY_TZ).date()
    rows = []
    for it in items:
        color = SITE_COLORS.get(it["source"], "#666")
        # Show a clock time only for today's articles. Older items (e.g.
        # Barron's "1 DAY AGO") have no real time precision, so show the date
        # instead of implying a specific minute.
        # Today -> clock time. Older -> date + time when we know the real time
        # (WSJ RSS), or date only when the source gave day-granularity such as
        # Barron's "1 DAY AGO".
        if it.get("ts"):
            ts = it["ts"].astimezone(DISPLAY_TZ)
            if ts.date() == today:
                t = ts.strftime("%H:%M")
            elif it.get("precise", True):
                t = ts.strftime("%d/%m %H:%M")
            else:
                t = ts.strftime("%d/%m")
        else:
            t = "—"
        label = it["source"] + (f" · {it['section']}" if it.get("section") else "")
        title = html.escape(it["title"])
        rows.append(
            f'<a class="item" data-src="{html.escape(it["source"])}" data-title="{title.lower()}" '
            f'href="{html.escape(it["link"])}" target="_blank" rel="noopener">'
            f'<span class="tag" style="background:{color}">{html.escape(label)}</span>'
            f'<span class="ttl">{title}</span>'
            f'<span class="tm">{t}</span></a>')
    body = "\n".join(rows)
    btns = ['<button class="fbtn active" data-f="all" onclick="flt(this)">All</button>']
    for name in ["WSJ", "MarketWatch", "Barron's"]:
        color = SITE_COLORS[name]
        btns.append(
            f'<button class="fbtn" data-f="{html.escape(name)}" onclick="flt(this)" '
            f'style="--c:{color}">{html.escape(name)}</button>')
    buttons = "\n".join(btns)

    doc = f"""<!doctype html><html lang="en"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>English Finance Aggregator</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system,"Segoe UI",Arial,sans-serif; max-width:780px;
         margin:0 auto; padding:1rem; background:#fafafa; color:#111; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background:#16181c; color:#eee; }}
    .item {{ border-color:#2a2d33 !important; }} .item:hover {{ background:#1e2127 !important; }}
    .fbtn {{ background:#23262d; color:#ddd; border-color:#333 !important; }}
    .stickybar {{ background:#16181c !important; border-bottom-color:#2a2d33 !important; }}
    #q {{ background:#23262d !important; color:#eee !important; border-color:#333 !important; }} }}
  h1 {{ font-size:1.3rem; margin:.3rem 0; }}
  .sub {{ color:#888; font-size:.8rem; margin-bottom:.7rem; }}
  .stickybar {{ position:sticky; top:0; z-index:20; background:#fafafa;
               padding:.5rem 0 .4rem; border-bottom:1px solid #e5e5e5; }}
  #q {{ width:100%; padding:.6rem .8rem; margin-bottom:.5rem; border:1px solid #ccc;
       border-radius:8px; font-size:.95rem; background:#fff; color:#111; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:.4rem; }}
  .fbtn {{ cursor:pointer; border:1px solid #ccc; border-radius:999px;
          padding:.35rem .8rem; font-size:.8rem; font-weight:600; background:#fff; color:#333; }}
  .fbtn.active {{ background:var(--c,#333); color:#fff; border-color:var(--c,#333); }}
  .item {{ display:flex; align-items:center; gap:.6rem; text-decoration:none;
          color:inherit; padding:.7rem .5rem; border-bottom:1px solid #e5e5e5; }}
  .item:hover {{ background:#f0f0f0; }}
  .item.hide {{ display:none; }}
  .tag {{ flex:0 0 auto; color:#fff; font-size:.66rem; font-weight:600;
         padding:.12rem .45rem; border-radius:4px; min-width:96px; text-align:center; }}
  .ttl {{ flex:1 1 auto; font-size:.95rem; line-height:1.35; }}
  .tm {{ flex:0 0 auto; color:#999; font-size:.72rem; white-space:nowrap;
        font-variant-numeric:tabular-nums; }}
</style></head><body>
<h1>English Finance Aggregator</h1>
<div class="sub">WSJ · MarketWatch · Barron's — {len(items)} headlines ·
updated {now.astimezone(DISPLAY_TZ).strftime('%d/%m %H:%M')} ({TZ_LABEL}) · <a href="feed.xml">RSS</a> · <a href="../">‹ עברית</a></div>
<div class="stickybar">
<input id="q" type="search" placeholder="Search headlines…" oninput="applyFilters()" />
<div class="filters">
{buttons}
</div>
</div>
{body}
<script>
var curSrc = 'all';
function flt(btn) {{
  curSrc = btn.getAttribute('data-f');
  document.querySelectorAll('.fbtn').forEach(function(b){{ b.classList.remove('active'); }});
  btn.classList.add('active');
  applyFilters();
}}
function applyFilters() {{
  var q = (document.getElementById('q').value || '').trim().toLowerCase();
  document.querySelectorAll('.item').forEach(function(it){{
    var okSrc = (curSrc === 'all' || it.getAttribute('data-src') === curSrc);
    var okQ = (q === '' || (it.getAttribute('data-title') || '').indexOf(q) !== -1);
    if (okSrc && okQ) it.classList.remove('hide');
    else it.classList.add('hide');
  }});
}}
</script>
</body></html>"""
    with open("en.html", "w", encoding="utf-8") as f:
        f.write(doc)


if __name__ == "__main__":
    main()
