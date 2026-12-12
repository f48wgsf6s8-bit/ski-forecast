#!/usr/bin/env python3
"""
Utah Snow Forecaster News
-------------------------
Builds ski_news.html: what the expert forecasters are saying about Utah weather.

  - National Weather Service Salt Lake City "Area Forecast Discussion":
    the duty forecasters' own write-up of what they expect and why.
  - Latest posts from Wasatch Weather Weenies, the blog by University of
    Utah atmospheric sciences professor Jim Steenburgh.
  - Links to OpenSnow's Utah Daily Snow (Evan Thayer), the Utah Avalanche
    Center, and the NWS Salt Lake City office.

Run on its own:  python3 ski_news.py
Or let ski_forecast.py build it for you each run.
"""
import json
import os
import re
import urllib.request
import webbrowser
import xml.etree.ElementTree as ET
from datetime import datetime
from email.utils import parsedate_to_datetime
from html import escape, unescape

HERE = os.path.dirname(os.path.abspath(__file__))
HEADERS = {"User-Agent": "ski-forecast personal project (python urllib)"}  # NWS asks for one

NWS_AFD_LIST = "https://api.weather.gov/products/types/AFD/locations/SLC"
BLOG_FEED = "https://wasatchweatherweenies.blogspot.com/feeds/posts/default?alt=rss"
BLOG_POSTS = 5

# Parts of the NWS discussion that aren't about mountain weather
SKIP_SECTIONS = ("AVIATION", "FIRE", "WATCHES", "WARNINGS", "MARINE", "CLIMATE")

LINKS = [
    ("OpenSnow: Utah Daily Snow", "https://opensnow.com/dailysnow/utah",
     "Evan Thayer's daily Utah forecast. Part of it is behind OpenSnow's paywall."),
    ("Utah Avalanche Center: Salt Lake", "https://utahavalanchecenter.org/forecast/salt-lake",
     "Daily avalanche forecast. Read it before going near the backcountry."),
    ("NWS Salt Lake City", "https://www.weather.gov/slc/",
     "Official forecasts, watches and winter storm warnings."),
    ("Wasatch Weather Weenies", "https://wasatchweatherweenies.blogspot.com/",
     "Professor Jim Steenburgh's blog (the full site)."),
]


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read()


# ----------------------------------------------------------------------------
# NWS Area Forecast Discussion
# ----------------------------------------------------------------------------
def fetch_afd():
    """Returns (issued time, [(section title, [paragraphs])])."""
    latest = json.loads(get(NWS_AFD_LIST))["@graph"][0]
    product = json.loads(get(latest["@id"]))
    issued = product.get("issuanceTime", "")
    return issued, afd_sections(product["productText"])


def afd_sections(text):
    # Sections look like ".SYNOPSIS...text" and end at "&&"
    pattern = re.compile(r"^\.([A-Z][^\n]*?)\.\.\.(.*?)(?=^&&|^\.[A-Z][^\n]*?\.\.\.|\Z)", re.S | re.M)
    sections = []
    for title, body in pattern.findall(text):
        title = title.strip()
        if any(word in title.upper() for word in SKIP_SECTIONS):
            continue
        paragraphs = []
        for block in re.split(r"\n\s*\n", body):
            # Bullet lists ("- ...") stay one bullet per paragraph
            for part in re.split(r"\n\s*(?=- )", block):
                if part.strip():
                    paragraphs.append(" ".join(part.split()))
        if paragraphs:
            sections.append((title.split("(")[0].strip().capitalize(), paragraphs))
    return sections


# ----------------------------------------------------------------------------
# Wasatch Weather Weenies blog
# ----------------------------------------------------------------------------
def fetch_blog():
    """Returns [(title, link, date, snippet)] for the newest posts."""
    root = ET.fromstring(get(BLOG_FEED))
    posts = []
    for item in root.iter("item"):
        title = item.findtext("title") or "(untitled)"
        link = item.findtext("link") or ""
        try:
            when = parsedate_to_datetime(item.findtext("pubDate") or "").strftime("%a %b %-d")
        except (TypeError, ValueError):
            when = ""
        text = unescape(re.sub(r"<[^>]+>", " ", item.findtext("description") or ""))
        text = " ".join(text.split())
        snippet = text[:280].rsplit(" ", 1)[0] + "…" if len(text) > 280 else text
        posts.append((title, link, when, snippet))
        if len(posts) == BLOG_POSTS:
            break
    return posts


