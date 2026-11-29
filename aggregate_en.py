#!/usr/bin/env python3
"""
English finance news aggregator — WSJ, MarketWatch and Barron's.
All sources are RSS: no scraping, no browser, nothing that can be blocked.
Writes en-feed.xml and en.html. Times shown in US Eastern.
"""

import re
import sys
import html
import datetime as dt
from zoneinfo import ZoneInfo

import feedparser
from feedgen.feed import FeedGenerator

DISPLAY_TZ = ZoneInfo("America/New_York")
TZ_LABEL = "ET"

# Feed hosts kept short so no source line can get truncated.
DJ = "https://feeds.content.dowjones.io/public/rss/"
BING = "https://www.bing.com/news/search?"
GNEWS = "https://news.google.com/rss/search?"

WSJ_FEEDS = {
    "Markets": DJ + "RSSMarketsMain",
    "Business": DJ + "WSJcomUSBusiness",
    "Real Estate": DJ + "latestnewsrealestate",
}

MW_FEEDS = {
    "Top Stories": DJ + "mw_topstories",
}

# Barron's blocks datacenter IPs and publishes no RSS, so we reach it through
# news-search feeds. These fetch from Bing/Google, never from barrons.com.
BARRONS_FEEDS = {
    "Bing": BING + "q=site%3Abarrons.com&format=rss",
    "Google": GNEWS + "q=site:barrons.com+when:2d&hl=en-US&ceid=US:en",
}

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/122.0 Safari/537.36")


def clean(t):
    if not t:
        return ""
    return html.unescape(" ".join(t.split())).strip()


def fetch_feeds(feeds, source):
    """Pull a set of RSS feeds. Returns list of item dicts."""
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


def fetch_news_search(feeds, source):
    """Pull a publisher's articles via Bing/Google news-search RSS."""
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
    all_items.extend(fetch_feeds(MW_FEEDS, "MarketWatch"))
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
    fg
