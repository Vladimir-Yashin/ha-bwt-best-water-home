# BWT Home App API reference

Unofficial read API reference, based on OAuth discovery, GraphQL introspection,
and read requests inspected on 2026-12-06. Skyline behavior was verified live;
Perla fields below are schema evidence only. This is a relevant subset, not a
complete service specification. Examples contain variable names, not account data.

## OAuth 2.0 / OpenID Connect

| Setting | Value |
| --- | --- |
| Authority | `https://account.bwt-group.com` |
| Discovery | `https://account.bwt-group.com/.well-known/openid-configuration` |
| Authorization endpoint | `https://account.bwt-group.com/connect/authorize` |
| Token endpoint | `https://account.bwt-group.com/connect/token` |
| Public client ID | `bwt-best-water-app-prod` |
| Registered redirect URI | `com.bwt.home.app://signin` |
| Scope | `openid profile offline_access email aidu-api` |

Use authorization code flow with PKCE; there is no client secret:

1. Generate a random `state` and RFC 7636 `code_verifier` (43–128 characters).
   `code_challenge` is base64url(SHA-256(verifier)), without padding.
2. Open the authorization endpoint in a normal browser with query parameters
   `client_id`, `redirect_uri`, `response_type=code`, `scope`, `state`,
   `code_challenge`, and `code_challenge_method=S256`.
3. Capture the custom-scheme redirect, reject OAuth errors, and validate `state`
   before extracting `code`. A desktop browser may not open the custom scheme;
   copying the redirect URL allows a manual callback flow.
4. POST an `application/x-www-form-urlencoded` body to the token endpoint:
   `grant_type=authorization_code`, `client_id`, `redirect_uri`, `code`,
   and `code_verifier`. The redirect URI must match the authorization request.
5. Use the returned `access_token` as a Bearer token. Track `expires_in`; refresh
   using `grant_type=refresh_token`, `client_id`, and `refresh_token` at the same
   endpoint. Save a replacement refresh token when returned. Do not assume a
   fixed expiry or log token responses.

The repository's [auth_flow.py](../custom_components/bwt_best_water_home/auth_flow.py)
implements these requests.

## GraphQL transport and discovery

POST `https://api.aidu.solutions/api/graphql/homeapp/` with JSON
`{"query": "...", "variables": {...}}` and these headers:

| Header | Value |
| --- | --- |
| `content-type`, `accept` | `application/json` |
| `authorization` | Bearer authentication using the OAuth access token |
| `app-version` | `3.13.2` (verified value, not a claim about the latest app) |
| `ctx-current-customer-id` | Customer ID discovered below; required for customer-scoped requests |
| `experimental-features` | `CustomerContext` when supplying customer context |

First discover customers without a customer-context header:

```graphql
query Customers {
  userProfile { assignedCustomerIds myCustomers { id type } }
}
```

For each applicable customer, set the context headers and discover products:

```graphql
query Products {
  userProfile {
    myProducts {
      items {
        productInstanceId customProductName productVariantName isOnlineOperation
        customerInformation { site { timeZone { timeZoneId } } }
        productShadow { __typename }
      }
    }
  }
}
```

Choose endpoints by `productShadow.__typename`, not the marketed product name:
a product named My Perla can have `SkylineShadow`. Product details are also
available through `productProfileByProductInstanceId(productInstanceId: String!)`.

## Consumption statistics

All fields below are root queries with the same argument names:
`productInstanceId: String!`, `format: IDataPointResolutionFormat`,
`fromDate: DateTime`, `untilDate: DateTime`, and `ianaTimeZone: String`.
**Perla requires `format` (`IDataPointResolutionFormat!`); Skyline permits null.**