# ----------------------------------------------------------------------------
# The page
# ----------------------------------------------------------------------------
def nice_time(iso):
    try:
        return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone().strftime("%a %b %-d, %-I:%M %p")
    except ValueError:
        return iso


def render(afd, blog):
    if isinstance(afd, Exception):
        afd_html = f"<p class='err'>Couldn't load the NWS discussion: {escape(str(afd))}</p>"
    else:
        issued, sections = afd
        afd_html = f"<p class='quiet'>Issued {escape(nice_time(issued))}</p>" + "".join(
            f"<h3>{escape(t)}</h3>" + "".join(f"<p>{escape(p)}</p>" for p in paras)
            for t, paras in sections
        )

    if isinstance(blog, Exception):
        blog_html = f"<p class='err'>Couldn't load the blog: {escape(str(blog))}</p>"
    elif not blog:
        blog_html = "<p class='quiet'>No posts found.</p>"
    else:
        blog_html = "".join(
            f"<article><a href='{escape(link)}'>{escape(title)}</a>"
            f"<small>{escape(when)}</small><p>{escape(snippet)}</p></article>"
            for title, link, when, snippet in blog
        )

    links_html = "".join(
        f"<li><a href='{escape(url)}'>{escape(name)}</a><span>{escape(note)}</span></li>"
        for name, url, note in LINKS
    )
    stamp = datetime.now().strftime("%a %b %-d, %-I:%M %p")

    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Utah Forecaster News</title>
<style>
:root{{--bg:#f7f9fc;--card:#fff;--ink:#0d1b2a;--mute:#5b6b7d;--line:#dde4ee;--acc:#1668d6}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0b1220;--card:#121b2c;--ink:#e8eef7;--mute:#93a3b8;--line:#22314a}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
main{{max-width:1180px;margin:auto;padding:28px 16px 60px}}
nav a{{color:var(--acc);font-weight:600;text-decoration:none}}
h1{{font-size:clamp(28px,5vw,42px);line-height:1.05;margin:12px 0 4px}}
h2{{font-size:20px;margin:0 0 6px}}
h3{{font-size:16px;margin:18px 0 4px}}
a{{color:var(--acc)}}
.quiet{{color:var(--mute)}}
.cols{{display:grid;grid-template-columns:minmax(0,3fr) minmax(0,2fr);gap:20px;margin-top:24px;align-items:start}}
@media(max-width:820px){{.cols{{grid-template-columns:minmax(0,1fr)}}}}
section{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:20px}}
section+section{{margin-top:20px}}
.afd p{{max-width:70ch}}
article{{padding:12px 0;border-bottom:1px solid var(--line)}}
article:last-child{{border-bottom:0}}
article a{{font-weight:600}}
article small{{display:block;color:var(--mute)}}
article p{{margin:6px 0 0;font-size:15px}}
ul{{list-style:none;padding:0;margin:0}}
li{{padding:10px 0;border-bottom:1px solid var(--line)}}
li:last-child{{border-bottom:0}}
li a{{font-weight:600}}
li span{{display:block;color:var(--mute);font-size:14px}}
.err{{color:#b91c1c}}
</style></head><body><main>
<nav><a href="ski_forecast.html">← Powder forecast</a></nav>
<h1>Utah Forecaster News</h1>
<p class="quiet">Updated {escape(stamp)} · what the people who forecast for a living are saying</p>
<div class="cols">
  <section class="afd">
    <h2>National Weather Service, Salt Lake City</h2>
    <p class="quiet">The duty forecasters' discussion: what they expect and why.</p>
    {afd_html}
  </section>
  <div>
    <section>
      <h2>Wasatch Weather Weenies</h2>
      <p class="quiet">Professor Jim Steenburgh, University of Utah</p>
      {blog_html}
    </section>
    <section>
      <h2>More forecasters</h2>
      <ul>{links_html}</ul>
    </section>
  </div>
</div>
</main></body></html>"""


def build():
    """Fetch everything and write ski_news.html. Returns the file path."""
    try:
        afd = fetch_afd()
    except Exception as e:
        afd = e
    try:
        blog = fetch_blog()
    except Exception as e:
        blog = e
    out = os.path.join(HERE, "ski_news.html")
    with open(out, "w") as f:
        f.write(render(afd, blog))
    return out


if __name__ == "__main__":
    path = build()
    print(f"Done. News page: {path}")
    webbrowser.open("file://" + path)
