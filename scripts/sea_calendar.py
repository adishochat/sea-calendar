#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
sea_calendar.py - find swim windows from wave + wind forecasts and keep them in a
Google Calendar, together with kite windows from the "יש משהו?" email alerts in Gmail
(read-only). Each real sync run also writes status.json next to this script.

Standard library only (Python 3.9+), so it runs on a stock Mac with no installs.

Commands
  init                 create ~/.sea-calendar/ with config + a stable copy of this script
  auth                 one-time Google sign-in (needs ~/.sea-calendar/client_secret.json)
  check                print the assessment, touch nothing
  sync --mode M        write to the calendar; M = week | today | tomorrow
  tune                 check the kite forecast rule against the measured wind (every evening; only suggests)
  install-schedule     install the automatic runs (cron on Linux, launchd on macOS)
  uninstall-schedule   remove them
"""
import argparse
import base64
import copy
import datetime as dt
import email.errors
import email.header
import email.utils
import html
import http.client
import http.server
import json
import math
import os
import plistlib
import random
import re
import secrets
import shlex
import shutil
import sqlite3
import socket
import ssl
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
try:
    from zoneinfo import ZoneInfo
except ImportError:  # Python < 3.9
    sys.exit("sea_calendar.py needs Python 3.9 or newer (zoneinfo). Check with: python3 --version")

HOME =os.path.expanduser("~/.sea-calendar")
CONFIG_PATH = os.path.join(HOME, "config.json")
STATE_PATH = os.path.join(HOME, "state.json")
TOKEN_PATH = os.path.join(HOME, "token.json")
CLIENT_PATH = os.path.join(HOME, "client_secret.json")
LOG_DIR = os.path.join(HOME, "logs")
HISTORY_PATH = os.path.join(HOME, "forecasts.sqlite")   # what each run's models said, for tuning the kite rule
# The evening tuning needs tune_kite.py and the user's reports, but only this file is installed: it keeps a clone.
REPO_URL = "https://github.com/adishochat/sea-calendar.git"
TUNE_REPO = os.path.join(HOME, "tune-repo")
# read by the dashboard; next to the installed script (~/.sea-calendar/)
STATUS_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "status.json")

DEFAULT_CONFIG = {
    "timezone": "Asia/Jerusalem",
    "location": {
        "name": "חוף דור",
        "lat": 32.614, "lon": 34.910,          # wind point (beach)
        "wave_lat": 32.62, "wave_lon": 34.88,  # wave point (a little offshore, so the grid cell is sea)
    },
    "horizon_days": 7,
    # Window = sunrise + start_offset .. sunset + end_offset
    "daylight": {"start_offset_min": 0, "end_offset_min": 30},
    "min_window_minutes": 60,
    "swim": {"max_wave_m": 0.4, "max_wind_kn": 10},
    "sources": {
        # A failed request (network error, timeout, HTTP 429 or 5xx) is retried after each of these waits,
        # in seconds; [] turns retries off. Bad settings (other 4xx) fail at once.
        "open_meteo": {"enabled": True, "retry_delays_s": [30, 120, 300]},
        # Experimental, off by default. See references/windguru.md for how to enable it.
        "windguru": {"enabled": False, "url_template": None, "spot_id": None,
                     "model_id": None, "headers": {}, "speed_multiplier": 1.0},
    },
    # When two wind sources disagree: keep the window but mark it "one source only"
    "include_partial": True,
    "calendar": {"calendar_name": "תחזית ים", "calendar_id": None},
    # Kite windows from the "יש משהו?" email alerts in Gmail (read-only). The app alerts up to 72 hours ahead.
    "kite_alerts": {"enabled": True, "lookback_days": 4, "horizon_days": 3,
                    "sender_name": "יש משהו?", "query": 'subject:("יש רוח" OR "עוד לא")'},
    # Kite windows from the wind forecast, kept apart from the email alerts. An hour counts when at least
    # min_models of the models (or all models with data that far ahead, if fewer) forecast min_wind_kn or more.
    # The user's bar (2026-12-19): 17 kn forecast, any direction (east wind is good too). On 2026-12-17 GFS still
    # fired the evening before at 17 kn (12:00 and 15:00-17:00). To limit it, set direction_filter to
    # {"from_deg": ..., "to_deg": ...} (degrees the wind comes from, clockwise). Every scheduled run also records
    # what the models said in forecasts.sqlite, so the rule can be tuned later.
    "kite_forecast": {"enabled": True,
                      "models": ["ecmwf_ifs025", "icon_seamless", "gfs_seamless", "meteofrance_seamless",
                                 "ukmo_seamless"],
                      "min_wind_kn": 17, "min_models": 1, "horizon_days": 10,
                      "direction_filter": None,
                      "history": True, "history_days": 730},
    "titles": {"swim": "🏊 שחייה – תחזית", "partial_suffix": " (מקור אחד)",
               "kite_yes": "🪁 קייט – יש רוח", "kite_maybe": "🪁 קייט – אולי",
               "kite_forecast": "🪁 קייט – תחזית"},
    # Links at the end of the swim and kite-forecast events, e.g. {"label": "...", "url": "https://..."}.
    # {lat} and {lon} in the URL are the location's wind point. None by default (user, 2026-12-20).
    "links": [],
    "event_status": "tentative",
    "notify": True,
    "schedule": {
        # Sunday 08:00 (launchd: 0 = Sunday), then a random wait of 15-120 minutes, so the run starts
        # between 08:15 and 10:00: Open-Meteo often fails right at 08:00. The wait is read from here at
        # run time, so the cron line / launchd job stay as they were and need no reinstall.
        "week": {"weekday": 0, "hour": 8, "minute": 0, "random_delay_minutes": [15, 120]},
        "today": {"hour": 6, "minute": 0},                  # every morning
        "tomorrow": {"hour": 20, "minute": 0},              # every evening
        # Kite tuning, after dark all year (user, 2026-12-28). null turns it off.
        "tune": {"hour": 21, "minute": 10},
    },
}

GOOGLE_SCOPE = "https://www.googleapis.com/auth/calendar https://www.googleapis.com/auth/gmail.readonly"
AUTH_URI = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URI = "https://oauth2.googleapis.com/token"
CAL_API = "https://www.googleapis.com/calendar/v3"
GMAIL_API = "https://gmail.googleapis.com/gmail/v1/users/me"
GMAIL_ACCESS_HELP = ("Gmail access missing - enable the Gmail API in your Google Cloud project, then run: "
                     "python3 sea_calendar.py auth (see references/google-setup.md)")

# Kite was dropped 2026-12-04. Old kite events in the calendar are left alone: sync only looks at these kinds.
KIND_ORDER = ("swim",)
COLORS = {"swim": "7", "kite_yes": "10", "kite_maybe": "5",   # 10 green, 5 yellow (Google colorId)
          "kite_forecast": "6"}                                # 6 orange: the forecast, not the app
HOUR = dt.timedelta(hours=1)


# --------------------------------------------------------------------------- config / state

def deep_merge(base, extra):
    out = copy.deepcopy(base)
    for k, v in (extra or {}).items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = deep_merge(out[k], v)
        else:
            out[k] = v
    return out


def load_config():
    user = {}
    if os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, encoding="utf-8") as f:
            user = json.load(f)
    return deep_merge(DEFAULT_CONFIG, user)


def load_state():
    if os.path.exists(STATE_PATH):
        with open(STATE_PATH, encoding="utf-8") as f:
            return json.load(f)
    return {"calendar_id": None, "created": {}, "dismissed": []}


def save_state(state):
    os.makedirs(HOME, exist_ok=True)
    tmp = STATE_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATE_PATH)


def log(msg):
    print(f"[{dt.datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}", flush=True)


# --------------------------------------------------------------------------- fetching

def ssl_context():
    """A Python installed from python.org on macOS ships with no CA certificates, so every HTTPS call
    fails with CERTIFICATE_VERIFY_FAILED. Adding the macOS system bundle fixes that and is harmless
    elsewhere. Verification stays on."""
    ctx = ssl.create_default_context()
    for path in ("/etc/ssl/cert.pem",):
        if os.path.exists(path):
            try:
                ctx.load_verify_locations(path)
            except (ssl.SSLError, OSError):
                pass
    return ctx


class HttpError(RuntimeError):
    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


def http_json(url, headers=None, timeout=30, data=None, method=None):
    h = {"User-Agent": "sea-calendar/1.0"}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ssl_context()) as r:
            body = r.read()
            return json.loads(body) if body else {}
    except urllib.error.HTTPError as e:
        raise HttpError(e.code, f"HTTP {e.code} for {url.split('?')[0]}: {e.read().decode('utf-8', 'replace')[:300]}")


def local_dt(s, tz):
    return dt.datetime.fromisoformat(s).replace(tzinfo=tz)


def is_transient(e):
    """Worth retrying: the server or the network failed, not our request."""
    if isinstance(e, HttpError):
        return e.code == 429 or e.code >= 500
    if isinstance(e, urllib.error.URLError):
        return not isinstance(e.reason, ssl.SSLCertVerificationError)   # a bad certificate will not heal
    # socket.timeout is not a TimeoutError before Python 3.10 (Oracle Linux 9 ships 3.9)
    return isinstance(e, (TimeoutError, socket.timeout, ConnectionError, http.client.HTTPException,
                          json.JSONDecodeError))


def with_retries(fn, cfg, what):
    """Call fn(); on a transient failure wait and try again, once per entry in
    sources.open_meteo.retry_delays_s. The last failure is raised as is."""
    delays = list(cfg["sources"]["open_meteo"].get("retry_delays_s") or [])
    for attempt in range(len(delays) + 1):
        try:
            return fn()
        except Exception as e:
            if attempt == len(delays) or not is_transient(e):
                raise
            log(f"{what} failed ({e}); retry {attempt + 1}/{len(delays)} in {delays[attempt]} s")
            time.sleep(delays[attempt])


def fetch_open_meteo(cfg, tz):
    """Wind (knots) + sunrise/sunset from the forecast API, waves from the marine API.
    Each request is retried on its own, so a marine failure does not refetch the wind."""
    loc = cfg["location"]
    days = cfg["horizon_days"] + 2
    wind_url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": loc["lat"], "longitude": loc["lon"],
        "hourly": "wind_speed_10m,wind_direction_10m,wind_gusts_10m",
        "daily": "sunrise,sunset", "wind_speed_unit": "kn",
        "timezone": cfg["timezone"], "forecast_days": days})
    marine_url = "https://marine-api.open-meteo.com/v1/marine?" + urllib.parse.urlencode({
        "latitude": loc["wave_lat"], "longitude": loc["wave_lon"],
        "hourly": "wave_height,wave_period,wave_direction,sea_surface_temperature",
        "timezone": cfg["timezone"], "forecast_days": days})
    wind = with_retries(lambda: http_json(wind_url), cfg, "Open-Meteo forecast")
    marine = with_retries(lambda: http_json(marine_url), cfg, "Open-Meteo marine")

    hw = wind["hourly"]
    wind_by_hour = {}
    for i, t in enumerate(hw["time"]):
        wind_by_hour[local_dt(t, tz)] = {
            "kn": hw["wind_speed_10m"][i], "dir": hw["wind_direction_10m"][i],
            "gust": hw["wind_gusts_10m"][i]}

    hm = marine["hourly"]
    waves = {}
    for i, t in enumerate(hm["time"]):
        waves[local_dt(t, tz)] = {
            "m": hm["wave_height"][i], "period": hm["wave_period"][i],
            "dir": hm["wave_direction"][i],
            "sst": (hm.get("sea_surface_temperature") or [None] * len(hm["time"]))[i]}

    sun = {}
    for i, d in enumerate(wind["daily"]["time"]):
        sun[dt.date.fromisoformat(d)] = (local_dt(wind["daily"]["sunrise"][i], tz),
                                         local_dt(wind["daily"]["sunset"][i], tz))
    return {"wind": wind_by_hour, "waves": waves, "sun": sun}


def fetch_windguru(cfg, tz):
    """Experimental. Windguru has no documented public API, so the URL comes from config
    (see references/windguru.md). Any failure just drops this source for the run."""
    wg = cfg["sources"]["windguru"]
    url = (wg.get("url_template") or "").format(spot_id=wg.get("spot_id"), model_id=wg.get("model_id"))
    data = http_json(url, headers=wg.get("headers"))
    f = data.get("fcst") or data
    hours, spd, wdir = f.get("hours"), f.get("WINDSPD"), f.get("WINDDIR")
    init = f.get("initstamp") or data.get("initstamp")
    if not (hours and spd and init):
        raise ValueError("unexpected Windguru response shape (need hours, WINDSPD, initstamp)")
    mult = float(wg.get("speed_multiplier", 1.0))
    gust = f.get("GUST") or [None] * len(hours)
    out = {}
    for i, h in enumerate(hours):
        when = dt.datetime.fromtimestamp(int(init) + int(h) * 3600, tz).replace(minute=0, second=0, microsecond=0)
        if spd[i] is None:
            continue
        out[when] = {"kn": spd[i] * mult, "dir": (wdir[i] if wdir else None),
                     "gust": (gust[i] * mult if gust[i] is not None else None)}
    return out


def fetch_all(cfg):
    tz = ZoneInfo(cfg["timezone"])
    data = {"wind": {}, "waves": {}, "sun": {}, "warnings": []}
    srcs = cfg["sources"]
    if srcs["open_meteo"]["enabled"]:
        om = fetch_open_meteo(cfg, tz)   # essential: let it raise
        data["wind"]["open_meteo"] = om["wind"]
        data["waves"], data["sun"] = om["waves"], om["sun"]
    if srcs["windguru"]["enabled"]:
        try:
            data["wind"]["windguru"] = fetch_windguru(cfg, tz)
        except Exception as e:  # experimental source must never break the run
            data["warnings"].append(f"Windguru skipped: {e}")
    if not data["wind"]:
        raise RuntimeError("no wind source is enabled")
    return data


# --------------------------------------------------------------------------- evaluation

def compass(deg):
    if deg is None:
        return "?"
    names = ["N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE", "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW"]
    return names[int((deg % 360) / 22.5 + 0.5) % 16]


HEB_DIRS = ["צפונית", "צפון-מזרחית", "מזרחית", "דרום-מזרחית", "דרומית", "דרום-מערבית", "מערבית", "צפון-מערבית"]


def heb_dir(deg):
    """The wind's direction (where it comes from) as a Hebrew word, 8 points. None stays None."""
    if deg is None:
        return None
    return HEB_DIRS[int((deg % 360) / 45 + 0.5) % 8]