| Shadow | Root query | Return type |
| --- | --- | --- |
| Skyline | `skylineStatisticsTotalWaterConsumption` | `SkylineStatistic!` |
| Skyline | `skylineStatisticsTotalSaltConsumption` | `SkylineStatistic!` |
| Perla | `perlaTreatedWaterStatistics` | `PerlaSingleStatistics!` |
| Perla | `perlaConsumedWaterStatistics` | `PerlaSingleStatistics!` |
| Perla | `perlaResourceStatistics` | `PerlaSingleStatistics!` |

Each result exposes `measurementUnit`, `min`, `max`, `avg`, and
`dataPoints { date value }`. Point dates and integer values are nullable.
Skyline's min/max/avg are non-null integers; Perla's are nullable integers.
Skyline values are period consumption deltas, not monotonically increasing meter readings.

```graphql
query Consumption($id: String!, $format: IDataPointResolutionFormat!,
                  $from: DateTime, $until: DateTime, $zone: String) {
  water: skylineStatisticsTotalWaterConsumption(
    productInstanceId: $id, format: $format, fromDate: $from,
    untilDate: $until, ianaTimeZone: $zone
  ) { measurementUnit dataPoints { date value } }
  salt: skylineStatisticsTotalSaltConsumption(
    productInstanceId: $id, format: $format, fromDate: $from,
    untilDate: $until, ianaTimeZone: $zone
  ) { measurementUnit dataPoints { date value } }
}
```

Use ISO 8601 timestamps with an explicit UTC offset or `Z`, and an IANA zone.
For Perla, substitute the Perla query fields; do not assume that “consumed” and
“treated” water have identical physical meaning. Their distinction was not verified.

| Format | Skyline behavior |
| --- | --- |
| `Hour` | Request duration must be **≤48 hours**. A partial current hour can be returned. For completed hours, use UTC, start at the current UTC hour minus 48 hours, and end one millisecond before the current hour. |
| `Day` | Includes today's partial bucket if `untilDate` reaches the current time. Use local midnight and the device's IANA zone for calendar-day consumption. |
| `Month` | Monthly buckets, including a partial current month. |
| `NotSet` | Aggregation varies with the requested interval; neither raw telemetry nor a guaranteed single total. Prefer an explicit format. |
| `Week`, `Year` | Advertised by the enum; not exercised. |

Dates label **bucket starts**. Convert to the requested zone before assigning
calendar dates; local midnight can be on the preceding UTC date. Preserve UTC
hour timestamps across DST. Water returned `Litre`, salt `Gram`; always inspect
`measurementUnit` rather than hardcoding units. Missing/null readings are not zero.
Partial/recent buckets may change: reconcile overlapping history instead of adding
each response to a total. No guaranteed update frequency, rate limit, or historical
retention period was established. The 48-hour request limit is not a retention limit.

## Additional device fields

Fetch fields through `productProfileByProductInstanceId(...).productShadow` with
an inline fragment for the correct shadow. For example:

```graphql
query Status($id: String!) {
  productProfileByProductInstanceId(productInstanceId: $id) {
    isOnlineOperation
    productShadow {
      __typename
      ... on SkylineShadow {
        lastTimeDataReceived wifiRssi_dbm standbyModeActive
        overallState { productStatus sourceEventName }
        configuration { inletWaterHardness outletWaterHardness waterHardnessUnit }
      }
    }
  }
}
```

Useful `SkylineShadow` selections:

