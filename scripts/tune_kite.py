#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
tune_kite.py - check the kite forecast rule against what really happened, and find better settings.

Run it on the server (from the deploy clone or a working clone): the IMS key lives there, in the app's folder
next to the Google sign-in (~/.sea-calendar/ims_token.txt). It only reads; it never touches the calendar.

What really happened, per day:
  1. the user's report in data/kite_days.csv (hit / miss / false) wins;
  2. otherwise the measured wind at the IMS stations Hadera Port and Zikhron Ya'akov (the user: about the same
     wind as at Dor): a kite day when either station measured at least --obs-min-kn (in the kite forecast's
     wind directions, all by default) for an unbroken hour of daylight;
  3. otherwise unknown, and the day is not counted at all (never assumed to be a false alarm).

What the forecast said: Open-Meteo's Previous Runs API, per model, 1..3 days before (lead 0 = same day). The rule
itself is sea_calendar.kite_forecast_windows, so the result matches what the calendar would have shown.

The IMS API needs a key, read from ~/.sea-calendar/ims_token.txt (one line; IMS_API_TOKEN in the environment
wins if set). Downloads are cached in --cache, so a rerun fetches only new days.

  python3 scripts/tune_kite.py --from 2026-12-17 --to 2026-12-31
"""
import argparse
import csv
import datetime as dt
import hashlib
import json
import os
import sys
import urllib.parse

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sea_calendar as sc  # noqa: E402

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover
    sys.exit("needs Python 3.9 or newer")

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPORTS_PATH = os.path.join(REPO, "data", "kite_days.csv")
CACHE_DIR = os.path.expanduser("~/.cache/sea-calendar-tune")
IMS_API = "https://api.ims.gov.il/v1/envista"
IMS_TOKEN_PATH = os.path.join(sc.HOME, "ims_token.txt")   # next to token.json / client_secret.json; never committed
STATIONS = ("HADERA PORT", "ZIKHRON YAAQOV")      # names as IMS lists them; Caesarea has no IMS station
MS_TO_KN = 1.94384                                # IMS units: WS / WSmax in m/s, WD in degrees
IMS_STANDARD_TIME = dt.timezone(dt.timedelta(hours=2))   # IMS times are always Israel standard time, also in summer
# IMS terms of use, section 3: whoever uses the data credits IMS prominently and says it is not responsible for it
IMS_CREDIT = ("מקור נתוני הרוח הנמדדת: השירות המטאורולוגי הישראלי (השמ\"ט). השמ\"ט אינו אחראי למידע ולשימוש בו "
              "ואינו צד לפרסום זה. / Measured wind: Israel Meteorological Service (IMS); IMS is not responsible "
              "for the data or its use and is not a party to this publication.")
OUTCOMES = {"hit", "miss", "false"}               # hit/miss: kite day (forecast was / wasn't there); false: no kite
OBS_MIN_KN = 18        # measured-wind bar, the user's choice (2026-12-19): 18 kn actual wind, any direction
OBS_MIN_MINUTES = 60

GRID_KN = range(12, 23)
GRID_MODELS = (1, 2, 3)
GRID_DIRECTIONS = (None, (180, 360), (200, 340))   # None = any direction (the user kites east wind too)


# --------------------------------------------------------------------------- reports

def read_reports(path):
    """data/kite_days.csv -> {date: {"outcome", "start", "end", "note"}}. Times are optional."""
    out = {}
    with open(path, encoding="utf-8", newline="") as f:
        for row in csv.DictReader(f):
            outcome = row["outcome"].strip()
            if outcome not in OUTCOMES:
                raise ValueError(f"{path}: {row['date']}: outcome must be one of {sorted(OUTCOMES)}, not {outcome!r}")
            t = lambda v: dt.time.fromisoformat(v.strip()) if v and v.strip() else None
            out[dt.date.fromisoformat(row["date"].strip())] = {
                "outcome": outcome, "start": t(row.get("start")), "end": t(row.get("end")),
                "note": (row.get("note") or "").strip()}
    return out


def truth(report, measured):
    """Was it a kite day? The user's report wins; then the measurement; None = unknown."""
    if report:
        return report["outcome"] in ("hit", "miss")
    return measured


# --------------------------------------------------------------------------- cache + HTTP

def cached_json(url, cache, headers=None):
    path = os.path.join(cache, hashlib.sha256(url.encode()).hexdigest()[:24] + ".json")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    data = sc.http_json(url, headers=headers or {}, timeout=60)
    if not data or (isinstance(data, dict) and not any(data.values())):   # empty: may fill in later, don't keep
        return data
    os.makedirs(cache, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f)
    return data


# --------------------------------------------------------------------------- IMS measured wind

