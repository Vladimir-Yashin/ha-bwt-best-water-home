from __future__ import annotations

from dataclasses import dataclass
import datetime as dt
import json
from typing import Any, Protocol
from urllib import error, request
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from .const import APP_VERSION, DEFAULT_TIME_ZONE, GRAPHQL_URL


class BwtError(Exception):
    """Base BWT integration error."""


class BwtAuthError(BwtError):
    """BWT token is missing, expired, or lacks the required customer context."""


class BwtApiError(BwtError):
    """BWT GraphQL returned an application-level or HTTP error."""


@dataclass(frozen=True)
class BwtProduct:
    product_instance_id: str
    name: str
    product_variant_name: str | None
    shadow_type: str | None
    is_online: bool | None
    time_zone: str | None = None
    last_data_received: str | None = None
    wifi_rssi_dbm: int | None = None


@dataclass(frozen=True)
class BwtDataPoint:
    date: dt.datetime
    value: float


@dataclass(frozen=True)
class BwtDeviceStats:
    water_unit: str | None
    water_points: list[BwtDataPoint]
    salt_unit: str | None
    salt_points: list[BwtDataPoint]
    time_zone: str = DEFAULT_TIME_ZONE
    includes_today: bool = False
    until_date: dt.datetime | None = None


BwtSkylineStats = BwtDeviceStats


class BwtTransport(Protocol):
    async def post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]: ...


def _is_auth_error_response(status_code: int, parsed: Any) -> bool:
    """Return true for HTTP responses that are really auth failures.

    BWT/AIDU sometimes returns HTTP 500 with an authentication error body instead
    of a normal 401/403. Treat only narrowly auth-looking bodies as auth errors.
    """

    if status_code in (401, 403):
        return True
    if not isinstance(parsed, dict):
        return False
    text = " ".join(str(parsed.get(key, "")) for key in ("title", "detail", "message"))
    text = text.lower()
    return "authenticating request" in text or "unauthorized" in text


