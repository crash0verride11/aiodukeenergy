"""Tests for aiodukeenergy_co library."""

import asyncio
import base64
import logging
import re
from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock

import aiohttp
import pytest
import yarl
from aiointercept import aiointercept
from zoneinfo import ZoneInfo

from aiodukeenergy_co import (
    AbstractDukeEnergyAuth,
    Auth0Client,
    DukeEnergy,
    DukeEnergyAuth,
    DukeEnergyBlockedError,
    DukeEnergyError,
)
from aiodukeenergy_co import dukeenergy as dukeenergy_module

_ET = ZoneInfo("America/New_York")
# 8pm EST on Dec 6, already Dec 7 in UTC: a UTC host's local date runs a day
# ahead of Duke's here.
_LATE_EVENING_ET = datetime(2026, 12, 7, 1, 0, tzinfo=timezone.utc).astimezone(_ET)


# Create a valid-looking JWT for testing (not cryptographically valid, but parseable)
def _create_test_jwt(exp_offset_seconds: int = 3600, **extra_claims: str) -> str:
    """Create a test JWT token with configurable expiration."""
    import base64
    import json

    header = (
        base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode())
        .rstrip(b"=")
        .decode()
    )
    exp = int(
        (datetime.now(timezone.utc) + timedelta(seconds=exp_offset_seconds)).timestamp()
    )
    payload_data = {
        "sub": "auth0|TEST",
        "email": "TEST@EXAMPLE.COM",
        "internal_identifier": "DUKE_TEST_USER",
        "exp": exp,
        **extra_claims,
    }
    payload = (
        base64.urlsafe_b64encode(json.dumps(payload_data).encode())
        .rstrip(b"=")
        .decode()
    )
    signature = base64.urlsafe_b64encode(b"fake_signature").rstrip(b"=").decode()
    return f"{header}.{payload}.{signature}"


@pytest.fixture
def mock_auth0_token_response():
    """Create a mock Auth0 token response."""
    return {
        "access_token": _create_test_jwt(),
        "refresh_token": "refresh_token_value",
        "id_token": _create_test_jwt(de_auth="encrypted_auth_data"),
        "token_type": "Bearer",
        "expires_in": 86400,
    }


@pytest.fixture
def mock_duke_token_response():
    """Create a mock Duke Energy API token response."""
    return {
        "access_token": _create_test_jwt(),
        "internalUserID": "DUKE_TEST_USER",
        "email": "TEST@EXAMPLE.COM",
    }


@pytest.fixture
def mock_account_list_response():
    """Create a mock account list response."""
    return {
        "accounts": [
            {
                "accountNumber": "accountNumber",
                "primaryBpNumber": "primaryBpNumber",
                "serviceAddressParsed": {
                    "zipCode": "zipCode",
                    "addressLine1": "123 Test St",
                    "city": "Test City",
                    "state": "NC",
                },
                "srcSysCd": "srcSysCd",
                "srcAcctId": "srcAcctId",
                "srcAcctId2": "srcAcctId2",
            }
        ],
        "relatedBpNumber": "relatedBpNumber",
    }


@pytest.fixture
def mock_account_list_response_new():
    """Create a mock account list response without source IDs."""
    return {
        "accounts": [
            {
                "accountNumber": "accountNumber",
                "primaryBPNumber": "primaryBPNumber",
                "serviceAddressParsed": {
                    "zipCode": "zipCode",
                    "addressLine1": "123 Test St",
                    "city": "Test City",
                    "state": "NC",
                },
            }
        ],
        "relatedBPNumber": "relatedBPNumber",
    }


@pytest.fixture
def mock_account_details_response():
    """Create a mock account details response."""
    return {
        "meterInfo": [
            {
                "serviceType": "ELECTRIC",
                "serialNum": "serialNum",
                "agreementActiveDate": "2000-01-01",
                "agreementEndDate": "2999-01-01",
                "isCertifiedSmartMeter": True,
                "meterCertificationDate": "2020-01-01",
            }
        ],
    }


@pytest.fixture
def mock_usage_data():
    """Create mock usage data for hourly interval."""
    hour_formats = [
        "12 AM",
        "01 AM",
        "02 AM",
        "03 AM",
        "04 AM",
        "05 AM",
        "06 AM",
        "07 AM",
        "08 AM",
        "09 AM",
        "10 AM",
        "11 AM",
        "12 PM",
        "01 PM",
        "02 PM",
        "03 PM",
        "04 PM",
        "05 PM",
        "06 PM",
        "07 PM",
        "08 PM",
        "09 PM",
        "10 PM",
        "11 PM",
    ]

    hourly_data = []
    for day in range(31):
        for hour in range(24):
            idx = day * 24 + hour
            # Skip 02 AM on first day to simulate missing data
            if day == 0 and hour == 2:
                continue
            hourly_data.append(
                {
                    "date": hour_formats[hour],
                    "usage": str(idx),
                    "temperatureAvg": 30,
                }
            )
    return hourly_data


@pytest.fixture
def mock_daily_usage_data():
    """Create mock usage data for daily interval."""
    daily_data = []
    start = datetime.strptime("2024-01-01", "%Y-%m-%d")

    for day in range(31):
        current_date = start + timedelta(days=day)
        date_str = f"{current_date.month}/{current_date.strftime('%d/%Y')}"
        # Day 3 (index 2) will have 0 usage (detected as missing)
        usage_value = "0" if day == 2 else str(day * 10)
        daily_data.append(
            {
                "date": date_str,
                "usage": usage_value,
                "temperatureAvg": 30,
            }
        )

    return daily_data


@pytest.fixture
def mock_invoice_list_response():
    """Create a mock invoice list response (most recent first)."""
    return {
        "invoices": [
            {
                "billStartDate": "2024-05-28",
                "billEndDate": "2024-06-26",
                "billDays": "30",
                "invAmt": "100.000",
                "invId": "200000000002",
            },
            {
                "billStartDate": "2024-04-29",
                "billEndDate": "2024-05-27",
                "billDays": "29",
                "invAmt": "90.000",
                "invId": "200000000001",
            },
        ],
    }


@pytest.fixture
def mock_billing_payment_info_response():
    """Create a mock billing and payment info response."""
    return {
        "accounts": [
            {
                "accountNumber": "accountNumber",
                "balance": 100.00,
                "dueDate": "2024-07-22",
                "message": "The balance on this account is $100.00.",
                "messageCode": "144",
                "cpiMessagePriority": "LOW",
                "serviceAddress": "123 Test St Test City, NC 00000",
                "nickname": "",
                "allowedPaymentMethods": ["BY_MAIL", "BANK_ACCOUNT"],
                "abbreviatedBillStatus": "PAYMENT SCHEDULED",
                "usePrimaryBPForDirectDebitAndKubra": False,
                "hasSpeedpayFee": True,
                "digitalPaymentIneligible": False,
            }
        ],
    }


@pytest.fixture
def mock_monthly_usage_data():
    """Create mock summarized monthly usage data."""
    return {
        "lastPeriod": {
            "averageTemp": "60",
            "bill": 100.00,
            "days": "30",
            "totalUsage": 500.00,
        },
        "lastYearPeriod": {
            "averageTemp": "65",
            "bill": 150.00,
            "days": "31",
            "totalUsage": 750.00,
        },
        "thisPeriod": {
            "averageTemp": "70",
            "bill": None,
            "days": "15",
            "totalUsage": 250.00,
        },
    }