def ims_headers():
    token = os.environ.get("IMS_API_TOKEN")
    if not token and os.path.exists(IMS_TOKEN_PATH):
        with open(IMS_TOKEN_PATH, encoding="utf-8") as f:
            token = f.read().strip()
    return {"Authorization": "ApiToken " + token} if token else {}


def ims_get(path):
    try:
        return sc.http_json(IMS_API + path, headers=ims_headers(), timeout=60)
    except RuntimeError as e:
        if "401" in str(e) or "403" in str(e):
            raise RuntimeError(f"IMS key missing or refused: put the key in {IMS_TOKEN_PATH} "
                               "(one line, chmod 600)") from e
        raise


def ims_station_ids(stations, names):
    by_name = {(s.get("name") or "").strip().upper(): s["stationId"] for s in stations}
    out = {}
    for n in names:
        if n.upper() not in by_name:
            raise RuntimeError(f"IMS station {n!r} not found; nearby names: "
                               + ", ".join(sorted(k for k in by_name if k[:3] in ("HAD", "ZIK", "CAE", "EN "))))
        out[n] = by_name[n.upper()]
    return out


def parse_ims_data(raw, tz):
    """IMS station data -> {time: {"kn", "gust", "dir"}}, 10-minute readings. A channel counts only when IMS marks
    it valid (valid true, status 1). A time without an offset is Israel standard time (IMS docs)."""
    out = {}
    for rec in raw.get("data", []):
        ch = {c["name"]: c["value"] for c in rec.get("channels", [])
              if c.get("valid", True) and c.get("status", 1) == 1}
        if ch.get("WS") is None:
            continue
        t = dt.datetime.fromisoformat(rec["datetime"])
        t = (t if t.tzinfo else t.replace(tzinfo=IMS_STANDARD_TIME)).astimezone(tz)
        out[t] = {"kn": ch["WS"] * MS_TO_KN,
                  "gust": ch["WSmax"] * MS_TO_KN if ch.get("WSmax") is not None else None,
                  "dir": ch.get("WD")}
    return out


def fetch_observed(start, end, tz, cache, today=None):
    """10-minute readings per station, start .. end, one request per station per day (IMS's daily endpoint, so no
    guessing whether a range's end date is included). Past days are cached; today is partial and fetched live."""
    ids = ims_station_ids(ims_get("/stations"), STATIONS)
    today = today or dt.date.today()
    out = {}
    for name, sid in ids.items():
        out[name] = {}
        d = start
        while d <= end:
            path = f"/stations/{sid}/data/daily/{d:%Y/%m/%d}"
            try:
                raw = ims_get(path) if d >= today else cached_json(IMS_API + path, cache, ims_headers())
            except RuntimeError as e:
                raise RuntimeError(f"IMS {name} {d}: {e}") from e
            out[name].update(parse_ims_data(raw, tz))
            d += dt.timedelta(days=1)
    return out


def observed_kite(cfg, obs, sun, day, min_kn=OBS_MIN_KN, min_minutes=OBS_MIN_MINUTES):
    """(kite day?, longest passing spell) from 10-minute readings at any of the stations. A slot passes when a
    station measured at least min_kn in the kite forecast's directions (all, unless direction_filter is set), in
    daylight.
    No readings that day: (None, None)."""
    if day not in sun:
        return None, None
    start = sun[day][0] + dt.timedelta(minutes=cfg["daylight"]["start_offset_min"])
    end = sun[day][1] + dt.timedelta(minutes=cfg["daylight"]["end_offset_min"])
    flt = cfg["kite_forecast"].get("direction_filter")
    step = dt.timedelta(minutes=10)
    slots, seen = set(), False
    for readings in obs.values():
        for t, r in readings.items():
            if t.date() != day:
                continue
            seen = True
            if start <= t < end and r["kn"] >= min_kn and sc.direction_ok(r.get("dir"), flt):
                slots.add(t)
    if not seen:
        return None, None
    best, cur = None, None
    for t in sorted(slots):
        cur = (cur[0], t + step) if cur and cur[1] == t else (t, t + step)
        if not best or cur[1] - cur[0] > best[1] - best[0]:
            best = cur
    ok = bool(best) and best[1] - best[0] >= dt.timedelta(minutes=min_minutes)
    return ok, best


# --------------------------------------------------------------------------- what the forecast said

def previous_run_url(cfg, model, lead, start, end):
    suffix = f"_previous_day{lead}" if lead else ""
    loc = cfg["location"]
    return "https://previous-runs-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": loc["lat"], "longitude": loc["lon"],
        "hourly": ",".join(f"{v}{suffix}" for v in ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m")),
        "models": model, "wind_speed_unit": "kn", "timezone": cfg["timezone"],
        "start_date": start.isoformat(), "end_date": end.isoformat()})


