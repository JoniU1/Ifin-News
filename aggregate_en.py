#!/usr/bin/env python3
"""
English finance news aggregator — WSJ and Barron's.
Writes en-feed.xml and en.html. Times shown in US Eastern.
"""

import re
import sys
import html
import datetime as dt
from zoneinfo import ZoneInfo
import urllib.request
import xml.etree.ElementTree as ET

import feedparser
from feedgen.feed import FeedGenerator

DISPLAY_TZ = ZoneInfo("America/New_York")
TZ_LABEL = "ET"

DJ = "https://feeds.content.dowjones.io/public/rss/"
BING = "https://www.bing.com/news/search?"
SORT = "&qft=sortbydate%3d%221%22&format=rss"

WSJ_FEEDS = {
    "Markets": DJ + "RSSMarketsMain",
    "Business": DJ + "WSJcomUSBusiness",
    "Real Estate": DJ + "latestnewsrealestate",
}

BARRONS_SITEMAPS = [
    "https://www.barrons.com/news-sitemap.xml",
    "https://www.barrons.com/sitemap/news.xml",
    "https://www.barrons.com/sitemap-news.xml",
    "https://www.barrons.com/google-news-sitemap.xml",
]

BARRONS_FEEDS = {
    "Latest": BING + "q=site%3Abarrons.com" + SORT,
    "Markets": BING + "q=site%3Abarrons.com+markets" + SORT,
    "Stocks": BING + "q=site%3Abarrons.com+stocks" + SORT,
    "Earnings": BING + "q=site%3Abarrons.com+earnings" + SORT,
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def clean(t):
    if not t:
        return ""
    return html.unescape(" ".join(t.split())).strip()


def fetch_feeds(feeds, source):
    items, seen = [], set()
    for section, url in feeds.items():
        print(f"[{source}/{section}] fetching {url}", file=sys.stderr)
        try:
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
                items.append({"title": title, "link": link,
                              "source": source, "section": section,
                              "ts": ts, "precise": True,
                              "order": len(items)})
                n += 1
            print(f"[{source}/{section}] {n} items", file=sys.stderr)
        except Exception as ex:
            print(f"[{source}/{section}] error: {ex}", file=sys.stderr)
    print(f"[{source}] total {len(items)} items", file=sys.stderr)
    return items
def fetch_sitemap(urls, source):
    """Read a news sitemap: titles, links and exact publish times."""
    NS = {"s": "http://www.sitemaps.org/schemas/sitemap/0.9",
          "n": "http://www.google.com/schemas/sitemap-news/0.9"}
    items = []
    for url in urls:
        print(f"[{source}/sitemap] trying {url}", file=sys.stderr)
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            raw = urllib.request.urlopen(req, timeout=30).read()
            root = ET.fromstring(raw)
        except Exception as ex:
            print(f"[{source}/sitemap] failed: {ex}", file=sys.stderr)
            continue
        for u in root.findall("s:url", NS):
            loc = u.findtext("s:loc", default="", namespaces=NS)
            title = clean(u.findtext(".//n:title", default="",
                                     namespaces=NS))
            pub = u.findtext(".//n:publication_date", default="",
                             namespaces=NS)
            if not loc or len(title) < 15:
                continue
            ts = None
            if pub:
                try:
                    ts = dt.datetime.fromisoformat(
                        pub.replace("Z", "+00:00")
                    ).astimezone(dt.timezone.utc)
                except Exception:
                    ts = None
            items.append({"title": title, "link": loc, "source": source,
                          "section": "", "ts": ts, "precise": True,
                          "order": len(items)})
        print(f"[{source}/sitemap] got {len(items)} articles",
              file=sys.stderr)
        if items:
            break
    return items


def fetch_news_search(feeds, source):
    """Pull a publisher's articles via Bing news-search RSS."""
    items = []
    seen_links, seen_titles = set(), set()
    for engine, url in feeds.items():
        print(f"[{source}/{engine}] fetching {url}", file=sys.stderr)
        try:
            fp = feedparser.parse(url, request_headers={"User-Agent": UA})
            n = 0
            for e in fp.entries:
                title = clean(e.get("title"))
                title = re.sub(r"\s+[-–|]\s+[^-–|]{2,40}$", "", title)
                title = title.strip()
                link = (e.get("link") or "").split("#")[0]
                if len(title) < 15 or not link:
                    continue
                src_name = ""
                if e.get("source"):
                    src_name = str(e.source.get("title", ""))
                if ("barrons.com" not in link
                        and "barron" not in src_name.lower()):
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
                items.append({"title": title, "link": link,
                              "source": source, "section": "",
                              "ts": ts, "precise": True,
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
        counts[it["source"]] = max(counts.get(it["source"], 0),
                                   it["order"] + 1)
    for it in items:
        if it.get("ts"):
            it["sort_dt"] = it["ts"]
        else:
            n = counts.get(it["source"], 1)
            frac = 1 - (it["order"] / max(n, 1))
            it["sort_dt"] = now - dt.timedelta(hours=12 * (1 - frac))


def main():
    all_items = []
    all_items.extend(fetch_feeds(WSJ_FEEDS, "WSJ"))
    all_items.extend(fetch_sitemap(BARRONS_SITEMAPS, "Barron's"))
    all_items.extend(fetch_news_search(BARRONS_FEEDS, "Barron's"))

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
    fg.title("English Finance Aggregator")
    fg.link(href="https://joniu1.github.io/Ifin-News/en/feed.xml", rel="self")
    fg.description("WSJ and Barron's")
    fg.language("en")
    fg.lastBuildDate(now)
    for it in reversed(deduped):
        fe = fg.add_entry()
        sec = it.get("section")
        label = it["source"] + (f"/{sec}" if sec else "")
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
    for s in ["WSJ", "Barron's"]:
        print(f"  {s}: {c.get(s, 0)}")


SITE_COLORS = {"WSJ": "#0080c6", "Barron's": "#00625b"}


def write_html(items, now):
    today = now.astimezone(DISPLAY_TZ).date()
    rows = []
    for it in items:
        color = SITE_COLORS.get(it["source"], "#666")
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
        sec = it.get("section")
        label = it["source"] + (f" · {sec}" if sec else "")
        title = html.escape(it["title"])
        rows.append(
            f'<a class="item" data-src="{html.escape(it["source"])}" '
            f'data-title="{title.lower()}" '
            f'href="{html.escape(it["link"])}" '
            f'target="_blank" rel="noopener">'
            f'<span class="tag" style="background:{color}">'
            f'{html.escape(label)}</span>'
            f'<span class="ttl">{title}</span>'
            f'<span class="tm">{t}</span></a>')
    body = "\n".join(rows)
    btns = ['<button class="fbtn active" data-f="all" '
            'onclick="flt(this)">All</button>']
    for name in ["WSJ", "Barron's"]:
        color = SITE_COLORS[name]
        btns.append(
            f'<button class="fbtn" data-f="{html.escape(name)}" '
            f'onclick="flt(this)" style="--c:{color}">'
            f'{html.escape(name)}</button>')
    buttons = "\n".join(btns)
    stamp = now.astimezone(DISPLAY_TZ).strftime('%d/%m %H:%M')
    doc = f"""<!doctype html><html lang="en"><head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>English Finance Aggregator</title>
<style>
  :root {{ color-scheme: light dark; }}
  * {{ box-sizing: border-box; }}
  body {{ font-family: -apple-system,"Segoe UI",Arial,sans-serif;
         max-width:780px; margin:0 auto; padding:1rem;
         background:#fafafa; color:#111; }}
  @media (prefers-color-scheme: dark) {{
    body {{ background:#16181c; color:#eee; }}
    .item {{ border-color:#2a2d33 !important; }}
    .item:hover {{ background:#1e2127 !important; }}
    .fbtn {{ background:#23262d; color:#ddd;
            border-color:#333 !important; }}
    .stickybar {{ background:#16181c !important;
                 border-bottom-color:#2a2d33 !important; }}
    #q {{ background:#23262d !important; color:#eee !important;
         border-color:#333 !important; }} }}
  h1 {{ font-size:1.3rem; margin:.3rem 0; }}
  .sub {{ color:#888; font-size:.8rem; margin-bottom:.7rem; }}
  .stickybar {{ position:sticky; top:0; z-index:20;
               background:#fafafa; padding:.5rem 0 .4rem;
               border-bottom:1px solid #e5e5e5; }}
  #q {{ width:100%; padding:.6rem .8rem; margin-bottom:.5rem;
       border:1px solid #ccc; border-radius:8px; font-size:.95rem;
       background:#fff; color:#111; }}
  .filters {{ display:flex; flex-wrap:wrap; gap:.4rem; }}
  .fbtn {{ cursor:pointer; border:1px solid #ccc; border-radius:999px;
          padding:.35rem .8rem; font-size:.8rem; font-weight:600;
          background:#fff; color:#333; }}
  .fbtn.active {{ background:var(--c,#333); color:#fff;
                 border-color:var(--c,#333); }}
  .item {{ display:flex; align-items:center; gap:.6rem;
          text-decoration:none; color:inherit; padding:.7rem .5rem;
          border-bottom:1px solid #e5e5e5; }}
  .item:hover {{ background:#f0f0f0; }}
  .item.hide {{ display:none; }}
  .tag {{ flex:0 0 auto; color:#fff; font-size:.66rem; font-weight:600;
         padding:.12rem .45rem; border-radius:4px; min-width:96px;
         text-align:center; }}
  .ttl {{ flex:1 1 auto; font-size:.95rem; line-height:1.35; }}
  .tm {{ flex:0 0 auto; color:#999; font-size:.72rem;
        white-space:nowrap; font-variant-numeric:tabular-nums; }}
</style></head><body>
<h1>English Finance Aggregator</h1>
<div class="sub">WSJ · Barron's — {len(items)} headlines ·
updated {stamp} ({TZ_LABEL}) · <a href="feed.xml">RSS</a> ·
<a href="../">‹ עברית</a></div>
<div class="stickybar">
<input id="q" type="search" placeholder="Search headlines…"
       oninput="applyFilters()" />
<div class="filters">
{buttons}
</div>
</div>
{body}
<script>
var curSrc = 'all';
function flt(btn) {{
  curSrc = btn.getAttribute('data-f');
  document.querySelectorAll('.fbtn').forEach(function(b){{
    b.classList.remove('active'); }});
  btn.classList.add('active');
  applyFilters();
}}
function applyFilters() {{
  var q = (document.getElementById('q').value || '').trim().toLowerCase();
  document.querySelectorAll('.item').forEach(function(it){{
    var okSrc = (curSrc === 'all' ||
                 it.getAttribute('data-src') === curSrc);
    var okQ = (q === '' ||
               (it.getAttribute('data-title') || '').indexOf(q) !== -1);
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