def wind_summary(deg, avg, gust):
    """The short line at the top of an event: "צפונית, 18 גאסט 25". deg may also be a ready Hebrew word."""
    d = deg if isinstance(deg, str) else heb_dir(deg)
    nums = f"{avg:.0f}" + (f" גאסט {gust:.0f}" if gust is not None else "")
    return f"{d}, {nums}" if d else nums


def mean_dir(vals):
    vals = [v for v in vals if v is not None]
    if not vals:
        return None
    s = sum(math.sin(math.radians(v)) for v in vals)
    c = sum(math.cos(math.radians(v)) for v in vals)
    return (math.degrees(math.atan2(s, c)) + 360) % 360


def hour_levels(cfg, data, h):
    """For one hour: level per kind. 'single' (one source, passes), 'agree' (all sources pass),
    'partial' (some pass), None (nothing passes or not enough data)."""
    srcs = {n: w[h] for n, w in data["wind"].items() if h in w and w[h].get("kn") is not None}
    if not srcs:
        return {"swim": None}
    wave = data["waves"].get(h)
    swim_pass = []
    if wave and wave.get("m") is not None and wave["m"] <= cfg["swim"]["max_wave_m"]:
        swim_pass = [n for n, v in srcs.items() if v["kn"] <= cfg["swim"]["max_wind_kn"]]

    def level(passing):
        if not passing:
            return None
        if len(passing) == len(srcs):
            return "agree" if len(srcs) > 1 else "single"
        return "partial"
    return {"swim": level(swim_pass)}


def window_stats(data, hours):
    stats = {"wind": {}, "wave": None}
    for name, w in data["wind"].items():
        pts = [w[h] for h in hours if h in w and w[h].get("kn") is not None]
        if pts:
            stats["wind"][name] = {
                "avg": sum(p["kn"] for p in pts) / len(pts),
                "max": max(p["kn"] for p in pts),
                "gust": max((p["gust"] for p in pts if p.get("gust") is not None), default=None),
                "dir": mean_dir([p.get("dir") for p in pts])}
    wv = [data["waves"][h]["m"] for h in hours if h in data["waves"] and data["waves"][h].get("m") is not None]
    if wv:
        stats["wave"] = {"avg": sum(wv) / len(wv), "max": max(wv)}
    sst = [data["waves"][h]["sst"] for h in hours if data["waves"].get(h, {}).get("sst") is not None]
    stats["water"] = sum(sst) / len(sst) if sst else None
    return stats


WEAKEST = {"partial": 0, "single": 1, "agree": 2}


def day_windows(cfg, data, date):
    if date not in data["sun"]:
        return []
    sunrise, sunset = data["sun"][date]
    start = sunrise + dt.timedelta(minutes=cfg["daylight"]["start_offset_min"])
    end = sunset + dt.timedelta(minutes=cfg["daylight"]["end_offset_min"])
    min_len = dt.timedelta(minutes=cfg["min_window_minutes"])
    done, cur = [], {}

    def close(kind):
        c = cur.pop(kind, None)
        if c and c["end"] - c["start"] >= min_len:
            c["level"] = min(c["levels"], key=lambda l: WEAKEST[l])
            c["stats"] = window_stats(data, c["hours"])
            done.append(c)

    h = start.replace(minute=0, second=0, microsecond=0)
    while h < end:
        seg_s, seg_e = max(h, start), min(h + HOUR, end)
        lv = hour_levels(cfg, data, h)
        for kind in KIND_ORDER:
            level = lv[kind]
            ok = level in ("agree", "single") or (level == "partial" and cfg["include_partial"])
            c = cur.get(kind)
            if ok and c and c["end"] == seg_s:
                c["end"] = seg_e
                c["hours"].append(h)
                c["levels"].append(level)
            else:
                if c:
                    close(kind)
                if ok:
                    cur[kind] = {"kind": kind, "date": date, "start": seg_s, "end": seg_e,
                                 "hours": [h], "levels": [level]}
        h += HOUR
    for kind in KIND_ORDER:
        close(kind)
    return sorted(done, key=lambda w: (w["start"], w["kind"]))


def evaluate(cfg, data, dates):
    out = []
    for d in dates:
        out.extend(day_windows(cfg, data, d))
    return out


# --------------------------------------------------------------------------- kite windows from the forecast

MODEL_LABELS = {"ecmwf_ifs025": "ECMWF", "icon_seamless": "ICON", "gfs_seamless": "GFS",
                "meteofrance_seamless": "Météo-France", "ukmo_seamless": "UKMO"}


