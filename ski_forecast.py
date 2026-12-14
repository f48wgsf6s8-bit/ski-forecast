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
]
CHART_SKIP = {"Arapahoe Basin", "Copper"}  # in the report, but not the bar chart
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
}
# Three big weather models. When they disagree, trust the forecast less.
MODELS = {
    "gfs_seamless": "American",
    "ecmwf_ifs025": "European",
    "gem_seamless": "Canadian",
}

DAYS = 14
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
    return water * snow_ratio(sum(temps) / len(temps) if temps else None)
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
        if snow_avg is None or snow_avg < 1:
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


def depth_gain(rows, start, end):
    """New snow in a window = deepest reading minus the depth at the start.
    Using the deepest point (not the last) so settling after a storm doesn't eat it."""
    window = [d for t, d in rows if start <= t <= end]
    if len(window) < 3:
        return None
    return max(0, max(window) - window[0])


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


def snow_chart(results):
    """One row of bars per resort, one bar per day."""
    top = max((d["snow_avg"] or 0) for name, days in results.items()
              if name not in CHART_SKIP for d in days) or 1
    rows = ""
    for name, days in results.items():
        if name in CHART_SKIP:
            continue
        bars = ""
        for d in days:
            inches = d["snow_avg"] or 0
            height = max(2, inches / top * 70)  # tallest bar = 70px
            label = f"{inches:.0f}" if inches >= 1 else ""
            bars += (
                f'<div class="bar" title="{escape(day_label(d["date"]))}: {inches:.1f} in">'
                f"<small>{label}</small>"
                f'<span style="height:{height:.0f}px;background:{snow_color(inches)}"></span></div>'
            )
        rows += f'<div class="chart-row"><b>{escape(name)}</b><div class="bars">{bars}</div></div>'
    first = next(iter(results.values()))
    days_row = "".join(f"<small>{escape(day_label(d['date']))}</small>" for d in first)
    legend = "".join(
        f'<span><i style="background:{c}"></i>{f}&Prime;+</span>' for f, c in reversed(SNOW_COLORS)
    )
    return (
        f'<div class="chart">{rows}'
        f'<div class="chart-row"><b></b><div class="bars labels">{days_row}</div></div>'
        f'<div class="legend">{legend}</div></div>'
    )
