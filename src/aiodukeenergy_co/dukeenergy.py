"""
Duke Energy API client.

This module provides a client for interacting with the Duke Energy API.
The client requires an AbstractDukeEnergyAuth instance for authentication.

Example usage:
    async with aiohttp.ClientSession() as session:
        auth0_client = Auth0Client(session)
        auth = DukeEnergyAuth(session, auth0_client)

        # Initial authentication
        auth_url, state, code_verifier = auth0_client.get_authorization_url()
        # ... user logs in and gets code ...
        await auth.authenticate_with_code(code, code_verifier)

        # Create API client
        client = DukeEnergy(auth)
        accounts = await client.get_accounts()
        meters = await client.get_meters()
"""

from __future__ import annotations

import base64
import binascii
import logging
import re
from datetime import datetime, timedelta
from itertools import count
from typing import TYPE_CHECKING, Any, Literal

import yarl
from zoneinfo import ZoneInfo

from ._redact import mask_id, redact, redact_body, redacted_errors
from .exceptions import DukeEnergyBlockedError, DukeEnergyError

if TYPE_CHECKING:
    from aiohttp import ClientResponse

    from .duke_auth import AbstractDukeEnergyAuth

_BASE_URL = yarl.URL("https://api-v2.cma.duke-energy.app")

_DATE_FORMAT = "%m/%d/%Y"

# All Duke Energy service areas are in Eastern time. Built at import rather
# than per call: the first lookup reads the time zone database from disk,
# which an event loop must not do.
_DUKE_TZ = ZoneInfo("America/New_York")

# The media types aiohttp's ClientResponse.json() accepts by default.
_JSON_CONTENT_TYPE = re.compile(r"^application/(?:[\w.+-]+?\+)?json")

_LOGGER = logging.getLogger(__name__)


def _now_et() -> datetime:
    """Return the current time in Duke Energy's time zone."""
    return datetime.now(_DUKE_TZ)