def parse_kite_forecast(raw, models, tz):
    """An Open-Meteo multi-model response -> {"models": {model: {hour: {kn, gust, dir}}}, "sun": {date: (rise, set)}}.
    Keys carry a _<model> suffix; with one model asked for they may not. A model with no wind data is left out."""
    hw, daily = raw["hourly"], raw.get("daily", {})

    def col(block, var, model):
        return block.get(f"{var}_{model}") or (block.get(var) if len(models) == 1 else None)

    out = {"models": {}, "sun": {}}
    for m in models:
        kn = col(hw, "wind_speed_10m", m)
        if not kn or all(v is None for v in kn):
            continue
        gust = col(hw, "wind_gusts_10m", m) or [None] * len(kn)
        dirs = col(hw, "wind_direction_10m", m) or [None] * len(kn)
        out["models"][m] = {local_dt(t, tz): {"kn": kn[i], "gust": gust[i], "dir": dirs[i]}
                            for i, t in enumerate(hw["time"]) if kn[i] is not None}
    rise = next((daily[k] for k in daily if k == "sunrise" or k.startswith("sunrise_")), None)
    sset = next((daily[k] for k in daily if k == "sunset" or k.startswith("sunset_")), None)
    for i, d in enumerate(daily.get("time", [])):
        if rise and sset and rise[i] and sset[i]:
            out["sun"][dt.date.fromisoformat(d)] = (local_dt(rise[i], tz), local_dt(sset[i], tz))
    return out


def fetch_kite_forecast(cfg, tz):
    """Wind from several models in one request of its own, so it never affects the swim forecast."""
    kf, loc = cfg["kite_forecast"], cfg["location"]
    url = "https://api.open-meteo.com/v1/forecast?" + urllib.parse.urlencode({
        "latitude": loc["lat"], "longitude": loc["lon"],
        "hourly": "wind_speed_10m,wind_gusts_10m,wind_direction_10m", "daily": "sunrise,sunset",
        "models": ",".join(kf["models"]), "wind_speed_unit": "kn",
        "timezone": cfg["timezone"], "forecast_days": kf["horizon_days"] + 1})
    return parse_kite_forecast(with_retries(lambda: http_json(url), cfg, "Open-Meteo models"), kf["models"], tz)


def direction_ok(deg, flt):
    """Is the wind direction inside the clockwise range from_deg -> to_deg? No filter: always. No direction: no."""
    if not flt:
        return True
    if deg is None:
        return False
    lo, hi, d = flt["from_deg"] % 360, flt["to_deg"] % 360, deg % 360
    if flt["to_deg"] - flt["from_deg"] >= 360:
        return True
    return lo <= d <= hi if lo <= hi else (d >= lo or d <= hi)


def kite_forecast_windows(cfg, kf, dates, today):
    """Daylight windows where enough models forecast kite wind. One window per unbroken run of passing hours."""
    k = cfg["kite_forecast"]
    min_len = dt.timedelta(minutes=cfg["min_window_minutes"])
    out = []
    for d in dates:
        if d not in kf["sun"]:
            continue
        sunrise, sunset = kf["sun"][d]
        start = sunrise + dt.timedelta(minutes=cfg["daylight"]["start_offset_min"])
        end = sunset + dt.timedelta(minutes=cfg["daylight"]["end_offset_min"])
        avail = [m for m, hours in kf["models"].items() if any(h.date() == d for h in hours)]
        if not avail:
            continue
        need = max(1, min(k["min_models"], len(avail)))
        runs, cur = [], None
        h = start.replace(minute=0, second=0, microsecond=0)
        while h < end:
            seg_s, seg_e = max(h, start), min(h + HOUR, end)
            hit = [m for m in avail if kf["models"][m].get(h, {}).get("kn") is not None
                   and kf["models"][m][h]["kn"] >= k["min_wind_kn"]
                   and direction_ok(kf["models"][m][h].get("dir"), k.get("direction_filter"))]
            if len(hit) >= need:
                if cur and cur["end"] == seg_s:
                    cur["end"] = seg_e
                    cur["hours"].append(h)
                    cur["hit"].update(hit)
                else:
                    cur = {"start": seg_s, "end": seg_e, "hours": [h], "hit": set(hit)}
                    runs.append(cur)
            h += HOUR
        for r in runs:
            if r["end"] - r["start"] < min_len:
                continue
            stats = {}
            for m in avail:
                pts = [kf["models"][m][x] for x in r["hours"] if x in kf["models"][m]]
                if pts:
                    gusts = [p["gust"] for p in pts if p.get("gust") is not None]
                    stats[m] = {"avg": sum(p["kn"] for p in pts) / len(pts), "max": max(p["kn"] for p in pts),
                                "gust": max(gusts) if gusts else None,
                                "dir": mean_dir([p.get("dir") for p in pts])}
            out.append({"kind": "kite_forecast", "date": d, "start": r["start"], "end": r["end"],
                        "hours": r["hours"], "level": "single", "lead_days": (d - today).days,
                        "models_hit": sorted(r["hit"]), "models_avail": len(avail), "stats": stats})
    return sorted(out, key=lambda w: w["start"])


# --------------------------------------------------------------------------- event content

def fmt_stats(w):
    """Per-source lines for `check`."""
    lines = []
    labels = {"open_meteo": "Open-Meteo", "windguru": "Windguru WRF-9"}
    for name, s in w["stats"]["wind"].items():
        lines.append(f"רוח {labels.get(name, name)}: ממוצע {s['avg']:.0f} קשר, מקס׳ {s['max']:.0f}, "
                     f"כיוון {compass(s['dir'])}")
    if w["stats"]["wave"]:
        wv = w["stats"]["wave"]
        lines.append(f"גל: ממוצע {wv['avg']:.1f} מ׳, מקס׳ {wv['max']:.1f}")
    if w["stats"].get("water") is not None:
        lines.append(f"מים: {w['stats']['water']:.1f}°")
    return lines


def link_lines(cfg):
    loc = cfg["location"]
    return [f"{l['label']}: " + l["url"].format(lat=loc["lat"], lon=loc["lon"]) for l in cfg.get("links") or []]


def swim_summary(w):
    """"מערבית, 6 גאסט 9 · גל 0.4 מ׳ · מים 21°". With several wind sources: the stronger wind and gust."""
    winds = list(w["stats"]["wind"].values())
    parts = []
    if winds:
        gusts = [s["gust"] for s in winds if s.get("gust") is not None]
        parts.append(wind_summary(mean_dir([s.get("dir") for s in winds]), max(s["avg"] for s in winds),
                                  max(gusts) if gusts else None))
    if w["stats"].get("wave"):
        parts.append(f"גל {w['stats']['wave']['max']:.1f} מ׳")
    if w["stats"].get("water") is not None:
        parts.append(f"מים {w['stats']['water']:.0f}°")
    return " · ".join(parts)


def event_title(cfg, w):
    t = cfg["titles"][w["kind"]]
    return t + (cfg["titles"]["partial_suffix"] if w["level"] == "partial" else "")


def event_description(cfg, w):
    lines = [swim_summary(w)]
    notes = {"agree": "כל מקורות הרוח מסכימים.",
             "partial": "רק חלק ממקורות הרוח עומדים בתנאים – כדאי לבדוק שוב קרוב לזמן.",
             "single": ""}
    if notes[w["level"]]:
        lines.append(notes[w["level"]])
    lines += link_lines(cfg)
    lines.append(AUTO_NOTE)
    return "\n".join(lines)


def kite_forecast_description(cfg, w):
    """Summary from the models that fired, the spread of all models with data, links."""
    hit = [w["stats"][m] for m in w["models_hit"] if m in w["stats"]]
    lines = []
    if hit:
        gusts = [s["gust"] for s in hit if s.get("gust") is not None]
        lines.append(wind_summary(mean_dir([s.get("dir") for s in hit]), sum(s["avg"] for s in hit) / len(hit),
                                  max(gusts) if gusts else None))
    count = f"{len(w['models_hit'])} מתוך {w['models_avail']} מודלים"
    avgs = [s["avg"] for s in w["stats"].values()]
    if len(avgs) > 1:
        lines.append(f"טווח בין המודלים {min(avgs):.0f}–{max(avgs):.0f} · {count}")
    else:
        lines.append(count)
    lines += link_lines(cfg)
    lines.append(AUTO_NOTE)
    return "\n".join(lines)


def kite_forecast_body(cfg, w):
    tz = cfg["timezone"]
    return {
        "summary": cfg["titles"]["kite_forecast"],
        "description": kite_forecast_description(cfg, w),
        "location": cfg["location"]["name"],
        "start": {"dateTime": w["start"].isoformat(), "timeZone": tz},
        "end": {"dateTime": w["end"].isoformat(), "timeZone": tz},
        "transparency": "transparent",
        "status": cfg["event_status"],
        "colorId": COLORS["kite_forecast"],
        "reminders": {"useDefault": False},
        "extendedProperties": {"private": {"seaCal": "1", "kind": "kite_forecast", "date": w["date"].isoformat()}},
    }


def event_body(cfg, w):
    if w["kind"] == "kite_forecast":
        return kite_forecast_body(cfg, w)
    tz = cfg["timezone"]
    return {
        "summary": event_title(cfg, w),
        "description": event_description(cfg, w),
        "location": cfg["location"]["name"],
        "start": {"dateTime": w["start"].isoformat(), "timeZone": tz},
        "end": {"dateTime": w["end"].isoformat(), "timeZone": tz},
        "transparency": "transparent",
        "status": cfg["event_status"],
        "colorId": COLORS[w["kind"]],
        "reminders": {"useDefault": False},
        "extendedProperties": {"private": {"seaCal": "1", "kind": w["kind"], "date": w["date"].isoformat()}},
    }


# --------------------------------------------------------------------------- Google Calendar

