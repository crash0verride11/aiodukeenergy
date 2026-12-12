#!/usr/bin/env python3
"""
Check what the usage graph's optional flags change in Duke's answer.

The Duke Energy app (7.12.1) sends three flags to ``account/usage/graph`` that
the library left out up to 1.5.3: ``includeWeatherData``, ``showYear`` and
``includeNetMetering``. The app also leaves out ``srcAcctId2``, which the
library sent up to 1.5.3. This script finds out what each of these changes.
With a newer library, the baseline already matches the app, step 2 below
repeats it, and step 3 still tries every combination of the flags.

The script only reads data from Duke. For each meter and for each request the
integration makes (HOURLY/DAY, DAILY/WEEK, MONTHLY/YEAR) it sends:

1. The library's own request, unchanged (the baseline).
2. The same request without ``srcAcctId2``.
3. That request with every true/false combination of the three flags (8).

It then compares each answer with the baseline: status, row count, any new
fields (such as ``generated``, which the app ignores) and their values, date
labels, temperatures, negative usage, and which rows' usage changed. Usage
values are summarized, not printed; only the total change is shown as a
percentage. With ``--dump DIR`` the raw answers are also saved,
readable by the owner only, for a closer look.

That is 30 requests per meter, spaced out. It reuses the tokens saved by
``browser_auth.py`` (``duke_tokens.json``) when available; otherwise it runs
the browser OAuth flow first. The token file is the only thing it writes,
unless ``--dump`` is given.

Usage:
    python usage_graph_flags.py

    # Only meters whose serial number ends with these digits
    python usage_graph_flags.py --meter 1234

    # Also save every raw answer to a directory
    python usage_graph_flags.py --dump graph_flags_out
"""

import argparse
import asyncio
import itertools
import json
import os
import sys
import webbrowser
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Literal
from urllib.parse import quote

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

FLAGS = ("includeWeatherData", "showYear", "includeNetMetering")
# Row fields the app reads. Anything else in a row is new.
KNOWN_ROW_KEYS = {"date", "startDate", "endDate", "temperatureAvg", "usage"}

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


def _cases(today: datetime) -> list[Case]:
    """Return the requests to vary, with windows like the integration's."""
    recent = today - 3 * ONE_DAY  # Published for sure.
    yesterday = datetime.now(TZ) - ONE_DAY
    return [
        Case("HOURLY", "DAY", recent - ONE_DAY, recent),
        Case("DAILY", "WEEK", recent - 13 * ONE_DAY, recent),
        Case("MONTHLY", "YEAR", yesterday - 62 * ONE_DAY, yesterday),
    ]


def _variants(library_body: dict[str, Any]) -> list[tuple[str, dict[str, Any]]]:
    """Return the request bodies to send after the baseline."""
    app_body = {k: v for k, v in library_body.items() if k != "srcAcctId2"}
    variants = [("no srcAcctId2", dict(app_body))]
    for values in itertools.product((False, True), repeat=len(FLAGS)):
        flags = dict(zip(FLAGS, values, strict=True))
        label = " ".join(
            f"{short}={'T' if value else 'F'}"
            for short, value in zip(("weather", "year", "net"), values, strict=True)
        )
        variants.append((label, {**app_body, **flags}))
    return variants


def _usage(row: dict[str, Any]) -> float | None:
    """Return a row's usage, or None if it is not a number."""
    try:
        return float(row["usage"])
    except (KeyError, TypeError, ValueError):
        return None


def _column(rows: list[dict[str, Any]], key: str) -> list[Any]:
    """Return one field from every row."""
    return [row.get(key) for row in rows]


def compare(answer: Answer, baseline: Answer) -> str:
    """Summarize how an answer differs from the baseline."""
    text = f"HTTP {answer.status}"
    if answer.error:
        return f"{text}, {answer.error}"
    if answer.status >= 400:
        return f"{text}, {answer.body[:200]!r}"
    rows = answer.rows
    if rows is None:
        return f"{text}, no usageArray, {answer.body[:200]!r}"

    notes = [f"{len(rows)} rows"]
    data = answer.data or {}
    extra_top = sorted(set(data) - {"usageArray"})
    if extra_top:
        notes.append(f"top-level fields {extra_top}")
    extra_row = sorted({key for row in rows for key in row} - KNOWN_ROW_KEYS)
    for key in extra_row:
        filled = sum(1 for row in rows if row.get(key) not in (None, ""))
        notes.append(f"NEW row field {key!r} ({filled}/{len(rows)} set)")

    usages = [_usage(row) for row in rows]
    negative = sum(1 for u in usages if u is not None and u < 0)
    if negative:
        notes.append(f"{negative} NEGATIVE usage")
    unreadable = sum(1 for u in usages if u is None)
    if unreadable:
        notes.append(f"{unreadable} unreadable usage")
    temps = sum(1 for row in rows if row.get("temperatureAvg") not in (None, ""))
    notes.append(f"{temps} with temperature")

    base_rows = baseline.rows
    if answer is baseline or base_rows is None:
        if rows:
            notes.append(f"first date {rows[0].get('date')!r}")
        return f"{text}, " + ", ".join(notes)
    if data == baseline.data:
        return f"{text}, {len(rows)} rows, identical to baseline"

    if len(rows) != len(base_rows):
        notes.append(f"row count differs from baseline ({len(base_rows)})")
    for key in ("date", "startDate", "endDate"):
        if _column(rows, key) != _column(base_rows, key):
            first = rows[0].get(key) if rows else None
            notes.append(f"{key} labels differ (first {first!r})")
    if _column(rows, "temperatureAvg") != _column(base_rows, "temperatureAvg"):
        notes.append("temperatures differ")
    base_extra = {key for row in base_rows for key in row} - KNOWN_ROW_KEYS
    for key in sorted(base_extra | set(extra_row)):
        if _column(rows, key) != _column(base_rows, key):
            notes.append(f"{key!r} values differ")

    base_usages = [_usage(row) for row in base_rows]
    changed = sum(1 for a, b in zip(usages, base_usages, strict=False) if a != b)
    if changed:
        total = sum(u or 0.0 for u in usages)
        base_total = sum(u or 0.0 for u in base_usages)
        delta = (
            f"{(total - base_total) / abs(base_total):+.1%}"
            if base_total
            else "baseline total is 0"
        )
        notes.append(f"usage differs in {changed} rows (total {delta})")
    elif len(rows) == len(base_rows):
        notes.append("usage same as baseline")
    return f"{text}, " + ", ".join(notes)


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
        if self.last_answer.status >= 400 or self.last_answer.error:
            raise RuntimeError("the baseline request failed")
        data = self.last_answer.data
        if data is None:
            raise RuntimeError("the baseline answer is not a JSON object")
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