class UrllibTransport:
    """Small stdlib transport; Home Assistant calls it through async_add_executor_job."""

    def post_json_sync(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        req = request.Request(
            url,
            data=json.dumps(payload).encode(),
            headers=headers,
            method="POST",
        )
        try:
            with request.urlopen(req, timeout=30) as resp:
                return json.loads(resp.read().decode())
        except error.HTTPError as exc:
            body = exc.read().decode(errors="replace")
            try:
                parsed = json.loads(body)
            except json.JSONDecodeError:
                parsed = {"message": body}
            if _is_auth_error_response(exc.code, parsed):
                raise BwtAuthError(f"BWT HTTP {exc.code}: {parsed}") from exc
            raise BwtApiError(f"BWT HTTP {exc.code}: {parsed}") from exc

    async def post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        # This async method is useful for tests. In HA, ExecutorTransport wraps post_json_sync.
        return self.post_json_sync(url, payload, headers)


class ExecutorTransport:
    """Run the stdlib HTTP transport in Home Assistant's executor."""

    def __init__(self, hass: Any) -> None:
        self.hass = hass
        self._sync = UrllibTransport()

    async def post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        return await self.hass.async_add_executor_job(self._sync.post_json_sync, url, payload, headers)


class BwtBestWaterHomeClient:
    def __init__(self, access_token: str, *, transport: BwtTransport | None = None, app_version: str = APP_VERSION) -> None:
        self.access_token = _normalize_access_token(access_token)
        self.transport = transport or UrllibTransport()
        self.app_version = app_version

    async def _graphql(
        self,
        query: str,
        variables: dict[str, Any] | None = None,
        *,
        customer_id: str | None = None,
    ) -> dict[str, Any]:
        headers = {
            "content-type": "application/json",
            "accept": "application/json",
            "authorization": f"Bearer {self.access_token}",
            "app-version": self.app_version,
        }
        if customer_id:
            headers["ctx-current-customer-id"] = customer_id
            headers["experimental-features"] = "CustomerContext"
        data = await self.transport.post_json(GRAPHQL_URL, {"query": query, "variables": variables or {}}, headers)
        errors = data.get("errors") or []
        if errors:
            codes = {((err.get("extensions") or {}).get("code") or "").upper() for err in errors}
            messages = "; ".join(str(err.get("message")) for err in errors)
            if "UNAUTHORIZED" in codes or "AUTHENTICATION_ERROR" in codes:
                raise BwtAuthError(messages)
            raise BwtApiError(messages)
        return data

    async def get_customer_id(self) -> str:
        query = """
        query UserProfileCustomers {
          userProfile { assignedCustomerIds myCustomers { id type } }
        }
        """
        data = await self._graphql(query)
        profile = (data.get("data") or {}).get("userProfile") or {}
        ids = profile.get("assignedCustomerIds") or [c.get("id") for c in profile.get("myCustomers") or [] if c.get("id")]
        if not ids:
            raise BwtAuthError("No BWT customer context id found")
        return ids[0]

    async def get_products(self, customer_id: str) -> list[BwtProduct]:
        query = """
        query UserProfileProducts {
          userProfile {
            myProducts { items {
              productInstanceId customProductName productVariantName isOnlineOperation
              customerInformation { site { timeZone { timeZoneId } } }
              productShadow {
                __typename
                ... on SkylineShadow { lastTimeDataReceived wifiRssi_dbm }
              }
            } }
          }
        }
        """
        data = await self._graphql(query, customer_id=customer_id)
        items = (((data.get("data") or {}).get("userProfile") or {}).get("myProducts") or {}).get("items") or []
        products: list[BwtProduct] = []
        for item in items:
            shadow = item.get("productShadow") or {}
            customer_information = item.get("customerInformation") or {}
            site = customer_information.get("site") or {}
            time_zone = (site.get("timeZone") or {}).get("timeZoneId")
            products.append(BwtProduct(
                product_instance_id=item["productInstanceId"],
                name=item.get("customProductName") or item.get("productVariantName") or item["productInstanceId"],
                product_variant_name=item.get("productVariantName"),
                shadow_type=shadow.get("__typename"),
                is_online=item.get("isOnlineOperation"),
                time_zone=time_zone,
                last_data_received=shadow.get("lastTimeDataReceived"),
                wifi_rssi_dbm=shadow.get("wifiRssi_dbm"),
            ))
        return products

    async def get_device_stats(
        self,
        customer_id: str,
        product: BwtProduct,
        *,
        days: int = 7,
        time_zone: str = DEFAULT_TIME_ZONE,
        resolution: str = "Day",
    ) -> BwtDeviceStats:
        if product.shadow_type == "PerlaShadow":
            return await self.get_perla_stats(
                customer_id,
                product.product_instance_id,
                days=days,
                time_zone="UTC",
                resolution=resolution,
            )
        return await self.get_skyline_stats(
            customer_id,
            product.product_instance_id,
            days=days,
            time_zone=getattr(product, "time_zone", None) or time_zone,
            resolution=resolution,
        )

    async def get_skyline_stats(
        self,
        customer_id: str,
        product_instance_id: str,
        *,
        days: int = 7,
        time_zone: str = DEFAULT_TIME_ZONE,
        resolution: str = "Day",
    ) -> BwtDeviceStats:
        query = """
        query SkylineStats($productInstanceId: String!, $format: IDataPointResolutionFormat, $fromDate: DateTime, $untilDate: DateTime, $ianaTimeZone: String) {
          water: skylineStatisticsTotalWaterConsumption(productInstanceId: $productInstanceId, format: $format, fromDate: $fromDate, untilDate: $untilDate, ianaTimeZone: $ianaTimeZone) {
            measurementUnit dataPoints { date value }
          }
          salt: skylineStatisticsTotalSaltConsumption(productInstanceId: $productInstanceId, format: $format, fromDate: $fromDate, untilDate: $untilDate, ianaTimeZone: $ianaTimeZone) {
            measurementUnit dataPoints { date value }
          }
        }
        """
        return await self._get_bucketed_stats(
            query,
            customer_id,
            product_instance_id,
            days=days,
            time_zone="UTC" if resolution == "Hour" else time_zone,
            resolution=resolution,
            include_today=True,
        )

    async def get_perla_stats(
        self,
        customer_id: str,
        product_instance_id: str,
        *,
        days: int = 7,
        time_zone: str = DEFAULT_TIME_ZONE,
        resolution: str = "Day",
    ) -> BwtDeviceStats:
        query = """
        query PerlaStats($productInstanceId: String!, $format: IDataPointResolutionFormat!, $fromDate: DateTime, $untilDate: DateTime, $ianaTimeZone: String) {
          water: perlaTreatedWaterStatistics(productInstanceId: $productInstanceId, format: $format, fromDate: $fromDate, untilDate: $untilDate, ianaTimeZone: $ianaTimeZone) {
            measurementUnit dataPoints { date value }
          }
          salt: perlaResourceStatistics(productInstanceId: $productInstanceId, format: $format, fromDate: $fromDate, untilDate: $untilDate, ianaTimeZone: $ianaTimeZone) {
            measurementUnit dataPoints { date value }
          }
        }
        """
        return await self._get_bucketed_stats(
            query,
            customer_id,
            product_instance_id,
            days=days,
            time_zone="UTC",
            resolution=resolution,
        )

    async def _get_bucketed_stats(
        self,
        query: str,
        customer_id: str,
        product_instance_id: str,
        *,
        days: int,
        time_zone: str,
        resolution: str,
        include_today: bool = False,
    ) -> BwtDeviceStats:
        from_date, until_date = _bucketed_stats_window(
            days=days, time_zone=time_zone, resolution=resolution, include_today=include_today,
        )
        data = await self._graphql(query, {
            "productInstanceId": product_instance_id,
            "format": resolution,
            "fromDate": _format_graphql_datetime(from_date),
            "untilDate": _format_graphql_datetime(until_date),
            "ianaTimeZone": time_zone,
        }, customer_id=customer_id)
        stats = data.get("data") or {}
        water = stats.get("water") or {}
        salt = stats.get("salt") or {}
        return BwtDeviceStats(
            water_unit=water.get("measurementUnit"),
            water_points=_parse_points(water.get("dataPoints") or []),
            salt_unit=salt.get("measurementUnit"),
            salt_points=_parse_points(salt.get("dataPoints") or []),
            time_zone=time_zone,
            includes_today=include_today and resolution == "Day",
            until_date=until_date,
        )


def _parse_points(points: list[dict[str, Any]]) -> list[BwtDataPoint]:
    parsed: list[BwtDataPoint] = []
    for point in points:
        # A missing reading is not zero consumption. Preserve it as missing.
        if point.get("date") is None or point.get("value") is None:
            continue
        raw_date = str(point["date"])
        if raw_date.endswith("Z"):
            raw_date = raw_date[:-1] + "+00:00"
        parsed.append(BwtDataPoint(date=dt.datetime.fromisoformat(raw_date), value=float(point["value"])))
    return parsed


def _bucketed_stats_window(
    *,
    days: int = 7,
    time_zone: str = DEFAULT_TIME_ZONE,
    now: dt.datetime | None = None,
    resolution: str = "Day",
    include_today: bool = False,
) -> tuple[dt.datetime, dt.datetime]:
    """Return daily history or the last 48 complete UTC hours.

    Skyline rejects hourly requests spanning more than 48 hours. Use UTC hour
    boundaries so DST never changes the duration or duplicates a bucket.
    """

    zone = _zoneinfo_or_utc(time_zone)
    current = now or dt.datetime.now(dt.UTC)
    if current.tzinfo is None:
        current = current.replace(tzinfo=dt.UTC)
    if resolution == "Hour":
        hour = current.astimezone(dt.UTC).replace(minute=0, second=0, microsecond=0)
        return hour - dt.timedelta(hours=48), hour - dt.timedelta(milliseconds=1)
    local_now = current.astimezone(zone)
    from_local = (local_now - dt.timedelta(days=days)).replace(hour=0, minute=0, second=0, microsecond=0)
    until_local = (local_now - dt.timedelta(days=1)).replace(hour=23, minute=59, second=59, microsecond=999000)
    until_date = current if include_today else until_local
    return from_local.astimezone(dt.UTC), until_date.astimezone(dt.UTC)


def _zoneinfo_or_utc(time_zone: str) -> dt.tzinfo:
    if not time_zone:
        return dt.UTC
    try:
        return ZoneInfo(time_zone)
    except (ZoneInfoNotFoundError, ValueError):
        return dt.UTC


def _format_graphql_datetime(value: dt.datetime) -> str:
    return value.astimezone(dt.UTC).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _normalize_access_token(access_token: str) -> str:
    token = access_token.strip()
    if token.lower().startswith("bearer "):
        token = token[7:].strip()
    return token