class GoogleAuth:
    """Access token from the saved refresh token (shared by Calendar and Gmail)."""

    def __init__(self):
        self._access = None
        self._exp = 0

    def _client(self):
        with open(CLIENT_PATH, encoding="utf-8") as f:
            raw = json.load(f)
        return raw.get("installed") or raw.get("web")

    def token(self):
        if self._access and time.time() < self._exp - 60:
            return self._access
        if not os.path.exists(TOKEN_PATH):
            raise RuntimeError("not signed in - run: python3 sea_calendar.py auth")
        with open(TOKEN_PATH, encoding="utf-8") as f:
            tok = json.load(f)
        c = self._client()
        body = urllib.parse.urlencode({
            "client_id": c["client_id"], "client_secret": c["client_secret"],
            "refresh_token": tok["refresh_token"], "grant_type": "refresh_token"}).encode()
        try:
            r = http_json(TOKEN_URI, data=body, method="POST",
                          headers={"Content-Type": "application/x-www-form-urlencoded"})
        except RuntimeError as e:
            if "invalid_grant" in str(e):
                raise RuntimeError("Google sign-in expired - run: python3 sea_calendar.py auth "
                                   "(if this repeats every week, publish the OAuth app, see references/google-setup.md)")
            raise
        self._access = r["access_token"]
        self._exp = time.time() + int(r.get("expires_in", 3600))
        return self._access


class GCal:
    def __init__(self):
        self.auth = GoogleAuth()

    def _req(self, method, path, params=None, body=None):
        url = CAL_API + path
        if params:
            url += "?" + urllib.parse.urlencode(params, doseq=True)
        data = json.dumps(body).encode() if body is not None else None
        return http_json(url, method=method, data=data, headers={
            "Authorization": "Bearer " + self.auth.token(), "Content-Type": "application/json"})

    def ensure_calendar(self, cfg, state):
        c = cfg["calendar"]
        if c.get("calendar_id"):
            return c["calendar_id"]
        if state.get("calendar_id"):
            return state["calendar_id"]
        name = c["calendar_name"]
        token = None
        while True:
            r = self._req("GET", "/users/me/calendarList", {"pageToken": token} if token else None)
            for item in r.get("items", []):
                if item.get("summary") == name and item.get("accessRole") == "owner":
                    state["calendar_id"] = item["id"]
                    return item["id"]
            token = r.get("nextPageToken")
            if not token:
                break
        created = self._req("POST", "/calendars", body={"summary": name, "timeZone": cfg["timezone"]})
        state["calendar_id"] = created["id"]
        log(f"created calendar '{name}'")
        return created["id"]

    def list_managed(self, cal_id, tmin, tmax):
        out, token = [], None
        while True:
            p = {"privateExtendedProperty": "seaCal=1", "timeMin": tmin.isoformat(),
                 "timeMax": tmax.isoformat(), "singleEvents": "true", "maxResults": 250}
            if token:
                p["pageToken"] = token
            r = self._req("GET", f"/calendars/{urllib.parse.quote(cal_id)}/events", p)
            out.extend(r.get("items", []))
            token = r.get("nextPageToken")
            if not token:
                return out

    def insert(self, cal_id, body):
        return self._req("POST", f"/calendars/{urllib.parse.quote(cal_id)}/events", body=body)

    def patch(self, cal_id, event_id, body):
        return self._req("PATCH", f"/calendars/{urllib.parse.quote(cal_id)}/events/{event_id}", body=body)

    def delete(self, cal_id, event_id):
        return self._req("DELETE", f"/calendars/{urllib.parse.quote(cal_id)}/events/{event_id}")


class Gmail:
    """Read-only Gmail access: search and read messages."""

    def __init__(self, auth=None):
        self.auth = auth or GoogleAuth()

    def _req(self, path, params=None):
        url = GMAIL_API + path + ("?" + urllib.parse.urlencode(params) if params else "")
        try:
            return http_json(url, headers={"Authorization": "Bearer " + self.auth.token()})
        except RuntimeError as e:
            msg = str(e).lower()
            if "http 403" in msg and any(k in msg for k in ("insufficient", "service_disabled", "has not been used")):
                raise RuntimeError(GMAIL_ACCESS_HELP)
            raise

    def search(self, q):
        ids, token = [], None
        while True:
            p = {"q": q, "maxResults": 100}
            if token:
                p["pageToken"] = token
            r = self._req("/messages", p)
            ids.extend(m["id"] for m in r.get("messages", []))
            token = r.get("nextPageToken")
            if not token:
                return ids

    def get(self, msg_id):
        return self._req(f"/messages/{urllib.parse.quote(msg_id)}", {"format": "full"})


# --------------------------------------------------------------------------- sync

def ev_time(e, key):
    return dt.datetime.fromisoformat(e[key]["dateTime"])


def overlap(a_s, a_e, b_s, b_e):
    return max(dt.timedelta(0), min(a_e, b_e) - max(a_s, b_s))


def sync_calendar(cal, cal_id, cfg, state, windows, dates, now, dry_run=False, kinds=KIND_ORDER):
    """Make the managed events for `dates` match `windows`. Returns a list of change dicts.
    - events we did not create (no seaCal marker) are never touched
    - an event the user deleted is remembered and not recreated
    - events that already ended are left alone"""
    tz = ZoneInfo(cfg["timezone"])
    tmin = dt.datetime.combine(min(dates), dt.time(0), tz)
    tmax = dt.datetime.combine(max(dates) + dt.timedelta(days=1), dt.time(0), tz)
    existing = cal.list_managed(cal_id, tmin, tmax)
    live_ids = {e["id"] for e in existing}
    date_set = {d.isoformat() for d in dates}

    # detect user deletions: we created it, it is in range, it is gone
    for eid, sig in list(state["created"].items()):
        day = sig.split("|")[0]
        if day in date_set and eid not in live_ids:
            if sig not in state["dismissed"]:
                state["dismissed"].append(sig)
            del state["created"][eid]

    changes = []
    for d in dates:
        for kind in kinds:
            sig = f"{d.isoformat()}|{kind}"
            want = [w for w in windows if w["date"] == d and w["kind"] == kind]
            have = [e for e in existing
                    if e.get("extendedProperties", {}).get("private", {}).get("date") == d.isoformat()
                    and e.get("extendedProperties", {}).get("private", {}).get("kind") == kind]
            used = set()
            for w in want:
                best, best_ov = None, dt.timedelta(0)
                for e in have:
                    if e["id"] in used:
                        continue
                    ov = overlap(w["start"], w["end"], ev_time(e, "start"), ev_time(e, "end"))
                    if ov > best_ov:
                        best, best_ov = e, ov
                body = event_body(cfg, w)
                if best:
                    used.add(best["id"])
                    moved = (ev_time(best, "start") != w["start"] or ev_time(best, "end") != w["end"])
                    retitled = best.get("summary") != body["summary"]
                    redescribed = any(best.get(k) != body.get(k) for k in ("description", "location"))
                    if moved or retitled or redescribed:
                        if not dry_run:
                            cal.patch(cal_id, best["id"], body)
                        changes.append({"type": "moved" if moved else ("level" if retitled else "details"),
                                        "kind": kind, "date": d, "window": w})
                else:
                    if sig in state["dismissed"] or w["end"] <= now:
                        continue
                    if not dry_run:
                        created = cal.insert(cal_id, body)
                        state["created"][created["id"]] = sig
                    changes.append({"type": "added", "kind": kind, "date": d, "window": w})
            for e in have:
                if e["id"] in used or ev_time(e, "end") <= now:
                    continue
                if not dry_run:
                    cal.delete(cal_id, e["id"])
                    state["created"].pop(e["id"], None)
                changes.append({"type": "removed", "kind": kind, "date": d, "event": e})

    # forget dismissals for days that are over
    today = now.date().isoformat()
    state["dismissed"] = [s for s in state["dismissed"] if s.split("|")[0] >= today]
    return changes


def describe_change(c):
    d = c["date"].strftime("%d/%m")
    kind = {"kite_alert": "קייט", "kite_forecast": "קייט (תחזית)"}.get(c.get("kind"), "שחייה")
    if c["type"] == "removed":
        e = c["event"]
        return f"{d} {kind}: בוטל החלון {ev_time(e, 'start').strftime('%H:%M')}-{ev_time(e, 'end').strftime('%H:%M')}"
    w = c["window"]
    span = f"{w['start'].strftime('%H:%M')}-{w['end'].strftime('%H:%M')}"
    verb = {"added": "נוסף", "moved": "עודכן", "level": "עודכנה רמת הוודאות", "details": "עודכנו פרטים"}[c["type"]]
    return f"{d} {kind}: {verb} {span}"


def notify(title, message):
    if sys.platform != "darwin":
        return
    esc = lambda s: s.replace("\\", "\\\\").replace('"', '\\"')
    subprocess.run(["osascript", "-e", f'display notification "{esc(message)}" with title "{esc(title)}"'],
                   check=False)


# --------------------------------------------------------------------------- kite alerts (email)

# Kite windows come from the "יש משהו?" email alerts (goupwind.co.il), read from Gmail.
HEBREW_WEEKDAYS = {"ראשון": 6, "שני": 0, "שלישי": 1, "רביעי": 2, "חמישי": 3, "שישי": 4, "שבת": 5}
ALERT_SUBJECT_RE = re.compile(r"^(יש רוח|עוד לא\s*[–—-]\s*אולי)\s*:\s*(.+?)\s+[–—-]\s+(היום|מחר|יום \S+)\s*$")
ALERT_LINK_RE = re.compile(r"^https://(www\.)?goupwind\.co\.il(/|$)")   # only the app's own links go in events
TIME_RANGE_RE = re.compile(r"(\d{1,2}:\d{2})\s*[–-]\s*(\d{1,2}:\d{2})")


def resolve_alert_date(day_word, dm, received):
    """The window's date. dm = (day, month) from the HTML wins; otherwise the day word is read relative to the
    date the alert arrived. A weekday name means the first such day after that date (the app says היום for today)."""
    if dm:
        d, m = dm
        try:
            out = dt.date(received.year, m, d)
        except ValueError:
            return None
        if out < received - dt.timedelta(days=180):
            out = dt.date(received.year + 1, m, d)
        return out
    if day_word == "היום":
        return received
    if day_word == "מחר":
        return received + dt.timedelta(days=1)
    if day_word.startswith("יום "):
        wd = HEBREW_WEEKDAYS.get(day_word[4:].strip())
        if wd is None:
            return None
        return received + dt.timedelta(days=(wd - received.weekday() - 1) % 7 + 1)
    return None


