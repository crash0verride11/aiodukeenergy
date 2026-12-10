#!/usr/bin/env python3
"""
Check what Duke's ``includeNetMetering`` flag does for a net-metered account.

The Duke Energy app (7.12.1) asks the usage graph for net metering on every
request, and every row Duke returns carries a ``generated`` field that the app
ignores. On an account without solar, the flag changes nothing and
``generated`` is always empty. This script is for an account WITH net metering
(for example rooftop solar), to find out what the flag and the field mean.

It only reads data from Duke. For each electric meter, and for each request
the Home Assistant integration makes (HOURLY/DAY, DAILY/WEEK, MONTHLY/YEAR),
it sends three requests (9 per meter, spaced out):

- ``library``: the request exactly as aiodukeenergy-co builds it today.
- ``net=false``: the request as the app builds it, with
  ``includeNetMetering`` false.
- ``net=true``: the same, with ``includeNetMetering`` true.

It then compares the answers row by row, and checks whether the net=true
usage equals the net=false usage minus or plus ``generated``.

Privacy: the output names no account, meter number or address, and prints no
usage values; it shows counts, hour or day labels, and percentages only. It is
meant to be shared as is. With ``--dump DIR`` the raw answers are also saved
(readable by you only). They hold your usage and generation values but no
account details, so share them only if you are comfortable with that.

Setup (Python 3.11 or newer):

    pip install aiodukeenergy-co

    # Sign in once; this saves duke_tokens.json in the current directory.
    # See the README's "Authentication" section (the browser must identify
    # as an iPhone).
    python browser_auth.py

Usage:
    python net_metering_check.py

    # A sunny day gives the clearest answer; the window ends on this day
    python net_metering_check.py --end 2026-12-01

    # Also save the raw answers
    python net_metering_check.py --dump net_metering_out

``duke_tokens.json`` is a sign-in credential: never share it. The script may
rewrite it, as refreshing a token can replace the saved one.
"""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal

import aiohttp
import yarl
from zoneinfo import ZoneInfo

from aiodukeenergy_co import (
    Auth0Client,
    DukeEnergy,
    DukeEnergyAuth,
    DukeEnergyAuthError,
)

TOKEN_FILE = Path("duke_tokens.json")
TZ = ZoneInfo("America/New_York")
ONE_DAY = timedelta(days=1)

# Seconds between requests.
REQUEST_DELAY = 1.0
# Usage values are rounded by Duke; differences below this are equal.
TOLERANCE = 0.001

Interval = Literal["HOURLY", "DAILY", "MONTHLY"]
Period = Literal["DAY", "WEEK", "YEAR"]


@dataclass
class Case:
    """One request the integration makes: interval, period, and window."""

    interval: Interval
    period: Period
    start: datetime
    end: datetime

    @property
    def name(self) -> str:
        """Return a short label."""
        return f"{self.interval}/{self.period}"


@dataclass
class Answer:
    """What Duke returned for one request body."""

    label: str
    status: int = 0
    body: str = ""
    error: str | None = None

    @property
    def data(self) -> dict[str, Any] | None:
        """Return the decoded answer, or None if it is not a JSON object."""
        if not 200 <= self.status < 300:
            return None
        try:
            data = json.loads(self.body)
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    @property
    def rows(self) -> list[dict[str, Any]] | None:
        """Return the usageArray rows, or None if there are none to read."""
        rows = (self.data or {}).get("usageArray")
        if not isinstance(rows, list):
            return None
        return [row for row in rows if isinstance(row, dict)]

    def failure(self) -> str | None:
        """Return why there are no rows to compare, or None if there are."""
        if self.error:
            return self.error
        if self.status >= 400:
            return f"HTTP {self.status}, {self.body[:200]!r}"
        if self.rows is None:
            return f"HTTP {self.status}, no usageArray, {self.body[:200]!r}"
        return None


def _cases(end_day: datetime) -> list[Case]:
    """Return the requests to compare, with windows like the integration's."""
    return [
        Case("HOURLY", "DAY", end_day - ONE_DAY, end_day),
        Case("DAILY", "WEEK", end_day - 13 * ONE_DAY, end_day),
        Case("MONTHLY", "YEAR", end_day - 62 * ONE_DAY, end_day),
    ]


def _number(value: Any) -> float | None:
    """Return a field as a number, or None if it is empty or not a number."""
    if value in (None, ""):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _labels(rows: list[dict[str, Any]], indexes: list[int]) -> str:
    """Return the first and last date labels of some rows."""
    if not indexes:
        return ""
    first, last = rows[indexes[0]].get("date"), rows[indexes[-1]].get("date")
    return f" ({first!r} to {last!r})" if first != last else f" ({first!r})"


