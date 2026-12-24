"""The services are replaced by replies that were saved from them on 24 December 2026."""

import io
import json
import urllib.error
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import pytest

import forecast

REPLIES = Path(__file__).parent / "replies"
FORECAST = json.loads((REPLIES / "forecast.json").read_text())
READINGS = (REPLIES / "readings.csv").read_text().splitlines()
# The readings of 23 December in India, a full day: station, hours after the day began, value.
DAY_START = datetime(2026, 12, 22, 18, 30)
FULL_DAY = [
    (station, datetime.fromisoformat(valid) - DAY_START, value)
    for station, valid, value in (line.split(",") for line in READINGS[1:])
    if datetime.fromisoformat(valid) - DAY_START < timedelta(days=1)
]


class Services:
    """Answers like the two services do. A test can break one of the replies."""

    def __init__(self):
        self.now = datetime(2026, 12, 24, 15, 47, tzinfo=UTC)
        self.calls = []
        self.change_forecast = lambda reply: reply
        self.change_readings = lambda lines: lines

    def fetch(self, url):
        query = parse_qs(urlparse(url).query)
        self.calls.append(query)
        if "run" in query:
            shift = date.fromisoformat(query["run"][0][:10]) - date(2026, 12, 24)
            reply = json.loads(json.dumps(FORECAST))
            for place in reply:
                place["hourly"]["time"] = [
                    f"{datetime.fromisoformat(t) + shift:%Y-%m-%dT%H:%M}"
                    for t in place["hourly"]["time"]
                ]
            return json.dumps(self.change_forecast(reply))
        start, end = (datetime.fromisoformat(query[key][0]) for key in ("sts", "ets"))
        lines = [
            f"{station},{start + timedelta(days=n) + after:%Y-%m-%d %H:%M},{value}"
            for n in range((end - start).days)
            for station, after, value in FULL_DAY
            if station in query["station"] and start + timedelta(days=n) + after <= self.now
        ]
        return "\n".join(["station,valid,tmpc", *self.change_readings(lines)]) + "\n"


@pytest.fixture
def services(monkeypatch, tmp_path):
    services = Services()
    monkeypatch.setattr(forecast, "DATA", tmp_path)
    monkeypatch.setattr(forecast, "fetch", services.fetch)
    monkeypatch.setattr(forecast, "utcnow", lambda: services.now)
    return services


def rows(**wanted):
    return [r for r in forecast.load() if all(r[key] == value for key, value in wanted.items())]


def test_one_evening_saves_everything(services):
    forecast.main()
    # Bengaluru has 22 of 24 readings on 23 December, which is enough.
    assert len(rows(kind="forecast", status="ok")) == 30
    assert len(rows(kind="reading", day="2026-12-23", status="ok")) == 10
    # Its readings of 18:30 and 19:30 may still arrive, so today waits for a later run.
    assert len(rows(kind="so_far", day="2026-12-24", status="ok")) == 9
    delhi = rows(kind="forecast", city="Delhi", day="2026-12-25")[0]
    assert delhi["run"] == "2026-12-24"
    hourly = [float(value) for value in delhi["hourly"].split()]
    assert len(hourly) == 24
    assert float(delhi["high"]) == max(hourly)


def test_second_run_changes_nothing_and_asks_nothing_for_complete_cities(services):
    forecast.main()
    before = {path: path.read_bytes() for path in forecast.DATA.iterdir()}
    services.calls.clear()
    forecast.main()
    assert {path: path.read_bytes() for path in forecast.DATA.iterdir()} == before
    assert not any("run" in call for call in services.calls)


def test_run_that_is_not_out_yet_is_saved_by_a_later_run(services, monkeypatch):
    def refuse(url):
        if "run=" in url:
            raise forecast.Refused("The requested model run is not available")
        return services.fetch(url)

    monkeypatch.setattr(forecast, "fetch", refuse)
    with pytest.raises(SystemExit, match="forecast Delhi: nothing new"):
        forecast.main()
    monkeypatch.setattr(forecast, "fetch", services.fetch)
    services.now += timedelta(hours=1)
    forecast.main()
    assert len(rows(kind="forecast", status="ok")) == 30


def incomplete(reply):
    for place in reply:
        place["hourly"]["temperature_2m"][60:] = [None] * 36
    return reply


def wrong_start(reply):
    for place in reply:
        place["hourly"]["time"] = [t.replace("T05", "T11") for t in place["hourly"]["time"]]
    return reply


def odd_value(reply):
    for place in reply:
        place["hourly"]["temperature_2m"][30] = 99.0
    return reply


def same_all_day(reply):
    for place in reply:
        place["hourly"]["temperature_2m"] = [20.0] * 96
    return reply


@pytest.mark.parametrize(
    "change",
    [incomplete, wrong_start, odd_value, same_all_day, lambda r: r[:9], lambda r: r[::-1]],
    ids=["incomplete", "wrong start", "odd value", "same all day", "nine cities", "mixed up"],
)
def test_bad_forecast_is_not_saved(services, change):
    services.change_forecast = change
    with pytest.raises(SystemExit, match="nothing new for 30 hours"):
        forecast.main()
    assert rows(kind="forecast") == []
    assert len(rows(kind="reading")) == 10  # the readings do not suffer


def test_one_bad_city_does_not_stop_the_others(services):
    def change(reply):
        reply[3]["hourly"]["temperature_2m"][40] = None
        return reply

    services.change_forecast = change
    with pytest.raises(SystemExit) as error:
        forecast.main()
    assert str(error.value) == "forecast Delhi: nothing new for 30 hours"
    assert len(rows(kind="forecast")) == 27