def html_to_text(s):
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", s or "")).split())


def parse_alert(msg, tz, sender_name):
    """One alert email -> Alert dict, or None if it is not a readable alert from the app."""
    if (msg.get("from_name") or "").strip() != sender_name:
        return None
    m = ALERT_SUBJECT_RE.match((msg.get("subject") or "").strip())
    if not m:
        return None
    level = "yes" if m.group(1) == "יש רוח" else "maybe"
    spot, day_word = m.group(2).strip(), m.group(3)
    text, html_text = msg.get("text") or "", html_to_text(msg.get("html"))
    tm = TIME_RANGE_RE.search(text) or TIME_RANGE_RE.search(html_text)
    if not tm:
        return None
    s_txt, e_txt = tm.group(1), tm.group(2)
    try:
        s_t = dt.datetime.strptime(s_txt, "%H:%M").time()
        e_t = dt.datetime.strptime(e_txt, "%H:%M").time()
    except ValueError:
        return None
    if e_t <= s_t:
        return None
    dmm = re.search(r"(\d{1,2})\.(\d{1,2})\s*·\s*" + re.escape(s_txt), html_text)
    date = resolve_alert_date(day_word, (int(dmm.group(1)), int(dmm.group(2))) if dmm else None,
                              msg["received"].astimezone(tz).date())
    if date is None:
        return None
    details, lines = [], text.splitlines()
    idx = next((i for i, line in enumerate(lines) if TIME_RANGE_RE.search(line)), None)
    if idx is not None:
        for line in lines[idx + 1:]:
            if not line.strip():
                break
            details.append(line.strip())
    link = next((u for u in re.findall(r"https?://\S+", text) if ALERT_LINK_RE.match(u)), None)
    return {"id": msg["id"], "level": level, "spot": spot, "date": date,
            "start": dt.datetime.combine(date, s_t, tz), "end": dt.datetime.combine(date, e_t, tz),
            "details": details, "link": link, "received": msg["received"]}


def wanted_kite_alerts(alerts, now, horizon_days):
    """The windows to show, from all recent alerts, applied oldest first:
    - a "yes" removes earlier "maybe" alerts for the same spot and date
    - a newer alert replaces an earlier one of the same level, spot and date whose hours overlap
    Then only windows that have not ended, fall within today .. today+horizon_days, and lie at most horizon_days
    after the alert arrived (the app's reach; anything further is a misread date) are kept."""
    seen, unique = set(), []
    for a in alerts:
        if a["id"] not in seen:
            seen.add(a["id"])
            unique.append(a)
    kept = []
    for a in sorted(unique, key=lambda a: a["received"]):
        def same(k):
            return k["spot"] == a["spot"] and k["date"] == a["date"]
        if a["level"] == "yes":
            kept = [k for k in kept if not (same(k) and k["level"] == "maybe")]
        kept = [k for k in kept if not (same(k) and k["level"] == a["level"]
                                        and overlap(k["start"], k["end"], a["start"], a["end"]))]
        kept.append(a)
    today = now.date()
    last = today + dt.timedelta(days=horizon_days)
    def in_reach(k):
        return 0 <= (k["date"] - k["received"].astimezone(now.tzinfo).date()).days <= horizon_days
    return sorted((k for k in kept if k["end"] > now and today <= k["date"] <= last and in_reach(k)),
                  key=lambda k: k["start"])


AUTO_NOTE = "נוצר ומתעדכן אוטומטית (sea-calendar)."


ALERT_AVG_RE = re.compile(r"(\d+(?:\.\d+)?)\s*קשר בממוצע")
ALERT_GUST_RE = re.compile(r"משבים עד\s*(\d+(?:\.\d+)?)")
ALERT_DEG_RE = re.compile(r"\((\d{1,3})°\)")
ALERT_DIR_RE = re.compile(r"כיוון\s+([^,(]+?)\s*(?:\(|,|$)")


def alert_summary(line):
    """The app's wind line -> "דרום-מערבית, 18 גאסט 23", or None if it does not read as one."""
    avg = ALERT_AVG_RE.search(line)
    if not avg:
        return None
    gust, deg, word = ALERT_GUST_RE.search(line), ALERT_DEG_RE.search(line), ALERT_DIR_RE.search(line)
    d = int(deg.group(1)) if deg else (word.group(1).strip() if word else None)
    return wind_summary(d, float(avg.group(1)), float(gust.group(1)) if gust else None)


def kite_alert_description(a):
    """The first wind line from the email becomes the short summary; other lines (range, confidence) stay."""
    lines = list(a["details"])
    for i, line in enumerate(lines):
        summary = alert_summary(line)
        if summary:
            lines = [summary] + lines[:i] + lines[i + 1:]
            break
    if a["link"]:
        lines.append(a["link"])
    lines.append(AUTO_NOTE)
    return "\n".join(lines)


def kite_event_body(cfg, a):
    key = "kite_" + a["level"]
    tz = cfg["timezone"]
    return {
        "summary": cfg["titles"][key],
        "description": kite_alert_description(a),
        "location": a["spot"],
        "start": {"dateTime": a["start"].isoformat(), "timeZone": tz},
        "end": {"dateTime": a["end"].isoformat(), "timeZone": tz},
        "transparency": "transparent",
        "status": cfg["event_status"],
        "colorId": COLORS[key],
        "reminders": {"useDefault": False},
        "extendedProperties": {"private": {"seaCal": "1", "kind": "kite_alert", "level": a["level"],
                                           "date": a["date"].isoformat(), "alertId": a["id"]}},
    }


def sync_kite_alerts(cal, cal_id, cfg, state, wanted, now, horizon_days, dry_run=False):
    """Make the kite_alert events from today .. today+horizon_days match `wanted` (one event per alert).
    Never touches other kinds. An event the user deleted is not recreated from the same alert; events that
    already ended are left alone. Returns change dicts like sync_calendar."""
    created = state.setdefault("kite_created", {})
    dismissed = state.setdefault("kite_dismissed", [])
    today = now.date()
    tmin = dt.datetime.combine(today, dt.time(0), now.tzinfo)
    tmax = dt.datetime.combine(today + dt.timedelta(days=horizon_days + 1), dt.time(0), now.tzinfo)
    existing = [e for e in cal.list_managed(cal_id, tmin, tmax)
                if e.get("extendedProperties", {}).get("private", {}).get("kind") == "kite_alert"]
    live_ids = {e["id"] for e in existing}
    first, last = today.isoformat(), (today + dt.timedelta(days=horizon_days)).isoformat()

    if not dry_run:
        for eid, sig in list(created.items()):
            if first <= sig.split("|")[1] <= last and eid not in live_ids:
                if sig not in dismissed:
                    dismissed.append(sig)
                del created[eid]

    by_alert = {e["extendedProperties"]["private"].get("alertId"): e for e in existing}
    changes, wanted_ids = [], {a["id"] for a in wanted}
    for a in wanted:
        body, sig = kite_event_body(cfg, a), f"{a['id']}|{a['date'].isoformat()}"
        e = by_alert.get(a["id"])
        if e:
            moved = ev_time(e, "start") != a["start"] or ev_time(e, "end") != a["end"]
            if moved or any(e.get(k) != body[k] for k in ("summary", "description", "location")):
                if not dry_run:
                    cal.patch(cal_id, e["id"], body)
                changes.append({"type": "moved" if moved else "details", "kind": "kite_alert",
                                "date": a["date"], "window": a})
        elif sig not in dismissed and a["end"] > now:
            if not dry_run:
                created[cal.insert(cal_id, body)["id"]] = sig
            changes.append({"type": "added", "kind": "kite_alert", "date": a["date"], "window": a})
    for e in existing:
        if e["extendedProperties"]["private"].get("alertId") in wanted_ids or ev_time(e, "end") <= now:
            continue
        if not dry_run:
            cal.delete(cal_id, e["id"])
            created.pop(e["id"], None)
        changes.append({"type": "removed", "kind": "kite_alert",
                        "date": dt.date.fromisoformat(e["extendedProperties"]["private"]["date"]), "event": e})
    if not dry_run:
        state["kite_dismissed"] = [x for x in dismissed if x.split("|")[1] >= first]
    return changes


def _decode_header(v):
    try:
        return str(email.header.make_header(email.header.decode_header(v or "")))
    except (UnicodeDecodeError, LookupError, email.errors.HeaderParseError):
        return v or ""


def gmail_message_to_input(raw, tz):
    """A Gmail API message (format=full) -> MailMessage dict."""
    payload = raw.get("payload", {})
    headers = {h["name"].lower(): _decode_header(h.get("value")) for h in payload.get("headers", [])}
    bodies = {}

    def walk(part):
        mime = part.get("mimeType", "")
        data = part.get("body", {}).get("data")
        if mime in ("text/plain", "text/html") and data and mime not in bodies:
            ctype = next((h.get("value", "") for h in part.get("headers", []) if h["name"].lower() == "content-type"), "")
            cs = re.search(r'charset="?([\w-]+)', ctype)
            raw_bytes = base64.urlsafe_b64decode(data + "=" * (-len(data) % 4))
            try:
                bodies[mime] = raw_bytes.decode(cs.group(1) if cs else "utf-8", errors="replace")
            except LookupError:
                bodies[mime] = raw_bytes.decode("utf-8", errors="replace")
        for sub in part.get("parts", []) or []:
            walk(sub)

    walk(payload)
    return {"id": raw["id"],
            "received": dt.datetime.fromtimestamp(int(raw["internalDate"]) / 1000, tz),
            "from_name": email.utils.parseaddr(headers.get("from", ""))[0],
            "subject": headers.get("subject", ""),
            "text": bodies.get("text/plain", ""), "html": bodies.get("text/html", "")}