def describe(answer: Answer) -> str:
    """Summarize one answer: rows, generated, negative usage."""
    if failure := answer.failure():
        return failure
    rows = answer.rows or []
    generated = [
        i for i, row in enumerate(rows) if _number(row.get("generated")) is not None
    ]
    positive = [i for i in generated if (_number(rows[i].get("generated")) or 0) > 0]
    negative = [i for i, row in enumerate(rows) if (_number(row.get("usage")) or 0) < 0]
    unreadable = sum(1 for row in rows if _number(row.get("usage")) is None)
    extra = sorted(
        {key for row in rows for key in row}
        - {"date", "startDate", "endDate", "temperatureAvg", "usage", "generated"}
    )
    text = f"HTTP {answer.status}, {len(rows)} rows"
    text += f", 'generated' set in {len(generated)}"
    if generated:
        text += f", above 0 in {len(positive)}{_labels(rows, positive)}"
    text += f", negative usage in {len(negative)}{_labels(rows, negative)}"
    if unreadable:
        text += f", unreadable usage in {unreadable}"
    if extra:
        text += f", other new fields {extra}"
    if "generated" not in {key for row in rows for key in row}:
        text += ", NO 'generated' field"
    return text


def compare(off: Answer, on: Answer) -> list[str]:
    """Compare net=false with net=true row by row and return the findings."""
    if off.failure() or on.failure():
        return ["Cannot compare: a request failed."]
    if off.data == on.data:
        return ["net=true and net=false answers are identical."]
    rows_off, rows_on = off.rows or [], on.rows or []
    lines = []
    if len(rows_off) != len(rows_on):
        lines.append(f"Row counts differ: {len(rows_off)} vs {len(rows_on)}.")
    keys = ("date", "startDate", "endDate")
    if [[r.get(k) for k in keys] for r in rows_off] != [
        [r.get(k) for k in keys] for r in rows_on
    ]:
        lines.append("Date labels differ, so rows are matched by position only.")

    counts = {
        "usage unchanged, no generation": 0,
        "usage unchanged, though 'generated' is set": 0,
        "true = false - generated": 0,
        "true = false + generated": 0,
        "other change": 0,
        "usage unreadable": 0,
    }
    other: list[int] = []
    gen_total = use_off_total = use_on_total = 0.0
    gen_moved = 0
    for i, (row_off, row_on) in enumerate(zip(rows_off, rows_on, strict=False)):
        use_off, use_on = _number(row_off.get("usage")), _number(row_on.get("usage"))
        gen_off = _number(row_off.get("generated"))
        gen_on = _number(row_on.get("generated"))
        if gen_off != gen_on:
            gen_moved += 1
        gen = gen_on if gen_on is not None else gen_off
        gen_total += gen or 0.0
        if use_off is None or use_on is None:
            counts["usage unreadable"] += 1
            continue
        use_off_total += use_off
        use_on_total += use_on
        if abs(use_on - use_off) < TOLERANCE:
            key = "usage unchanged, no generation"
            if gen:
                key = "usage unchanged, though 'generated' is set"
            counts[key] += 1
        elif gen and abs(use_on - (use_off - gen)) < TOLERANCE:
            counts["true = false - generated"] += 1
        elif gen and abs(use_on - (use_off + gen)) < TOLERANCE:
            counts["true = false + generated"] += 1
        else:
            counts["other change"] += 1
            other.append(i)

    total = min(len(rows_off), len(rows_on))
    lines.append(f"Row by row, over {total} rows:")
    width = max(len(key) for key in counts)
    for key, count in counts.items():
        if count:
            labels = _labels(rows_on, other) if key == "other change" else ""
            lines.append(f"  {key:<{width}}  {count}{labels}")
    if gen_moved:
        lines.append(f"'generated' itself differs between the two in {gen_moved} rows.")
    if use_off_total:
        lines.append(
            "Totals as a share of the net=false usage total: "
            f"net=true usage {use_on_total / use_off_total:.1%}, "
            f"generated {gen_total / use_off_total:.1%}."
        )
    return lines


class RecordingDukeEnergy(DukeEnergy):
    """Client that keeps the library's usage request and Duke's raw answer."""

    last_url: yarl.URL | None = None
    last_body: dict[str, Any] | None = None
    last_answer: Answer | None = None

    def forget(self) -> None:
        """Drop what the last usage request kept."""
        self.last_url = None
        self.last_body = None
        self.last_answer = None

    async def _post_json(
        self,
        url: yarl.URL,
        body: dict[str, Any] | None = None,
        *,
        log_response: bool = True,
    ) -> dict[str, Any]:
        """Post JSON, keeping the body and raw answer of usage requests."""
        if not url.path.endswith("/usage/graph"):
            return await super()._post_json(url, body, log_response=log_response)

        self.last_url = url
        self.last_body = dict(body or {})
        self.last_answer = await self.send(url, self.last_body, "library")
        data = self.last_answer.data
        if data is None:
            raise RuntimeError("the library's request failed")
        return data

    async def send(self, url: yarl.URL, body: dict[str, Any], label: str) -> Answer:
        """Send one usage request body and keep whatever comes back."""
        await asyncio.sleep(REQUEST_DELAY)
        answer = Answer(label)
        try:
            async with await self._auth.request("POST", url, json=body) as response:
                answer.status = response.status
                answer.body = await response.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            # Not repr(): an HTTP error's repr can include the bearer token.
            answer.error = f"{type(err).__name__}: {err}"
        return answer