class DukeEnergy:
    """
    Duke Energy API client.

    This client provides access to the Duke Energy API for retrieving
    account information, meter data, and energy usage.

    The client requires an AbstractDukeEnergyAuth instance for authentication.
    Use DukeEnergyAuth for the standard OAuth flow, or implement a custom
    subclass of AbstractDukeEnergyAuth for integrations like Home Assistant.

    Example usage:
        # Create auth provider
        auth0_client = Auth0Client(session)
        auth = DukeEnergyAuth(session, auth0_client)

        # Authenticate
        auth_url, state, code_verifier = auth0_client.get_authorization_url()
        # ... user logs in ...
        await auth.authenticate_with_code(code, code_verifier)

        # Create API client and access data
        client = DukeEnergy(auth)
        accounts = await client.get_accounts()
        meters = await client.get_meters()
    """

    def __init__(self, auth: AbstractDukeEnergyAuth) -> None:
        """
        Initialize the Duke Energy API client.

        :param auth: Authentication provider implementing AbstractDukeEnergyAuth.
        """
        self._auth = auth
        self._accounts: dict[str, Any] | None = None
        self._meters: dict[str, Any] | None = None

    @property
    def email(self) -> str | None:
        """Get the email from the auth provider."""
        return self._auth.email

    @property
    def internal_user_id(self) -> str | None:
        """Get the internal user ID from the auth provider."""
        return self._auth.internal_user_id

    async def get_accounts(self, fresh: bool = False) -> dict[str, dict[str, Any]]:
        """
        Get account details from Duke Energy.

        :param fresh: Whether to fetch fresh data.
        :returns: Dictionary of account number to account details.
        """
        if self._accounts and not fresh:
            return self._accounts

        account_list = await self._get_json(
            _BASE_URL.joinpath("account", "list"),
            {
                "email": self.email,
                "internalUserID": self.internal_user_id,
                "fetchFreshData": "true",
            },
        )

        # account/list spells BP as "BP" and may omit the source IDs, so
        # normalize each account to the fields usage requests and callers use.
        accounts = {}
        for account in account_list["accounts"]:
            account["primaryBpNumber"] = account.get("primaryBPNumber") or account.get(
                "primaryBpNumber"
            )
            account["srcSysCd"] = account.get("srcSysCd") or "ISU"
            account["srcAcctId"] = account.get("srcAcctId") or account["accountNumber"]
            details = await self._post_json(
                _BASE_URL.joinpath("account", "details"),
                {"accountNumber": account["accountNumber"]},
            )
            accounts[account["accountNumber"]] = {
                **account,
                "details": details,
            }

        self._accounts = accounts
        return self._accounts

    async def get_meters(self, fresh: bool = False) -> dict[str, dict[str, Any]]:
        """
        Get meter details from Duke Energy.

        :param fresh: Whether to fetch fresh data.
        :returns: Dictionary of meter serial number to meter details.
        """
        if self._meters and not fresh:
            return self._meters

        if not self._accounts:
            await self.get_accounts(fresh)

        meters = {}
        for account in self._accounts.values() if self._accounts else []:
            for meter in account["details"]["meterInfo"]:
                meters[meter["serialNum"]] = {
                    **meter,
                    "account": {k: v for k, v in account.items() if k != "details"},
                }

        self._meters = meters
        return self._meters

    async def get_energy_usage(
        self,
        serial_number: str,
        interval: Literal["HOURLY", "DAILY", "MONTHLY"],
        period: Literal["DAY", "WEEK", "YEAR", "BILLINGCYCLE"],
        start_date: datetime,
        end_date: datetime,
        include_temperature: bool = True,
        include_net_metering: bool = True,
    ) -> dict[str, Any]:
        """
        Get energy usage from Duke Energy.

        For HOURLY and DAILY intervals, 'data' maps each interval start to its
        usage and temperature, and 'missing' lists gaps. For MONTHLY (use with
        the YEAR period), 'data' is the raw list of completed billing cycle
        entries, oldest first; the current cycle's start is the last
        entry's endDate plus one day.

        :param serial_number: The serial number of the meter.
        :param interval: The interval (HOURLY, DAILY, or MONTHLY).
        :param period: The period (DAY, WEEK, YEAR, or BILLINGCYCLE).
        :param start_date: The start date.
        :param end_date: The end date.
        :param include_temperature: Whether to ask Duke for temperature data
            (``includeWeatherData``).
        :param include_net_metering: Whether to ask Duke for net metering data
            (``includeNetMetering``), as the Duke app does. Duke has answered
            MONTHLY requests for a net-metered account with HTTP 500 unless
            this is True, so turn it off only to work around a change on
            Duke's side.
        :returns: Dictionary with 'data' and 'missing' keys.
        """
        if not self._meters:
            await self.get_meters()

        meter = self._meters.get(serial_number) if self._meters else None

        if meter is None:
            raise ValueError(f"Meter {mask_id(serial_number)} not found")

        # Duke uses the selected (start) date with the current date's H:M:S:M
        # as the anchor for HOURLY and DAILY series.
        # Monthly queries instead backdate to yesterday, keeping current time.
        # "Now" is taken in start_date's time zone, or in Eastern time for a
        # naive start_date, which then gets a naive anchor (no UTC offset)
        # as before.
        now = _now_et()
        if start_date.tzinfo is not None:
            now = now.astimezone(start_date.tzinfo)
        else:
            now = now.replace(tzinfo=None)
        if interval == "MONTHLY":
            graph_date = now - timedelta(days=1)
        else:
            graph_date = now.replace(
                year=start_date.year,
                month=start_date.month,
                day=start_date.day,
            )

        result = await self._post_json(
            _BASE_URL.joinpath("account", "usage", "graph"),
            {
                "srcSysCd": meter["account"]["srcSysCd"],
                "srcAcctId": meter["account"]["srcAcctId"],
                "meterSerialNumber": meter["serialNum"],
                "serviceType": meter["serviceType"],
                "intervalFrequency": interval,
                "periodType": period,
                "date": graph_date.isoformat(timespec="milliseconds"),
                "agrmtStartDt": datetime.strptime(
                    meter["agreementActiveDate"], "%Y-%m-%d"
                ).strftime(_DATE_FORMAT),
                "agrmtEndDt": datetime.strptime(
                    meter["agreementEndDate"], "%Y-%m-%d"
                ).strftime(_DATE_FORMAT),
                "meterCertDt": datetime.strptime(
                    meter["meterCertificationDate"], "%Y-%m-%d"
                ).strftime(_DATE_FORMAT),
                "startDate": start_date.strftime(_DATE_FORMAT),
                "endDate": end_date.strftime(_DATE_FORMAT),
                "zipCode": meter["account"]["serviceAddressParsed"]["zipCode"],
                # Flags the Duke app (7.12.1) sends on every request, with
                # showYear and includeNetMetering always true.
                "includeWeatherData": include_temperature,
                "showYear": True,
                "includeNetMetering": include_net_metering,
            },
        )

        if interval == "MONTHLY":
            # Raw billing cycle entries; the per-interval reconstruction
            # below only applies to HOURLY and DAILY series.
            return {"data": result["usageArray"], "missing": []}

        usage_array = result["usageArray"]
        usage_len = len(usage_array)
        num_expected_values = (end_date - start_date).days + 1

        # Extract temperature data. HOURLY responses carry one daily average
        # per day of the window in the first rows, unrelated to the hours
        # those rows describe. DAILY rows each carry their own day's value.
        # The API can return fewer rows than the requested window covers
        # (e.g. a window reaching past the meter's data horizon), so never
        # index beyond what actually came back; days without a value fall
        # back to None via the temp_len guard.
        temp = [
            usage_array[i]["temperatureAvg"]
            for i in range(min(num_expected_values, usage_len))
        ]
        temp_len = len(temp)

        # If interval is hourly, multiply the number of values by 24
        if interval == "HOURLY":
            num_expected_values = num_expected_values * 24

        data = {}
        missing = []
        offset = 0
        duplicates = 0
        for i in count():
            # A duplicate hour uses up a pass without advancing the date, so
            # going by passes alone would stop short of the last expected hour.
            step = i - duplicates if interval == "HOURLY" else i
            if i >= usage_len and step >= num_expected_values:
                break

            delta = (
                timedelta(hours=step) if interval == "HOURLY" else timedelta(days=step)
            )
            date = start_date + delta
            n = i - offset

            expected_series = (
                date.strftime("%I %p")
                if interval == "HOURLY"
                else f"{date.month}/{date.strftime('%d/%Y')}"
            )

            # Past the end of the returned array: the window reached beyond
            # the rows the API sent back, so the remaining dates are missing.
            if n >= usage_len:
                missing.append(date)
                continue

            # Skip duplicate dates
            if n > 0 and usage_array[n]["date"] == usage_array[n - 1]["date"]:
                duplicates += 1
                continue

            # Skip missing dates
            if usage_array[n]["date"] != expected_series:
                missing.append(date)
                offset += 1
                continue

            if not float(usage_array[n]["usage"]) > 0:
                missing.append(date)
                continue

            # HOURLY rows can be missing or repeated (e.g. DST changes), so
            # the row position does not give the day; the date does.
            t = (date.date() - start_date.date()).days if interval == "HOURLY" else n
            data[date] = {
                "energy": float(usage_array[n]["usage"]),
                "temperature": temp[t] if t < temp_len else None,
            }

        return {"data": data, "missing": missing}

    async def get_invoices(self, account_number: str) -> list[dict[str, Any]]:
        """
        Get the invoice list for an account, most recent first.

        :param account_number: The account number.
        :returns: List of invoice dictionaries.
        """
        if not self._accounts:
            await self.get_accounts()

        account = self._accounts.get(account_number) if self._accounts else None

        if account is None:
            raise ValueError(f"Account {mask_id(account_number)} not found")

        result = await self._post_json(
            _BASE_URL.joinpath("billing-and-payment", "invoice", "list"),
            {"accountNumber": account["accountNumber"]},
        )
        return result["invoices"] or []

    async def get_invoice_pdf(self, invoice_id: str) -> bytes | None:
        """
        Get an invoice's bill as a PDF.

        The response is close to 1 MB, far larger than any other call, and an
        issued bill does not change. Fetch it once per invoice rather than on
        every poll.

        :param invoice_id: The ``invId`` of an invoice from :meth:`get_invoices`.
        :returns: The PDF file's bytes, or None if Duke has no PDF for it.
        :raises DukeEnergyError: If the returned data is not a PDF.
        """
        result = await self._post_json(
            _BASE_URL.joinpath("billing-and-payment", "invoice", "image"),
            {"invoiceId": invoice_id},
            log_response=False,
        )
        image_data = result.get("imageData")
        if not image_data:
            return None

        try:
            pdf = base64.b64decode(image_data)
        except (binascii.Error, ValueError) as err:
            raise DukeEnergyError("Invoice image is not valid base64") from err

        if not pdf.startswith(b"%PDF-"):
            raise DukeEnergyError("Invoice image is not a PDF")

        return pdf

    async def get_billing_payment_info(
        self, include_closed: bool = True
    ) -> dict[str, dict[str, Any]]:
        """
        Get billing and payment info for each account.

        Each account includes its balance, dueDate, and abbreviatedBillStatus,
        among other billing and payment details.

        :param include_closed: Whether to include closed accounts.
        :returns: Dictionary of account number to billing and payment info.
        """
        result = await self._get_json(
            _BASE_URL.joinpath(
                "billing-and-payment", "multi-account-payment", "info-v3"
            ),
            {"includeClosedAccounts": "1" if include_closed else "0"},
        )
        return {account["accountNumber"]: account for account in result["accounts"]}

    async def get_monthly_usage(
        self,
        serial_number: str,
        period: Literal["DAY", "WEEK", "BILLINGCYCLE"] = "BILLINGCYCLE",
        start_date: datetime | None = None,
    ) -> dict[str, Any]:
        """
        Get summarized usage and bill comparison from Duke Energy.

        Returns a summary for this period, the last period, and the same
        period one year ago, each with usage, bill, days, and averageTemp.

        For BILLINGCYCLE, ``start_date`` should be the current cycle's start:
        the most recent invoice's ``billEndDate`` plus one day. Fetch invoices
        once with :meth:`get_invoices` and reuse the derived date across meters
        on the same account. When omitted, ``start_date`` defaults to yesterday,
        which only returns the yesterday's usage for 'this bill cycle'.
        "Yesterday" is in Eastern time, where all Duke service areas are,
        whatever the host's time zone.

        :param serial_number: The serial number of the meter.
        :param period: The period (DAY, WEEK, or BILLINGCYCLE).
        :param start_date: The period start date. Defaults to yesterday (Eastern).
        :returns: Dictionary with 'thisPeriod', 'lastPeriod', and
            'lastYearPeriod' keys.
        """
        if not self._meters:
            await self.get_meters()

        meter = self._meters.get(serial_number) if self._meters else None

        if meter is None:
            raise ValueError(f"Meter {mask_id(serial_number)} not found")

        # endDate is always yesterday in Eastern time, wherever this runs;
        # startDate defaults to it when not given.
        end_date = _now_et() - timedelta(days=1)
        if start_date is None:
            start_date = end_date

        return await self._post_json(
            _BASE_URL.joinpath("account", "usage", "comparison"),
            {
                "accountNumber": meter["account"]["accountNumber"],
                "serviceType": meter["serviceType"],
                "unitOfMeasure": "CCF" if meter["serviceType"] == "GAS" else "KWH",
                "meterNumber": meter["serialNum"],
                "isCertifiedSmartMeter": meter["isCertifiedSmartMeter"],
                "periodType": period,
                "startDate": start_date.strftime(_DATE_FORMAT),
                "endDate": end_date.strftime(_DATE_FORMAT),
                "zipCode": meter["account"]["serviceAddressParsed"]["zipCode"],
            },
        )

    async def _get_json(
        self, url: yarl.URL, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """
        Get JSON from the Duke Energy API.

        :param url: URL to request.
        :param params: Query parameters.
        :returns: JSON response as dictionary.
        """
        _LOGGER.debug("Calling %s with params: %s", url, redact(params))

        with redacted_errors():
            async with await self._auth.request(
                "GET", url, params=params or {}
            ) as response:
                json_data = await self._read_json(response, url, params)
        if _LOGGER.isEnabledFor(logging.DEBUG):
            # Redacting copies the whole response; skip it when nothing is logged.
            _LOGGER.debug("JSON from %s: %s", url, redact(json_data))
        return json_data

    async def _post_json(
        self,
        url: yarl.URL,
        body: dict[str, Any] | None = None,
        *,
        log_response: bool = True,
    ) -> dict[str, Any]:
        """
        Post JSON to the Duke Energy API and return JSON response.

        :param url: URL to request.
        :param body: JSON body.
        :param log_response: Whether to include the JSON in debug logs. Turn off
            for large responses.
        :returns: JSON response as dictionary.
        """
        _LOGGER.debug("Posting to %s with body: %s", url, redact(body))

        with redacted_errors():
            async with await self._auth.request(
                "POST", url, json=body or {}
            ) as response:
                json_data = await self._read_json(response, url, body)
        if log_response and _LOGGER.isEnabledFor(logging.DEBUG):
            # Redacting copies the whole response; skip it when nothing is logged.
            _LOGGER.debug("JSON from %s: %s", url, redact(json_data))
        return json_data

    @staticmethod
    async def _read_json(
        response: ClientResponse, url: yarl.URL, sent: dict[str, Any] | None
    ) -> Any:
        """
        Check a data response's status and type, and return its JSON.

        :param response: The response, inside its ``async with`` block.
        :param url: URL requested, for logs.
        :param sent: The request's query parameters or JSON body, kept out of
            logged response bodies.
        :returns: The decoded JSON.
        :raises aiohttp.ClientResponseError: If the status is an error.
        :raises DukeEnergyBlockedError: If a success status came with a body
            that is not JSON: a CDN/WAF page rather than the API's answer.
        """
        _LOGGER.debug("Response from %s: %s", url, response.status)
        if not response.ok:
            error_body = await response.text()
            _LOGGER.debug(
                "Error response body from %s: %s",
                url,
                redact_body(error_body, sent),
            )
        response.raise_for_status()
        if not _JSON_CONTENT_TYPE.match(response.content_type.lower()):
            # Non-JSON means the request never reached Duke's API, as in the
            # token exchange. Error statuses stay ClientResponseError whatever
            # their body: callers read some 4xx responses as "no data for
            # this range", and what Duke sends then is not yet known.
            body = await response.text(errors="replace")
            _LOGGER.debug(
                "Blocked response body from %s: %s", url, redact_body(body, sent)
            )
            raise DukeEnergyBlockedError(
                f"Duke Energy request to {url.path} blocked: {response.status} "
                f"({response.content_type})"
            )
        return await response.json()