def parse_previous_run(raw, lead, tz):
    suffix = f"_previous_day{lead}" if lead else ""
    h = raw["hourly"]
    kn, d, g = (h.get(f"{v}{suffix}") or [None] * len(h["time"])
                for v in ("wind_speed_10m", "wind_direction_10m", "wind_gusts_10m"))
    return {sc.local_dt(t, tz): {"kn": kn[i], "dir": d[i], "gust": g[i]}
            for i, t in enumerate(h["time"]) if kn[i] is not None}


def fetch_sun(cfg, start, end, tz, cache):
    loc = cfg["location"]
    url = "https://historical-forecast-api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": loc["lat"], "longitude": loc["lon"], "daily": "sunrise,sunset", "timezone": cfg["timezone"],
        "start_date": start.isoformat(), "end_date": end.isoformat()})
    d = cached_json(url, cache)["daily"]
    return {dt.date.fromisoformat(x): (sc.local_dt(d["sunrise"][i], tz), sc.local_dt(d["sunset"][i], tz))
            for i, x in enumerate(d["time"])}


def fetch_forecasts(cfg, start, end, leads, tz, cache):
    """({lead: kf}, sun, {lead: [models that failed]}). kf is in the shape sea_calendar.kite_forecast_windows reads.
    One small request per model and lead (bigger ones are refused by Open-Meteo from shared addresses). A model
    that failed makes its lead incomplete: the rule would have seen it, so results for that lead are not real."""
    sun = fetch_sun(cfg, start, end, tz, cache)
    out, incomplete = {}, {}
    for lead in leads:
        models = {}
        for m in cfg["kite_forecast"]["models"]:
            try:
                hours = parse_previous_run(cached_json(previous_run_url(cfg, m, lead, start, end), cache), lead, tz)
            except RuntimeError as e:
                print(f"! {m} lead {lead}: {e}", file=sys.stderr)
                incomplete.setdefault(lead, []).append(m)
                continue
            if hours:
                models[m] = hours
        out[lead] = {"models": models, "sun": sun}
    return out, sun, incomplete


# --------------------------------------------------------------------------- scoring

def variant(cfg, min_wind_kn, min_models, direction):
    return sc.deep_merge(cfg, {"kite_forecast": {
        "min_wind_kn": min_wind_kn, "min_models": min_models,
        "direction_filter": {"from_deg": direction[0], "to_deg": direction[1]} if direction else None}})


def score(cfg, kfs, truths, days):
    """Per lead: days the rule caught, missed, fired on a measured calm day (false), fired on an unknown day."""
    out = {}
    for lead, kf in kfs.items():
        s = {"caught": [], "missed": [], "false": [], "unknown": []}
        for d in days:
            fired = bool(sc.kite_forecast_windows(cfg, kf, [d], d - dt.timedelta(days=lead)))
            t = truths.get(d)
            if t is True:
                s["caught" if fired else "missed"].append(d)
            elif t is False and fired:
                s["false"].append(d)
            elif t is None and fired:
                s["unknown"].append(d)
        out[lead] = s
    return out


def false_rate(s):
    fired = len(s["caught"]) + len(s["false"])
    return len(s["false"]) / fired if fired else 0.0


def settings_of(cfg):
    k = cfg["kite_forecast"]
    f = k.get("direction_filter")
    return {"min_wind_kn": k["min_wind_kn"], "min_models": k["min_models"],
            "direction": (f["from_deg"], f["to_deg"]) if f else None}


def rank(variants, kfs, truths, days, lead=1, max_false_rate=0.33):
    """Variants within the false-alarm limit at `lead`, most kite days caught first, then fewest false alarms,
    then the strictest wind bar. Variants over the limit follow, best first."""
    rows = []
    for v in variants:
        s = score(v, kfs, truths, days)
        sl = s[lead]
        rows.append({"settings": settings_of(v), "score": s,
                     "key": (false_rate(sl) > max_false_rate, -len(sl["caught"]), len(sl["false"]),
                             -v["kite_forecast"]["min_wind_kn"])})
    return sorted(rows, key=lambda r: r["key"])


def all_variants(cfg):
    return [variant(cfg, kn, m, d) for kn in GRID_KN for m in GRID_MODELS for d in GRID_DIRECTIONS]


# --------------------------------------------------------------------------- report

def fmt_days(ds):
    return " ".join(d.strftime("%d/%m") for d in ds) or "-"


def fmt_settings(st):
    d = f"{st['direction'][0]}-{st['direction'][1]}°" if st["direction"] else "any dir"
    return f"{st['min_wind_kn']} kn, {st['min_models']} model(s), {d}"