def fetch_alerts(cfg, now):
    """All readable alerts from the last lookback_days in Gmail."""
    ka, tz = cfg["kite_alerts"], ZoneInfo(cfg["timezone"])
    gm = Gmail()
    out = []
    for mid in gm.search(f'{ka["query"]} newer_than:{ka["lookback_days"]}d'):
        msg = gmail_message_to_input(gm.get(mid), tz)
        a = parse_alert(msg, tz, ka["sender_name"])
        if a:
            out.append(a)
        elif msg["from_name"].strip() == ka["sender_name"]:
            log(f"kite alert skipped (could not read): {msg['subject']}")
    return out


def kite_alerts_fetch(cfg, now):
    """(alerts read, alerts to show) from Gmail; (None, None) when turned off or on failure (a warning only: the
    swim sync must not depend on Gmail)."""
    ka = cfg["kite_alerts"]
    if not ka.get("enabled"):
        return None, None
    try:
        alerts = fetch_alerts(cfg, now)
        return alerts, wanted_kite_alerts(alerts, now, ka["horizon_days"])
    except Exception as e:
        log(f"warning: kite alerts skipped: {e}")
        return None, None


def resolve_kite_priority(wanted, windows, yes_days=(), forecast_days=()):
    """One kite source per day (user, 2026-12-19): יש רוח > תחזית > אולי, for the whole day and any spot.
    wanted (app alerts) or windows (forecast windows) is None when that source is off or failed; then the days it
    already has in the calendar (yes_days / forecast_days) stand in for it. Returns the filtered (wanted, windows)."""
    yes = set(yes_days) | {a["date"] for a in wanted or [] if a["level"] == "yes"}
    if windows is not None:
        windows = [w for w in windows if w["date"] not in yes]
    forecast = set(forecast_days) | {w["date"] for w in windows or []}
    if wanted is not None:
        wanted = [a for a in wanted if a["level"] == "yes" or (a["date"] not in yes and a["date"] not in forecast)]
    return wanted, windows


def kite_days_in_calendar(cal, cal_id, now, horizon_days, kind, level=None):
    """Days with a kite event of this kind (and level) that has not ended, today .. today+horizon_days."""
    tmin = dt.datetime.combine(now.date(), dt.time(0), now.tzinfo)
    out = set()
    for e in cal.list_managed(cal_id, tmin, tmin + dt.timedelta(days=horizon_days + 1)):
        p = e.get("extendedProperties", {}).get("private", {})
        if p.get("kind") == kind and (level is None or p.get("level") == level) and ev_time(e, "end") > now:
            out.add(dt.date.fromisoformat(p["date"]))
    return out


def kite_steps(cfg, cal, cal_id, state, now, dry_run):
    """Both kite sources, then one kite event source per day (resolve_kite_priority), then the calendar.
    Returns (changes, alerts read, the forecast fetched or None, the forecast windows before priority) - the
    last two go to the history as the rule's own decision."""
    ka, kfc = cfg["kite_alerts"], cfg["kite_forecast"]
    alerts, wanted = kite_alerts_fetch(cfg, now)
    kf, windows = kite_forecast_fetch(cfg, now)
    horizon = max(ka["horizon_days"], kfc["horizon_days"])
    yes_days, forecast_days = set(), set()
    try:
        if wanted is None and ka.get("enabled"):
            yes_days = kite_days_in_calendar(cal, cal_id, now, horizon, "kite_alert", "yes")
        if windows is None and kfc.get("enabled"):
            forecast_days = kite_days_in_calendar(cal, cal_id, now, horizon, "kite_forecast")
    except Exception as e:
        log(f"warning: could not read kite events: {e}")
    shown_alerts, shown_windows = resolve_kite_priority(wanted, windows, yes_days, forecast_days)
    changes = []
    if shown_alerts is not None:
        try:
            changes += sync_kite_alerts(cal, cal_id, cfg, state, shown_alerts, now, ka["horizon_days"],
                                        dry_run=dry_run)
        except Exception as e:
            log(f"warning: kite alerts skipped: {e}")
    if shown_windows is not None:
        try:
            changes += sync_calendar(cal, cal_id, cfg, state, shown_windows, kite_forecast_dates(cfg, now.date()),
                                     now, dry_run=dry_run, kinds=("kite_forecast",))
        except Exception as e:
            log(f"warning: kite forecast skipped: {e}")
    return changes, alerts or [], kf, windows or []


# --------------------------------------------------------------------------- forecast history (SQLite)

HISTORY_SCHEMA = """
CREATE TABLE IF NOT EXISTS forecast (run_at TEXT, model TEXT, valid_at TEXT, lead_days INTEGER,
    wind_kn REAL, gust_kn REAL, dir_deg REAL, PRIMARY KEY (run_at, model, valid_at));
CREATE TABLE IF NOT EXISTS fired (run_at TEXT, date TEXT, start TEXT, end_ TEXT, models TEXT);
CREATE TABLE IF NOT EXISTS kite_day (date TEXT, source TEXT, level TEXT, spot TEXT,
    PRIMARY KEY (date, source, level, spot));
CREATE INDEX IF NOT EXISTS forecast_valid ON forecast (valid_at);
"""


def history_open(path):
    conn = sqlite3.connect(path)
    conn.executescript(HISTORY_SCHEMA)
    return conn


def record_history(conn, cfg, now, kf, windows, alerts):
    """One run's model numbers (daylight hours only), the forecast kite windows it decided on, and the app's alert
    days. Rows from runs older than history_days are deleted. One transaction."""
    run_at, today = now.isoformat(), now.date()
    rows = []
    for m, hours in (kf or {}).get("models", {}).items():
        for h, v in hours.items():
            sun = kf["sun"].get(h.date())
            if not sun:
                continue
            start = sun[0] + dt.timedelta(minutes=cfg["daylight"]["start_offset_min"])
            end = sun[1] + dt.timedelta(minutes=cfg["daylight"]["end_offset_min"])
            if h + HOUR > start and h < end:
                rows.append((run_at, m, h.isoformat(), (h.date() - today).days, v["kn"], v.get("gust"), v.get("dir")))
    cutoff = (now - dt.timedelta(days=cfg["kite_forecast"]["history_days"])).isoformat()
    with conn:
        conn.executemany("INSERT OR REPLACE INTO forecast VALUES (?, ?, ?, ?, ?, ?, ?)", rows)
        conn.executemany("INSERT INTO fired VALUES (?, ?, ?, ?, ?)",
                         [(run_at, w["date"].isoformat(), w["start"].isoformat(), w["end"].isoformat(),
                           ",".join(w["models_hit"])) for w in windows])
        conn.executemany("INSERT OR IGNORE INTO kite_day VALUES (?, 'app', ?, ?)",
                         [(a["date"].isoformat(), a["level"], a["spot"]) for a in alerts])
        conn.execute("DELETE FROM forecast WHERE run_at < ?", (cutoff,))
        conn.execute("DELETE FROM fired WHERE run_at < ?", (cutoff,))


def history_step(cfg, now, kf, windows, alerts):
    """Record the run in HISTORY_PATH. A failure is a warning only."""
    if not cfg["kite_forecast"].get("history"):
        return
    try:
        conn = history_open(HISTORY_PATH)
        try:
            record_history(conn, cfg, now, kf, windows, alerts)
        finally:
            conn.close()
    except Exception as e:
        log(f"warning: forecast history skipped: {e}")


def kite_forecast_dates(cfg, today):
    return [today + dt.timedelta(days=i) for i in range(cfg["kite_forecast"]["horizon_days"] + 1)]


def kite_forecast_fetch(cfg, now):
    """(forecast, windows) from the models, today .. today+horizon_days; (None, None) when turned off or on
    failure (a warning only)."""
    if not cfg["kite_forecast"].get("enabled"):
        return None, None
    try:
        kf = fetch_kite_forecast(cfg, now.tzinfo)
        return kf, kite_forecast_windows(cfg, kf, kite_forecast_dates(cfg, now.date()), now.date())
    except Exception as e:
        log(f"warning: kite forecast skipped: {e}")
        return None, None


def print_kite_check(alerts, wanted):
    def line(a):
        return f"{a['spot']} {a['date'].strftime('%d/%m')} {a['start'].strftime('%H:%M')}-{a['end'].strftime('%H:%M')}"
    level = {"yes": "יש רוח", "maybe": "אולי"}
    print("\nהתראות קייט מ-Gmail")
    if not alerts:
        print("  אין התראות")
    for a in sorted(alerts, key=lambda a: a["received"]):
        print(f"  {a['received'].strftime('%d/%m %H:%M')}  {level[a['level']]:7} {line(a)}")
    print("ייכנסו ליומן")
    if not wanted:
        print("  אין")
    for a in wanted:
        print(f"  {level[a['level']]:7} {line(a)}")


# --------------------------------------------------------------------------- commands

def dates_for_mode(cfg, mode, today):
    if mode == "week":
        return [today + dt.timedelta(days=i) for i in range(cfg["horizon_days"])]
    if mode == "today":
        return [today]
    if mode == "tomorrow":
        return [today + dt.timedelta(days=1)]
    raise ValueError(mode)


