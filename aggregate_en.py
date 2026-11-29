#!/usr/bin/env python3
"""
English finance news aggregator — WSJ (official RSS) + Barron's (browser scrape).

Writes en-feed.xml and en.html (separate from the Hebrew feed).

Empirical findings (2026-07): Bloomberg hard-blocks scrapers (CAPTCHA) and has
no public RSS, so it's dropped. WSJ blocks scraping but publishes official RSS
feeds, so we use those. Barron's scrape works, so we keep it.

WSJ pulls multiple sections including Real Estate. Barron's is rendered with a
headless browser and extracted by article-URL pattern.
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
from playwright.sync_api import sync_playwright

# ---- WSJ official RSS feeds (section -> URL) ----
WSJ_FEEDS = {
    "Markets":     "https://feeds.content.dowjones.io/public/rss/RSSMarketsMain",
    "Business":    "https://feeds.content.dowjones.io/public/rss/WSJcomUSBusiness",
    "Real Estate": "https://feeds.content.dowjones.io/public/rss/latestnewsrealestate",
}

# ---- Google News RSS: gets recent articles from sites with no own feed ----
# Technique: news.google.com/rss/search?q=when:24h+allinurl:<domain>
# Returns real RSS with timestamps. Used because Barron's publishes no feed
# and its own pages only expose ~20 links to a scraper.
# Google News returned 0 items for Barron's in testing, so it's disabled.
GNEWS_FEEDS = {}

BARRONS = {
    "name": "Barron's",
    "pattern": r"barrons\.com/articles/[A-Za-z0-9\-]+",
    "min_title": 15,
    # /real-time renders only ~20 items. Rather than guess section URLs,
    # we start from these seeds and then AUTO-DISCOVER further section pages
    # from Barron's own navigation links.
    # Barron's paginates with a PATH segment: /real-time/2, /real-time/3 ...
    # (query params like ?page=2 are ignored and serve page 1). ~20 per page.
    "seeds": [
        "https://www.barrons.com/real-time",
        "https://www.barrons.com/real-time/2",
        "https://www.barrons.com/real-time/3",
        "https://www.barrons.com/real-time/4",
        "https://www.barrons.com/real-time/5",
        "https://www.barrons.com/real-time/6",
        "https://www.barrons.com/real-time/7",
        "https://www.barrons.com/real-time/8",
    ],
    # how many auto-discovered section pages to visit
    "max_discovered": 0,
    # skip obviously non-editorial paths when discovering
    "skip_words": ("subscribe", "login", "signin", "account", "customer",
                   "advertis", "privacy", "terms", "help", "podcast", "video",
                   "watchlist", "market-data", "quote", "author", "newsletter",
                   "magazine", "print", "gift", "corporate", "legal"),
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def clean(t):
    if not t:
        return ""
    return html.unescape(" ".join(t.split())).strip()


def fetch_wsj():
    """Pull all WSJ section feeds via RSS. Returns list of item dicts."""
    items, seen = [], set()
    for section, url in WSJ_FEEDS.items():
        print(f"[WSJ/{section}] fetching {url}", file=sys.stderr)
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
                items.append({"title": title, "link": link, "source": "WSJ",
                              "section": section, "ts": ts, "order": len(items)})
                n += 1
            print(f"[WSJ/{section}] {n} items", file=sys.stderr)
        except Exception as ex:
            print(f"[WSJ/{section}] error: {ex}", file=sys.stderr)
    print(f"[WSJ] total {len(items)} items", file=sys.stderr)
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


def barrons_via_proxy(page, url, pat, min_title, seen):
    """
    Fallback when Barron's serves our datacenter IP a blank page.
    Fetches through the r.jina.ai reader proxy (different IP, returns Markdown)
    and pulls [title](link) pairs plus any "X MIN/HOUR/DAY AGO" on the same line.
    """
    now_utc = dt.datetime.now(dt.timezone.utc)
    proxy_url = "https://r.jina.ai/" + url
    print(f"[Barron's]   proxy: {proxy_url}", file=sys.stderr)
    try:
        page.goto(proxy_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(3500)
        text = page.eval_on_selector("body", "el => el.innerText")
    except Exception as e:
        print(f"[Barron's]   proxy error: {e}", file=sys.stderr)
        return []

    if not text or len(text) < 400:
        print("[Barron's]   proxy returned little content", file=sys.stderr)
        return []

    found = []
    dated = 0
    for m in re.finditer(r"\[([^\]]{10,250})\]\((https?://[^)\s]+)\)", text):
        title = clean(m.group(1))
        link = m.group(2).split("#")[0].split("?")[0]
        if not pat.search(link):
            continue
        if len(title) < min_title or link in seen:
            continue
        seen.add(link)

        # relative time on the same markdown line, e.g. "15 MIN AGO"
        ls = text.rfind("\n", 0, m.start()) + 1
        le = text.find("\n", m.end())
        line = text[ls: le if le != -1 else len(text)].lower()
        ts, precise = None, True
        rm = re.search(
            r"(\d+)\s*(second|sec|minute|min|hour|hr|day)s?\s*ago", line)
        if rm:
            qty, unit = int(rm.group(1)), rm.group(2)
            if unit in ("second", "sec"):
                delta = dt.timedelta(seconds=qty)
            elif unit in ("minute", "min"):
                delta = dt.timedelta(minutes=qty)
            elif unit in ("hour", "hr"):
                delta = dt.timedelta(hours=qty)
            else:
                delta = dt.timedelta(days=qty)
                precise = False
            ts = now_utc - delta
            dated += 1

        found.append({"title": title, "link": link, "source": "Barron's",
                      "section": "", "ts": ts, "precise": precise, "order": 0})

    print(f"[Barron's]   proxy +{len(found)} new ({dated} with time)",
          file=sys.stderr)
    return found


def scrape_barrons_page(page, url, pat, min_title, seen):
    """Scrape one Barron's section page. Returns list of new items."""
    print(f"[Barron's] loading {url}", file=sys.stderr)
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=45000)
    except Exception as e:
        print(f"[Barron's]   goto error: {e}", file=sys.stderr)
        return []
    page.wait_for_timeout(3000)
    # Diagnostics: is this page real content, or a block/paywall shell?
    try:
        ttl = page.title()
        print(f"[Barron's]   title: {ttl!r}", file=sys.stderr)
    except Exception:
        pass
    try:
        sample = page.eval_on_selector("body", "el => el.innerText.slice(0,140)")
        print(f"[Barron's]   body: {' '.join((sample or '').split())[:120]!r}",
              file=sys.stderr)
    except Exception:
        pass
    # Light scroll to ensure lazy images/links render (pagination does the
    # heavy lifting via /real-time/N, so no load-more clicking needed).
    try:
        for _ in range(3):
            page.mouse.wheel(0, 5000)
            page.wait_for_timeout(600)
    except Exception:
        pass

    # how many barrons links exist at all vs. article links?
    try:
        stats = page.eval_on_selector_all(
            "a[href]",
            """els => {
                const all = els.filter(e => (e.href||'').includes('barrons.com'));
                const arts = all.filter(e => (e.href||'').includes('/articles/'));
                return {allLinks: els.length, barrons: all.length, articles: arts.length};
            }""")
        print(f"[Barron's]   links: {stats}", file=sys.stderr)
        # Blank page => our IP is blocked. Retry this URL via the proxy.
        if stats and stats.get("allLinks", 0) == 0:
            print("[Barron's]   blank page — trying proxy", file=sys.stderr)
            return barrons_via_proxy(page, url, pat, min_title, seen)
    except Exception:
        pass
    try:
        anchors = page.eval_on_selector_all(
            "a[href]",
            """els => els.map(e => {
                // Barron's uses a timeline layout: the "X ago" label sits in a
                // separate column from the headline. Climb up only while the
                // container still holds exactly ONE article link — otherwise we
                // grab a neighbouring article's timestamp.
                let ctx = e;
                let best = null;
                let node = e;
                for (let i = 0; i < 6 && node.parentElement; i++) {
                    node = node.parentElement;
                    const arts = node.querySelectorAll('a[href*="/articles/"]');
                    if (arts.length > 1) break;      // climbed too far
                    const txt = node.innerText || "";
                    if (/\\d+\\s*(second|sec|minute|min|hour|hr|day)s?\\s*ago/i.test(txt)) {
                        best = txt;                  // this row has its own time
                        break;
                    }
                    ctx = node;
                }
                return {href: e.href, text: e.innerText,
                        ctx: best !== null ? best : (ctx.innerText || "")};
            })""")
    except Exception as e:
        print(f"[Barron's]   anchor read error: {e}", file=sys.stderr)
        return []

    now_utc = dt.datetime.now(dt.timezone.utc)
    found = []
    dated = 0
    for a in anchors:
        href = a.get("href") or ""
        if not pat.search(href):
            continue
        title = clean(a.get("text"))
        if len(title) < min_title:
            continue
        link = href.split("#")[0].split("?")[0]
        if link in seen:
            continue
        seen.add(link)

        # Barron's shows relative times like "2 hours ago" / "15 minutes ago"
        ts = None
        ctx = (a.get("ctx") or "").lower()
        m = re.search(
            r"(\d+)\s*(second|sec|minute|min|hour|hr|day)s?\s*ago", ctx)
        precise = True
        if m:
            qty = int(m.group(1))
            unit = m.group(2)
            if unit in ("second", "sec"):
                delta = dt.timedelta(seconds=qty)
            elif unit in ("minute", "min"):
                delta = dt.timedelta(minutes=qty)
            elif unit in ("hour", "hr"):
                delta = dt.timedelta(hours=qty)
            else:
                delta = dt.timedelta(days=qty)
                # "3 days ago" tells us the day, not the minute
                precise = False
            ts = now_utc - delta
            dated += 1

        found.append({"title": title, "link": link, "source": "Barron's",
                      "section": "", "ts": ts, "precise": precise, "order": 0})
    print(f"[Barron's]   +{len(found)} new from this page "
          f"({dated} with time)", file=sys.stderr)
    return found


