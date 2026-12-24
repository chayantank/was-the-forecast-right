"""Save the weather forecast for ten Indian cities, and what the thermometers said."""

import csv
import json
import os
import sys
import time
import urllib.parse
import urllib.request
from datetime import UTC, date, datetime, timedelta
from datetime import time as clock
from http.client import HTTPException
from pathlib import Path
from zoneinfo import ZoneInfo

DATA = Path(__file__).parent / "data"
FIELDS = [
    "saved_at",
    "kind",
    "city",
    "run",
    "day",
    "high",
    "hours_missing",
    "hourly",
    "status",
    "reason",
]
# Airport code, latitude and longitude, as listed by the Iowa Environmental Mesonet.
CITIES = {
    "Ahmedabad": ("VAAH", 23.0772, 72.6346),
    "Bengaluru": ("VOBL", 13.1979, 77.7063),
    "Chennai": ("VOMM", 12.9944, 80.1805),
    "Delhi": ("VIDP", 28.5667, 77.1167),
    "Guwahati": ("VEGT", 26.1061, 91.5859),
    "Hyderabad": ("VOHS", 17.2406, 78.4289),
    "Kolkata": ("VECC", 22.6547, 88.4467),
    "Mumbai": ("VABB", 19.1005, 72.8585),
    "Nagpur": ("VANP", 21.0922, 79.0472),
    "Patna": ("VEPT", 25.5913, 85.0880),
}
IST = ZoneInfo("Asia/Kolkata")
DAY = timedelta(days=1)
PAUSES = (30, 120, 600)  # seconds before each new try
SETTLED = timedelta(hours=6)
GIVE_UP = 3 * DAY  # after this long, a day without enough readings is recorded as missing
STALE = timedelta(hours=30)
FORECAST_URL = "https://single-runs-api.open-meteo.com/v1/forecast?"
READINGS_URL = "https://mesonet.agron.iastate.edu/cgi-bin/request/asos.py?"


class Refused(Exception):
    """A reply that did not pass a check."""


BAD_REPLY = (Refused, LookupError, TypeError, ValueError)


def utcnow():
    return datetime.now(UTC)


def fetch(url):
    request = urllib.request.Request(url, headers={"User-Agent": "forecast-archive/1.0"})
    for pause in (*PAUSES, None):
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                return reply.read().decode()
        except (OSError, HTTPException) as error:
            code = getattr(error, "code", 500)
            if code != 429 and code < 500:  # asking again does not help
                raise Refused(f"{error}: {error.read().decode(errors='replace')[:200]}") from error
            if pause is None:
                raise Refused(f"no answer after {len(PAUSES) + 1} tries: {error}") from error
            time.sleep(pause)


def marks(day, last="23:30"):
    """The clock times of a day in India that fall on a full UTC hour: 00:30, 01:30 and so on."""
    return [f"{day}T{hour:02}:30" for hour in range(24) if f"{hour:02}:30" <= last]


def highest(values, times, may_miss):
    """The highest value and the times without one, or Refused if the day fails a check."""
    found = [values[t] for t in times if values.get(t) is not None]
    missing = [t[11:] for t in times if values.get(t) is None]
    if len(missing) > may_miss:
        raise Refused(f"{len(missing)} of {len(times)} hours missing")
    if any("11:00" <= t <= "17:00" for t in missing):
        raise Refused("an hour between 11:00 and 17:00 missing")
    if not all(-10 <= value <= 55 for value in found):
        raise Refused("a value outside -10 to 55 degrees")
    if len(set(found)) == 1:
        raise Refused("the same value all day")
    return max(found), " ".join(missing)


