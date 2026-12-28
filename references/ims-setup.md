# IMS API key (measured wind for tuning the kite forecast)

`scripts/tune_kite.py` reads measured wind from the Israel Meteorological Service (IMS, השירות המטאורולוגי) stations
Hadera Port and Zikhron Ya'akov. That needs a free IMS API key. Source: https://ims.gov.il/he/ObservationDataAPI and
its PDFs (API explanation, curl/wget and Python examples, terms of use), read 2026-12-20.

## 1. Request the key

1. Download the undertaking form (כתב התחייבות, "זכויות ותנאי שימוש") linked on
   https://ims.gov.il/he/ObservationDataAPI, fill it in and sign it.
2. Email it to the IMS (ims@ims.gov.il) and ask for an API token.

## 2. Save it next to the Google sign-in (on the server)

```
read -rsp "IMS key: " K && printf '%s\n' "$K" > ~/.sea-calendar/ims_token.txt && chmod 600 ~/.sea-calendar/ims_token.txt && unset K
```

The file is git-ignored. Never commit it or paste it into a chat.

## 3. Check it

```
curl -s -H "Authorization: ApiToken $(cat ~/.sea-calendar/ims_token.txt)" https://api.ims.gov.il/v1/envista/stations | python3 -c 'import json,sys; s=json.load(sys.stdin); print(len(s), "stations"); [print(x["stationId"], x["name"]) for x in s if x["name"].strip().upper() in ("HADERA PORT","ZIKHRON YAAQOV")]'
```

`Authorization has been denied` means the key is wrong or not active yet.

## 4. Run the tuning tool

It runs by itself every evening at 21:10; the result is in `~/.sea-calendar/kite_tuning.txt`. By hand:

```
cd ~ && { git -C sea-calendar-tune pull -q 2>/dev/null || git clone -q https://github.com/adishochat/sea-calendar.git sea-calendar-tune; } && python3 sea-calendar-tune/scripts/tune_kite.py
```

With no options it does a full tuning: from the first report in `data/kite_days.csv` to yesterday, 0–3 days ahead.
After a new report, Claude gives a version of this command that runs the branch holding that report.

It only reads (no calendar, Gmail or settings), and caches downloads in `~/.cache/sea-calendar-tune`.

## What the IMS docs say that the tool relies on

- Header `Authorization: ApiToken <key>`.
- One day of a station's data: `/v1/envista/stations/{id}/data/daily/YYYY/MM/DD` (the tool asks day by day).
- `WS` and `WSmax` are in m/s (the tool converts to knots), `WD` in degrees. A reading counts only if IMS marks it
  valid (`valid: true`, `status: 1`).
- Times are always Israel standard time (winter time), also in summer.
- No continuity is promised (terms §9–10): the tool prints each station's reading count per day, so gaps show.

## Terms of use (credit)

Section 3: anyone using the data must credit IMS prominently, without misleading, and say IMS is not responsible for
the data or its use and is not a party to the publication. The tool prints this line under its results; quote it
wherever IMS numbers are shown:

> מקור נתוני הרוח הנמדדת: השירות המטאורולוגי הישראלי (השמ"ט). השמ"ט אינו אחראי למידע ולשימוש בו ואינו צד לפרסום זה.
> / Measured wind: Israel Meteorological Service (IMS); IMS is not responsible for the data or its use and is not a
> party to this publication.
