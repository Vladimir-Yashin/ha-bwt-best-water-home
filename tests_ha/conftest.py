"""Fixtures for tests that run the integration inside a real Home Assistant.

Kept apart from tests/, which replaces Home Assistant modules with stubs.
"""

from __future__ import annotations

import datetime as dt
from unittest.mock import patch

import pytest

from custom_components.bwt_best_water_home.api import UrllibTransport

PRODUCT_ID = "product-1"


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant load the integration from custom_components/."""


def _series(unit: str, values: list[float | None], period: dict) -> dict:
    """Daily buckets from three days ago to today, limited like BWT to the requested period."""
    today = dt.datetime.now(dt.UTC).replace(hour=0, minute=0, second=0, microsecond=0)
    first = dt.datetime.fromisoformat(period["fromDate"])
    last = dt.datetime.fromisoformat(period["untilDate"])
    dates = [today - dt.timedelta(days=age) for age in (3, 2, 1, 0)]
    return {
        "measurementUnit": unit,
        "dataPoints": [
            {"date": date.isoformat(), "value": value}
            for date, value in zip(dates, values)
            if value is not None and first <= date <= last
        ],
    }


def _products(shadow: dict) -> dict:
    item = {"productInstanceId": PRODUCT_ID, "customProductName": "Softener", "productShadow": shadow}
    return {"data": {"userProfile": {"myProducts": {"items": [item]}}}}


@pytest.fixture
def today_usage():
    """Today's optional bucket can change between polls."""
    return {"water": 50, "salt": 5}


@pytest.fixture
def bwt_cloud(today_usage):
    """Fake the BWT GraphQL cloud at the HTTP layer and record the queries made."""
    calls: list[str] = []

    def post(self, url, payload, headers):
        operation = payload["query"].split()[1].split("(")[0]
        calls.append(operation)
        if operation == "UserProfileCustomers":
            return {"data": {"userProfile": {"assignedCustomerIds": ["customer-1"]}}}
        if operation == "UserProfileProducts":
            return _products({"__typename": "SkylineShadow"})
        if operation == "SkylineStats":
            period = payload["variables"]
            return {"data": {
                "water": _series("Liter", [100, 200, 300, today_usage["water"]], period),
                "salt": _series("Gram", [10, 20, 30, today_usage["salt"]], period),
            }}
        if operation == "SkylineStatus":
            return _products({
                "__typename": "SkylineShadow",
                "overallState": {"productStatus": "Ok"},
                "configuration": {"inletWaterHardness": 30, "waterHardnessUnit": "FrenchHardness"},
            })
        raise AssertionError(f"Unexpected BWT query: {operation}")

    with patch.object(UrllibTransport, "post_json_sync", post):
        yield calls