def fetch_forecast(run):
    """One forecast per city, all from the model run that started on this day at 00:00 UTC."""
    places = CITIES.values()
    reply = json.loads(
        fetch(
            FORECAST_URL
            + urllib.parse.urlencode(
                {
                    "latitude": ",".join(str(p[1]) for p in places),
                    "longitude": ",".join(str(p[2]) for p in places),
                    "hourly": "temperature_2m",
                    "models": "ecmwf_ifs",
                    "timezone": "Asia/Kolkata",
                    "run": f"{run}T00:00",
                    "forecast_days": 4,
                },
                safe=",:/",
            )
        )
    )
    if not isinstance(reply, list) or len(reply) != len(CITIES):
        raise Refused("the reply does not hold all ten cities")
    return dict(zip(CITIES, reply, strict=True))


def forecast_values(reply, city, run):
    _, latitude, longitude = CITIES[city]
    if abs(reply["latitude"] - latitude) > 0.2 or abs(reply["longitude"] - longitude) > 0.2:
        raise Refused("the reply is for another place")
    times, values = reply["hourly"]["time"], reply["hourly"]["temperature_2m"]
    # A run at 00:00 UTC starts at 05:30 in India. The reply names no run, so this is the proof.
    if times[0] != f"{run}T05:30":
        raise Refused(f"wrong start time {times[0]}")
    return dict(zip(times, values, strict=True))


def fetch_readings(cities, first, last):
    """Temperatures by city and Indian clock time, on full UTC hours only."""
    start = datetime.combine(first, clock(), IST).astimezone(UTC)
    end = datetime.combine(last + DAY, clock(), IST).astimezone(UTC)
    names = {CITIES[city][0]: city for city in cities}
    text = fetch(
        READINGS_URL
        + urllib.parse.urlencode(
            {
                "station": list(names),
                "data": "tmpc",
                "sts": f"{start:%Y-%m-%dT%H:%MZ}",
                "ets": f"{end:%Y-%m-%dT%H:%MZ}",
                "tz": "Etc/UTC",
                "format": "onlycomma",
                "missing": "M",
                "report_type": [3, 4],  # routine and special reports
            },
            doseq=True,
        )
    )
    lines = text.splitlines()
    if not lines or lines[0] != "station,valid,tmpc":
        raise Refused(f"not a table of readings: {text[:200]!r}")
    values = {city: {} for city in cities}
    for line in lines[1:]:
        station, valid, celsius = line.split(",")
        if valid.endswith(":00") and celsius != "M":
            local = datetime.fromisoformat(valid + "+00:00").astimezone(IST)
            values[names[station]][f"{local:%Y-%m-%dT%H:%M}"] = float(celsius)
    return values


def load():
    """All rows, oldest first. A damaged file stops the program before it writes anything."""
    rows = []
    for path in sorted(DATA.glob("????-??.csv")):
        text = path.read_text()
        table = list(csv.reader(text.splitlines()))
        if (
            not text.endswith("\n")
            or table[0] != FIELDS
            or {len(r) for r in table} != {len(FIELDS)}
        ):
            raise SystemExit(f"{path.name} is damaged. Restore it from git, then run again.")
        rows += [dict(zip(FIELDS, row, strict=True)) for row in table[1:]]
    return rows


def append(rows, now):
    """Add rows to this month's file. The file is replaced in one step, never left half written."""
    if not rows:
        return
    path = DATA / f"{now.astimezone(IST):%Y-%m}.csv"
    part = path.with_suffix(".part")
    DATA.mkdir(exist_ok=True)
    with part.open("w", newline="") as file:
        file.write(path.read_text() if path.exists() else ",".join(FIELDS) + "\n")
        writer = csv.DictWriter(file, FIELDS, restval="", lineterminator="\n")
        writer.writerows({"saved_at": f"{now:%Y-%m-%dT%H:%M:%SZ}", **row} for row in rows)
    os.replace(part, path)


def mark_missed(saved, today, first):
    """A row for every forecast that was not saved on its own day. It holds no values."""
    rows = [
        {"kind": "forecast", "city": city, "run": run, "day": run + lead * DAY}
        | {"status": "late", "reason": "not saved in time"}
        for run in (first + n * DAY for n in range((today - first).days))
        for city in CITIES
        if ("forecast", city, str(run)) not in saved
        for lead in (1, 2, 3)
    ]
    append(rows, utcnow())
    return rows