async def check_case(
    client: RecordingDukeEnergy, serial: str, case: Case, dump: Path | None
) -> None:
    """Send the baseline and every variant for one case, and print the result."""
    print(f"  {case.name}  {case.start:%Y-%m-%d} to {case.end:%Y-%m-%d}")
    client.forget()
    try:
        await client.get_energy_usage(
            serial, case.interval, case.period, case.start, case.end
        )
    except Exception as err:  # Kept as a finding, not fatal.
        if client.last_answer is None:
            print(f"    Stopped: {type(err).__name__}: {err}")
            return
        if client.last_answer.status < 400 and not client.last_answer.error:
            reason = f"{type(err).__name__}: {err}"
            print(f"    Note: the library could not read the baseline ({reason})")

    baseline, body, url = client.last_answer, client.last_body, client.last_url
    if baseline is None or body is None or url is None:
        print("    Stopped: the request did not reach the usage endpoint")
        return
    answers = [baseline]
    for label, variant in _variants(body):
        answers.append(await client.send(url, variant, label))

    width = max(len(answer.label) for answer in answers)
    for answer in answers:
        print(f"    {answer.label:<{width}}  {compare(answer, baseline)}")
    if dump is not None:
        _dump(dump, serial, case, answers)


def _dump(directory: Path, serial: str, case: Case, answers: list[Answer]) -> None:
    """Save the raw answers for one case, readable by the owner only."""
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    path = directory / f"{serial[-4:]}_{case.interval}_{case.period}.json"
    content = {
        answer.label: {"status": answer.status, "answer": answer.data or answer.body}
        for answer in answers
    }
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w") as f:
        path.chmod(0o600)
        json.dump(content, f, indent=2)
    print(f"    Saved to {path}")


async def _authenticate(
    session: aiohttp.ClientSession, auth0_client: Auth0Client
) -> DukeEnergyAuth:
    """Load tokens from disk or run the browser OAuth flow."""
    auth = DukeEnergyAuth(session, auth0_client)

    if TOKEN_FILE.exists():
        print(f"Loading tokens from {TOKEN_FILE}...")
        with TOKEN_FILE.open() as f:
            auth.restore_token(json.load(f))
        if _is_complete(auth):
            return auth
        print("They are incomplete, so signing in again.")

    email = input("Duke Energy sign-in email (Enter to skip): ").strip()
    auth_url, _state, code_verifier = auth0_client.get_authorization_url()
    auth_url = _sign_in_url(auth_url, email)
    print()
    print("If the browser doesn't open, manually visit this URL, unchanged:")
    print()
    print(auth_url)
    print()
    webbrowser.open(auth_url)

    print("After logging in, copy the authorization code from the extension.")
    print("Enter the authorization code:")
    code = input("> ").strip()
    if not code:
        print("Error: No code provided")
        sys.exit(1)

    await auth.authenticate_with_code(code, code_verifier)
    if not _is_complete(auth):
        raise DukeEnergyAuthError(
            "Duke's answer has no ID or refresh token. Was the sign-in URL changed?"
        )
    _save_tokens(auth)
    return auth


def _sign_in_url(auth_url: str, email: str) -> str:
    """
    Return the sign-in URL encoded for a browser, with the email filled in.

    The library's URL has raw spaces in its scope, where a copied or clicked
    link can be cut off. The "email" in that scope is a permission name and has
    to stay; the address to sign in with goes in login_hint.
    """
    auth_url = auth_url.replace(" ", "%20")
    return f"{auth_url}&login_hint={quote(email, safe='')}" if email else auth_url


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


async def main() -> None:
    """Run every case for every meter."""
    parser = argparse.ArgumentParser(description="Compare usage graph flags.")
    parser.add_argument("--meter", default="", help="serial number ending")
    parser.add_argument("--dump", type=Path, help="directory for raw answers")
    args = parser.parse_args()

    today = datetime.now(TZ).replace(hour=0, minute=0, second=0, microsecond=0)
    async with aiohttp.ClientSession() as session:
        auth = None
        try:
            auth = await _authenticate(session, Auth0Client(session))
            client = RecordingDukeEnergy(auth)
            meters = await client.get_meters()
            serials = [serial for serial in meters if serial.endswith(args.meter)]
            print(f"Checking {len(serials)} meter(s).")

            for serial in serials:
                print()
                print(f"Meter ...{serial[-4:]} ({meters[serial]['serviceType']})")
                for case in _cases(today):
                    await check_case(client, serial, case, args.dump)
        except DukeEnergyAuthError as err:
            print(f"Authentication error: {err}")
            sys.exit(1)
        finally:
            if auth is not None:
                _save_tokens(auth)


if __name__ == "__main__":
    asyncio.run(main())