def _app_body(library_body: dict[str, Any], net: bool) -> dict[str, Any]:
    """Return the library's request as the app builds it."""
    body = {k: v for k, v in library_body.items() if k != "srcAcctId2"}
    return {
        **body,
        "showYear": True,
        "includeWeatherData": True,
        "includeNetMetering": net,
    }


async def check_case(
    client: RecordingDukeEnergy,
    serial: str,
    number: int,
    case: Case,
    dump: Path | None,
) -> None:
    """Send the three requests for one case and print the findings."""
    print(f"  {case.name}  {case.start:%Y-%m-%d} to {case.end:%Y-%m-%d}")
    client.forget()
    library_note = ""
    try:
        await client.get_energy_usage(
            serial, case.interval, case.period, case.start, case.end
        )
    except Exception as err:  # Kept as a finding, not fatal.
        if client.last_answer is None:
            print(f"    Stopped: {type(err).__name__}: {err}")
            return
        if client.last_answer.data is not None:
            library_note = f"the library could not read it ({type(err).__name__})"

    library, body, url = client.last_answer, client.last_body, client.last_url
    if library is None or body is None or url is None:
        print("    Stopped: the request did not reach the usage endpoint")
        return
    off = await client.send(url, _app_body(body, net=False), "net=false")
    on = await client.send(url, _app_body(body, net=True), "net=true")

    for answer in (library, off, on):
        text = describe(answer)
        if answer is library and library_note:
            text += f", {library_note}"
        elif answer is off and library.data is not None and off.data == library.data:
            text = f"HTTP {off.status}, identical to library"
        print(f"    {answer.label:<9}  {text}")
    for line in compare(off, on):
        print(f"    {line}")
    if dump is not None:
        _dump(dump, number, case, (library, off, on))


def _dump(
    directory: Path, number: int, case: Case, answers: tuple[Answer, ...]
) -> None:
    """Save the raw answers for one case, readable by the owner only."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"meter{number}_{case.interval}_{case.period}.json"
    content = {
        answer.label: {"status": answer.status, "answer": answer.data or answer.body}
        for answer in answers
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        path.chmod(0o600)
        json.dump(content, f, indent=2)
    print(f"    Saved to {path}")


def _is_complete(auth: DukeEnergyAuth) -> bool:
    """Return True if there are tokens to call and refresh with."""
    token = auth.token or {}
    return bool(token.get("id_token") and token.get("refresh_token"))


def _save_tokens(auth: DukeEnergyAuth) -> None:
    """Save the current tokens, as a refresh can replace the stored ones."""
    if not _is_complete(auth):
        return
    # Readable by the owner only. The mode applies to a new file, and the
    # chmod tightens an existing one before the tokens are written.
    fd = os.open(TOKEN_FILE, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        TOKEN_FILE.chmod(0o600)
        json.dump(auth.token, f, indent=2)


def _day(text: str) -> datetime:
    """Parse a YYYY-MM-DD day in Duke's time zone."""
    return datetime.strptime(text, "%Y-%m-%d").replace(tzinfo=TZ)


async def main() -> None:
    """Run every case for every electric meter."""
    parser = argparse.ArgumentParser(description="Check Duke's net metering flag.")
    parser.add_argument("--end", type=_day, help="last day of each window (YYYY-MM-DD)")
    parser.add_argument("--dump", type=Path, help="directory for raw answers")
    args = parser.parse_args()

    today = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    end_day = args.end or today - 3 * ONE_DAY  # Published for sure.
    if end_day >= today:
        parser.error("--end must be before today; today's data isn't published")

    if not TOKEN_FILE.exists():
        print(f"No {TOKEN_FILE} here. Run browser_auth.py first, in this directory.")
        sys.exit(1)

    async with aiohttp.ClientSession() as session:
        auth = DukeEnergyAuth(session, Auth0Client(session))
        with TOKEN_FILE.open() as f:
            auth.restore_token(json.load(f))
        if not _is_complete(auth):
            print(f"{TOKEN_FILE} is incomplete. Run browser_auth.py again.")
            sys.exit(1)

        try:
            client = RecordingDukeEnergy(auth)
            meters = await client.get_meters()
            serials = [s for s, m in meters.items() if m["serviceType"] == "ELECTRIC"]
            print(f"Checking {len(serials)} electric meter(s).")
            for number, serial in enumerate(serials, start=1):
                print()
                print(f"Electric meter {number}")
                for case in _cases(end_day):
                    await check_case(client, serial, number, case, args.dump)
        except DukeEnergyAuthError as err:
            print(f"Sign-in expired or was refused ({err}). Run browser_auth.py again.")
            sys.exit(1)
        except (aiohttp.ClientError, TimeoutError) as err:
            print(f"Stopped: {type(err).__name__}: {err}. Try again later.")
            sys.exit(1)
        finally:
            _save_tokens(auth)


if __name__ == "__main__":
    asyncio.run(main())