def save_forecast(saved, today, first):
    """This morning's run for the next three days."""
    due = [city for city in CITIES if ("forecast", city, str(today)) not in saved]
    if not due:
        return []
    rows = []
    replies = fetch_forecast(today)
    for city in due:
        try:
            values = forecast_values(replies[city], city, today)
            days = [
                {
                    "kind": "forecast",
                    "city": city,
                    "run": today,
                    "day": day,
                    "high": highest(values, marks(day), may_miss=0)[0],
                    "hourly": " ".join(str(values[t]) for t in marks(day)),
                    "status": "ok",
                }
                for day in (today + DAY, today + 2 * DAY, today + 3 * DAY)
            ]
        except BAD_REPLY as error:
            print(f"forecast {today} {city}: not saved yet, {error!r}")
        else:
            rows += days
    now = utcnow()
    if now.astimezone(IST).date() != today:
        raise Refused("midnight has passed in India, so this forecast is too late")
    append(rows, now)
    print(f"forecast {today}: saved {len(rows)} rows")
    return []


def save_readings(saved, today, first):
    """The highest reading of each full day, and of today up to 20:30 in India."""
    now = utcnow()
    due = []
    # Full days start with the day before the first forecast.
    for kind, last, start in (("reading", "23:30", first - DAY), ("so_far", "20:30", first)):
        for day in (start + n * DAY for n in range((today - start).days + 1)):
            end = datetime.fromisoformat(f"{day}T{last}").replace(tzinfo=IST)
            due += [
                (kind, city, day, marks(day, last), now - end)
                for city in CITIES
                if now >= end and (kind, city, str(day)) not in saved
            ]
    if not due:
        return []
    cities = [city for city in CITIES if any(city == d[1] for d in due)]
    values = fetch_readings(cities, min(d[2] for d in due), max(d[2] for d in due))
    rows = []
    for kind, city, day, times, age in due:
        row = {"kind": kind, "city": city, "day": day}
        try:
            # Reports can arrive late, so a day that has just ended must have every hour.
            may_miss = 0 if age < SETTLED else len(times) // 6
            high, missing = highest(values[city], times, may_miss)
            rows.append(row | {"high": high, "hours_missing": missing, "status": "ok"})
        except Refused as error:
            if age > GIVE_UP:
                rows.append(row | {"status": "missing", "reason": str(error)})
            else:
                print(f"{kind} {day} {city}: not saved yet, {error}")
    append(rows, utcnow())
    print(f"readings: saved {len(rows)} rows")
    return [row for row in rows if row["status"] != "ok"]


def stale(rows):
    """What has had no good new row for 30 hours: the forecast of any city, or all readings."""
    limit = f"{utcnow() - STALE:%Y-%m-%dT%H:%M:%SZ}"
    fresh = [row for row in rows if row["status"] == "ok" and row["saved_at"] >= limit]
    cities = {row["city"] for row in fresh if row["kind"] == "forecast"}
    old = [f"forecast {city}" for city in CITIES if city not in cities]
    return old + ["readings"] * all(row["kind"] != "reading" for row in fresh)


def main():
    rows = load()
    saved = {(row["kind"], row["city"], row["run"] or row["day"]) for row in rows}
    today = utcnow().astimezone(IST).date()
    runs = [date.fromisoformat(run) for kind, _, run in saved if kind == "forecast"]
    failed = []
    for save in (mark_missed, save_forecast, save_readings):
        try:
            failed += save(saved, today, min(runs, default=today))
        except BAD_REPLY as error:
            print(f"{save.__name__}: {error!r}")
    problems = [f"{r['kind']} {r['day']} {r['city']}: {r['reason']}" for r in failed]
    problems += [f"{name}: nothing new for 30 hours" for name in stale(load())]
    if problems:
        sys.exit("\n".join(problems))


if __name__ == "__main__":
    main()