def scrape_barrons(page):
    """
    Barron's has no public RSS and /real-time shows only ~20 items.
    Strategy: scrape seed pages, then auto-discover more section pages from
    Barron's own nav links (so we never depend on guessed URLs), and scrape
    those too. All results deduped by article URL.
    """
    site = BARRONS
    pat = re.compile(site["pattern"])
    seen = set()
    items = []
    visited = set()

    # 1) scrape the seed pages
    for url in site["seeds"]:
        if url in visited:
            continue
        visited.add(url)
        try:
            items.extend(scrape_barrons_page(page, url, pat,
                                             site["min_title"], seen))
        except Exception as e:
            print(f"[Barron's] page error {url}: {e}", file=sys.stderr)

    # 2) discover candidate section pages from the links already on the page
    discovered = []
    try:
        hrefs = page.eval_on_selector_all(
            "a[href]", "els => els.map(e => e.href)")
        for h in hrefs:
            if "barrons.com" not in h:
                continue
            if "/articles/" in h:          # that's an article, not a section
                continue
            low = h.lower()
            if any(w in low for w in site["skip_words"]):
                continue
            clean_url = h.split("#")[0].split("?")[0].rstrip("/")
            # want section-ish paths: barrons.com/<something>[/<something>]
            tail = clean_url.replace("https://www.barrons.com", "").strip("/")
            if not tail or tail.count("/") > 1 or len(tail) < 3:
                continue
            if clean_url in visited or clean_url in discovered:
                continue
            discovered.append(clean_url)
    except Exception as e:
        print(f"[Barron's] discovery error: {e}", file=sys.stderr)

    discovered = discovered[: site["max_discovered"]]
    if discovered:
        print(f"[Barron's] auto-discovered {len(discovered)} section pages",
              file=sys.stderr)

    # 3) scrape the discovered sections
    for url in discovered:
        if url in visited:
            continue
        visited.add(url)
        try:
            items.extend(scrape_barrons_page(page, url, pat,
                                             site["min_title"], seen))
        except Exception as e:
            print(f"[Barron's] page error {url}: {e}", file=sys.stderr)

    for i, it in enumerate(items):
        it["order"] = i
    print(f"[Barron's] extracted {len(items)} headlines total", file=sys.stderr)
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
    # WSJ via RSS (no browser needed)
    all_items.extend(fetch_wsj())
    # Barron's via Google News RSS (last 24h) — its own site has no feed
    all_items.extend(fetch_gnews())
    # Barron's via browser
    try:
        with sync_playwright() as p:
            browser = p.chromium.launch(args=["--no-sandbox"])
            ctx = browser.new_context(
                locale="en-US", timezone_id="America/New_York",
                user_agent=UA, viewport={"width": 1280, "height": 1600})
            page = ctx.new_page()
            all_items.extend(scrape_barrons(page))
            browser.close()
    except Exception as e:
        print(f"[Barron's] browser error: {e}", file=sys.stderr)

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
    fg.title("English Finance Aggregator — WSJ & Barron's")
    fg.link(href="https://example.github.io/Ifin-News/en/feed.xml", rel="self")
    fg.description("Combined: WSJ (Markets, Business, Real Estate) + Barron's")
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
    for s in ["WSJ", "Barron's"]:
        print(f"  {s}: {c.get(s,0)}")


SITE_COLORS = {"WSJ": "#0080c6", "Barron's": "#00625b"}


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
    for name in ["WSJ", "Barron's"]:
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
<div class="sub">WSJ · Barron's — {len(items)} headlines ·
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
