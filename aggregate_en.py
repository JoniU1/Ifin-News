#!/usr/bin/env python3
"""
English finance news aggregator — WSJ, MarketWatch and Barron's.

All sources are RSS: no scraping, no browser, nothing that can be IP-blocked.
WSJ and MarketWatch use official Dow Jones feeds. Barron's blocks datacenter
IPs and has no feed of its own, so it is pulled from Bing/Google news-search
RSS instead (those requests go to Bing/Google, not to barrons.com).

Writes en-feed.xml and en.html. Times shown in US Eastern.
"""

import re
import sys
import html
import datetime as dt
from zoneinfo import ZoneInfo

import feedparser
from feedgen.feed import FeedGenerator

# Display timezone for the English page. US Eastern matches the markets these
# sources cover. ZoneInfo handles EST/EDT automatically. The Hebrew page is
# unaffected and stays on Israel time.
DISPLAY_TZ = ZoneInfo("America/New_York")
TZ_LABEL = "ET"

# ---- WSJ official RSS feeds (section -> URL) ----
WSJ_FEEDS = {
    "Markets":     "https://feeds.content.dowjones.io/public/rss/RSSMarketsM