def print_check(cfg, data, windows, dates, hourly=False):
    for w in data["warnings"]:
        print("!", w)
    lv = {"agree": "כל המקורות מסכימים", "single": "", "partial": "מקור אחד בלבד"}
    for d in dates:
        day = [w for w in windows if w["date"] == d]
        print(f"\n{d.strftime('%a %d/%m')}")
        if d in data["sun"]:
            s, e = data["sun"][d]
            print(f"  אור: {s.strftime('%H:%M')} - {e.strftime('%H:%M')} (שקיעה)")
        if not day:
            print("  אין חלון מתאים")
        for w in day:
            print(f"  {'שחייה':6} {w['start'].strftime('%H:%M')}-{w['end'].strftime('%H:%M')}  {lv[w['level']]}")
            for line in fmt_stats(w):
                print("         " + line)
        if hourly and d in data["sun"]:
            s, e = data["sun"][d]
            h = s.replace(minute=0, second=0, microsecond=0)
            while h < e:
                parts = [f"{n}:{data['wind'][n][h]['kn']:.0f}kn" for n in data["wind"] if h in data["wind"][n]]
                wv = data["waves"].get(h, {}).get("m")
                lvl = hour_levels(cfg, data, h)
                print(f"    {h.strftime('%H:%M')}  {'  '.join(parts)}  גל {wv if wv is None else format(wv, '.1f')}  "
                      f"שחייה={lvl['swim'] or '-'}")
                h += HOUR


def print_kite_forecast_check(cfg, kf, dates, today, hourly=False, hidden_days=()):
    """hidden_days: days a יש רוח alert wins (one kite source per day), so the window won't be in the calendar."""
    k = cfg["kite_forecast"]
    windows = kite_forecast_windows(cfg, kf, dates, today)
    print(f"\nקייט (תחזית): לפחות {k['min_models']} מודלים עם {k['min_wind_kn']} קשר ומעלה")
    if not windows:
        print("  אין חלון")
    for w in windows:
        hit = ", ".join(MODEL_LABELS.get(m, m) for m in w["models_hit"])
        hidden = "  – לא ייכנס ליומן: יש רוח באותו יום" if w["date"] in hidden_days else ""
        print(f"  {w['date'].strftime('%a %d/%m')}  קייט (תחזית)  {w['start'].strftime('%H:%M')}-"
              f"{w['end'].strftime('%H:%M')}  {hit}  ({w['lead_days']} ימים מראש){hidden}")
    if not hourly:
        return
    names = list(kf["models"])
    for d in dates:
        if d not in kf["sun"]:
            continue
        print(f"\n  {d.strftime('%a %d/%m')}  " + "  ".join(f"{MODEL_LABELS.get(m, m):>12}" for m in names))
        s, e = kf["sun"][d]
        h = s.replace(minute=0, second=0, microsecond=0)
        while h < e:
            cells = []
            for m in names:
                v = kf["models"][m].get(h)
                cells.append(f"{v['kn']:>12.1f}" if v and v.get("kn") is not None else f"{'-':>12}")
            print(f"    {h.strftime('%H:%M')}  " + "  ".join(cells))
            h += HOUR


def cmd_check(args):
    cfg = load_config()
    tz = ZoneInfo(cfg["timezone"])
    today = dt.datetime.now(tz).date()
    n = args.days or cfg["horizon_days"]
    dates = [today + dt.timedelta(days=i) for i in range(n)]
    data = fetch_all(cfg)
    print_check(cfg, data, evaluate(cfg, data, dates), dates, hourly=args.hourly)
    now = dt.datetime.now(tz)
    kf = windows = alerts = wanted = None
    if cfg["kite_forecast"].get("enabled"):
        try:
            kf = fetch_kite_forecast(cfg, tz)
            windows = kite_forecast_windows(cfg, kf, kite_forecast_dates(cfg, today), today)
        except Exception as e:
            print(f"! kite forecast: {e}")
    ka = cfg["kite_alerts"]
    if ka.get("enabled"):
        try:
            alerts = fetch_alerts(cfg, now)
            wanted = wanted_kite_alerts(alerts, now, ka["horizon_days"])
        except Exception as e:
            print(f"! kite alerts: {e}")
    shown_alerts, shown_windows = resolve_kite_priority(wanted, windows)   # one kite source per day
    if kf is not None:
        hidden = {w["date"] for w in windows} - {w["date"] for w in shown_windows}
        print_kite_forecast_check(cfg, kf, kite_forecast_dates(cfg, today), today, hourly=args.hourly,
                                  hidden_days=hidden)
    if alerts is not None:
        print_kite_check(alerts, shown_alerts)


def should_run(now, only_hour=None, only_weekday=None):
    """Gate for hourly cron: weekday uses 0 = Sunday, like launchd."""
    if only_hour is not None and now.hour != only_hour:
        return False
    if only_weekday is not None and (now.weekday() + 1) % 7 != only_weekday:
        return False
    return True


def is_scheduled(args):
    """A run started by the schedule: cron passes --only-hour, launchd passes --scheduled.
    Manual runs (no flags) start at once."""
    return getattr(args, "only_hour", None) is not None or getattr(args, "scheduled", False)


def random_delay(window):
    """Seconds to wait before a scheduled sync, uniform within [min, max] minutes, so the run does not hit
    the forecast servers at the busy round hour. None or empty means no wait."""
    if not window:
        return 0
    lo, hi = sorted(max(0, int(m)) for m in window)
    return random.randint(lo * 60, hi * 60)


def write_status(status):
    tmp = STATUS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(status, f, ensure_ascii=False, indent=2)
    os.replace(tmp, STATUS_PATH)


def cmd_sync(args):
    """Writes status.json only for runs that really happen: not when gated by --only-hour/--only-weekday
    (cron fires hourly) and not for --dry-run, so a missed scheduled run shows up as a stale lastRun."""
    cfg = load_config()
    tz = ZoneInfo(cfg["timezone"])
    now = dt.datetime.now(tz)
    if not should_run(now, args.only_hour, args.only_weekday):
        return
    if args.dry_run:
        return run_sync(args, cfg, now)
    delay = random_delay(cfg["schedule"][args.mode].get("random_delay_minutes")) if is_scheduled(args) else 0
    if delay:
        log(f"waiting {delay // 60} min {delay % 60} s before syncing (random start)")
        time.sleep(delay)
        now = dt.datetime.now(tz)
    status = {"lastRun": now.isoformat(), "ok": False, "nextSwimWindow": None, "eventsThisWeek": 0,
              "nextKiteWindow": None, "kiteEventsThisWeek": 0}
    try:
        status.update(run_sync(args, cfg, now), ok=True)
    finally:
        write_status(status)


def run_sync(args, cfg, now):
    """One sync. Returns the status fields: next swim window computed this run that has not ended,
    the number of swim events in the calendar from today through +6 days, and the same two for kite, read from the
    kite events in the calendar (so a kite event the user deleted is not reported)."""
    tz = now.tzinfo
    dates = dates_for_mode(cfg, args.mode, now.date())
    try:
        data, swim_error = fetch_all(cfg), None
    except Exception as e:   # the kite steps below still run; the run fails at the end
        data, swim_error = None, e
        log(f"error: swim forecast failed: {e}")
    windows = []
    if data:
        for w in data["warnings"]:
            log("warning: " + w)
        windows = evaluate(cfg, data, dates)
    state = load_state()
    cal = GCal()
    cal_id = cal.ensure_calendar(cfg, state)
    changes = []
    if data:
        changes += sync_calendar(cal, cal_id, cfg, state, windows, dates, now, dry_run=args.dry_run)
    kite_changes, alerts, kf, kite_windows = kite_steps(cfg, cal, cal_id, state, now, args.dry_run)
    changes += kite_changes
    if not args.dry_run:
        save_state(state)
        history_step(cfg, now, kf, kite_windows, alerts)
    if swim_error:
        for line in (describe_change(c) for c in changes):
            log(("[dry-run] " if args.dry_run else "") + line)
        raise RuntimeError(f"forecast failed: {swim_error}") from swim_error
    upcoming = [w for w in windows if w["kind"] == "swim" and w["end"] > now]
    nxt = min(upcoming, key=lambda w: w["start"], default=None)
    week_start = dt.datetime.combine(now.date(), dt.time(0), tz)
    in_week = cal.list_managed(cal_id, week_start, week_start + dt.timedelta(days=7))

    def private(e):
        return e.get("extendedProperties", {}).get("private", {})
    kite = [e for e in in_week if private(e).get("kind") == "kite_alert"]
    next_kite = min((e for e in kite if ev_time(e, "end") > now), key=lambda e: ev_time(e, "start"), default=None)
    result = {"nextSwimWindow": nxt and {"start": nxt["start"].isoformat(), "end": nxt["end"].isoformat()},
              "eventsThisWeek": sum(1 for e in in_week if private(e).get("kind") == "swim"),
              "nextKiteWindow": next_kite and {"start": ev_time(next_kite, "start").isoformat(),
                                               "end": ev_time(next_kite, "end").isoformat(),
                                               "level": "yes" if private(next_kite).get("level") == "yes" else "maybe"},
              "kiteEventsThisWeek": len(kite)}
    prefix = "[dry-run] " if args.dry_run else ""
    if not changes:
        log(f"{prefix}{args.mode}: no changes ({len(windows)} windows)")
        return result
    lines = [describe_change(c) for c in changes]
    for line in lines:
        log(prefix + line)
    significant = [describe_change(c) for c in changes if c["type"] != "details"]
    if cfg["notify"] and significant and not args.dry_run:
        notify("תחזית ים עודכנה", "\n".join(significant[:4]))
    return result


def update_tune_repo():
    """Bring TUNE_REPO to the latest main. Without GitHub, the copy from last time is used."""
    git = ["git", "-C", TUNE_REPO]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
    if not os.path.isdir(os.path.join(TUNE_REPO, ".git")):
        steps = [["git", "clone", "-q", "--depth", "1", "--branch", "main", REPO_URL, TUNE_REPO]]
    else:
        steps = [git + ["fetch", "-q", "--depth", "1", "origin", "main"], git + ["reset", "-q", "--hard", "FETCH_HEAD"]]
    for cmd in steps:
        r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=300)
        if r.returncode:
            msg = f"could not update the tuning tool: {r.stderr.strip()}"
            if len(steps) == 1:
                raise RuntimeError(msg)
            log(f"warning: {msg}; using the copy from last time")
            return


