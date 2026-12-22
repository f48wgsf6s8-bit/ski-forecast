#!/usr/bin/env python3
"""
Ikon Powder Forecast
-------------------------
Pulls free weather-model forecasts for Utah's six Ikon resorts, scores each
day for powder, and opens a report in your browser.

Run it:   python3 ski_forecast.py
Output:   ski_forecast.html  (the report, opens automatically)
          forecast_log.csv   (every run is saved here, for checking accuracy later)

Data: Open-Meteo (free, no API key, personal use). Only uses Python's
built-in libraries, so nothing to install.
"""
import csv
import json
import os
import urllib.parse
import urllib.request
import webbrowser
import ski_news  # builds the forecaster news page
import ski_hourly  # next-24-hours section
from datetime import date, datetime, timedelta
from html import escape

# ----------------------------------------------------------------------------
# Settings
# ----------------------------------------------------------------------------
# name, latitude, longitude, mid-mountain elevation (ft), pass access
RESORTS = [
    ("Alta",        40.5884, -111.6386, 9500, "Ikon"),
    ("Snowbird",    40.5830, -111.6508, 9500, "Ikon"),
    ("Brighton",    40.5980, -111.5832, 9600, "Ikon"),
    ("Solitude",    40.6199, -111.5919, 9200, "Ikon"),
    ("Deer Valley", 40.6374, -111.4783, 8100, "Ikon"),
    ("Snowbasin",   41.2160, -111.8569, 7900, "Ikon"),
    ("Arapahoe Basin", 39.6425, -105.8719, 11500, "Colorado"),
    ("Copper",         39.5022, -106.1497, 11000, "Colorado"),
    ("Winter Park",    39.8750, -105.7650, 10500, "Colorado"),
]
# Snow stake cams (YOUR TURN: swap in each resort's own snow stake page)
CAMS = {
    "Alta":           "https://www.skiutah.com/resorts/webcams?resort=Alta",
    "Snowbird":       "https://www.snowbird.com/the-mountain/webcams/view-all-webcams/webcam-modal/",
    "Brighton":       "https://www.skiutah.com/resorts/webcams",
    "Solitude":       "https://www.youtube.com/watch?v=lkEM6EC8NVA",
    "Deer Valley":    "https://www.youtube.com/watch?v=4vi7EiWba7E",
    "Snowbasin":      "https://www.snowbasin.com/The-Mountain/Web-Cams",
    "Arapahoe Basin": "https://www.arapahoebasin.com/mountain-cams/",
    "Copper":         "https://www.coppercolorado.com/the-mountain/webcams/webcam-modal/#snow-stake-cam",
    "Winter Park":    "https://winterparkresort.com/the-mountain/mountain-cams",
}
# Three big weather models. When they disagree, trust the forecast less.
MODELS = {
    "gfs_seamless": "American",
    "ecmwf_ifs025": "European",
    "gem_seamless": "Canadian",
}

DAYS = 15
CHART_FULL_INCHES = 12   # bars are drawn against at least this, so only a real dump looks tall
# The three snowfall totals on the main list: (label, first day, stop before this day).
# Day 0 is today, so (0, 5) is today plus the next four days.
PERIODS = [
    ("Next 5 days", 0, 5),
    ("Days 6–10", 5, 10),
    ("Days 11–15", 10, 15),
]
HERE = os.path.dirname(os.path.abspath(__file__))


# ----------------------------------------------------------------------------
# Powder score  (YOUR TURN: tweak these numbers and see how the rankings move)
# ----------------------------------------------------------------------------
INCHES_FOR_A_10 = 12      # this much fresh snow = a perfect 10
OVERNIGHT_WEIGHT = 0.5    # how much of yesterday's snow still counts at first chair
WINDY_MPH = 30            # gusts above this: -1 (some lifts on wind hold)
VERY_WINDY_MPH = 45       # gusts above this: -2 (upper lifts likely closed)
WARM_F = 34               # high above this: -1 (heavy, wet snow)
SNOW_MAX_TEMP = 36       # warmer than this: rain, not snow
# How many inches of snow one inch of water makes. Cold snow is fluffy, so it
# piles up deeper. (at or below this temp F, ratio) - coldest first
SNOW_RATIOS = [
    (10, 20),   # 10°F or colder: cold smoke, 20:1
    (20, 16),
    (28, 13),
    (32, 10),
    (36, 8),    # right around freezing: heavy, wet snow
]


