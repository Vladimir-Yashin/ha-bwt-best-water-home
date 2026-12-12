# BWT Best Water Home for Home Assistant

HACS custom integration for BWT Best Water Home / AIDU-backed water softeners such as **BWT My Perla Optimum**.

This is an unofficial interoperability project. It does not include BWT application code or BWT-owned brand assets.

It has been tested in Belgium with a My Perla Optimum water softener, there is no guarantees this integration works in other countries and/or with different water softeners.

## Disclaimer

This project is not affiliated with, endorsed by, sponsored by, or supported by BWT. BWT and related product names are trademarks of their respective owners. Use this integration at your own risk; cloud APIs may change, rate-limit, or stop working at any time.

## Status

Tested and working integration using the BWT Best Water Home / AIDU cloud backend:

- `https://api.aidu.solutions/api/graphql/homeapp/`
- auth authority `https://account.bwt-group.com`
- OAuth client `bwt-best-water-app-prod`
- app redirect URI `com.bwt.home.app://signin`

The integration supports the app-observed cloud statistic fields for:

- `productShadow.__typename: PerlaShadow`
  - `perlaTreatedWaterStatistics`
  - `perlaResourceStatistics`
- `productShadow.__typename: SkylineShadow`
  - `skylineStatisticsTotalWaterConsumption`
  - `skylineStatisticsTotalSaltConsumption`

## Entities

| Entity | Reading |
| --- | --- |
| Water total | Accumulated closed days, in m³. Existing users keep the same meter and history. |
| Daily water consumption | Cumulative meter in litres. On Skyline each poll combines the closed-day total with today's consumption so far. Perla provides only closed days. |
| Daily salt consumption | Today's consumption on Skyline, or the latest closed day on Perla, in the unit reported by BWT. |

Both water sensors have device class `water` and state class `total_increasing`.
Daily water consumption keeps its entity ID and litre unit. At local midnight the
next poll reconciles the previous day's final reading. A missing current-day bucket
gives an unknown reading. If BWT revises usage downwards, the meter holds its last
reading until the calculated total catches up.

## Water in the Energy dashboard

Under **Settings → Dashboards → Energy**, select **Daily water consumption** as
the water source and choose your current-price entity under cost tracking.
Select only one consumption source per softener to avoid counting the same water twice.

If you used the old external hourly statistic, replace it in Energy. The integration
no longer imports water or salt history. Home Assistant records the cumulative entity
at poll time, so missed hours appear together at the next poll. Existing history is
retained. Because the daily water entity previously showed only one day's usage,
its first cumulative reading can appear as a one-time increase in its statistics.

## Installation via HACS custom repository

1. In HACS: **Integrations → ⋮ → Custom repositories**.
2. Add this repository URL.
3. Category: **Integration**.
4. Install **BWT Best Water Home**.
5. Restart Home Assistant.
6. Add integration: **Settings → Devices & services → Add integration → BWT Best Water Home**.

## Current auth flow

The setup flow uses a normal-browser OAuth/PKCE flow:

1. Home Assistant shows a BWT login link built from the confirmed BWT Best Water Home public-client OAuth values.
2. The user opens that URL in a normal browser, not an iframe or embedded/headless browser.
3. After login, the user pastes the final redirected URL or authorization code back into Home Assistant.
4. Home Assistant validates the OAuth `state`, exchanges `code + code_verifier` for tokens, then discovers the user's BWT products.

This avoids embedding the provider login page inside Home Assistant and avoids asking Home Assistant to handle the user's BWT password.

Do not commit tokens, authorization codes, account IDs, serial numbers, callback URLs, or raw API responses.

## Privacy and security

- Credentials and OAuth tokens are stored only in the Home Assistant config entry for this integration.
- The integration sends requests only to the configured BWT/AIDU cloud endpoints needed for device discovery, token refresh, and statistics polling.
- The integration does not collect telemetry and does not send data to this repository or its maintainer.
- When reporting bugs, redact access tokens, refresh tokens, authorization codes, account IDs, customer IDs, serial numbers, callback URLs, and raw API responses.

## Polling schedule

The integration polls the BWT cloud on a cron schedule configured from the integration options:

```text
Settings → Devices & services → BWT Best Water Home → Configure
```

Default schedule:

```cron
0 2 * * *
```

This remains once per day at 02:00 in the configured IANA time zone (default
`UTC`; existing configured time zones are preserved). For updates every hour,
set the schedule to:

```cron
0 * * * *
```

For hourly resolution on Skyline, use the hourly schedule above. Each poll
reads today's consumption so far. BWT's cloud reporting delay still applies.
Avoid unnecessarily frequent polling to limit API traffic. Transient errors do
not cancel subsequent scheduled polls.

The integration does not refresh immediately during Home Assistant startup; it waits for the next scheduled run.

## Accuracy warning

BWT softener consumption may not equal whole-house water consumption. It may only count softened-water branches and it is cloud/bucket based. For billing-grade or whole-house Energy data, a dedicated main water meter reader is still better.

## Development

See the [API reference](docs/API.md) for OAuth, customer discovery, consumption
queries, additional device fields, and API limits.

Run tests with stdlib unittest:

```bash
python3 -m unittest discover tests
```

Syntax check:

```bash
python3 -m compileall -q custom_components tests
```
