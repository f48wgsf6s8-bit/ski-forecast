#!/usr/bin/env python3
"""
Forecast report card
--------------------
How good are our snow forecasts? This script:

  1. reads every forecast we've saved      (forecast_log.csv)
  2. gets the snow that really fell        (SNOTEL gauges -> snow_actuals.csv)
  3. lines them up and writes a workbook   (ski_accuracy.xlsx)

The workbook uses real Excel formulas, so you can click any number to see how
it was worked out, and change the yellow cells on the Settings sheet.

GitHub runs this automatically with the forecast. To run it yourself:
    pip3 install xlsxwriter      (first time only)
    python3 ski_accuracy.py
"""
import csv
import math
import os
import urllib.parse
import urllib.request
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import xlsxwriter
from xlsxwriter.utility import xl_col_to_name, xl_rowcol_to_cell

from ski_forecast import MODELS, SNOTEL, smooth

HERE = os.path.dirname(os.path.abspath(__file__))
LOG = os.path.join(HERE, "forecast_log.csv")
ACTUALS = os.path.join(HERE, "snow_actuals.csv")
OUT = os.path.join(HERE, "ski_accuracy.xlsx")
MODEL_NAMES = list(MODELS.values())

# ----------------------------------------------------------------------------
# Settings (these fill the yellow cells in the workbook)
# ----------------------------------------------------------------------------
IGNORE_RISE = 1        # gauges wiggle by an inch, so a rise this small counts as 0
STORM_INCHES = 4       # this much in a day counts as a storm
CONFIDENCE = 0.95      # 0.95 = 95% confidence intervals
DETAIL_LEAD = 1        # model and resort tables grade forecasts made this many days ahead
MIN_DAYS = 10          # fewer days than this: "Too early to say"
FIRST_RUN = date(2026, 12, 8)   # skip forecasts made before this date
MIN_READINGS = 12      # skip a day if the gauge reported fewer hours than this

# Forecasts grouped by how far ahead they were made: (label, from, to)
LEADS = [("Same day", 0, 0), ("1 day", 1, 1), ("2 days", 2, 2), ("3 days", 3, 3),
         ("4 days", 4, 4), ("5–9 days", 5, 9), ("10–14 days", 10, 14)]


# ----------------------------------------------------------------------------
# Step 1: what really fell
# ----------------------------------------------------------------------------
def fetch_depths(station_id, start):
    """Hourly snow depth since `start`, as [(Utah time, inches)]."""
    end = date.today() + timedelta(days=1)
    path = (f"/reportGenerator/view_csv/customSingleStationReport/hourly/start_of_period/"
            f'{station_id}|id=""|name/{start - timedelta(days=1)},{end}/SNWD::value')
    url = "https://wcc.sc.egov.usda.gov" + urllib.parse.quote(path, safe="/:,-=")
    with urllib.request.urlopen(url, timeout=60) as resp:
        text = resp.read().decode()
    rows = []
    for line in text.splitlines():
        if not line[:4].isdigit():
            continue
        stamp, _, depth = line.partition(",")
        if depth.strip():
            # Gauges report in Pacific Standard Time all year
            pacific = datetime.strptime(stamp, "%Y-%m-%d %H:%M").replace(tzinfo=timezone(timedelta(hours=-8)))
            rows.append((pacific.astimezone(ZoneInfo("America/Denver")).replace(tzinfo=None), float(depth)))
    return rows


def biggest_rise(depths):
    """The biggest climb from a low point to a later high point. If the snow
    settles from 33 to 27 and a storm brings it back to 33, that's 6 new inches."""
    low, best = depths[0], 0
    for d in depths:
        low = min(low, d)
        best = max(best, d - low)
    return best


def daily_rises(rows, start):
    """{day: (inches, number of readings)} for each finished day since `start`."""
    rows, out, day = smooth(rows), {}, start
    while day < date.today():
        midnight = datetime.combine(day, datetime.min.time())
        window = [d for t, d in rows if midnight <= t <= midnight + timedelta(days=1)]
        if len(window) >= MIN_READINGS:
            out[day] = (biggest_rise(window), len(window))
        day += timedelta(days=1)
    return out


def update_actuals():
    """Adds newly finished days to snow_actuals.csv. Returns {(day, resort): inches}."""
    saved = {}
    if os.path.exists(ACTUALS):
        with open(ACTUALS, newline="") as f:
            for r in csv.DictReader(f):
                saved[(date.fromisoformat(r["date"]), r["resort"])] = (r["station"], float(r["rise_in"]), int(r["readings"]))
    gauges = {}
    for resort, (station, _, _) in SNOTEL.items():
        days = [d for d, name in saved if name == resort]
        # Go back over the last week too, because gauge data gets corrected
        start = max(FIRST_RUN, max(days) - timedelta(days=7)) if days else FIRST_RUN
        try:
            if station not in gauges:
                gauges[station] = daily_rises(fetch_depths(station, start), start)
            for day, (inches, n) in gauges[station].items():
                saved[(day, resort)] = (station, inches, n)
        except Exception as e:  # keep what we have if a gauge is down
            print(f"Couldn't update the {resort} gauge: {e}")
    with open(ACTUALS, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["date", "resort", "station", "rise_in", "readings"])
        for (day, resort), (station, inches, n) in sorted(saved.items()):
            w.writerow([day, resort, station, f"{inches:g}", n])
    return {key: inches for key, (_, inches, _) in saved.items()}