@pytest.fixture
def mock_duplicate_hours_data():
    """Create mock usage data with duplicate hours (simulating DST fall back)."""
    hour_formats = [
        "12 AM",
        "01 AM",
        "02 AM",
        "03 AM",
        "04 AM",
        "05 AM",
        "06 AM",
        "07 AM",
        "08 AM",
        "09 AM",
        "10 AM",
        "11 AM",
        "12 PM",
        "01 PM",
        "02 PM",
        "03 PM",
        "04 PM",
        "05 PM",
        "06 PM",
        "07 PM",
        "08 PM",
        "09 PM",
        "10 PM",
        "11 PM",
    ]

    hourly_data = []
    for day in range(2):  # Just use 2 days for this test
        for hour in range(24):
            idx = day * 24 + hour

            # Add the regular entry
            hourly_data.append(
                {"date": hour_formats[hour], "usage": str(idx), "temperatureAvg": 30}
            )

            # For day 1, duplicate the 1 AM hour to simulate DST fall back
            if day == 1 and hour == 1:
                hourly_data.append(
                    {
                        "date": hour_formats[hour],
                        "usage": str(900),  # Special value for the duplicate hour
                        "temperatureAvg": 25,
                    }
                )

    return hourly_data


def _make_hourly_rows(days, omit=(), duplicate=(), zero=()):
    """
    Create hourly rows with a distinct temperature per day.

    As Duke does, the daily averages sit in the first rows of the response (one
    per day, whatever hour the row describes) and are None after that. The
    omit, duplicate, and zero arguments hold (day, hour) pairs.
    """
    rows: list[dict[str, Any]] = []
    for day in range(days):
        for hour in range(24):
            if (day, hour) in omit:
                continue
            row = {
                "date": datetime(2024, 1, 1, hour).strftime("%I %p"),
                "usage": "0" if (day, hour) in zero else str(day * 24 + hour + 1),
            }
            rows.extend(dict(row) for _ in range(1 + ((day, hour) in duplicate)))

    for idx, row in enumerate(rows):
        row["temperatureAvg"] = _day_temperature(idx) if idx < days else None
    return rows


def _day_temperature(day):
    """Return the distinct synthetic temperature used for a day of the window."""
    return f"{50 + day}.25"


def setup_api_mocks(mocked, account_list, account_details, usage_data=None):
    """Set up the mocked responses for Duke Energy API."""
    # Mock account list
    pattern = re.compile(r"^https://api-v2\.cma\.duke-energy\.app/account/list")
    mocked.get(pattern, payload=account_list, repeat=True)

    # Mock account details
    pattern = re.compile(r"^https://api-v2\.cma\.duke-energy\.app/account/details")
    mocked.post(pattern, payload=account_details, repeat=True)

    # Mock usage graph
    if usage_data is not None:
        pattern = re.compile(
            r"^https://api-v2\.cma\.duke-energy\.app/account/usage/graph"
        )
        mocked.post(pattern, payload={"usageArray": usage_data}, repeat=True)


def setup_auth_mocks(mocked, mock_duke_token_response, mock_auth0_token_response=None):
    """Set up authentication mocks."""
    # Mock Duke Energy API token exchange
    mocked.post(
        "https://api-v2.cma.duke-energy.app/login/auth-token",
        payload=mock_duke_token_response,
        repeat=True,
    )

    # Mock Auth0 token endpoint
    if mock_auth0_token_response:
        mocked.post(
            "https://login.duke-energy.com/oauth/token",
            payload=mock_auth0_token_response,
            repeat=True,
        )


def _billing_request_params(mocked):
    """Return the query params of the last billing-and-payment info request."""
    for (method, url), calls in mocked.requests.items():
        if method == "GET" and "info-v3" in str(url):
            # params may be recorded in kwargs or folded into the URL query.
            params = calls[-1].kwargs.get("params")
            return params if params is not None else url.query
    raise AssertionError("No billing-and-payment info request recorded")


@pytest.fixture
def mock_session():
    """Create a mock aiohttp session."""
    return aiohttp.ClientSession()


class MockAuth(AbstractDukeEnergyAuth):
    """Mock auth implementation for testing DukeEnergy client."""

    def __init__(self, session, email="TEST@EXAMPLE.COM", user_id="DUKE_TEST_USER"):
        super().__init__(session)
        self._email = email
        self._internal_user_id = user_id
        self._mock_responses = {}

    async def async_get_id_token(self) -> str:
        return _create_test_jwt()

    def set_mock_response(self, url_pattern: str, response: dict[str, Any]) -> None:
        """Set a mock response for a URL pattern."""
        self._mock_responses[url_pattern] = response


class TestClientCreation:
    """Tests for DukeEnergy client creation."""

    @pytest.mark.asyncio
    async def test_create_client_with_mock_auth(self):
        """Creating a client with mock auth works as expected."""
        async with aiohttp.ClientSession() as session:
            auth = MockAuth(session)
            client = DukeEnergy(auth)
            assert client.email == "TEST@EXAMPLE.COM"
            assert client.internal_user_id == "DUKE_TEST_USER"

    @pytest.mark.asyncio
    async def test_create_duke_energy_auth_with_tokens(self):
        """Creating DukeEnergyAuth with pre-provided tokens works."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_refresh = "refresh_token_value"
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token=test_refresh,
                id_token=test_id_token,
            )
            # Email should be populated from id_token
            assert auth.email == "TEST@EXAMPLE.COM"
            assert auth.internal_user_id == "DUKE_TEST_USER"

    @pytest.mark.asyncio
    async def test_duke_energy_auth_token_property(self):
        """Test that token property returns serializable dict."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_refresh = "refresh_token_value"
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token=test_refresh,
                id_token=test_id_token,
            )
            token_dict = auth.token
            assert token_dict is not None
            assert token_dict["access_token"] == test_token
            assert token_dict["refresh_token"] == test_refresh
            assert token_dict["id_token"] == test_id_token


class TestAuthorizationURL:
    """Tests for authorization URL generation."""

    @pytest.mark.asyncio
    async def test_get_authorization_url(self):
        """Test generating authorization URL."""
        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)

            auth_url, state, code_verifier = auth0_client.get_authorization_url()

            # Check URL structure
            assert auth_url.startswith("https://login.duke-energy.com/authorize")
            assert "client_id=" in auth_url
            assert "redirect_uri=" in auth_url
            assert "response_type=code" in auth_url
            assert "code_challenge=" in auth_url
            assert "code_challenge_method=S256" in auth_url
            assert "state=" in auth_url

            # State and code_verifier should be non-empty
            assert len(state) > 0
            assert len(code_verifier) > 0