def test_missed_days_are_marked_and_readings_are_fetched_later(services):
    forecast.main()
    services.now += timedelta(days=3)
    with pytest.raises(SystemExit, match="forecast 2026-12-26 Delhi: not saved in time"):
        forecast.main()
    late = rows(kind="forecast", status="late")
    assert {row["run"] for row in late} == {"2026-12-25", "2026-12-26"}
    assert len(late) == 60
    assert all(row["high"] == row["hourly"] == "" for row in late)
    days = {row["day"] for row in rows(kind="reading", city="Delhi", status="ok")}
    assert days == {"2026-12-23", "2026-12-24", "2026-12-25", "2026-12-26"}
    forecast.main()  # reported once, not every time


def test_start_after_midnight_in_india_marks_yesterday(services):
    forecast.main()
    services.now = datetime(2026, 12, 25, 19, 0, tzinfo=UTC)  # 26 December, 00:30 in India
    with pytest.raises(SystemExit, match="not saved in time"):
        forecast.main()
    assert {row["run"] for row in rows(status="late")} == {"2026-12-25"}


def test_forecast_that_arrives_after_midnight_is_not_saved(services):
    services.now = datetime(2026, 12, 24, 18, 25, tzinfo=UTC)

    def slow(reply):
        services.now += timedelta(minutes=10)
        return reply

    services.change_forecast = slow
    with pytest.raises(SystemExit):
        forecast.main()
    assert rows(kind="forecast") == []


def test_day_without_readings_is_missing_after_three_days(services):
    services.change_readings = lambda lines: [x for x in lines if not x.startswith("VIDP")]
    for _ in range(3):
        forecast.main()
        services.now += timedelta(days=1)
    assert rows(kind="reading", city="Delhi") == []
    with pytest.raises(SystemExit, match="reading 2026-12-23 Delhi: 24 of 24 hours missing"):
        forecast.main()
    assert [r["day"] for r in rows(kind="reading", status="missing")] == ["2026-12-23"]


def test_today_waits_until_the_last_reading_has_arrived(services):
    services.change_readings = lambda lines: [x for x in lines if "2026-12-24 15:00" not in x]
    forecast.main()
    assert rows(kind="so_far", day="2026-12-24") == []
    services.change_readings = lambda lines: lines
    services.now += timedelta(hours=1)
    forecast.main()
    assert len(rows(kind="so_far", day="2026-12-24")) == 9


@pytest.mark.parametrize(
    ("values", "may_miss", "reason"),
    [
        ({"03:30": None}, 0, "1 of 24 hours missing"),
        ({f"0{h}:30": None for h in range(5)}, 4, "5 of 24 hours missing"),
        ({"13:30": None}, 4, "between 11:00 and 17:00"),
        ({"13:30": 56.0}, 4, "outside"),
        ({"03:30": -11.0}, 4, "outside"),
    ],
)
def test_checks(values, may_miss, reason):
    times = forecast.marks("2026-12-24")
    day = {t: 20.0 + n for n, t in enumerate(times)}
    assert forecast.highest(day, times, 0) == (43.0, "")
    with pytest.raises(forecast.Refused, match=reason):
        forecast.highest(day | {f"2026-12-24T{t}": v for t, v in values.items()}, times, may_miss)


def test_new_month_and_year_start_a_new_file(services):
    services.now = datetime(2026, 12, 31, 15, 47, tzinfo=UTC)
    forecast.main()
    december = (forecast.DATA / "2026-12.csv").read_bytes()
    services.now += timedelta(days=1)
    forecast.main()
    assert (forecast.DATA / "2026-12.csv").read_bytes() == december
    assert {r["run"] for r in rows(kind="forecast")} == {"2026-12-31", "2027-01-01"}
    assert sorted(p.name for p in forecast.DATA.iterdir()) == ["2026-12.csv", "2027-01.csv"]


@pytest.mark.parametrize("cut", [-1, -40], ids=["no line end", "half a row"])
def test_half_written_file_stops_everything(services, cut):
    forecast.main()
    path = forecast.DATA / "2026-12.csv"
    path.write_text(path.read_text()[:cut])
    before = path.read_bytes()
    with pytest.raises(SystemExit, match="damaged"):
        forecast.main()
    assert path.read_bytes() == before


def test_no_internet_fails_only_after_30_hours(services, monkeypatch):
    forecast.main()

    def offline(url):
        raise forecast.Refused("no answer")

    monkeypatch.setattr(forecast, "fetch", offline)
    services.now += timedelta(hours=8)
    forecast.main()
    services.now += timedelta(hours=23)
    with pytest.raises(SystemExit) as error:
        forecast.main()
    assert "readings: nothing new for 30 hours" in str(error.value)
    assert "forecast Patna: nothing new for 30 hours" in str(error.value)


def test_fetch_tries_again_only_when_it_can_help(monkeypatch):
    pauses, answers = [], []
    monkeypatch.setattr(forecast.time, "sleep", pauses.append)

    def urlopen(request, timeout):
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return io.BytesIO(answer)

    def http_error(code):
        return urllib.error.HTTPError("https://example.org", code, "", {}, io.BytesIO(b"why"))

    monkeypatch.setattr(forecast.urllib.request, "urlopen", urlopen)
    answers[:] = [http_error(429), urllib.error.URLError("no internet"), b"fine"]
    assert forecast.fetch("https://example.org") == "fine"
    assert pauses == [30, 120]
    answers[:] = [http_error(400)]
    with pytest.raises(forecast.Refused, match="why"):
        forecast.fetch("https://example.org")
    answers[:] = [TimeoutError()] * 4
    with pytest.raises(forecast.Refused, match="after 4 tries"):
        forecast.fetch("https://example.org")