def render(results, errors, recent):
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
            f'<li><b>{escape(name)}</b>, {escape(day_label(d["date"]))}'
            f'<span class="big">{s:.1f}</span>'
            f'<small>{fmt(d["snow_avg"], "&Prime; new", 1)} · {escape(d["agree"] or "light snow")}</small></li>'
            for s, name, d in top
        )
        best = f'<ol class="picks">{picks}</ol>'
    else:
        best = '<p class="quiet">No real storms in the next 14 days. Groomer season.</p>'

    # Grid: resorts x days
    head = "".join(f"<th>{escape(day_label(d))}</th>" for d in dates)
    rows = ""
    for name, days in results.items():
        past_24h, past_7d = recent.get(name, (None, None))
        sid, station, elev = SNOTEL[name]
        tip = escape(f"Measured at the {station} SNOTEL gauge ({elev:,} ft)")
        past = (f'<td class="past" title="{tip}"><b>{fmt(past_24h, "&Prime;")}</b></td>'
                f'<td class="past past-end" title="{tip}"><b>{fmt(past_7d, "&Prime;")}</b></td>')
        cells = past + "".join(
            f'<td {cell_style(d["score"])} title="{escape(d["agree"])}">'
            f'<b>{fmt(d["score"], "", 1)}</b><small>{fmt(d["snow_avg"], "&Prime;", 1)}</small></td>'
            for d in days
        )
        rows += f"<tr><th>{escape(name)}</th>{cells}</tr>"

    # Detail per resort
    details = ""
    access = {r[0]: r[4] for r in RESORTS}
    for name, days in results.items():
        model_heads = "".join(f"<th>{escape(v)}</th>" for v in MODELS.values())
        body = ""
        for d in days:
            model_cells = "".join(f"<td>{fmt(d['snow'][m], '&Prime;', 1)}</td>" for m in MODELS)
            flag = "split" if d["agree"] == "Models split" else ""
            body += (
                f"<tr><td>{escape(day_label(d['date']))}</td>{model_cells}"
                f"<td>{fmt(d['hi'], '°')} / {fmt(d['lo'], '°')}</td>"
                f"<td>{fmt(d['gust'], ' mph')}</td>"
                f"<td class='{flag}'>{escape(d['agree'])}</td>"
                f"<td><b>{fmt(d['score'], '', 1)}</b></td></tr>"
            )
        details += (
            f"<details><summary>{escape(name)} <span class='quiet'>· {escape(access[name])}</span></summary>"
            f"<div class='scroll'><table class='detail'><thead><tr><th>Day</th>{model_heads}"
            f"<th>High / low</th><th>Gusts</th><th>Agreement</th><th>Score</th></tr></thead>"
            f"<tbody>{body}</tbody></table></div></details>"
        )

    err = "".join(f"<p class='err'>Couldn't load {escape(n)}: {escape(e)}</p>" for n, e in errors)
    stamp = datetime.now().strftime("%a %b %-d, %-I:%M %p")
    cams = " · ".join(f'<a href="{escape(url)}">{escape(name)}</a>' for name, url in CAMS.items())
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Utah Ikon Powder Forecast</title>
<style>
:root{{--bg:#f7f9fc;--card:#fff;--ink:#0d1b2a;--mute:#5b6b7d;--line:#dde4ee;--acc:#1668d6}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0b1220;--card:#121b2c;--ink:#e8eef7;--mute:#93a3b8;--line:#22314a}}}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font:16px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}}
main{{max-width:1180px;margin:auto;padding:28px 16px 60px}}
h1{{font-size:clamp(28px,5vw,42px);line-height:1.05;margin:0 0 4px}}
h2{{font-size:20px;margin:36px 0 12px}}
.quiet{{color:var(--mute);font-weight:400}}
.picks{{list-style:none;padding:0;display:grid;grid-template-columns:repeat(auto-fit,minmax(220px,1fr));gap:12px}}
.picks li{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;display:grid}}
.big{{font-size:44px;font-weight:700;color:var(--acc);line-height:1.1}}
.picks small{{color:var(--mute)}}
.scroll{{overflow-x:auto;background:var(--card);border:1px solid var(--line);border-radius:12px}}
table{{border-collapse:collapse;width:100%}}
th,td{{padding:8px 10px;text-align:center;white-space:nowrap;border-bottom:1px solid var(--line)}}
tbody th,.grid tbody th{{text-align:left}}
.grid tbody th,.grid thead th:first-child{{position:sticky;left:0;background:var(--card);z-index:1}}
.grid td{{min-width:64px}}
.chart{{background:var(--card);border:1px solid var(--line);border-radius:12px;padding:16px;min-width:760px}}
.chart-row{{display:grid;grid-template-columns:100px 1fr;align-items:end;gap:10px;margin-bottom:12px}}
.bars{{display:grid;grid-template-columns:repeat({DAYS},1fr);gap:4px;align-items:end}}
.bar{{display:flex;flex-direction:column;align-items:center;gap:2px}}
.bar span{{display:block;width:100%;border-radius:3px 3px 0 0}}
.bar small,.labels small{{font-size:11px;color:var(--mute);text-align:center;white-space:nowrap}}
.legend{{display:flex;gap:14px;flex-wrap:wrap;font-size:13px;color:var(--mute);margin-left:110px}}
.legend i{{display:inline-block;width:12px;height:12px;border-radius:3px;margin-right:5px;vertical-align:-1px}}
.grid td b{{display:block;font-size:17px}}
.grid td small{{opacity:.85}}
.grid .past{{background:var(--bg)}}
.grid .past-end{{border-right:2px solid var(--line)}}
details{{background:var(--card);border:1px solid var(--line);border-radius:12px;margin:10px 0;padding:4px 14px}}
summary{{cursor:pointer;font-weight:600;padding:10px 0}}
details `.`scroll{{border:0}}
.split{{color:#c2410c;font-weight:600}}
.err{{color:#b91c1c}}
footer{{margin-top:36px;color:var(--mute);font-size:14px}}
</style></head><body><main>
<nav><a href="ski_news.html">Forecaster news →</a></nav>
<h1>Utah Ikon Powder Forecast</h1>
<p class="quiet">Updated {escape(stamp)} · score 0–10 = fresh snow, minus wind and warmth</p>
<p class="cams">Snow stake cams: {cams}</p>
{err}
<h2>Best bets, next 14 days</h2>
{best}
{ski_hourly.section(RESORTS, snow_ratio)}
<h2>Snow by day</h2>
<div class="scroll">{snow_chart(results)}</div>
<h2>Every resort, every day</h2>
<p class="quiet">The first two columns are snow that already fell, measured by the nearest SNOTEL snow gauge (hover to see which). Gauges settle, so expect a bit less than the resort&rsquo;s stake. The rest is the forecast.</p>
<div class="scroll"><table class="grid"><thead><tr><th></th><th class="past">Last 24h</th><th class="past past-end">Last 7 days</th>{head}</tr></thead><tbody>{rows}</tbody></table></div>
<h2>Model by model</h2>
<p class="quiet">Snowfall at mid-mountain from each model. "Models split" means they disagree a lot, so treat that day as a maybe.</p>
{details}
<footer>Forecast data: Open-Meteo (GFS, ECMWF, GEM). Scores are a rough guide, not an avalanche or road report — check UDOT and the Utah Avalanche Center before you drive up.</footer>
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
    log_run(results)
    out = os.path.join(HERE, "ski_forecast.html")
    with open(out, "w") as f:
        f.write(render(results, errors, recent))
    print(f"Done. Report: {out}")
    ski_news.build()
    webbrowser.open("file://" + out)


if __name__ == "__main__":
    main()
