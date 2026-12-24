# Was the forecast right?

Every day this repository saves the weather forecast for ten Indian cities, before the days it
is about begin. It also saves what airport thermometers then measured. After 90 days the two can
be compared.

It only collects data now. The first rows are from 24 December 2026.

## What is saved

One file per month in [`data/`](data), named after the month in which the rows were saved.

| Kind of row | What it holds |
|---|---|
| `forecast` | The temperature for each hour of the next three days, and the highest value of each day |
| `reading` | The highest thermometer reading of a full day |
| `so_far` | The highest thermometer reading of a day up to 20:30 |

| Column | Meaning |
|---|---|
| `saved_at` | When the row was saved, in UTC |
| `city` | One of the ten cities |
| `run` | For forecasts: the day on which the forecast was made |
| `day` | The day the row is about, in India time |
| `high` | The highest temperature in °C |
| `hours_missing` | For readings: hours without a report |
| `hourly` | For forecasts: 24 values, for 00:30, 01:30 and so on until 23:30 India time |
| `status` | `ok`, `late` for a forecast that was not saved in time, `missing` for a day without enough readings |
| `reason` | Why a row is not `ok`, or why it corrects an older row |

Rows are added and never changed. A correction is a new row with a reason. If two rows are about
the same thing, the later one counts.

A forecast counts as saved in time if it was saved before midnight in India on the day it was
made. The history of this repository shows when each row arrived. The rows of 24 December 2026
were saved by hand, before the daily job started.

## The cities

Ahmedabad (VAAH), Bengaluru (VOBL), Chennai (VOMM), Delhi (VIDP), Guwahati (VEGT),
Hyderabad (VOHS), Kolkata (VECC), Mumbai (VABB), Nagpur (VANP) and Patna (VEPT).
The code in brackets is the airport with the thermometer. The forecast is for the same place.

## Checks

- **Forecast:** right city, right start time, 24 values for each day.
- **Readings:** at least 20 of 24 hours, or 18 of 21 for `so_far`, and every full UTC hour between
  11:00 and 17:00 India time. In the first six hours after the end of the period, all hours must
  be there, because reports can arrive late.
- **Both:** between -10 and 55 °C, and not the same value all day.

Data that fails a check is not saved, and the next run tries again. A forecast can be saved until
midnight in India. After that it is marked `late` and holds no values. Readings can be fetched
for about three more days. After that the day is marked `missing`. Nothing is filled in.

The job fails when it has to write `late` or `missing`, and when a forecast or all readings are
older than 30 hours. GitHub then sends an e-mail.

## When it runs

[A GitHub workflow](.github/workflows/collect.yml) is planned for every two hours. A run saves what
is still open and does nothing when the day is complete. It needs no key and no stored secret.

One run each evening would not be enough. GitHub
[does not promise a start time](https://docs.github.com/en/actions/reference/workflows-and-actions/events-that-trigger-workflows).
In a sample of public repositories from 25 November to 23 December 2026, about half started within
minutes. The others usually started hours late, some of them the next day. With the delays of that
slower half, one run planned for 20:47 India time would have been in time on 3 of the 29 days. Runs
planned for every two hours would have had at least one start in time on all 29 days.

The files of the morning forecast were stored between 11:23 and 14:51 India time on the 95 days
that were looked at.

## Limits of the thermometers

- They stand at airports, not in the city centres.
- They report whole degrees only.
- Only the reports on each full UTC hour are used. A short peak between two reports is not seen.
- The archive does very little quality control.

## Run it

It needs Python 3.12 or newer and nothing else. It asks each service once if all goes well.

```
python3 forecast.py
```

For the tests, with [uv](https://docs.astral.sh/uv/):

```
uv run pytest
uv run ruff check .
```

## Sources and licences

- **Forecast:** [Open-Meteo](https://open-meteo.com/), from the IFS model of
  [ECMWF](https://www.ecmwf.int/), under
  [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
- **Readings:** [Iowa Environmental Mesonet](https://mesonet.agron.iastate.edu/) of Iowa State
  University, public domain.
- **Data in this repository:** see [`data/LICENSE.md`](data/LICENSE.md).
- **Code:** [MIT](LICENSE).

## Later

A page that compares the forecasts with the readings.

Written in December 2026. The sample profile is invented. An AI assistant helped to build it.