class TestCodeExchange:
    """Tests for authorization code exchange."""

    @pytest.mark.asyncio
    async def test_authenticate_with_code(
        self,
        mock_auth0_token_response,
        mock_duke_token_response,
    ):
        """Test exchanging authorization code for tokens."""
        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)

            # Generate auth URL first (to get code_verifier)
            auth_url, state, code_verifier = auth0_client.get_authorization_url()

            auth = DukeEnergyAuth(session, auth0_client)

            async with aiointercept(mock_external_urls=True) as mocked:
                # Mock Auth0 token endpoint
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    payload=mock_auth0_token_response,
                )

                # Mock Duke Energy API token exchange
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    payload=mock_duke_token_response,
                )

                # Exchange code
                result = await auth.authenticate_with_code(
                    "test_auth_code", code_verifier
                )

                assert "access_token" in result
                assert auth.token is not None
                assert auth.internal_user_id == "DUKE_TEST_USER"

    @pytest.mark.asyncio
    async def test_get_id_token_without_authentication(self):
        """Test that async_get_id_token fails without authentication."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0_client)

            with pytest.raises(DukeEnergyAuthError, match="Not authenticated"):
                await auth.async_get_id_token()


class TestTokenRefresh:
    """Tests for token refresh functionality."""

    @pytest.mark.asyncio
    async def test_refresh_expired_token(
        self,
        mock_auth0_token_response,
        mock_duke_token_response,
        mock_account_list_response,
    ):
        """Test that expired tokens are automatically refreshed."""
        # Create an expired token
        expired_token = _create_test_jwt(exp_offset_seconds=-3600)
        expired_id_token = _create_test_jwt(exp_offset_seconds=-3600)
        fresh_token = _create_test_jwt(exp_offset_seconds=3600)
        fresh_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=expired_token,
                refresh_token="refresh_token",  # noqa: S106
                id_token=expired_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                # Mock token refresh
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    payload={
                        **mock_auth0_token_response,
                        "access_token": fresh_token,
                        "id_token": fresh_id_token,
                    },
                )

                # Mock Duke Energy API token exchange (for the refreshed token)
                setup_auth_mocks(mocked, mock_duke_token_response)

                # Mock account list endpoint
                setup_api_mocks(mocked, mock_account_list_response, {"meterInfo": []})

                # Create client and trigger API call (which triggers token refresh)
                client = DukeEnergy(auth)
                await client.get_accounts()

                # Token should now be refreshed
                token = auth.token
                assert token is not None
                assert token["access_token"] == fresh_token


class TestAccountAPI:
    """Tests for account-related API calls."""

    @pytest.mark.asyncio
    async def test_get_accounts(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """Test getting account information."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )

                client = DukeEnergy(auth)
                accounts = await client.get_accounts()

                assert len(accounts) == 1
                assert "accountNumber" in accounts
                assert accounts["accountNumber"]["srcSysCd"] == "srcSysCd"

    @pytest.mark.asyncio
    async def test_get_accounts_without_source_ids(
        self,
        mock_duke_token_response,
        mock_account_list_response_new,
        mock_account_details_response,
        mock_usage_data,
    ):
        """Test missing source IDs default to ISU and the account number."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response_new,
                    mock_account_details_response,
                    mock_usage_data,
                )

                client = DukeEnergy(auth)
                await client.get_energy_usage(
                    "serialNum",
                    "HOURLY",
                    "DAY",
                    datetime(2024, 1, 1),
                    datetime(2024, 1, 1),
                )

                details_body = next(
                    calls[0].kwargs["json"]
                    for (method, url), calls in mocked.requests.items()
                    if url.path == "/account/details"
                )
                assert details_body == {"accountNumber": "accountNumber"}

                usage_body = next(
                    calls[0].kwargs["json"]
                    for (method, url), calls in mocked.requests.items()
                    if url.path == "/account/usage/graph"
                )
                assert usage_body["srcSysCd"] == "ISU"
                assert usage_body["srcAcctId"] == "accountNumber"
                assert "srcAcctId2" not in usage_body

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("kwargs", "weather", "net_metering"),
        [
            ({}, True, True),
            ({"include_temperature": False}, False, True),
            ({"include_net_metering": False}, True, False),
        ],
        ids=["defaults", "no-temperature", "no-net-metering"],
    )
    async def test_usage_request_matches_app(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_usage_data,
        kwargs,
        weather,
        net_metering,
    ):
        """Test the usage request carries the app's flags and no srcAcctId2."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    mock_usage_data,
                )

                client = DukeEnergy(auth)
                await client.get_energy_usage(
                    "serialNum",
                    "HOURLY",
                    "DAY",
                    datetime(2024, 1, 1),
                    datetime(2024, 1, 1),
                    **kwargs,
                )

                usage_body = next(
                    calls[0].kwargs["json"]
                    for (method, url), calls in mocked.requests.items()
                    if url.path == "/account/usage/graph"
                )
                # Real booleans, as the app sends them.
                assert usage_body["includeWeatherData"] is weather
                assert usage_body["showYear"] is True
                assert usage_body["includeNetMetering"] is net_metering
                # The Duke app doesn't send srcAcctId2, and Duke answers the
                # same without it.
                assert usage_body["srcAcctId"] == "srcAcctId"
                assert "srcAcctId2" not in usage_body

    @pytest.mark.asyncio
    async def test_get_meters(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """Test getting meter information."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )

                client = DukeEnergy(auth)
                meters = await client.get_meters()

                assert len(meters) == 1
                assert "serialNum" in meters
                assert meters["serialNum"]["serviceType"] == "ELECTRIC"

    @pytest.mark.asyncio
    async def test_get_billing_payment_info(
        self,
        mock_duke_token_response,
        mock_billing_payment_info_response,
    ):
        """Test getting billing and payment info for each account."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/billing-and-payment"
                    r"/multi-account-payment/info-v3"
                )
                mocked.get(
                    pattern,
                    payload=mock_billing_payment_info_response,
                    repeat=True,
                )

                client = DukeEnergy(auth)
                info = await client.get_billing_payment_info()

                assert len(info) == 1
                account = info["accountNumber"]
                assert account["balance"] == 100.00
                assert account["dueDate"] == "2024-07-22"
                assert account["abbreviatedBillStatus"] == "PAYMENT SCHEDULED"

                # Closed accounts are included by default (includeClosedAccounts=1)
                assert _billing_request_params(mocked)["includeClosedAccounts"] == "1"

    @pytest.mark.asyncio
    async def test_get_billing_payment_info_exclude_closed(
        self,
        mock_duke_token_response,
        mock_billing_payment_info_response,
    ):
        """Test excluding closed accounts sends includeClosedAccounts=0."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/billing-and-payment"
                    r"/multi-account-payment/info-v3"
                )
                mocked.get(
                    pattern,
                    payload=mock_billing_payment_info_response,
                    repeat=True,
                )

                client = DukeEnergy(auth)
                await client.get_billing_payment_info(include_closed=False)

                assert _billing_request_params(mocked)["includeClosedAccounts"] == "0"


class TestUsageAPI:
    """Tests for energy usage API calls."""

    @pytest.mark.asyncio
    async def test_hourly_energy_usage(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_usage_data,
    ):
        """Test getting hourly energy usage."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    mock_usage_data,
                )

                client = DukeEnergy(auth)

                # Get meters first
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                # Query for energy usage
                start = datetime.strptime("2024-01-01", "%Y-%m-%d")
                end = datetime.strptime("2024-01-31", "%Y-%m-%d")
                result = await client.get_energy_usage(
                    serial_number,
                    "HOURLY",
                    "DAY",
                    start,
                    end,
                )

                # Check results
                assert len(result["data"]) == (31 * 24) - 2
                assert len(result["missing"]) == 2
                assert result["missing"][0] == start  # First hour on first day
                assert result["missing"][1] == start + timedelta(hours=2)  # 02 AM
                assert list(result["data"].values())[-1].get("temperature") == 30

    @pytest.mark.asyncio
    async def test_daily_energy_usage(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_daily_usage_data,
    ):
        """Test getting daily energy usage."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    mock_daily_usage_data,
                )

                client = DukeEnergy(auth)

                # Get meters first
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                # Query for energy usage
                start = datetime.strptime("2024-01-01", "%Y-%m-%d")
                end = datetime.strptime("2024-01-31", "%Y-%m-%d")
                result = await client.get_energy_usage(
                    serial_number,
                    "DAILY",
                    "BILLINGCYCLE",
                    start,
                    end,
                )

                # Check results
                assert len(result["data"]) > 0, "No data was processed"
                assert len(result["missing"]) > 0, "No missing days detected"

                # Day 3 should be missing (0 usage)
                missing_day = start + timedelta(days=2)
                assert missing_day in result["missing"]

    @pytest.mark.asyncio
    async def test_get_invoices(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_invoice_list_response,
    ):
        """Test getting the invoice list for an account."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )
                invoice_url = yarl.URL(
                    "https://api-v2.cma.duke-energy.app"
                    "/billing-and-payment/invoice/list"
                )
                mocked.post(
                    invoice_url, payload=mock_invoice_list_response, repeat=True
                )

                client = DukeEnergy(auth)
                await client.get_accounts()

                invoices = await client.get_invoices("accountNumber")

                assert len(invoices) == 2
                assert invoices[0]["billEndDate"] == "2024-06-26"

                sent = mocked.requests[("POST", invoice_url)][-1].kwargs["json"]
                assert sent == {"accountNumber": "accountNumber"}

    @pytest.mark.asyncio
    async def test_get_invoices_null(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """Test that a null invoice list is returned as an empty list."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )
                mocked.post(
                    "https://api-v2.cma.duke-energy.app"
                    "/billing-and-payment/invoice/list",
                    payload={"invoices": None},
                )

                client = DukeEnergy(auth)

                assert await client.get_invoices("accountNumber") == []

    @pytest.mark.asyncio
    async def test_get_invoice_pdf(self, mock_duke_token_response, caplog):
        """Test getting an invoice's PDF, without logging its contents."""
        pdf = b"%PDF-1.4\nbill\n%%EOF"
        image_data = base64.b64encode(pdf).decode()

        async with aiohttp.ClientSession() as session:
            auth = DukeEnergyAuth(
                session,
                Auth0Client(session),
                access_token=_create_test_jwt(exp_offset_seconds=3600),
                refresh_token="refresh",  # noqa: S106
                id_token=_create_test_jwt(exp_offset_seconds=3600),
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                url = yarl.URL(
                    "https://api-v2.cma.duke-energy.app"
                    "/billing-and-payment/invoice/image"
                )
                mocked.post(url, payload={"imageData": image_data})

                client = DukeEnergy(auth)
                with caplog.at_level(logging.DEBUG):
                    assert await client.get_invoice_pdf("200000000002") == pdf

                sent = mocked.requests[("POST", url)][-1].kwargs["json"]
                assert sent == {"invoiceId": "200000000002"}

        assert image_data not in caplog.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize("payload", [{}, {"imageData": None}, {"imageData": ""}])
    async def test_get_invoice_pdf_none(self, mock_duke_token_response, payload):
        """Test that an invoice without a PDF returns None."""
        async with aiohttp.ClientSession() as session:
            auth = DukeEnergyAuth(
                session,
                Auth0Client(session),
                access_token=_create_test_jwt(exp_offset_seconds=3600),
                refresh_token="refresh",  # noqa: S106
                id_token=_create_test_jwt(exp_offset_seconds=3600),
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                mocked.post(
                    "https://api-v2.cma.duke-energy.app"
                    "/billing-and-payment/invoice/image",
                    payload=payload,
                )

                client = DukeEnergy(auth)
                assert await client.get_invoice_pdf("200000000002") is None

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "image_data",
        ["abc", "not ascii \u00e9", base64.b64encode(b"GIF89a").decode()],
    )
    async def test_get_invoice_pdf_not_a_pdf(
        self, mock_duke_token_response, image_data
    ):
        """Test that data that is not a PDF raises DukeEnergyError."""
        async with aiohttp.ClientSession() as session:
            auth = DukeEnergyAuth(
                session,
                Auth0Client(session),
                access_token=_create_test_jwt(exp_offset_seconds=3600),
                refresh_token="refresh",  # noqa: S106
                id_token=_create_test_jwt(exp_offset_seconds=3600),
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                mocked.post(
                    "https://api-v2.cma.duke-energy.app"
                    "/billing-and-payment/invoice/image",
                    payload={"imageData": image_data},
                )

                client = DukeEnergy(auth)
                with pytest.raises(DukeEnergyError):
                    await client.get_invoice_pdf("200000000002")

    @pytest.mark.asyncio
    async def test_get_invoices_invalid_account(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """Test that get_invoices raises ValueError for an unknown account."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )

                client = DukeEnergy(auth)
                await client.get_accounts()

                with pytest.raises(
                    ValueError, match=r"Account \*\*REDACTED\*\* not found"
                ):
                    await client.get_invoices("bogus")

    @pytest.mark.asyncio
    async def test_monthly_usage(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_invoice_list_response,
        mock_monthly_usage_data,
    ):
        """Test getting summarized monthly usage."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )
                invoice_pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app"
                    r"/billing-and-payment/invoice/list"
                )
                mocked.post(
                    invoice_pattern, payload=mock_invoice_list_response, repeat=True
                )
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/account/usage/comparison"
                )
                mocked.post(pattern, payload=mock_monthly_usage_data, repeat=True)

                client = DukeEnergy(auth)

                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                # Caller derives the cycle start from the latest invoice's
                # billEndDate + 1 day and passes it in.
                invoices = await client.get_invoices("accountNumber")
                start_date = datetime.strptime(
                    invoices[0]["billEndDate"], "%Y-%m-%d"
                ) + timedelta(days=1)
                result = await client.get_monthly_usage(
                    serial_number, "BILLINGCYCLE", start_date
                )

                assert result == mock_monthly_usage_data
                # A null bill (current, unbilled period) surfaces as None
                assert result["thisPeriod"]["bill"] is None
                assert result["lastPeriod"]["bill"] == 100.00

                # The passed-in startDate is sent; endDate is yesterday.
                monthly_url = yarl.URL(
                    "https://api-v2.cma.duke-energy.app/account/usage/comparison"
                )
                monthly_request = mocked.requests[("POST", monthly_url)][-1]
                sent = monthly_request.kwargs["json"]
                assert sent["startDate"] == "06/27/2024"
                assert sent["periodType"] == "BILLINGCYCLE"
                yesterday = datetime.now(_ET) - timedelta(days=1)
                assert sent["endDate"] == yesterday.strftime("%m/%d/%Y")
                # comparison identifies the account by number, not source IDs
                assert sent["accountNumber"] == "accountNumber"
                assert "srcSysCd" not in sent
                assert "srcAcctId" not in sent

    @pytest.mark.asyncio
    async def test_monthly_usage_defaults_to_yesterday(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_monthly_usage_data,
    ):
        """Test that omitting start_date sends yesterday for both dates."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/account/usage/comparison"
                )
                mocked.post(pattern, payload=mock_monthly_usage_data, repeat=True)

                client = DukeEnergy(auth)
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                await client.get_monthly_usage(serial_number)

                monthly_url = yarl.URL(
                    "https://api-v2.cma.duke-energy.app/account/usage/comparison"
                )
                sent = mocked.requests[("POST", monthly_url)][-1].kwargs["json"]
                yesterday = datetime.now(_ET) - timedelta(days=1)
                assert sent["startDate"] == yesterday.strftime("%m/%d/%Y")
                assert sent["endDate"] == yesterday.strftime("%m/%d/%Y")

    def test_now_et_is_eastern(self):
        """The library's "now" is the current instant in Eastern time."""
        now = dukeenergy_module._now_et()
        assert now.tzinfo == _ET
        assert abs(now - datetime.now(timezone.utc)) < timedelta(seconds=5)

    @pytest.mark.asyncio
    async def test_monthly_usage_end_date_is_eastern_yesterday(
        self,
        monkeypatch,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_monthly_usage_data,
    ):
        """EndDate is yesterday in Eastern time even when UTC is a day ahead."""
        monkeypatch.setattr(dukeenergy_module, "_now_et", lambda: _LATE_EVENING_ET)

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/account/usage/comparison"
                )
                mocked.post(pattern, payload=mock_monthly_usage_data, repeat=True)

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                await client.get_monthly_usage(
                    serial_number, start_date=datetime(2026, 11, 20)
                )

                monthly_url = yarl.URL(
                    "https://api-v2.cma.duke-energy.app/account/usage/comparison"
                )
                sent = mocked.requests[("POST", monthly_url)][-1].kwargs["json"]
                assert sent["startDate"] == "11/20/2026"
                assert sent["endDate"] == "12/05/2026"

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("interval", "start", "expected_date"),
        [
            pytest.param(
                "DAILY",
                datetime(2026, 11, 1),
                "2026-11-01T20:00:00.000",
                id="naive-start-uses-eastern-time-without-offset",
            ),
            pytest.param(
                "DAILY",
                datetime(2026, 11, 1, tzinfo=timezone.utc),
                "2026-11-01T01:00:00.000+00:00",
                id="aware-start-uses-its-own-zone",
            ),
            pytest.param(
                "MONTHLY",
                datetime(2025, 12, 1),
                "2026-12-05T20:00:00.000",
                id="monthly-naive-start-is-eastern-yesterday",
            ),
        ],
    )
    async def test_energy_usage_graph_date_anchor(
        self,
        monkeypatch,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        interval,
        start,
        expected_date,
    ):
        """The graph request's "date" anchor takes "now" from start's zone or ET."""
        monkeypatch.setattr(dukeenergy_module, "_now_et", lambda: _LATE_EVENING_ET)

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    [],
                )

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                await client.get_energy_usage(
                    serial_number, interval, "WEEK", start, start + timedelta(days=6)
                )

                graph_url = yarl.URL(
                    "https://api-v2.cma.duke-energy.app/account/usage/graph"
                )
                sent = mocked.requests[("POST", graph_url)][-1].kwargs["json"]
                assert sent["date"] == expected_date

    @pytest.mark.asyncio
    async def test_energy_usage_duplicate_hours(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_duplicate_hours_data,
    ):
        """Test energy usage handling duplicate hours (like during DST changes)."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    mock_duplicate_hours_data,
                )

                client = DukeEnergy(auth)

                # Get meters first
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                # Query for energy usage - use a 2-day period
                start = datetime.strptime("2024-01-01", "%Y-%m-%d")
                end = datetime.strptime("2024-01-02", "%Y-%m-%d")
                result = await client.get_energy_usage(
                    serial_number,
                    "HOURLY",
                    "DAY",
                    start,
                    end,
                )

                # We should have 48 hours of data (2 days), minus 1 for the duplicate
                expected_data_count = (2 * 24) - 1
                assert len(result["data"]) == expected_data_count, (
                    f"Expected {expected_data_count} data points, "
                    f"got {len(result['data'])}"
                )

                # Verify all timestamps are sequential (no duplicates)
                timestamps = sorted(result["data"].keys())
                for i in range(1, len(timestamps)):
                    time_diff = timestamps[i] - timestamps[i - 1]
                    assert time_diff == timedelta(
                        hours=1
                    ), f"Expected 1 hour difference, got {time_diff}"

                # The 1 AM on day 2 should have the first value, not the duplicate
                day2_1am = start + timedelta(days=1, hours=1)
                if day2_1am in result["data"]:
                    energy_value = result["data"][day2_1am]["energy"]
                    assert (
                        energy_value != 900.0
                    ), "Should not have the duplicate hour value (900.0)"

    @pytest.mark.asyncio
    async def test_energy_usage_short_response(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        mock_daily_usage_data,
    ):
        """
        A response with fewer rows than the requested window must not raise.

        Windows reaching past the meter's data horizon can come back partial
        (rather than erroring); the uncovered tail is reported as missing and
        the returned rows keep their usage/temperature row alignment.
        """
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        # Keep only the first 5 of the 31 days the fixture builds.
        short_data = mock_daily_usage_data[:5]

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    short_data,
                )

                client = DukeEnergy(auth)

                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                # Request the full 31-day window; only 5 rows come back.
                start = datetime.strptime("2024-01-01", "%Y-%m-%d")
                end = datetime.strptime("2024-01-31", "%Y-%m-%d")
                result = await client.get_energy_usage(
                    serial_number,
                    "DAILY",
                    "BILLINGCYCLE",
                    start,
                    end,
                )

                # Of the 5 returned rows, days 2, 4, and 5 carry data (the
                # fixture zeroes day 1 via day*10 and day 3 explicitly);
                # the zeroed days plus the uncovered tail are missing.
                assert len(result["data"]) == 3
                assert len(result["missing"]) == 28
                for day in range(5, 31):
                    assert start + timedelta(days=day) in result["missing"]

                # Returned rows keep their own temperature (row alignment).
                day2 = start + timedelta(days=1)
                assert result["data"][day2]["energy"] == 10.0
                assert result["data"][day2]["temperature"] == 30

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("start", "row_kwargs", "expected_hours"),
        [
            pytest.param(
                # Spring DST on the second day of the window.
                datetime(2024, 3, 9),
                {"omit": {(1, 2)}},
                [24, 23, 24, 24, 24],
                id="spring-dst",
            ),
            pytest.param(
                datetime(2024, 1, 1, tzinfo=timezone(timedelta(hours=-5))),
                {"omit": {(1, hour) for hour in range(5, 13)}},
                [24, 16, 24, 24, 24],
                id="missing-consecutive-hours",
            ),
            pytest.param(
                # Fall DST on the second day of the window.
                datetime(2024, 11, 2),
                {"duplicate": {(1, 1)}},
                [24, 24, 24, 24, 24],
                id="fall-dst",
            ),
            pytest.param(
                datetime(2024, 1, 1),
                {"zero": {(1, hour) for hour in range(5, 13)}},
                [24, 16, 24, 24, 24],
                id="zero-usage-hours",
            ),
        ],
    )
    async def test_hourly_temperature_matches_day(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        start,
        row_kwargs,
        expected_hours,
    ):
        """Every hour of a day has that day's temperature despite row shifts."""
        days = len(expected_hours)

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    _make_hourly_rows(days, **row_kwargs),
                )

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                result = await client.get_energy_usage(
                    next(iter(meters)),
                    "HOURLY",
                    "DAY",
                    start,
                    start + timedelta(days=days - 1),
                )

        temperatures: dict[int, list[str | None]] = {}
        for date, reading in result["data"].items():
            day = (date.date() - start.date()).days
            temperatures.setdefault(day, []).append(reading["temperature"])

        assert temperatures == {
            day: [_day_temperature(day)] * hours
            for day, hours in enumerate(expected_hours)
        }
        # The window's final hour is present, and so part of the check above.
        assert start + timedelta(days=days, hours=-1) in result["data"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("omit", "num_rows"),
        [
            pytest.param({(0, 4)}, None, id="missing-before"),
            pytest.param({(3, 4)}, None, id="missing-after"),
            pytest.param({(0, 4), (3, 4), (3, 5)}, None, id="missing-around"),
            # Rows stop after day 2, which holds 24 rows plus the duplicate.
            pytest.param(set(), 49, id="missing-tail"),
        ],
    )
    async def test_hourly_usage_duplicate_and_missing_hours(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
        omit,
        num_rows,
    ):
        """Every hour is reported when a duplicate and gaps share a window."""
        # Fall DST on the second day of the window.
        start = datetime(2024, 11, 2)
        days = 5
        rows = _make_hourly_rows(days, omit=omit, duplicate={(1, 1)})[:num_rows]
        end_hour = 48 if num_rows else days * 24

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    rows,
                )

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                result = await client.get_energy_usage(
                    next(iter(meters)),
                    "HOURLY",
                    "DAY",
                    start,
                    start + timedelta(days=days - 1),
                )

        present = [hour for hour in range(end_hour) if divmod(hour, 24) not in omit]
        assert result["data"] == {
            start + timedelta(hours=hour): {
                "energy": float(hour + 1),
                "temperature": _day_temperature(hour // 24),
            }
            for hour in present
        }
        assert result["missing"] == [
            start + timedelta(hours=hour)
            for hour in range(days * 24)
            if hour not in present
        ]

    @pytest.mark.asyncio
    async def test_hourly_usage_short_response(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """
        An hourly response shorter than the window must not raise.

        Covers fewer rows than the window has days, so not even every day's
        temperature came back; the uncovered tail is reported as missing.
        """
        start = datetime(2024, 1, 1)

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    _make_hourly_rows(5)[:3],
                )

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                result = await client.get_energy_usage(
                    next(iter(meters)),
                    "HOURLY",
                    "DAY",
                    start,
                    start + timedelta(days=4),
                )

        hours = [start + timedelta(hours=hour) for hour in range(5 * 24)]
        assert result["data"] == {
            date: {"energy": float(idx + 1), "temperature": _day_temperature(0)}
            for idx, date in enumerate(hours[:3])
        }
        assert result["missing"] == hours[3:]

    @pytest.mark.asyncio
    async def test_hourly_usage_long_response(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """
        An hourly response longer than the window must not raise.

        Days past the window keep their usage but have no temperature, even
        when the rows after the window's daily averages carry a value.
        """
        start = datetime(2024, 1, 1)

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    _make_hourly_rows(7),
                )

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                result = await client.get_energy_usage(
                    next(iter(meters)),
                    "HOURLY",
                    "DAY",
                    start,
                    start + timedelta(days=4),
                )

        assert result["missing"] == []
        assert result["data"] == {
            start + timedelta(days=day, hours=hour): {
                "energy": float(day * 24 + hour + 1),
                "temperature": _day_temperature(day) if day < 5 else None,
            }
            for day in range(7)
            for hour in range(24)
        }

    @pytest.mark.asyncio
    async def test_daily_temperature_missing_day(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """DAILY rows keep their own temperature when a day is missing."""
        start = datetime(2024, 1, 1)
        rows = [
            {
                "date": f"1/{day + 1:02}/2024",
                "usage": str(day + 1),
                "temperatureAvg": _day_temperature(day),
            }
            for day in range(5)
            if day != 2
        ]

        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                    rows,
                )

                client = DukeEnergy(MockAuth(session))
                meters = await client.get_meters()
                result = await client.get_energy_usage(
                    next(iter(meters)),
                    "DAILY",
                    "WEEK",
                    start,
                    start + timedelta(days=4),
                )

        assert result["missing"] == [start + timedelta(days=2)]
        assert {
            date: reading["temperature"] for date, reading in result["data"].items()
        } == {
            start + timedelta(days=day): _day_temperature(day) for day in (0, 1, 3, 4)
        }


class TestErrorHandling:
    """Tests for error handling."""

    @pytest.mark.asyncio
    async def test_get_id_token_without_authentication(self):
        """Test that async_get_id_token fails without authentication."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0_client)

            with pytest.raises(DukeEnergyAuthError, match="Not authenticated"):
                await auth.async_get_id_token()

    @pytest.mark.asyncio
    async def test_token_refresh_with_expired_token_no_refresh(self):
        """Test token refresh with expired token and no refresh token."""
        from aiodukeenergy_co import DukeEnergyTokenExpiredError

        expired_token = _create_test_jwt(exp_offset_seconds=-3600)
        expired_id_token = _create_test_jwt(exp_offset_seconds=-3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=expired_token,
                id_token=expired_id_token,
                # No refresh token provided
            )

            with pytest.raises(DukeEnergyTokenExpiredError):
                await auth.async_get_id_token()

    @pytest.mark.asyncio
    async def test_auth0_token_exchange_failure(self):
        """Test Auth0 token exchange returns error on failure."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0_client)

            async with aiointercept(mock_external_urls=True) as mocked:
                # Mock Auth0 token endpoint with error
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    status=400,
                    payload={"error": "invalid_grant"},
                )

                with pytest.raises(DukeEnergyAuthError, match="Token exchange failed"):
                    await auth.authenticate_with_code("bad_code", "verifier")

    @pytest.mark.asyncio
    async def test_duke_energy_token_exchange_failure(self, mock_auth0_token_response):
        """Test Duke Energy token exchange returns error on failure."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0_client)

            async with aiointercept(mock_external_urls=True) as mocked:
                # Mock Auth0 token endpoint success
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    payload=mock_auth0_token_response,
                )
                # Mock Duke Energy API token exchange with error
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    status=401,
                    payload={"error": "unauthorized"},
                )

                with pytest.raises(
                    DukeEnergyAuthError, match="Duke Energy token exchange failed"
                ):
                    await auth.authenticate_with_code("test_code", "verifier")

    @pytest.mark.asyncio
    async def test_duke_energy_token_exchange_blocked(self, mock_auth0_token_response):
        """Test a non-JSON edge/WAF refusal raises DukeEnergyBlockedError."""
        from aiodukeenergy_co import DukeEnergyAuthError, DukeEnergyBlockedError

        # A CDN block is not a token verdict, so consumers catching
        # DukeEnergyAuthError (e.g. to trigger reauth) must not catch it.
        assert not issubclass(DukeEnergyBlockedError, DukeEnergyAuthError)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0_client)

            async with aiointercept(mock_external_urls=True) as mocked:
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    payload=mock_auth0_token_response,
                )
                # Akamai "Access Denied" page: HTML, never reached the origin.
                # content_type must be explicit; aiointercept defaults to JSON.
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    status=403,
                    content_type="text/html",
                    body=(
                        "<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD>"
                        "<BODY><H1>Access Denied</H1></BODY></HTML>"
                    ),
                )

                with pytest.raises(
                    DukeEnergyBlockedError,
                    match=r"Duke Energy token exchange blocked: 403 \(text/html\)",
                ):
                    await auth.authenticate_with_code("test_code", "verifier")

    @pytest.mark.asyncio
    async def test_duke_energy_token_exchange_json_403_is_auth_error(
        self, mock_auth0_token_response
    ):
        """Test a JSON 403 from the origin is still an auth error, not a block."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0_client)

            async with aiointercept(mock_external_urls=True) as mocked:
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    payload=mock_auth0_token_response,
                )
                # Same status as the blocked case; the split is on content type.
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    status=403,
                    payload={
                        "status": 403,
                        "error": "Forbidden",
                        "path": "/login/auth-token",
                    },
                )

                with pytest.raises(
                    DukeEnergyAuthError, match="Duke Energy token exchange failed"
                ):
                    await auth.authenticate_with_code("test_code", "verifier")

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "payload", "logged"),
        [
            pytest.param(
                500,
                {"errors": [{"error": "Login is disabled at this time"}]},
                "500 (Login is disabled at this time)",
                id="login-disabled",
            ),
            *(
                pytest.param(status, {"status": status}, str(status), id=str(status))
                for status in (408, 429, 502, 503, 504)
            ),
        ],
    )
    async def test_duke_energy_token_exchange_unavailable(
        self, mock_duke_token_response, caplog, status, payload, logged
    ):
        """Duke's login being unavailable is an HTTP error; the next call retries."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth = MockAuth(session)

            async with aiointercept(mock_external_urls=True) as mocked:
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    status=status,
                    payload=payload,
                )
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    payload=mock_duke_token_response,
                )

                with pytest.raises(aiohttp.ClientResponseError) as exc_info:
                    await auth.async_get_access_token()
                token = await auth.async_get_access_token()

        assert exc_info.value.status == status
        # Consumers that reauth on DukeEnergyAuthError must not catch this.
        assert not isinstance(exc_info.value, DukeEnergyAuthError)
        assert token == mock_duke_token_response["access_token"]
        assert f"login is temporarily unavailable: {logged}" in caplog.text

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "payload"),
        [
            # What Duke answered to made-up id_tokens (2026-12-14).
            pytest.param(
                500,
                {
                    "timestamp": "2026-12-14T17:03:37.149Z",
                    "status": 500,
                    "error": "Internal Server Error",
                    "path": "/login/auth-token",
                },
                id="generic-500",
            ),
            # Kept to 500: consumers may read a 4xx HTTP error as "no data".
            pytest.param(
                400,
                {"errors": [{"error": "Login is disabled at this time"}]},
                id="login-disabled-4xx",
            ),
        ],
    )
    async def test_duke_energy_token_exchange_ambiguous_is_auth_error(
        self, status, payload
    ):
        """An error that may be about the token still asks for a new sign-in."""
        from aiodukeenergy_co import DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth = MockAuth(session)

            async with aiointercept(mock_external_urls=True) as mocked:
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    status=status,
                    payload=payload,
                )

                with pytest.raises(
                    DukeEnergyAuthError,
                    match=f"Duke Energy token exchange failed: {status}",
                ):
                    await auth.async_get_access_token()

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("status", "content_type", "body", "expected"),
        [
            pytest.param(
                200,
                "text/html",
                "<HTML><HEAD><TITLE>Access Denied</TITLE></HEAD></HTML>",
                DukeEnergyBlockedError,
                id="success-status-html-is-blocked",
            ),
            pytest.param(
                200,
                "application/problem+json",
                '{"accounts": []}',
                None,
                id="success-status-json-suffix-is-parsed",
            ),
            pytest.param(
                404,
                "text/html",
                "<HTML><BODY>Not Found</BODY></HTML>",
                aiohttp.ClientResponseError,
                id="error-status-html-stays-http-error",
            ),
        ],
    )
    async def test_data_response_content_type(
        self, mock_duke_token_response, status, content_type, body, expected
    ):
        """A non-JSON success is a block; error statuses keep their HTTP error."""
        async with aiohttp.ClientSession() as session:
            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                # content_type must be explicit; aiointercept defaults to JSON.
                mocked.get(
                    re.compile(
                        r"^https://api-v2\.cma\.duke-energy\.app/billing-and-payment/"
                    ),
                    status=status,
                    content_type=content_type,
                    body=body,
                )

                client = DukeEnergy(MockAuth(session))
                if expected is None:
                    assert await client.get_billing_payment_info() == {}
                    return

                with pytest.raises(expected) as exc_info:
                    await client.get_billing_payment_info()

                if expected is DukeEnergyBlockedError:
                    assert str(exc_info.value) == (
                        "Duke Energy request to /billing-and-payment/"
                        "multi-account-payment/info-v3 blocked: 200 (text/html)"
                    )
                else:
                    assert not isinstance(exc_info.value, DukeEnergyBlockedError)
                    assert exc_info.value.status == status

    @pytest.mark.asyncio
    @pytest.mark.parametrize("method", ["GET", "POST"])
    async def test_data_response_released_on_cancellation(self, method):
        """A request cancelled while reading the body still releases it."""
        response = MagicMock()
        response.__aenter__.return_value = response
        response.__aexit__.return_value = False
        response.status = 200
        response.ok = True
        response.content_type = "application/json"
        response.json = AsyncMock(side_effect=asyncio.CancelledError)

        async with aiohttp.ClientSession() as session:
            auth = MockAuth(session)
            request = AsyncMock(return_value=response)
            auth.request = request  # type: ignore[method-assign]
            client = DukeEnergy(auth)

            with pytest.raises(asyncio.CancelledError):
                if method == "GET":
                    await client.get_billing_payment_info()
                else:
                    await client.get_invoice_pdf("INV1")

        request.assert_awaited_once()
        assert request.call_args.args[0] == method
        response.__aexit__.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_auth0_token_refresh_failure(self):
        """Test Auth0 token refresh returns error on failure."""
        from aiodukeenergy_co import DukeEnergyTokenExpiredError

        expired_token = _create_test_jwt(exp_offset_seconds=-3600)
        expired_id_token = _create_test_jwt(exp_offset_seconds=-3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=expired_token,
                id_token=expired_id_token,
                refresh_token="refresh_token",  # noqa: S106
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                # Mock Auth0 refresh endpoint with error
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    status=400,
                    payload={"error": "invalid_grant"},
                )

                with pytest.raises(DukeEnergyTokenExpiredError, match="Token refresh"):
                    await auth.async_get_id_token()

    @pytest.mark.asyncio
    async def test_get_energy_usage_invalid_serial_number(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """Test that get_energy_usage raises ValueError for unknown serial number."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )

                client = DukeEnergy(auth)
                await client.get_meters()

                start = datetime.strptime("2024-01-01", "%Y-%m-%d")
                end = datetime.strptime("2024-01-31", "%Y-%m-%d")
                with pytest.raises(ValueError, match=r"Meter \.\.\.rial not found"):
                    await client.get_energy_usage(
                        "invalid_serial", "DAILY", "WEEK", start, end
                    )

    @pytest.mark.asyncio
    async def test_get_json_logs_error_body_on_failure(
        self,
        mock_duke_token_response,
        mock_account_list_response,
    ):
        """Test that _get_json logs error body and raises on non-OK response."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/account/list"
                )
                mocked.get(pattern, status=500, body=b"Internal Server Error")

                client = DukeEnergy(auth)
                with pytest.raises(aiohttp.ClientResponseError):
                    await client.get_accounts()

    @pytest.mark.asyncio
    async def test_post_json_logs_error_body_on_failure(
        self,
        mock_duke_token_response,
        mock_account_list_response,
        mock_account_details_response,
    ):
        """Test that _post_json logs error body and raises on non-OK response."""
        test_token = _create_test_jwt(exp_offset_seconds=3600)
        test_id_token = _create_test_jwt(exp_offset_seconds=3600)

        async with aiohttp.ClientSession() as session:
            auth0_client = Auth0Client(session)
            auth = DukeEnergyAuth(
                session,
                auth0_client,
                access_token=test_token,
                refresh_token="refresh",  # noqa: S106
                id_token=test_id_token,
            )

            async with aiointercept(mock_external_urls=True) as mocked:
                setup_auth_mocks(mocked, mock_duke_token_response)
                setup_api_mocks(
                    mocked,
                    mock_account_list_response,
                    mock_account_details_response,
                )
                pattern = re.compile(
                    r"^https://api-v2\.cma\.duke-energy\.app/account/usage/graph"
                )
                mocked.post(pattern, status=400, body=b"Bad Request")

                client = DukeEnergy(auth)
                meters = await client.get_meters()
                serial_number = next(iter(meters.keys()))

                start = datetime.strptime("2024-01-01", "%Y-%m-%d")
                end = datetime.strptime("2024-01-31", "%Y-%m-%d")
                with pytest.raises(aiohttp.ClientResponseError):
                    await client.get_energy_usage(
                        serial_number, "DAILY", "WEEK", start, end
                    )


class TestUtilityFunctions:
    """Tests for utility functions."""

    def test_extract_code_from_url_valid(self):
        """Test extracting authorization code from valid redirect URL."""
        from aiodukeenergy_co.auth0 import extract_code_from_url

        url = "https://login.duke-energy.com/ios/com.duke-energy.app/callback?code=abc123&state=xyz"
        code = extract_code_from_url(url)
        assert code == "abc123"

    def test_extract_code_from_url_no_code(self):
        """Test extracting authorization code when not present."""
        from aiodukeenergy_co.auth0 import extract_code_from_url

        url = "https://login.duke-energy.com/ios/com.duke-energy.app/callback?state=xyz"
        code = extract_code_from_url(url)
        assert code is None

    def test_extract_code_from_url_with_ampersand(self):
        """Test extracting authorization code with trailing parameters."""
        from aiodukeenergy_co.auth0 import extract_code_from_url

        url = "https://login.duke-energy.com/ios/com.duke-energy.app/callback?code=test_code_123&state=abc&other=param"
        code = extract_code_from_url(url)
        assert code == "test_code_123"

    def test_is_token_expired_valid_token(self):
        """Test is_token_expired with a valid non-expired token."""
        from aiodukeenergy_co.auth0 import is_token_expired

        token = _create_test_jwt(exp_offset_seconds=3600)  # 1 hour in future
        assert is_token_expired(token) is False

    def test_is_token_expired_expired_token(self):
        """Test is_token_expired with an expired token."""
        from aiodukeenergy_co.auth0 import is_token_expired

        token = _create_test_jwt(exp_offset_seconds=-3600)  # 1 hour ago
        assert is_token_expired(token) is True

    def test_is_token_expired_invalid_token(self):
        """Test is_token_expired with an invalid token."""
        from aiodukeenergy_co.auth0 import is_token_expired

        assert is_token_expired("invalid.token") is True
        assert is_token_expired("") is True

    def test_is_token_expired_no_exp_claim(self):
        """Test is_token_expired with token missing exp claim."""
        import jwt as pyjwt

        from aiodukeenergy_co.auth0 import is_token_expired

        # Create token without exp claim
        payload = {"email": "test@example.com"}
        token = pyjwt.encode(payload, "secret", algorithm="HS256")
        assert is_token_expired(token) is True

    def test_decode_token(self):
        """Test decode_token returns payload."""
        from aiodukeenergy_co.auth0 import decode_token

        token = _create_test_jwt()
        payload = decode_token(token)
        assert payload["email"] == "TEST@EXAMPLE.COM"
        assert payload["internal_identifier"] == "DUKE_TEST_USER"


class TestAuth0Client:
    """Tests for Auth0Client class."""

    @pytest.mark.asyncio
    async def test_exchange_code_without_verifier(self):
        """Test exchange_code raises error when verifier not set."""
        from aiodukeenergy_co import Auth0Client, DukeEnergyAuthError

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)
            # Don't call get_authorization_url first, so no verifier is set
            with pytest.raises(DukeEnergyAuthError, match="Code verifier not set"):
                await auth0.exchange_code("test_code")

    @pytest.mark.asyncio
    async def test_get_user_info(self):
        """Test getting user info from Auth0."""
        from aiodukeenergy_co import Auth0Client

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)

            async with aiointercept(mock_external_urls=True) as mocked:
                mocked.get(
                    "https://login.duke-energy.com/userinfo",
                    payload={"email": "test@example.com", "sub": "user123"},
                )

                user_info = await auth0.get_user_info("test_access_token")
                assert user_info["email"] == "test@example.com"
                assert user_info["sub"] == "user123"


class TestDukeEnergyAuthTokenManagement:
    """Tests for DukeEnergyAuth token management."""

    @pytest.mark.asyncio
    async def test_token_property_returns_none_when_not_authenticated(self):
        """Test token property returns None when not authenticated."""
        from aiodukeenergy_co import Auth0Client, DukeEnergyAuth

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0)
            assert auth.token is None

    @pytest.mark.asyncio
    async def test_restore_token(self):
        """Test restore_token restores tokens and user info."""
        from aiodukeenergy_co import Auth0Client, DukeEnergyAuth

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0)

            # Create token data with valid JWT for user info extraction
            id_token = _create_test_jwt()
            token_data = {
                "access_token": "restored_access",
                "refresh_token": "restored_refresh",
                "id_token": id_token,
            }

            auth.restore_token(token_data)

            assert auth.token is not None
            assert auth.token["access_token"] == "restored_access"  # noqa: S105
            assert auth.token["refresh_token"] == "restored_refresh"  # noqa: S105
            assert auth.email == "TEST@EXAMPLE.COM"
            assert auth.internal_user_id == "DUKE_TEST_USER"

    @pytest.mark.asyncio
    async def test_restore_token_with_invalid_id_token(self):
        """Test restore_token handles invalid id_token gracefully."""
        from aiodukeenergy_co import Auth0Client, DukeEnergyAuth

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0)

            # Restore with invalid id_token - should not raise
            token_data = {
                "access_token": "restored_access",
                "refresh_token": "restored_refresh",
                "id_token": "invalid.jwt.token",
            }

            # Should not raise, just log debug message
            auth.restore_token(token_data)
            assert auth.token is not None

    @pytest.mark.asyncio
    async def test_duke_token_expired_without_expiry_info(self):
        """Test DE token is considered expired when no expiry info."""
        from aiodukeenergy_co import Auth0Client, DukeEnergyAuth

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0)

            # Set only the DE access token without issued_at/expires_in
            auth._de_access_token = "some_token"  # noqa: S105
            auth._de_token_issued_at = None
            auth._de_token_expires_in = None

            # Token should be considered expired
            assert auth._is_de_token_expired() is True

    @pytest.mark.asyncio
    async def test_duke_token_with_server_issued_at(self, mock_auth0_token_response):
        """Test Duke token exchange uses server's issued_at timestamp."""
        from aiodukeenergy_co import Auth0Client, DukeEnergyAuth

        async with aiohttp.ClientSession() as session:
            auth0 = Auth0Client(session)
            auth = DukeEnergyAuth(session, auth0)

            server_issued_at = 1700000000  # Fixed timestamp

            async with aiointercept(mock_external_urls=True) as mocked:
                # Mock Auth0 token endpoint
                mocked.post(
                    "https://login.duke-energy.com/oauth/token",
                    payload=mock_auth0_token_response,
                )
                # Mock Duke Energy API token exchange with server-provided issued_at
                mocked.post(
                    "https://api-v2.cma.duke-energy.app/login/auth-token",
                    payload={
                        "access_token": "de_token",
                        "expires_in": 1800,
                        "issued_at": server_issued_at,
                    },
                )

                await auth.authenticate_with_code("test_code", "verifier")

                # Verify server timestamp was used
                assert auth._de_token_issued_at is not None
                assert auth._de_token_issued_at.timestamp() == server_issued_at