def cmd_tune(args):
    """The evening kite tuning. Only reads the forecasts, the measured wind and the reports: no calendar, no
    status.json (that is sync's), no settings change."""
    cfg = load_config()
    if not should_run(dt.datetime.now(ZoneInfo(cfg["timezone"])), args.only_hour):
        return
    update_tune_repo()
    r = subprocess.run([sys.executable, os.path.join(TUNE_REPO, "scripts", "tune_kite.py"), "--evening"], timeout=3600)
    if r.returncode:
        raise RuntimeError("evening kite tuning did not finish (details above)")


def cmd_init(_args):
    os.makedirs(LOG_DIR, exist_ok=True)
    target = os.path.join(HOME, "sea_calendar.py")
    if os.path.abspath(__file__) != target:
        shutil.copy(os.path.abspath(__file__), target)
    os.chmod(target, 0o755)
    if not os.path.exists(CONFIG_PATH):
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(DEFAULT_CONFIG, f, ensure_ascii=False, indent=2)
        print(f"wrote {CONFIG_PATH}")
    print(f"script copy: {target}")
    print(f"next: put the Google OAuth file at {CLIENT_PATH}, then run: python3 {target} auth")


def cmd_auth(_args):
    if not os.path.exists(CLIENT_PATH):
        sys.exit(f"missing {CLIENT_PATH} - see references/google-setup.md")
    with open(CLIENT_PATH, encoding="utf-8") as f:
        raw = json.load(f)
    c = raw.get("installed") or raw.get("web")
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    redirect = f"http://127.0.0.1:{port}"
    nonce = secrets.token_urlsafe(16)
    result = {}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if q.get("state", [None])[0] == nonce and "code" in q:
                result["code"] = q["code"][0]
                msg = "Signed in. You can close this tab."
            else:
                result["error"] = q.get("error", ["bad request"])[0]
                msg = "Sign-in failed. Go back to the terminal."
            self.send_response(200)
            self.send_header("Content-Type", "text/plain; charset=utf-8")
            self.end_headers()
            self.wfile.write(msg.encode())

        def log_message(self, *a):
            pass

    srv = http.server.HTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=srv.handle_request, daemon=True).start()
    url = AUTH_URI + "?" + urllib.parse.urlencode({
        "client_id": c["client_id"], "redirect_uri": redirect, "response_type": "code",
        "scope": GOOGLE_SCOPE, "access_type": "offline", "prompt": "consent", "state": nonce})
    print("opening browser for Google sign-in...\nif it does not open, visit:\n" + url)
    webbrowser.open(url)
    for _ in range(300):
        if result:
            break
        time.sleep(1)
    srv.server_close()
    if "code" not in result:
        sys.exit("sign-in did not complete: " + result.get("error", "timeout"))
    r = http_json(TOKEN_URI, method="POST", headers={"Content-Type": "application/x-www-form-urlencoded"},
                  data=urllib.parse.urlencode({
                      "code": result["code"], "client_id": c["client_id"], "client_secret": c["client_secret"],
                      "redirect_uri": redirect, "grant_type": "authorization_code"}).encode())
    if "refresh_token" not in r:
        sys.exit("Google did not return a refresh token; remove the app under myaccount.google.com/permissions and retry")
    os.makedirs(HOME, exist_ok=True)
    with open(TOKEN_PATH, "w", encoding="utf-8") as f:
        json.dump({"refresh_token": r["refresh_token"]}, f)
    os.chmod(TOKEN_PATH, 0o600)
    print("signed in; token saved")


LABELS = {"week": "com.seacal.week", "today": "com.seacal.today", "tomorrow": "com.seacal.tomorrow",
          "tune": "com.seacal.tune"}


def install_launchd():
    cfg = load_config()
    script = os.path.join(HOME, "sea_calendar.py")
    if not os.path.exists(script):
        sys.exit("run init first")
    agents = os.path.expanduser("~/Library/LaunchAgents")
    os.makedirs(agents, exist_ok=True)
    os.makedirs(LOG_DIR, exist_ok=True)
    uid = os.getuid()
    for mode, label in LABELS.items():
        if not cfg["schedule"].get(mode):
            continue
        run = ["tune"] if mode == "tune" else ["sync", "--mode", mode, "--scheduled"]
        when = {k: v for k, v in {"Weekday": cfg["schedule"][mode].get("weekday"),
                                  "Hour": cfg["schedule"][mode]["hour"],
                                  "Minute": cfg["schedule"][mode]["minute"]}.items() if v is not None}
        plist = {
            "Label": label,
            "ProgramArguments": [sys.executable, script, *run],
            "StartCalendarInterval": when,
            "StandardOutPath": os.path.join(LOG_DIR, f"{mode}.log"),
            "StandardErrorPath": os.path.join(LOG_DIR, f"{mode}.log"),
        }
        path = os.path.join(agents, label + ".plist")
        with open(path, "wb") as f:
            plistlib.dump(plist, f)
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", path], check=False, capture_output=True)
        r = subprocess.run(["launchctl", "bootstrap", f"gui/{uid}", path], capture_output=True, text=True)
        print(f"{mode}: {'installed' if r.returncode == 0 else 'FAILED ' + r.stderr.strip()}  ({when})")


CRON_BEGIN = "# >>> sea-calendar (managed block, do not edit) >>>"
CRON_END = "# <<< sea-calendar <<<"


def cron_block(cfg, script, py, log_dir):
    """Hourly cron lines. The script itself only acts at the configured local hour, so the server's
    timezone, cron's CRON_TZ support and Israel's clock change do not matter."""
    s = cfg["schedule"]

    def line(mode, sched, extra="", cmd=None):
        return (f"{sched['minute']} * * * * {shlex.quote(py)} {shlex.quote(script)} {cmd or 'sync --mode ' + mode} "
                f"--only-hour {sched['hour']}{extra} >> {shlex.quote(os.path.join(log_dir, mode + '.log'))} 2>&1")
    wk = s["week"]
    return "\n".join([
        CRON_BEGIN,
        f"# cron fires hourly; sea_calendar.py acts only at the local hour set in config ({cfg['timezone']})",
        line("week", wk, f" --only-weekday {wk.get('weekday', 0)}"),
        line("today", s["today"]),
        line("tomorrow", s["tomorrow"]),
        *([line("tune", s["tune"], cmd="tune")] if s.get("tune") else []),
        CRON_END]) + "\n"


def strip_cron_block(text):
    out, skipping = [], False
    for ln in text.splitlines():
        if ln.strip() == CRON_BEGIN:
            skipping = True
            continue
        if skipping:
            if ln.strip() == CRON_END:
                skipping = False
            continue
        out.append(ln)
    return "\n".join(out).rstrip("\n") + ("\n" if out else "")


def read_crontab():
    r = subprocess.run(["crontab", "-l"], capture_output=True, text=True)
    return r.stdout if r.returncode == 0 else ""


def write_crontab(text):
    r = subprocess.run(["crontab", "-"], input=text, text=True, capture_output=True)
    if r.returncode != 0:
        raise RuntimeError("crontab failed: " + r.stderr.strip())


def install_cron():
    if not shutil.which("crontab"):
        sys.exit("crontab not found; install cron (e.g. 'sudo apt install cron' or 'sudo dnf install cronie') and enable it")
    cfg = load_config()
    script = os.path.join(HOME, "sea_calendar.py")
    if not os.path.exists(script):
        sys.exit("run init first")
    os.makedirs(LOG_DIR, exist_ok=True)
    block = cron_block(cfg, script, sys.executable, LOG_DIR)
    base = strip_cron_block(read_crontab())
    write_crontab((base + "\n" if base else "") + block)
    print("cron installed:\n" + block)


def uninstall_cron():
    write_crontab(strip_cron_block(read_crontab()))
    print("removed sea-calendar cron block")


def cmd_install_schedule(_args):
    install_launchd() if sys.platform == "darwin" else install_cron()


def cmd_uninstall_schedule(_args):
    uninstall_launchd() if sys.platform == "darwin" else uninstall_cron()


def uninstall_launchd():
    uid = os.getuid()
    for label in LABELS.values():
        path = os.path.expanduser(f"~/Library/LaunchAgents/{label}.plist")
        subprocess.run(["launchctl", "bootout", f"gui/{uid}", path], check=False, capture_output=True)
        if os.path.exists(path):
            os.remove(path)
        print("removed", label)


def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init").set_defaults(fn=cmd_init)
    sub.add_parser("auth").set_defaults(fn=cmd_auth)
    c = sub.add_parser("check")
    c.add_argument("--days", type=int)
    c.add_argument("--hourly", action="store_true")
    c.set_defaults(fn=cmd_check)
    s = sub.add_parser("sync")
    s.add_argument("--mode", choices=["week", "today", "tomorrow"], required=True)
    s.add_argument("--dry-run", action="store_true")
    s.add_argument("--only-hour", type=int, help="run only when the local hour matches (used by cron)")
    s.add_argument("--only-weekday", type=int, help="run only on this weekday, 0 = Sunday (used by cron)")
    s.add_argument("--scheduled", action="store_true",
                   help="started by the schedule (used by launchd): apply schedule.<mode>.random_delay_minutes")
    s.set_defaults(fn=cmd_sync)
    t = sub.add_parser("tune")
    t.add_argument("--only-hour", type=int, help="run only when the local hour matches (used by cron)")
    t.set_defaults(fn=cmd_tune)
    sub.add_parser("install-schedule").set_defaults(fn=cmd_install_schedule)
    sub.add_parser("uninstall-schedule").set_defaults(fn=cmd_uninstall_schedule)
    args = p.parse_args(argv)
    try:
        args.fn(args)
    except Exception as e:
        log(f"ERROR: {e}")
        sys.exit(1)


if __name__ == "__main__":
    main()