def snow_ratio(temp_f):
    if temp_f is None:
        return 12             # no temperature: use a middle-of-the-road guess
    for limit, ratio in SNOW_RATIOS:
        if temp_f <= limit:
            return ratio
    return 0                  # too warm, it's rain


def powder_score(snow_today, snow_yesterday, gust, temp_high):
    """Returns 0-10. None if there's no forecast for that day."""
    if snow_today is None:
        return None
    fresh = snow_today + OVERNIGHT_WEIGHT * (snow_yesterday or 0)
    score = fresh / INCHES_FOR_A_10 * 10
    if gust is not None and gust > VERY_WINDY_MPH:
        score -= 2
    elif gust is not None and gust > WINDY_MPH:
        score -= 1
    if temp_high is not None and temp_high > WARM_F:
        score -= 1
    return round(max(0, min(10, score)), 1)


# ----------------------------------------------------------------------------
# Getting the data
# ----------------------------------------------------------------------------
def fetch(lat, lon, elev_ft):
    params = {
        "latitude": lat,
        "longitude": lon,
        "elevation": round(elev_ft * 0.3048),  # model adjusts to mountain height
        "daily": "precipitation_sum,snowfall_sum,temperature_2m_max,temperature_2m_min,wind_gusts_10m_max",
        "models": ",".join(MODELS),
        "timezone": "America/Denver",
        "forecast_days": DAYS,
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.load(resp)["daily"]


def avg(values):
    values = [v for v in values if v is not None]
    return sum(values) / len(values) if values else None


def pick(daily, key, model, i):
    """One model's value for one day (None if missing)."""
    series = daily.get(f"{key}_{model}") or daily.get(key) or []
    return series[i] if i < len(series) else None

def snow_from_water(water, temp_high, temp_low):
    """Turn a model's water forecast into inches of snow."""
    if water is None:
        return None
    if temp_high is not None and temp_high > SNOW_MAX_TEMP:
        return 0
    # Typical snowfall temp for the day: halfway between the high and low
    temps = [t for t in (temp_high, temp_low) if t is not None]
    return max(0, water) * snow_ratio(sum(temps) / len(temps) if temps else None)
def build_resort(daily):
    days = []
    prev_snow = None
    for i, day in enumerate(daily["time"]):
        snow = {
            m: snow_from_water(
                pick(daily, "precipitation_sum", m, i),
                pick(daily, "temperature_2m_max", m, i),
                pick(daily, "temperature_2m_min", m, i),
            )
            for m in MODELS
        }
        snow_avg = avg(snow.values())
        hi = avg(pick(daily, "temperature_2m_max", m, i) for m in MODELS)
        lo = avg(pick(daily, "temperature_2m_min", m, i) for m in MODELS)
        gust = avg(pick(daily, "wind_gusts_10m_max", m, i) for m in MODELS)

        vals = [v for v in snow.values() if v is not None]
        if snow_avg is None or snow_avg < 1 or len(vals) < 2:
            agree = ""
        else:
            spread = max(vals) - min(vals)
            agree = "Models agree" if spread < 2 or spread < 0.4 * snow_avg else "Models split"

        days.append({
            "date": day, "snow": snow, "snow_avg": snow_avg, "hi": hi, "lo": lo,
            "gust": gust, "agree": agree,
            "score": powder_score(snow_avg, prev_snow, gust, hi),
        })
        prev_snow = snow_avg
    return days


# ----------------------------------------------------------------------------
# Snow that already fell (last 24 hours and last 7 days) - MEASURED, not modeled
# ----------------------------------------------------------------------------
# Each resort's nearest SNOTEL station: (station id, name, elevation ft).
# SNOTEL = government snow gauges run by the USDA. Free, no API key.
SNOTEL = {
    "Alta":           ("1308:UT:SNTL", "Atwater", 8750),
    "Snowbird":       ("766:UT:SNTL",  "Snowbird", 9170),
    "Brighton":       ("366:UT:SNTL",  "Brighton", 8790),
    "Solitude":       ("366:UT:SNTL",  "Brighton", 8790),        # 1.5 mi away
    "Deer Valley":    ("814:UT:SNTL",  "Thaynes Canyon", 9260),  # 3 mi away
    "Snowbasin":      ("1300:UT:SNTL", "Powder Mountain", 8490), # 12 mi away, closest there is
    "Arapahoe Basin": ("505:CO:SNTL",  "Grizzly Peak", 11110),
    "Copper":         ("415:CO:SNTL",  "Copper Mountain", 10500),
    "Winter Park":    ("335:CO:SNTL",  "Berthoud Summit", 11300),  # 5 mi away, and higher
}


def fetch_snotel(station_id):
    """Hourly snow depth (inches) for the last ~8 days, as [(time, depth), ...]."""
    path = (f"/reportGenerator/view_csv/customSingleStationReport/hourly/start_of_period/"
            f'{station_id}|id=""|name/-200,0/SNWD::value')
    url = "https://wcc.sc.egov.usda.gov" + urllib.parse.quote(path, safe="/:,-=")
    with urllib.request.urlopen(url, timeout=30) as resp:
        text = resp.read().decode()
    rows = []
    for line in text.splitlines():
        if not line or line.startswith("#") or line.startswith("Date"):
            continue
        stamp, _, depth = line.partition(",")
        if depth.strip():
            rows.append((datetime.strptime(stamp, "%Y-%m-%d %H:%M"), float(depth)))
    return rows


def smooth(rows):
    """Gauges glitch now and then (a 73" reading in the middle of 25s).
    Replace each reading with the middle value of it and its 4 neighbors."""
    out = []
    for i, (t, _) in enumerate(rows):
        nearby = sorted(d for _, d in rows[max(0, i - 2): i + 3])
        out.append((t, nearby[len(nearby) // 2]))
    return out


GAUGE_WIGGLE = 1   # gauges bounce by an inch on dry days, so a rise this small counts as 0


def biggest_rise(depths):
    """The biggest climb from a low point to a later high point. If the snow
    settles from 33 to 27 and a storm brings it back to 33, that's 6 new inches."""
    low, best = depths[0], 0
    for d in depths:
        low = min(low, d)
        best = max(best, d - low)
    return best


def depth_gain(rows, start, end):
    """New snow in a window, in inches (None if the gauge barely reported)."""
    window = [d for t, d in rows if start <= t <= end]
    if len(window) < 3:
        return None
    rise = biggest_rise(window)
    return rise if rise > GAUGE_WIGGLE else 0


def snotel_snow(rows):
    """Returns (last_24h, last_7_days) in inches, counted back from the latest reading."""
    rows = smooth(rows)
    if not rows:
        return None, None
    end = rows[-1][0]
    day = timedelta(hours=24)
    last_24h = depth_gain(rows, end - day, end)
    # 7 days: add up each day's gain, so snow from early in the week still counts
    gains = [depth_gain(rows, end - (k + 1) * day, end - k * day) for k in range(7)]
    last_7d = sum(g for g in gains if g is not None) if any(g is not None for g in gains) else None
    return last_24h, last_7d


# ----------------------------------------------------------------------------
# Saving every run (so you can grade the models later)
# ----------------------------------------------------------------------------
def log_run(results):
    path = os.path.join(HERE, "forecast_log.csv")
    new_file = not os.path.exists(path)
    today = date.today()
    with open(path, "a", newline="") as f:
        w = csv.writer(f)
        if new_file:
            w.writerow(["run_date", "resort", "target_date", "days_ahead", "model", "snow_in"])
        for name, days in results.items():
            for d in days:
                ahead = (date.fromisoformat(d["date"]) - today).days
                for model, val in d["snow"].items():
                    if val is not None:
                        w.writerow([today.isoformat(), name, d["date"], ahead, MODELS[model], round(val, 2)])


# ----------------------------------------------------------------------------
# The report
# ----------------------------------------------------------------------------
def fmt(v, unit="", digits=0):
    return "–" if v is None else f"{v:.{digits}f}{unit}"


def day_label(iso):
    d = date.fromisoformat(iso)
    return "Today" if d == date.today() else d.strftime("%a %-m/%-d")


def cell_style(score):
    if score is None:
        return ""
    alpha = 0.08 + score / 10 * 0.92
    ink = "#fff" if score >= 5 else "var(--ink)"
    return f'style="background:rgba(22,104,214,{alpha:.2f});color:{ink}"'

SNOW_COLORS = [  # (at least this many inches, color) - biggest first
    (12, "#e51818"),  # red: big dump
    (8,  "#5d16d8"),  # purple
    (4,  "#0656d7"),  # dark blue
    (1,  "#27e4f1"),  # light blue
    (0,  "#f9fafa"),  # gray: dusting or nothing
]


def snow_color(inches):
    for floor, color in SNOW_COLORS:
        if inches >= floor:
            return color
    return SNOW_COLORS[-1][1]


def period_total(days, start, stop):
    """Inches of snow added up over one period (None if there's no forecast)."""
    snow = [d["snow_avg"] for d in days[start:stop] if d["snow_avg"] is not None]
    return sum(snow) if snow else None


def fmt_total(inches):
    """Whole inches, but a dusting shows as <1 instead of 0."""
    if inches is not None and 0.1 <= inches < 1:
        return "&lt;1&Prime;"
    return fmt(inches, "&Prime;")


def date_range(days, start, stop):
    first, last = (date.fromisoformat(d["date"]) for d in (days[start], days[start:stop][-1]))
    end = last.strftime("%-d") if first.month == last.month else last.strftime("%b %-d")
    return f"{first.strftime('%b %-d')}–{end}"


def day_bars(days, top, tallest, dates):
    """Snow bars, one per day. The inches go on top of each bar.
    dates=True also writes the date under it."""
    bars = ""
    for d in days:
        inches = d["snow_avg"] or 0
        day = date.fromisoformat(d["date"])
        height = inches / top * tallest
        count = f"<b>{round(inches)}</b>" if round(inches) else ""
        label = f"{day.strftime('%a')[0]}<br>{day.day}" if dates else day.strftime("%a")[0]
        bars += (
            f'<span class="bar" title="{escape(day_label(d["date"]))}: {fmt(d["snow_avg"], " in", 1)}">'
            f'{count}<i style="height:{height:.0f}px;background:{snow_color(round(inches))}"></i>'
            f"<small>{label}</small></span>"
        )
    return bars


def bracket_chart(days, top, tallest, dates):
    """All the days in one unbroken row of bars, with a bracket over each
    period showing its total snow."""
    brackets = "".join(
        f'<span class="bracket" style="grid-column:{start + 1}/{stop + 1}"><small>{label}</small>'
        f"<b>{fmt_total(period_total(days, start, stop))}</b><i></i></span>"
        for label, start, stop in PERIODS
    )
    size = "big-chart" if dates else "small-chart"
    return (f'<span class="graph {size}"><span class="bars">{brackets}</span>'
            f'<span class="bars days">{day_bars(days, top, tallest, dates)}</span></span>')


def model_table(days):
    """Each model's snowfall, day by day."""
    heads = "".join(f"<th>{escape(v)}</th>" for v in MODELS.values())
    body = ""
    for d in days:
        cells = "".join(f"<td>{fmt(d['snow'][m], '&Prime;', 1)}</td>" for m in MODELS)
        flag = "split" if d["agree"] == "Models split" else ""
        body += (
            f"<tr><td>{escape(day_label(d['date']))}</td>{cells}"
            f"<td>{fmt(d['hi'], '°')} / {fmt(d['lo'], '°')}</td>"
            f"<td>{fmt(d['gust'], ' mph')}</td>"
            f"<td class='{flag}'>{escape(d['agree'])}</td>"
            f"<td><b>{fmt(d['score'], '', 1)}</b></td></tr>"
        )
    return (
        f"<div class='scroll'><table class='detail'><thead><tr><th>Day</th>{heads}"
        f"<th>High / low</th><th>Gusts</th><th>Agreement</th><th>Score</th></tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
    )


def resort_row(name, days, past, top, hourly):
    """One resort: the snowfall totals, and a dropdown holding its graphs."""
    past_24h, past_7d = past
    _, station, elev = SNOTEL[name]
    gauge = f"{station} SNOTEL gauge, {elev:,} ft"
    # The big daily chart is scaled to this resort's own biggest day
    own_top = max(max((d["snow_avg"] or 0) for d in days), CHART_FULL_INCHES)
    return f"""<details class="resort"><summary><span class="row">
<span class="who"><b>{escape(name)}</b><small title="{escape(gauge)}">{fmt(past_24h, "&Prime;")} last 24h · {fmt(past_7d, "&Prime;")} last 7 days</small></span>
{bracket_chart(days, top, 95, False)}<span class="chev" aria-hidden="true"></span></span></summary>
<div class="inside">
<h3>Snow by day</h3>
{bracket_chart(days, own_top, 130, True)}
<h3>Next 24 hours</h3>
{hourly or "<p class='quiet'>No hourly forecast right now.</p>"}
<details class="models"><summary>Model by model</summary>{model_table(days)}</details>
<p class="quiet">Past snow measured at the {escape(gauge)}. <a href="{escape(CAMS[name])}">Snow stake cam</a></p>
</div></details>"""


def resort_list(results, recent, hourly):
    """Every resort, grouped by state."""
    # One scale for all the small bars, so resorts can be compared by eye
    top = max(max((d["snow_avg"] or 0) for days in results.values() for d in days), CHART_FULL_INCHES)
    first = next(iter(results.values()))
    head = "".join(
        f"<span>{label}<small>{date_range(first, start, stop)}</small></span>" for label, start, stop in PERIODS
    )
    out = ""
    for region, access in (("Utah", "Ikon"), ("Colorado", "Colorado")):
        rows = "".join(
            resort_row(r[0], results[r[0]], recent.get(r[0], (None, None)), top, hourly.get(r[0]))
            for r in RESORTS if r[4] == access and r[0] in results
        )
        if rows:
            out += (f'<section class="list"><div class="row head"><h2>{region}</h2><div class="periods">{head}</div><span></span></div>'
                    f"{rows}</section>")
    return out


def render(results, errors, recent, hourly):
    dates = next(iter(results.values()))[: DAYS] if results else []
    dates = [d["date"] for d in dates]

    # Best resort-days this week
    ranked = sorted(
        ((d["score"], name, d) for name, days in results.items() for d in days if d["score"] is not None),
        key=lambda t: -t[0],
    )
    top = [t for t in ranked if t[0] >= 2][:3]
    if top:
        picks = "".join(
            f'<li><span><b>{escape(name)}</b>, {escape(day_label(d["date"]))}</span>'
            f'<span class="big">{fmt(d["snow_avg"], "&Prime;")}</span>'
            f'<small>Powder score {s:.1f} · {escape(d["agree"] or "light snow")}</small></li>'
            for s, name, d in top
        )
        best = f'<ol class="picks">{picks}</ol>'
    else:
        best = f'<p class="quiet">No real storms in the next {DAYS} days. Groomer season.</p>'

    # Grid: resorts x days
    head = "".join(f"<th>{escape(day_label(d))}</th>" for d in dates)
    rows = ""
    for name, days in results.items():
        cells = "".join(
            f'<td {cell_style(d["score"])} title="{escape(d["agree"])}">'
            f'<b>{fmt(d["snow_avg"], "&Prime;", 1)}</b><small>{fmt(d["score"], "", 1)}</small></td>'
            for d in days
        )
        total = f'<td class="total"><b>{fmt_total(period_total(days, 0, DAYS))}</b><small>next {DAYS} days</small></td>'
        past_24h, past_7d = recent.get(name, (None, None))
        _, station, elev = SNOTEL[name]
        tip = escape(f"Measured at the {station} SNOTEL gauge ({elev:,} ft)")
        past = (f'<td class="past" title="{tip}"><b>{fmt(past_24h, "&Prime;")}</b></td>'
                f'<td class="past past-end" title="{tip}"><b>{fmt(past_7d, "&Prime;")}</b></td>')
        rows += f"<tr><th>{escape(name)}</th>{past}{total}{cells}</tr>"

    err = "".join(f"<p class='err'>Couldn't load {escape(n)}: {escape(e)}</p>" for n, e in errors)
    stamp = datetime.now().strftime("%a %b %-d, %-I:%M %p")
    # ski_accuracy.py makes this workbook; only link to it if it's there
    has_report = os.path.exists(os.path.join(HERE, "ski_accuracy.xlsx"))
    report_card = ' &nbsp; <a href="ski_accuracy.xlsx">How accurate are we? (Excel)</a>' if has_report else ""
    legend = "".join(
        f'<span><i style="background:{c}"></i>{f}&Prime;+</span>' for f, c in reversed(SNOW_COLORS) if f
    )
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Utah Ikon Powder Forecast</title>
<style>
:root{{--bg:#f7f9fc;--card:#fff;--ink:#0d1b2a;--mute:#5b6b7d;--line:#dde4ee;--acc:#1668d6;--head:#12355b;--bad:#b91c1c}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0b1220;--card:#121b2c;--ink:#e8eef7;--mute:#93a3b8;--line:#2b3c58;--acc:#6aa8ff;--head:#1b3a61;--bad:#ff8a80}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
main{{max-width:900px;margin:auto;padding:28px 16px 60px}}
h1{{font-size:clamp(28px,5vw,42px);line-height:1.05;margin:0 0 4px}}
h2{{font-size:20px;margin:36px 0 12px}}
.quiet{{color:var(--mute);font-weight:400}}
a{{color:var(--acc)}}
h3{{font-size:15px;margin:20px 0 8px}}
nav a{{font-weight:600;text-decoration:none}}
.err{{color:var(--bad)}}
.picks{{list-style:none;padding:0;margin:20px 0 0;display:grid;grid-template-columns:repeat(auto-fit,minmax(240px,1fr));gap:10px}}
.picks li{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px 14px;display:grid;grid-template-columns:1fr auto;align-items:center}}
.picks small{{color:var(--mute);grid-column:1}}
.big{{font-size:28px;font-weight:700;color:var(--acc);line-height:1;grid-column:2;grid-row:1/3}}

/* the resort list */
.list{{background:var(--card);border:1px solid var(--line);border-radius:12px;margin-top:20px;overflow:hidden}}
.row{{display:grid;grid-template-columns:minmax(0,1fr) minmax(0,520px) 16px;gap:20px;align-items:center;padding:12px 18px}}
.head{{background:var(--head);color:#fff;padding-top:10px;padding-bottom:10px}}
.head h2{{margin:0;font-size:18px}}
.head span{{font-weight:600;font-size:14px;line-height:1.3}}
.head small{{display:block;font-weight:400;opacity:.8}}
.resort{{border-top:1px solid var(--line)}}
summary{{cursor:pointer}}
.resort>summary{{list-style:none}}
.resort>summary::-webkit-details-marker{{display:none}}
.resort>summary:hover,.resort[open]>summary{{background:var(--bg)}}
summary:focus-visible{{outline:2px solid var(--acc);outline-offset:-2px}}
.who b{{display:block;font-size:18px;line-height:1.3}}
.who small{{color:var(--mute);font-size:13px}}
.periods{{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));text-align:center}}
.graph{{display:block}}
.graph .bars{{grid-template-columns:repeat({DAYS},minmax(0,1fr))}}
.small-chart .days{{height:131px}}
.bracket{{text-align:center;margin:0 2px 4px}}
.bracket b{{display:block;font-size:22px;line-height:1.2;font-variant-numeric:tabular-nums}}
.bracket small{{display:block;font-size:12px;color:var(--mute)}}
.bracket i{{display:block;height:7px;border:2px solid var(--mute);border-bottom:0;border-radius:3px 3px 0 0}}
.small-chart .bracket small{{display:none}}
.chev{{width:9px;height:9px;border-right:2px solid var(--mute);border-bottom:2px solid var(--mute);transform:rotate(45deg)}}
.resort[open]>summary .chev{{transform:rotate(225deg)}}
.bars{{display:grid;grid-auto-flow:column;grid-auto-columns:minmax(0,1fr);align-items:end}}
.bar{{display:flex;flex-direction:column;align-items:center}}
.bar i{{display:block;box-sizing:content-box;width:100%;border-bottom:2px solid var(--mute);box-shadow:inset 1px 0 rgba(255,255,255,.5)}}  /* no gaps: bars touch */
.bar b{{font-size:14px;line-height:1.3;font-variant-numeric:tabular-nums}}

.bar small{{font-size:11px;line-height:1.3;color:var(--mute);text-align:center}}

/* inside a resort's dropdown */
.inside{{padding:0 18px 14px}}
.hourly u{{text-decoration:none}}
.hourly .bar b{{font-size:12px;font-weight:600}}
.models{{margin-top:16px}}
.models>summary,.more>summary{{font-weight:600;color:var(--acc);padding:6px 0}}

/* tables */
.scroll{{overflow-x:auto}}
table{{border-collapse:collapse;width:100%}}
th,td{{padding:8px 10px;text-align:center;white-space:nowrap;border-bottom:1px solid var(--line)}}
.grid tbody th{{text-align:left}}
.grid tbody th,.grid thead th:first-child{{position:sticky;left:0;background:var(--card);z-index:1}}
.grid td{{min-width:64px}}
.grid td b{{display:block;font-size:17px}}
.grid td small{{opacity:.85}}
.grid .total,.grid .past-end{{border-right:2px solid var(--line)}}
.grid .past{{background:var(--bg)}}
.more{{background:var(--card);border:1px solid var(--line);border-radius:12px;margin-top:20px;padding:6px 18px}}
.split{{color:var(--bad);font-weight:600}}
.legend{{display:flex;gap:4px 14px;flex-wrap:wrap;font-size:13px;color:var(--mute);margin-top:10px}}
.legend i{{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-1px}}
footer{{margin-top:28px;color:var(--mute);font-size:14px}}

/* phones: name on top, the three totals bracketed over the graph under it */
@media(max-width:760px){{
.row{{grid-template-columns:minmax(0,1fr);gap:8px;padding:12px 14px;position:relative}}
.who{{padding-right:24px}}
.head .periods,.head>span{{display:none}}
.small-chart .bracket small{{display:block}}
.chev{{position:absolute;right:18px;top:20px}}
.inside{{padding:0 14px 14px}}
.bar b{{font-size:13px}}
.hourly .bar b{{font-size:10px}}
.hourly .bar small{{font-size:10px}}
.hourly u{{display:none}}  /* "p" instead of "pm": no room on a phone */
}}
</style></head><body><main>
<nav><a href="ski_news.html">Forecaster news →</a>{report_card}</nav>
<h1>Utah Ikon Powder Forecast</h1>
<p class="quiet">Updated {escape(stamp)} · tap a resort for its graphs</p>
{err}
{best}
{resort_list(results, recent, hourly)}
<div class="legend"><span>Snow per day:</span>{legend}</div>
<details class="more"><summary>Snow and powder scores, every resort by day</summary>
<p class="quiet">Top number is that day&rsquo;s snow. Under it is the powder score: 0–10 for fresh snow, minus wind and warmth. Darker blue = better score. The gray columns are snow that already fell, measured by the nearest snow gauge.</p>
<div class="scroll"><table class="grid"><thead><tr><th></th><th class="past">Last 24h</th><th class="past past-end">Last 7 days</th><th class="total">Total</th>{head}</tr></thead><tbody>{rows}</tbody></table></div>
</details>
<footer>Days 11–15 are a rough guess: fewer models reach that far and they often disagree. Forecast data: Open-Meteo (GFS, ECMWF, GEM). Scores are a rough guide, not an avalanche or road report — check UDOT and the Utah Avalanche Center before you drive up.</footer>
</main></body></html>"""


# ----------------------------------------------------------------------------
def main():
    results, errors, recent = {}, [], {}
    for name, lat, lon, elev, _ in RESORTS:
        print(f"Fetching {name}...")
        try:
            results[name] = build_resort(fetch(lat, lon, elev))
        except Exception as e:  # keep going if one resort fails
            errors.append((name, str(e)))
    gauges = {}
    for name in results:
        sid = SNOTEL[name][0]
        try:
            if sid not in gauges:
                gauges[sid] = snotel_snow(fetch_snotel(sid))
            recent[name] = gauges[sid]
        except Exception as e:
            errors.append((f"{name} snow gauge", str(e)))
    if not results:
        print("Couldn't reach the weather service. Check your internet and try again.")
        for n, e in errors:
            print(f"  {n}: {e}")
        return
    hourly, hourly_errors = ski_hourly.charts([r for r in RESORTS if r[0] in results], snow_ratio)
    errors += [(f"{n} hourly", e) for n, e in hourly_errors]
    log_run(results)
    out = os.path.join(HERE, "ski_forecast.html")
    with open(out, "w") as f:
        f.write(render(results, errors, recent, hourly))
    print(f"Done. Report: {out}")
    ski_news.build()
    webbrowser.open("file://" + out)


if __name__ == "__main__":
    main()