class TestImports:
    """Tests for module imports and exports."""

    def test_package_exports(self):
        """Test that the package exports the expected symbols."""
        from aiodukeenergy_co import (
            AbstractDukeEnergyAuth,
            Auth0Client,
            DukeEnergy,
            DukeEnergyAuth,
            DukeEnergyAuthError,
            DukeEnergyBlockedError,
            DukeEnergyError,
            DukeEnergyTokenExpiredError,
        )

        assert AbstractDukeEnergyAuth is not None
        assert Auth0Client is not None
        assert DukeEnergy is not None
        assert DukeEnergyAuth is not None
        assert DukeEnergyError is not None
        assert DukeEnergyAuthError is not None
        assert DukeEnergyBlockedError is not None
        assert DukeEnergyTokenExpiredError is not None

    def test_duke_energy_auth_is_subclass_of_abstract(self):
        """Test that DukeEnergyAuth is a subclass of AbstractDukeEnergyAuth."""
        from aiodukeenergy_co import AbstractDukeEnergyAuth, DukeEnergyAuth

        assert issubclass(DukeEnergyAuth, AbstractDukeEnergyAuth)

    def test_version_available(self):
        """Test that version is available."""
        from aiodukeenergy_co import __version__

        assert __version__ is not None
        assert isinstance(__version__, str)