def main(argv=None):
    p = argparse.ArgumentParser(description="Check the kite forecast rule against reports and measured wind.")
    p.add_argument("--from", dest="start", type=dt.date.fromisoformat)
    p.add_argument("--to", dest="end", type=dt.date.fromisoformat)
    p.add_argument("--reports", default=REPORTS_PATH)
    p.add_argument("--leads", default="0,1,2,3", help="days ahead to check (default: all, 0 = same day)")
    p.add_argument("--lead", type=int, default=1, help="days ahead the ranking optimises for")
    p.add_argument("--obs-min-kn", type=float, default=OBS_MIN_KN)
    p.add_argument("--max-false-rate", type=float, default=0.33)
    p.add_argument("--no-ims", action="store_true", help="use only the reports (no measured wind)")
    p.add_argument("--cache", default=CACHE_DIR)
    a = p.parse_args(argv)

    cfg = sc.deep_merge(sc.DEFAULT_CONFIG, {})
    tz = ZoneInfo(cfg["timezone"])
    reports = read_reports(a.reports)
    yesterday = dt.datetime.now(tz).date() - dt.timedelta(days=1)
    start = a.start or (min(reports) if reports else yesterday)
    end = min(a.end or yesterday, yesterday)
    days = [start + dt.timedelta(days=i) for i in range((end - start).days + 1)]
    leads = [int(x) for x in a.leads.split(",")]
    if a.lead not in leads:
        leads.append(a.lead)

    kfs, sun, incomplete = fetch_forecasts(cfg, start, end, leads, tz, a.cache)
    obs = {}
    if not a.no_ims:
        try:
            obs = fetch_observed(start, end, tz, a.cache)
        except RuntimeError as e:
            print(f"! measured wind unavailable: {e}\n  (only the reports are used)", file=sys.stderr)

    print(f"Days {start} .. {end}  ({len(days)})")
    truths = {}
    for d in days:
        measured, spell = observed_kite(cfg, obs, sun, d, min_kn=a.obs_min_kn) if obs else (None, None)
        truths[d] = truth(reports.get(d), measured)
        r = reports.get(d)
        label = "-" if not obs else {True: "kite", False: "no", None: "no readings"}[measured]
        span = f"  spell {spell[0]:%H:%M}-{spell[1]:%H:%M}" if measured and spell else ""
        counts = ", ".join(f"{n} {sum(1 for t in rd if t.date() == d)}" for n, rd in obs.items())
        print(f"  {d:%a %d/%m}  report={r['outcome'] if r else '-':5}  measured={label}{span}"
              + (f"  readings: {counts}" if obs else "") + (f"  ({r['note']})" if r and r["note"] else ""))
        if r and r["outcome"] in ("hit", "miss") and obs:   # what the stations read on a known kite day
            for name, readings in obs.items():
                vals = [x for t, x in sorted(readings.items()) if t.date() == d
                        and (not r["start"] or t.time() >= r["start"]) and (not r["end"] or t.time() <= r["end"])]
                if vals:
                    print(f"      {name}: avg {sum(v['kn'] for v in vals) / len(vals):.1f} kn, "
                          f"min {min(v['kn'] for v in vals):.1f}, max gust "
                          f"{max((v['gust'] or 0) for v in vals):.1f}")
    known = sum(1 for t in truths.values() if t is not None)
    print(f"Known days: {known} ({sum(1 for t in truths.values() if t)} kite)")
    if obs:
        print(IMS_CREDIT)

    def show(label, row):
        print(f"\n{label}: {fmt_settings(row['settings'])}")
        for lead, s in sorted(row["score"].items()):
            if lead in incomplete:
                print(f"  {lead} day(s) ahead: INCOMPLETE, no data from {', '.join(incomplete[lead])}: not counted")
                continue
            print(f"  {lead} day(s) ahead: caught {len(s['caught'])} [{fmt_days(s['caught'])}], "
                  f"missed {len(s['missed'])} [{fmt_days(s['missed'])}], false {len(s['false'])} "
                  f"[{fmt_days(s['false'])}] ({false_rate(s):.0%}), fired on unmeasured days {len(s['unknown'])}")

    current = rank([cfg], kfs, truths, days, a.lead, a.max_false_rate)[0]
    show("Current rule", current)
    if a.lead in incomplete:
        print(f"\nNo options ranked: {a.lead} day(s) ahead is INCOMPLETE (no data from "
              f"{', '.join(incomplete[a.lead])}). Run again later; what was fetched is cached.")
        return 1
    if known < 5:
        print(f"\nOnly {known} known day(s): the options below fit those days, not the season.")
    ranked = rank(all_variants(cfg), kfs, truths, days, a.lead, a.max_false_rate)
    for i, row in enumerate(ranked[:5], 1):
        show(f"Option {i}", row)
    return 0


if __name__ == "__main__":
    sys.exit(main())
