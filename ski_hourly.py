#!/usr/bin/env python3
"""
Next-24-hours snow, hour by hour
--------------------------------
Used by ski_forecast.py. For each resort it fetches an hourly forecast and
draws 24 bars, one per hour, colored by how hard it's snowing.

The hourly forecast comes from the American model setup, which uses the
HRRR for the first day or two. The HRRR is a high-resolution US model
(about 2 miles per grid square), so it sees the mountains better than the
global models in the 15-day forecast.
"""
import json
import urllib.parse
import urllib.request
from datetime import datetime
from html import escape

HOURS = 24
HOURLY_MODEL = "gfs_seamless"   # HRRR for the first ~2 days, then GFS
RAIN_ABOVE_F = 34               # hour warmer than this: counts as rain

# (at least this many inches in one hour, color) - biggest first
HOUR_COLORS = [
    (2,   "#e81212"),  # purple: 2"+ an hour, puking
    (1,   "#500ddf"),  # dark blue: 1"+ an hour, heavy
    (0.5, "#040cfa"),  # blue: steady
    (0.1, "#06c1f4"),  # light blue: light snow
    (0,   "#fafafa"),  # gray: nothing
]


def fetch_hourly(lat, lon, elev_ft):
    params = {
        "latitude": lat,
        "longitude": lon,
        "elevation": round(elev_ft * 0.3048),
        "hourly": "precipitation,temperature_2m,wind_gusts_10m",
        "models": HOURLY_MODEL,
        "forecast_hours": HOURS,  # starts at the current hour
        "timezone": "America/Denver",
        "temperature_unit": "fahrenheit",
        "wind_speed_unit": "mph",
        "precipitation_unit": "inch",
    }
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode(params)
    with urllib.request.urlopen(url, timeout=30) as resp:
        return json.load(resp)["hourly"]


def series(hourly, key):
    # One model: plain key. Some responses add the model name to the key.
    return hourly.get(key) or hourly.get(f"{key}_{HOURLY_MODEL}") or []


def snow_for_hour(water, temp, ratio):
    """ratio is a number, or a function that takes the temperature (see snow_ratio)."""
    if water is None:
        return None
    if temp is not None and temp > RAIN_ABOVE_F:
        return 0.0
    return water * (ratio(temp) if callable(ratio) else ratio)


def hour_color(inches):
    for floor, color in HOUR_COLORS:
        if inches >= floor:
            return color
    return HOUR_COLORS[-1][1]


def hour_label(iso):
    return datetime.fromisoformat(iso).strftime("%-I%p").lower()  # "7pm"


def build_rows(resorts, ratio):
    """Returns (rows, times, errors). Each row is (name, [(inches, temp, gust)])."""
    rows, times, errors = [], [], []
    for name, lat, lon, elev, *_ in resorts:
        try:
            h = fetch_hourly(lat, lon, elev)
        except Exception as e:
            errors.append((name, str(e)))
            continue
        water, temp, gust = series(h, "precipitation"), series(h, "temperature_2m"), series(h, "wind_gusts_10m")
        hours = []
        for i in range(len(h.get("time", []))):
            w = water[i] if i < len(water) else None
            t = temp[i] if i < len(temp) else None
            g = gust[i] if i < len(gust) else None
            hours.append((snow_for_hour(w, t, ratio), t, g))
        rows.append((name, hours))
        times = times or h["time"]
    return rows, times, errors


def charts(resorts, ratio):
    """Returns ({resort name: its 24-hour chart as HTML}, errors)."""
    rows, times, errors = build_rows(resorts, ratio)
    biggest = max([s or 0 for _, hours in rows for s, _, _ in hours], default=0)
    top = max(biggest, 1.0)  # so a light dusting doesn't look like a dump
    out = {}
    for name, hours in rows:
        total = sum(s or 0 for s, _, _ in hours)
        bars = ""
        for i, (s, t, g) in enumerate(hours):
            inches = s or 0
            tip = f"{hour_label(times[i])}: {inches:.1f} in"
            if t is not None:
                tip += f", {t:.0f}°F"
            if g is not None:
                tip += f", gusts {g:.0f} mph"
            amount = f"{inches:.1f}".removeprefix("0") if inches >= 0.05 else ""  # 0.3 -> .3
            hour = datetime.fromisoformat(times[i])
            bars += (f'<span class="bar" title="{escape(tip)}"><b>{amount}</b>'
                     f'<i style="height:{inches / top * 80:.0f}px;background:{hour_color(inches)}"></i>'
                     f'<small>{hour.strftime("%-I")}<br>{hour.strftime("%p").lower()[0]}<u>m</u></small></span>')
        out[name] = (f'<p class="quiet">{total:.1f}&Prime; total. Inches each hour:</p>'
                     f'<div class="bars hourly">{bars}</div>')
    return out, errors