| Selection | Fields / meaning |
| --- | --- |
| Direct fields | `lastTimeDataReceived`, `lastTimeMessageReceived`, `wifiRssi_dbm`, `rssiQualityAverage`, `standbyModeActive`, `upTime_s`, `lastRebootTime`, `isCommissioned` |
| Maintenance | `commissioningDate`, `lastExpertMaintenance`, `lastRoutineMaintenance` |
| Firmware | `firmwareVersion`, `firmwareVersionMcu`, `hardwareVersion`; `productFirmware { currentVersion updateStatus updateTry updateStarted versionUpdated }` |
| `configuration` | `inletWaterHardness`, `outletWaterHardness`, `waterHardnessUnit`, `hourStartRegeneration`, `minuteStartRegeneration`, `correctedCapacity_l`, `totalCapacityOfTank_l`, `volumeResin_l`, `pressureProportional_bar` |
| `overallState` | `productStatus`, `sourceEventName`; the profile's `productState` has the same object type |
| `productCircleIndicator` | `title`, `description`, `productStatus`, `remainingDays`, `remainingPercentage`, `expiryDate`, `lastTimeMessageReceived` |
| `openNotifications` | `occurrence`, `sourceEventName`, `event { eventName displayTitle displayDescription }` |
| `productDetails` | `connectionType`, `operatingTime`, `upTime_s`, firmware/hardware and reboot fields; introspect for the full selection |

`IProductStatus`: `Error`, `NotSet`, `Offline`, `Ok`, `Warning`.
`IBwtSkylineWaterHardnessUnit`: `FrenchHardness`, `GermanHardness`,
`PartsPerMillion`, `NotSet`. Configuration values are settings, not established
live pressure or remaining-capacity measurements. Nullable fields can be absent
on a device. No lifetime-water or instantaneous-flow field was found on Skyline.

`PerlaShadow.consumptionDetail` additionally exposes these schema fields (values
and freshness not verified on a Perla device):

- Water: `waterTreatedDaily_l`, `waterTreatedCurrentMonth_l`,
  `waterTreatedCurrentYear_m3`, `waterTreatedSinceSetup_l`, `waterTreatedSinceSetup_m3`.
- Resource: `totalConsumptionOfResource`, `totalConsumptionOfResource_kg`,
  `consumptionOfResourceSinceRefill`, `availableAmountOfResource_percent`,
  `saltAvailabilityInDays`.
- Regeneration: `lastRegenerationS1`, `lastRegenerationS2`,
  `regenerationCountColumn1`, `regenerationCountColumn2`.
- Hardness: `waterHardnessIn_dH`, `waterHardnessOut_dH`.

## Event history

```graphql
query Events($id: String!, $from: DateTime, $until: DateTime,
             $limit: Float!, $offset: Float!) {
  customerProductEventHistoryByProductInstanceId(
    productInstanceId: $id, fromDate: $from, untilDate: $until,
    limit: $limit, offset: $offset
  ) {
    total limit offset
    items { eventName timestamp additionalData { key value } }
  }
}
```

Pagination arguments are **Float**, although returned `total`, `limit`, and
`offset` are integers. An empty `items` list is valid. An optional
`findCustomerProductEventsFilterInput: FindCustomerProductEventsFilterInput`
also exists; its filtering semantics were not exercised.

## Errors and further discovery

Check both HTTP status and GraphQL `errors`, including on HTTP 200. A failing
non-null root field can make the entire `data` value null. HTTP 401/403 and GraphQL
extension codes `UNAUTHORIZED` / `AUTHENTICATION_ERROR` indicate authentication
failure. The integration also handles narrowly identified authentication errors
inside HTTP 500 responses; not every 500 is an authentication failure.

Authenticated introspection is available. Use this query with a type name such
as `Query`, `SkylineShadow`, `ConsumptionDetail`, or an enum name to discover
additional fields and their argument types. `!` means non-null; list and non-null
wrappers appear through nested `ofType` objects.

```graphql
query InspectType($name: String!) {
  __type(name: $name) {
    name kind
    fields(includeDeprecated: true) {
      name description isDeprecated deprecationReason
      type { ...TypeRef }
      args { name defaultValue type { ...TypeRef } }
    }
    inputFields { name type { ...TypeRef } }
    enumValues { name }
    possibleTypes { name }
  }
}
fragment TypeRef on __Type {
  kind name
  ofType { kind name ofType { kind name ofType { kind name } } }
}
```

This reference covers read operations only. Raw errors and responses can contain
customer/device identifiers; do not publish them with API examples.