# ----------------------------------------------------------------------------
# Step 2: line the forecasts up with what fell
# ----------------------------------------------------------------------------
def load_pairs(actuals):
    """One row per resort, day and forecast. The site forecasts several times a
    day, so this keeps only each day's FIRST forecast, to not count it twice."""
    first = {}
    with open(LOG, newline="") as f:
        for r in csv.DictReader(f):
            key = (r["target_date"], r["resort"], r["run_date"])
            first.setdefault(key, {}).setdefault(r["model"], float(r["snow_in"]))
    pairs = []
    for (target, resort, run), models in sorted(first.items()):
        target, run = date.fromisoformat(target), date.fromisoformat(run)
        if (target, resort) in actuals:
            pairs.append({"target": target, "resort": resort, "run": run, "lead": (target - run).days,
                          "models": [models.get(m) for m in MODEL_NAMES], "rise": actuals[(target, resort)]})
    return pairs


# ----------------------------------------------------------------------------
# Statistics. Excel works these out itself; the script does too, so the numbers
# already show in previews that can't run formulas.
# ----------------------------------------------------------------------------
def mean(v):
    return sum(v) / len(v) if v else None


def t_two_tail(t, df):
    """Chance of a t value at least this far from 0 (Excel's TDIST(t, df, 2))."""
    c = math.exp(math.lgamma((df + 1) / 2) - math.lgamma(df / 2)) / math.sqrt(df * math.pi)
    n, top = 2000, math.atan(abs(t) / math.sqrt(df))    # area under the curve, by Simpson's rule
    f = lambda a: c * math.sqrt(df) * math.cos(a) ** (df - 1)
    h = top / n
    area = h / 3 * sum(f(i * h) * (1 if i in (0, n) else 4 if i % 2 else 2) for i in range(n + 1))
    return max(0.0, 1 - 2 * area)


def t_cutoff(alpha, df):
    """Excel's TINV(alpha, df)."""
    lo, hi = 0.0, 1000.0
    for _ in range(60):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if t_two_tail(mid, df) > alpha else (lo, mid)
    return lo


def interval(v):
    """(average, low end, high end, p-value) for a list of daily values."""
    m, n = mean(v), len(v)
    if n < 2:
        return m, None, None, None
    sd = math.sqrt(sum((x - m) ** 2 for x in v) / (n - 1))
    half = t_cutoff(1 - CONFIDENCE, n - 1) * sd / math.sqrt(n)
    return m, m - half, m + half, (t_two_tail(m / (sd / math.sqrt(n)), n - 1) if sd else None)


def wilson(hits, n):
    """Confidence interval for a percentage (works for small samples)."""
    if not n:
        return None, None
    z = t_cutoff(1 - CONFIDENCE, 10 ** 6)
    p, d = hits / n, 1 + z * z / n
    mid, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return (mid - half) / d, (mid + half) / d


def verdict(n, lo, hi):
    if n < MIN_DAYS or lo is None:
        return "Too early to say"
    return "Too high" if lo > 0 else "Too low" if hi < 0 else "No clear lean"


# ----------------------------------------------------------------------------
# Step 3: the workbook
# ----------------------------------------------------------------------------
def build(pairs):
    for p in pairs:
        have = [m for m in p["models"] if m is not None]
        p["fcst"] = mean(have)
        p["fell"] = 0 if p["rise"] <= IGNORE_RISE else p["rise"]
        p["err"] = p["fcst"] - p["fell"]
        p["use"] = int(p["run"] >= FIRST_RUN)
    used = [p for p in pairs if p["use"]]
    dates = sorted({p["target"] for p in pairs})

    wb = xlsxwriter.Workbook(OUT)
    wb.set_calc_mode("auto")
    wb.formats[0].set_font_name("Arial")
    wb.formats[0].set_font_size(10)

    def style(**kw):
        return wb.add_format({"font_name": "Arial", "font_size": 10, "valign": "vcenter", **kw})
    title, h2 = style(bold=True, font_size=16), style(bold=True, font_size=12)
    note, wrap = style(font_color="#5B6B7D"), style(text_wrap=True, valign="top")
    big = style(font_size=12)
    head = style(bold=True, bg_color="#12355B", font_color="#FFFFFF", text_wrap=True, align="center")
    text, center = style(), style(align="center")
    bold = style(bold=True)
    num, sign = style(num_format='0.0'), style(num_format='+0.0;-0.0;0.0')
    whole, pct = style(num_format="0"), style(num_format="0%")
    pval, day = style(num_format="0.000"), style(num_format="ddd mmm d", align="left")
    raw = style(num_format="0.0", font_color="#0000FF")
    raw_day = style(num_format="yyyy-mm-dd", font_color="#0000FF", align="left")
    raw_text, raw_int = style(font_color="#0000FF"), style(font_color="#0000FF", num_format="0")
    edit = dict(bg_color="#FFFF00", font_color="#0000FF", border=1, border_color="#C9C9C9")

    summary, detail, storms = (wb.add_worksheet(n) for n in ("Summary", "Models and resorts", "Storms"))
    settings, daily, data = (wb.add_worksheet(n) for n in ("Settings", "Daily", "Data"))
    for ws in (summary, detail, storms, settings):
        ws.hide_gridlines(2)

    def put(ws, r, c, formula, value, fmt):
        ws.write_formula(r, c, formula, fmt, "" if value is None else value)

    # --- Settings -----------------------------------------------------------
    settings.set_column(0, 0, 46); settings.set_column(1, 1, 13); settings.set_column(2, 2, 80)
    settings.write(0, 0, "Settings", title)
    settings.write(1, 0, "Change a yellow cell and the whole workbook updates.", note)
    options = [
        ("ignore_rise", "Ignore gauge rises of this many inches or less", IGNORE_RISE, "0",
         "Gauges only report whole inches and wiggle by 1 on dry days."),
        ("storm", "Inches in a day that count as a storm", STORM_INCHES, "0", "Used on the Storms sheet."),
        ("confidence", "Confidence level", CONFIDENCE, "0%", "95% is the usual choice."),
        ("detail_lead", "Days ahead for the model and resort tables", DETAIL_LEAD, "0", "1 = forecasts made the day before."),
        ("min_days", "Days needed before giving a verdict", MIN_DAYS, "0", "Fewer than this shows \"Too early to say\"."),
        ("first_run", "Skip forecasts made before", FIRST_RUN, "yyyy-mm-dd",
         "Set to 2026-12-14 to grade only the newer temperature-based snow ratio."),
    ]
    for i, (name, label, value, nf, why) in enumerate(options):
        settings.write(3 + i, 0, label, text)
        fmt = style(num_format=nf, align="center", **edit)
        (settings.write_datetime if isinstance(value, date) else settings.write_number)(3 + i, 1, value, fmt)
        settings.write(3 + i, 2, why, note)
        wb.define_name(name, f"=Settings!$B${4 + i}")
    settings.write(11, 0, "How to read this", h2)
    guide = [
        ("Error", "Forecast minus measured snow. +2 means we said 2 inches too many, -2 means 2 too few."),
        ("Average error (lean)", "Highs and lows cancel out, so this shows whether forecasts lean one way."),
        ("Average miss", "How far off we were, ignoring direction. This is the best single \"how accurate\" number."),
        ("Confidence interval", "The range the true value is probably in. If the average error's range includes 0, we can't say the forecasts lean either way. More days make it narrower."),
        ("p-value", "Chance of seeing a lean this big by luck if there really were none. Under 0.05 is the usual cutoff."),
        ("RMSE", "Like the average miss, but big misses count extra."),
        ("Correlation", "1 = forecasts rise and fall exactly with the real snow. 0 = no connection."),
        ("Skill", "How much better than always guessing the average day. 100% is perfect, 0% is no better, negative is worse."),
        ("Why days, not rows", "One storm hits every resort at once, so eight resorts on one day aren't eight separate tests. Intervals are built from one average per day. Back-to-back days are still a bit alike, so treat the ranges as slightly too narrow."),
        ("Measured snow", "The biggest rise in snow depth that day (midnight to midnight, Utah time) at the nearest government SNOTEL gauge. Snow settles as it falls, and gauges can be miles from the resort, so it often reads lower than a resort's report. Brighton and Solitude share one gauge."),
        ("Which forecast", "The first one saved each day, averaging the models available. Same-day forecasts can include hours that already happened, so they look a little too good."),
        ("Colors", "Blue numbers are raw data. Black numbers are formulas."),
    ]
    for i, (term, meaning) in enumerate(guide):
        settings.write(12 + i, 0, term, style(bold=True, valign="top"))
        settings.merge_range(12 + i, 1, 12 + i, 2, meaning, wrap)
        settings.set_row(12 + i, 15 * math.ceil(len(meaning) / 95) + 3)

    # --- Data: one row per forecast -----------------------------------------
    heads = ["Date", "Resort", "Forecast made", "Days ahead", *MODEL_NAMES, "Our forecast", "Gauge rise",
             "Measured snow", "Error", "Miss", "Counted?", *[f"{m} error" for m in MODEL_NAMES],
             "Error²", "Forecast × measured", "Forecast²", "Measured²"]
    for c, h in enumerate(heads):
        data.write(0, c, h, head)
    data.set_row(0, 32); data.freeze_panes(1, 2); data.set_column(0, len(heads) - 1, 12); data.set_column(1, 1, 16)
    n_rows = len(pairs)
    data.autofilter(0, 0, n_rows, len(heads) - 1)
    for i, p in enumerate(pairs):
        r, x = i + 1, i + 2
        data.write_datetime(r, 0, p["target"], raw_day)
        data.write(r, 1, p["resort"], raw_text)
        data.write_datetime(r, 2, p["run"], raw_day)
        data.write(r, 3, p["lead"], raw_int)
        for k, m in enumerate(p["models"]):
            if m is not None:
                data.write_number(r, 4 + k, m, raw)
        put(data, r, 7, f"=AVERAGE(E{x}:G{x})", p["fcst"], num)
        data.write_number(r, 8, p["rise"], raw)
        put(data, r, 9, f"=IF(I{x}<=ignore_rise,0,I{x})", p["fell"], num)
        put(data, r, 10, f"=H{x}-J{x}", p["err"], sign)
        put(data, r, 11, f"=ABS(K{x})", abs(p["err"]), num)
        put(data, r, 12, f"=IF(C{x}>=first_run,1,0)", p["use"], whole)
        for k, m in enumerate(p["models"]):
            src = "EFG"[k]
            put(data, r, 13 + k, f'=IF({src}{x}="","",{src}{x}-J{x})', None if m is None else m - p["fell"], sign)
        put(data, r, 16, f"=K{x}^2", p["err"] ** 2, num)
        put(data, r, 17, f"=H{x}*J{x}", p["fcst"] * p["fell"], num)
        put(data, r, 18, f"=H{x}^2", p["fcst"] ** 2, num)
        put(data, r, 19, f"=J{x}^2", p["fell"] ** 2, num)

    def col(letter):
        return f"Data!${letter}$2:${letter}${n_rows + 1}"

    def lead_filter(row):  # the hidden from/to columns on the Summary sheet
        return f'{col("D")},">="&Summary!$P${row},{col("D")},"<="&Summary!$Q${row},{col("M")},1'

    def in_lead(p, lo, hi):
        return lo <= p["lead"] <= hi

    # --- Daily: one row per day, averaged over resorts ----------------------
    daily.write(0, 0, "Averages across resorts for each day. The confidence intervals use these.", note)
    daily.write(2, 0, "Date", head)
    daily.freeze_panes(3, 1); daily.set_column(0, 0, 13); daily.set_column(1, 60, 10); daily.set_row(2, 32)
    d0, d1 = 4, 3 + len(dates)      # first and last Excel rows with days
    for i, d in enumerate(dates):
        daily.write_datetime(3 + i, 0, d, day)
    by_lead, by_model = {}, {}
    T0 = 9                          # first Excel row of the Summary table
    for b, (label, lo, hi) in enumerate(LEADS):
        c = 1 + 4 * b
        daily.merge_range(1, c, 1, c + 3, f"{label} ahead" if b else label, head)
        for k, h in enumerate(("Forecast", "Measured", "Error", "Miss")):
            daily.write(2, c + k, h, head)
        by_lead[b] = {k: [] for k in ("f", "a", "e", "m")}
        for i, d in enumerate(dates):
            rows = [p for p in used if p["target"] == d and in_lead(p, lo, hi)]
            x, where = 4 + i, f'{col("A")},$A{4 + i},{lead_filter(T0 + b)}'
            vals = [mean([p[k] for p in rows]) for k in ("fcst", "fell", "err")] + [mean([abs(p["err"]) for p in rows])]
            for k, (src, v, fmt) in enumerate(zip("HJKL", vals, (num, num, sign, num))):
                put(daily, 3 + i, c + k, f'=IFERROR(AVERAGEIFS({col(src)},{where}),"")', v, fmt)
                if v is not None:
                    by_lead[b]["faem"[k]].append(v)
    c0 = 1 + 4 * len(LEADS)       # the model columns come after those
    model_rows = ["Our average", *MODEL_NAMES]
    for j, m in enumerate(model_rows):
        c = c0 + 2 * j
        daily.merge_range(1, c, 1, c + 1, f"{m} (days ahead on Settings)", head)
        daily.write(2, c, "Error", head); daily.write(2, c + 1, "Miss", head)
        src = "KNOP"[j]
        by_model[j] = {"e": [], "m": []}
        for i, d in enumerate(dates):
            errs = [p["err"] if j == 0 else p["models"][j - 1] - p["fell"] for p in used
                    if p["target"] == d and p["lead"] == DETAIL_LEAD and (j == 0 or p["models"][j - 1] is not None)]
            e, a = mean(errs), mean([abs(v) for v in errs])
            put(daily, 3 + i, c, f'=IFERROR(AVERAGEIFS({col(src)},{col("A")},$A{4 + i},{col("D")},detail_lead,{col("M")},1),"")', e, sign)
            # average size of the misses: (sum of positives - sum of negatives) / count
            base = f'{col("A")},$A{4 + i},{col("D")},detail_lead,{col("M")},1'
            put(daily, 3 + i, c + 1,
                f'=IFERROR((SUMIFS({col(src)},{base},{col(src)},">0")-SUMIFS({col(src)},{base},{col(src)},"<0"))'
                f'/COUNTIFS({base},{col(src)},"<>",{col(src)},">-999"),"")', a, num)
            if e is not None:
                by_model[j]["e"].append(e); by_model[j]["m"].append(a)
    daily.set_row(1, 32)

    def day_range(c):
        L = xl_col_to_name(c)
        return f"Daily!${L}${d0}:${L}${d1}"

    def ci_cells(ws, r, c, rng, values, fmt, p_col=None):
        """Writes average, low, high (and p-value) for one column of daily values."""
        m, lo, hi, p = interval(values) if values else (None,) * 4
        half = f"TINV(1-confidence,COUNT({rng})-1)*STDEV({rng})/SQRT(COUNT({rng}))"
        put(ws, r, c, f'=IFERROR(AVERAGE({rng}),"")', m, fmt)
        put(ws, r, c + 1, f'=IFERROR(AVERAGE({rng})-{half},"")', lo, fmt)
        put(ws, r, c + 2, f'=IFERROR(AVERAGE({rng})+{half},"")', hi, fmt)
        if p_col is not None:
            put(ws, r, p_col, f'=IFERROR(TDIST(ABS(AVERAGE({rng})/(STDEV({rng})/SQRT(COUNT({rng})))),COUNT({rng})-1,2),"")', p, pval)
        return m, lo, hi

    def verdict_cell(ws, r, c, n_cell, lo_cell, hi_cell, value):
        put(ws, r, c, f'=IF(OR({n_cell}<min_days,{lo_cell}=""),"Too early to say",'
                      f'IF({lo_cell}>0,"Too high",IF({hi_cell}<0,"Too low","No clear lean")))', value, center)

    # --- Summary ------------------------------------------------------------
    summary.set_column(0, 0, 15); summary.set_column(1, 14, 10.5); summary.set_column(4, 4, 11)
    summary.set_column(8, 8, 16); summary.set_column(15, 16, 6, None, {"hidden": True})
    summary.write(0, 0, "Ski forecast report card", title)
    heads = ["Made how far ahead", "Days graded", "Average forecast", "Average measured", "Average error (lean)",
             "Lean: low end", "Lean: high end", "p-value", "Do we lean?", "Average miss", "Miss: low end",
             "Miss: high end", "RMSE", "Correlation", "Skill"]
    for c, h in enumerate(heads):
        summary.write(T0 - 2, c, h, head)
    summary.set_row(T0 - 2, 44)
    stats = []
    for b, (label, lo, hi) in enumerate(LEADS):
        r, x, c = T0 - 1 + b, T0 + b, 1 + 4 * b
        L, w = by_lead[b], lead_filter(T0 + b)
        summary.write(r, 0, label, bold)
        summary.write(r, 15, lo); summary.write(r, 16, hi)
        put(summary, r, 1, f"=COUNT({day_range(c + 2)})", len(L["e"]), whole)
        put(summary, r, 2, f'=IFERROR(AVERAGE({day_range(c)}),"")', mean(L["f"]), num)
        put(summary, r, 3, f'=IFERROR(AVERAGE({day_range(c + 1)}),"")', mean(L["a"]), num)
        e = ci_cells(summary, r, 4, day_range(c + 2), L["e"], sign, p_col=7)
        verdict_cell(summary, r, 8, f"B{x}", f"F{x}", f"G{x}", verdict(len(L["e"]), e[1], e[2]))
        m = ci_cells(summary, r, 9, day_range(c + 3), L["m"], num)
        rows = [p for p in used if in_lead(p, lo, hi)]
        mse, f1, a1 = mean([p["err"] ** 2 for p in rows]), mean([p["fcst"] for p in rows]), mean([p["fell"] for p in rows])
        f2, a2, fa = (mean([g(p) for p in rows]) for g in (lambda p: p["fcst"] ** 2, lambda p: p["fell"] ** 2, lambda p: p["fcst"] * p["fell"]))
        A = lambda s: f"AVERAGEIFS({col(s)},{w})"
        spread = (a2 - a1 ** 2) if rows else 0
        both = math.sqrt((f2 - f1 ** 2) * spread) if rows and f2 > f1 ** 2 and spread > 1e-9 else 0
        put(summary, r, 12, f'=IFERROR(SQRT({A("Q")}),"")', math.sqrt(mse) if rows else None, num)
        put(summary, r, 13, f'=IFERROR(({A("R")}-{A("H")}*{A("J")})/SQRT(({A("S")}-{A("H")}^2)*({A("T")}-{A("J")}^2)),"")',
            (fa - f1 * a1) / both if both else None, style(num_format="0.00"))
        put(summary, r, 14, f'=IFERROR(1-{A("Q")}/({A("T")}-{A("J")}^2),"")', 1 - mse / spread if spread > 1e-9 else None, pct)
        stats.append((len(L["e"]), e, m))

    # The three headline sentences (formulas too, so they follow the settings)
    n, e, m = stats[1]
    x = T0 + 1
    first, last = dates[0], dates[-1]
    put(summary, 1, 0, f'="Graded "&TEXT(Daily!A{d0},"mmm d")&" to "&TEXT(Daily!A{d1},"mmm d")&": "&B{x}&" days of day-before forecasts"',
        f"Graded {first:%b} {first.day} to {last:%b} {last.day}: {n} days of day-before forecasts", note)
    put(summary, 2, 0, f'="The day before, we miss by "&TEXT(J{x},"0.0")&" inches on average (likely between "&TEXT(MAX(0,K{x}),"0.0")&" and "&TEXT(L{x},"0.0")&")."',
        f"The day before, we miss by {m[0]:.1f} inches on average (likely between {max(0, m[1]):.1f} and {m[2]:.1f}).", big)
    lean = {"Too early to say": "It's too early to say if we lean high or low.",
            "Too high": f"We forecast too much snow, by {abs(e[0]):.1f} inches a day on average.",
            "Too low": f"We forecast too little snow, by {abs(e[0]):.1f} inches a day on average.",
            "No clear lean": "We don't clearly lean high or low."}
    put(summary, 3, 0, f'=IF(I{x}="Too early to say","It\'s too early to say if we lean high or low.",IF(I{x}="No clear lean","We don\'t clearly lean high or low.",'
                       f'"We forecast too "&IF(I{x}="Too high","much","little")&" snow, by "&TEXT(ABS(E{x}),"0.0")&" inches a day on average."))',
        lean[verdict(n, e[1], e[2])], big)
    rows = [p for p in used if p["lead"] == 1 and p["fell"] >= STORM_INCHES]
    put(summary, 4, 0, '="Most days are quiet, which flatters that number. Of "&(Storms!B6+Storms!C6)&" big days ("&storm&"+ inches at a resort), we called "&Storms!B6&"."',
        f"Most days are quiet, which flatters that number. Of {len(rows)} big days ({STORM_INCHES}+ inches at a resort), "
        f"we called {sum(p['fcst'] >= STORM_INCHES for p in rows)}.", big)
    summary.write(5, 0, "Snow is in inches per day, averaged across resorts. The Settings sheet explains each column.", note)

    t_end = T0 + len(LEADS) - 1
    helper = T0 + len(LEADS) + 1    # size of the error bars, for the charts
    summary.set_column(18, 20, 9, None, {"hidden": True})
    for b, (_, e, m) in enumerate(stats):
        r, x = T0 - 1 + b, T0 + b
        put(summary, r, 18, f'=IF(G{x}="",0,G{x}-E{x})', (e[2] - e[0]) if e[2] is not None else 0, num)
        put(summary, r, 19, f'=IF(L{x}="",0,L{x}-J{x})', (m[2] - m[0]) if m[2] is not None else 0, num)

    def bar_chart(ws, spot, name, vals, spread, cats, color, axis, ends):
        # Make room for the range lines, which Excel ignores when it sizes the chart
        ends = [v for v in ends if v is not None] or [1]
        ch = wb.add_chart({"type": "column"})
        ch.add_series({"values": vals, "categories": cats, "fill": {"color": color}, "gap": 80,
                       "y_error_bars": {"type": "custom", "plus_values": spread, "minus_values": spread,
                                        "line": {"color": "#0D1B2A", "width": 1.25}}})
        ch.set_title({"name": name, "overlay": False, "name_font": {"name": "Arial", "size": 12}})
        ch.set_legend({"none": True})
        ch.set_x_axis({"label_position": "low", "num_font": {"name": "Arial", "size": 9}})
        ch.set_y_axis({"name": axis, "min": min(0, math.floor(min(ends))), "max": max(1, math.ceil(max(ends))), "major_unit": 1 if max(ends) < 8 else 2, "num_format": "0", "major_gridlines": {"visible": True, "line": {"color": "#DDE4EE"}},
                       "num_font": {"name": "Arial", "size": 9}, "name_font": {"name": "Arial", "size": 9, "bold": False}})
        ch.set_size({"width": 560, "height": 300})
        ch.show_hidden_data()
        ws.insert_chart(spot, ch)
    S = lambda L: f"=Summary!${L}${T0}:${L}${t_end}"
    bar_chart(summary, f"A{helper + 1}", "Average miss, with confidence range", S("J"), S("T"), S("A"), "#1668D6", "Inches", [m[2] for _, _, m in stats])
    bar_chart(summary, f"H{helper + 1}", "Do we lean high (+) or low (-)?", S("E"), S("S"), S("A"), "#5D16D8", "Inches", [v for _, e, _ in stats for v in e[1:3]])

    # --- Models and resorts -------------------------------------------------
    detail.set_column(0, 0, 17); detail.set_column(1, 8, 11); detail.set_column(5, 5, 16)
    detail.write(0, 0, "Which model and which resort?", title)
    put(detail, 1, 0, '="Forecasts made "&detail_lead&" day(s) ahead. Change that on the Settings sheet."',
        f"Forecasts made {DETAIL_LEAD} day(s) ahead. Change that on the Settings sheet.", note)
    cols = ["Days graded", "Average error (lean)", "Lean: low end", "Lean: high end", "Do we lean?",
            "Average miss", "Miss: low end", "Miss: high end"]
    for c, h in enumerate(["Model", *cols]):
        detail.write(3, c, h, head)
    detail.set_row(3, 32)
    for j, m in enumerate(model_rows):
        r, x, c = 4 + j, 5 + j, c0 + 2 * j
        detail.write(r, 0, m, bold)
        put(detail, r, 1, f"=COUNT({day_range(c)})", len(by_model[j]["e"]), whole)
        e = ci_cells(detail, r, 2, day_range(c), by_model[j]["e"], sign)
        verdict_cell(detail, r, 5, f"B{x}", f"D{x}", f"E{x}", verdict(len(by_model[j]["e"]), e[1], e[2]))
        ci_cells(detail, r, 6, day_range(c + 1), by_model[j]["m"], num)
    detail.write(8, 0, "If two models' ranges overlap a lot, there isn't enough data yet to call one better.", note)
    R0 = 11
    for c, h in enumerate(["Resort", *cols[:6], "Correlation"]):
        detail.write(R0 - 1, c, h, head)
    detail.set_row(R0 - 1, 32)
    for i, resort in enumerate(r for r in SNOTEL if any(p["resort"] == r for p in pairs)):
        r, x = R0 + i, R0 + i + 1
        rows = [p for p in used if p["resort"] == resort and p["lead"] == DETAIL_LEAD]
        w = f'{col("B")},$A{x},{col("D")},detail_lead,{col("M")},1'
        A = lambda s: f"AVERAGEIFS({col(s)},{w})"
        e = interval([p["err"] for p in rows]) if rows else (None,) * 4
        half = f"TINV(1-confidence,B{x}-1)*SQRT(({A('Q')}-C{x}^2)/(B{x}-1))"
        detail.write(r, 0, resort, bold)
        put(detail, r, 1, f"=COUNTIFS({w})", len(rows), whole)
        put(detail, r, 2, f'=IFERROR({A("K")},"")', e[0], sign)
        put(detail, r, 3, f'=IFERROR(C{x}-{half},"")', e[1], sign)
        put(detail, r, 4, f'=IFERROR(C{x}+{half},"")', e[2], sign)
        verdict_cell(detail, r, 5, f"B{x}", f"D{x}", f"E{x}", verdict(len(rows), e[1], e[2]))
        put(detail, r, 6, f'=IFERROR({A("L")},"")', mean([abs(p["err"]) for p in rows]), num)
        f1, a1 = mean([p["fcst"] for p in rows]), mean([p["fell"] for p in rows])
        corr = None
        if rows:
            vf, va = mean([p["fcst"] ** 2 for p in rows]) - f1 ** 2, mean([p["fell"] ** 2 for p in rows]) - a1 ** 2
            if vf > 1e-9 and va > 1e-9:
                corr = (mean([p["fcst"] * p["fell"] for p in rows]) - f1 * a1) / math.sqrt(vf * va)
        put(detail, r, 7, f'=IFERROR(({A("R")}-{A("H")}*{A("J")})/SQRT(({A("S")}-{A("H")}^2)*({A("T")}-{A("J")}^2)),"")', corr, style(num_format="0.00"))
        end = r
    detail.write(end + 1, 0, "Brighton and Solitude share one gauge, so their measured snow is identical.", note)

    # Scatter: each dot is one resort on one day, forecast made the day before.
    # The points are copied here, sorted out by days ahead, so the chart can find them.
    dots = sorted((p for p in used if p["lead"] == DETAIL_LEAD), key=lambda p: (p["target"], p["resort"]))
    detail.set_column(20, 21, 9, None, {"hidden": True})
    for i, p in enumerate(dots):
        k = pairs.index(p) + 2
        put(detail, 4 + i, 20, f"=Data!H{k}", p["fcst"], num)
        put(detail, 4 + i, 21, f"=Data!J{k}", p["fell"], num)
    if dots:
        top = math.ceil(max(max(p["fcst"], p["fell"]) for p in dots)) + 1
        detail.write_row(1, 20, [0, 0]); detail.write_row(2, 20, [top, top])
        sc = wb.add_chart({"type": "scatter", "subtype": "straight"})
        sheet = "'Models and resorts'"
        sc.add_series({"name": "Perfect forecast", "categories": f"={sheet}!$U$2:$U$3", "values": f"={sheet}!$V$2:$V$3",
                       "line": {"color": "#93A3B8", "dash_type": "dash", "width": 1.5}, "marker": {"type": "none"}})
        rng = lambda L: f"={sheet}!${L}$5:${L}${4 + len(dots)}"
        sc.add_series({"name": "One resort, one day", "categories": rng("U"), "values": rng("V"), "line": {"none": True},
                       "marker": {"type": "circle", "size": 6, "fill": {"color": "#1668D6", "transparency": 40}, "border": {"none": True}}})
        when = "the day before" if DETAIL_LEAD == 1 else f"{DETAIL_LEAD} days ahead"
        sc.set_title({"name": f"Forecast {when} vs. measured", "overlay": False, "name_font": {"name": "Arial", "size": 12}})
        for axis, label in ((sc.set_x_axis, "Forecast (inches)"), (sc.set_y_axis, "Measured (inches)")):
            axis({"name": label, "min": 0, "max": top, "num_format": "0", "major_gridlines": {"visible": True, "line": {"color": "#DDE4EE"}},
                  "name_font": {"name": "Arial", "size": 9, "bold": False}, "num_font": {"name": "Arial", "size": 9}})
        sc.set_legend({"position": "bottom", "font": {"name": "Arial", "size": 9}})
        sc.set_size({"width": 470, "height": 430})
        sc.show_hidden_data()
        detail.insert_chart("K4", sc)

    # --- Storms -------------------------------------------------------------
    storms.set_column(0, 0, 19); storms.set_column(1, 9, 12.5)
    storms.write(0, 0, "Do we catch the storms?", title)
    put(storms, 1, 0, '="A storm is "&storm&" inches or more in a day at one resort."',
        f"A storm is {STORM_INCHES} inches or more in a day at one resort.", note)
    for c, h in enumerate(["Made how far ahead", "Storms we called", "Storms we missed", "False alarms", "Quiet days we got right",
                           "Storms caught", "Caught: low end", "Caught: high end", "False alarm rate", "Average miss on storm days"]):
        storms.write(3, c, h, head)
    storms.set_row(3, 32)
    for b, (label, lo, hi) in enumerate(LEADS):
        r, x, w = 4 + b, 5 + b, lead_filter(T0 + b)
        rows = [p for p in used if in_lead(p, lo, hi)]
        S_ = STORM_INCHES
        counts = [sum(1 for p in rows if (p["fcst"] >= S_) == f and (p["fell"] >= S_) == a)
                  for f, a in ((True, True), (False, True), (True, False), (False, False))]
        storms.write(r, 0, label, bold)
        for k, (f, a) in enumerate(((">=", ">="), ("<", ">="), (">=", "<"), ("<", "<"))):
            put(storms, r, 1 + k, f'=COUNTIFS({w},{col("H")},"{f}"&storm,{col("J")},"{a}"&storm)', counts[k], whole)
        hits, real, called = counts[0], counts[0] + counts[1], counts[0] + counts[2]
        z, nn, pp = "NORMSINV(1-(1-confidence)/2)", f"(B{x}+C{x})", f"F{x}"
        put(storms, r, 5, f'=IF({nn}=0,"",B{x}/{nn})', hits / real if real else None, pct)
        lo_, hi_ = wilson(hits, real)
        for c, op, v in ((6, "-", lo_), (7, "+", hi_)):
            put(storms, r, c, f'=IF({nn}=0,"",({pp}+{z}^2/(2*{nn}){op}{z}*SQRT({pp}*(1-{pp})/{nn}+{z}^2/(4*{nn}^2)))/(1+{z}^2/{nn}))', v, pct)
        put(storms, r, 8, f'=IF(B{x}+D{x}=0,"",D{x}/(B{x}+D{x}))', counts[2] / called if called else None, pct)
        put(storms, r, 9, f'=IFERROR(AVERAGEIFS({col("L")},{w},{col("J")},">="&storm),"")',
            mean([abs(p["err"]) for p in rows if p["fell"] >= S_]), num)
    e = 5 + len(LEADS)
    storms.write(e, 0, "Each resort counts separately here, and one storm hits several at once, so the real ranges are wider than shown.", note)
    storms.write(e + 1, 0, "False alarm rate: of the storms we called, how many didn't happen.", note)

    for ws in (summary, detail, storms, settings):
        ws.set_landscape(); ws.fit_to_pages(1, 0)
    summary.activate()
    wb.close()
    return stats


def main():
    print("Getting measured snow from the gauges...")
    pairs = load_pairs(update_actuals())
    if not pairs:
        print("Nothing to grade yet: no forecast has a measured day to compare with.")
        return
    stats = build(pairs)
    print(f"Done. {len(pairs)} forecasts graded: {OUT}")
    for (label, _, _), (n, _, m) in zip(LEADS, stats):
        if n:
            print(f"  {label:>10}: off by {m[0]:.1f} in on average ({n} days)")


if __name__ == "__main__":
    main()
