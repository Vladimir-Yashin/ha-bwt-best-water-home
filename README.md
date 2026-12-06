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

For Skyline devices, the integration reads today's partial daily consumption and
the last 48 completed hours of water and salt consumption. Hourly values are
imported into Home Assistant's long-term statistics at their original timestamps,
so a daily poll can still produce hourly history. More frequent polling makes
today's values available sooner.

The existing water-total sensor continues to sum closed daily buckets. Its
identity, restored total, and history are preserved. PerlaShadow devices retain
their existing daily behavior; hourly statistics have been verified on Skyline.

## Entities

- `sensor.<device>_water_total`
  - unit: `m³`
  - `device_class: water`
  - `state_class: total_increasing`
  - existing accumulated closed-day total, still usable in the Energy dashboard
  - for consumption attributed to individual hours, use the new statistic below
- `sensor.<device>_daily_water`
  - today's consumption so far in litres for Skyline; latest closed day for Perla
- `sensor.<device>_daily_salt`
  - today's consumption so far for Skyline; latest closed day for Perla
  - grams or kilograms, according to the API's measurement unit

Existing entity names and unique IDs are unchanged. Both daily sensors include a
`period_start` attribute identifying the bucket. A missing current-day bucket is
reported as unknown rather than yesterday's value or a fabricated zero.

## Hourly water and salt statistics (Skyline)

With Home Assistant's Recorder enabled, each successful poll also imports:

| Statistic name | Unit | Use |
| --- | --- | --- |
| `<device> hourly water consumption` | m³ | Energy water source or Statistics Graph |
| `<device> hourly salt consumption` | kg | Statistics Graph |

These are external statistics, not renamed or replacement sensor entities.
Their IDs are `bwt_best_water_home:<config_entry_id>_water_consumption` and
`bwt_best_water_home:<config_entry_id>_salt_consumption` (the entry ID is normalized
to lowercase). Find the exact IDs in **Developer tools → Statistics** after the
first poll. The existing **Force data polling** button can trigger that poll.

For hourly water in Energy:

1. Open **Settings → Dashboards → Energy** and configure a water source.
2. Select **`<device> hourly water consumption`**.
3. If the existing water-total sensor already represents this same device,
   replace that selection rather than adding both and counting usage twice.

Existing Energy settings are not changed automatically, and their recorded
history is not rewritten or migrated. The new source starts with the latest
48 completed hours; switching sources does not transfer older sensor history.

Home Assistant's [Energy dashboard](https://www.home-assistant.io/docs/energy/faq/)
supports water volume, but not salt mass. Use a
[Statistics Graph card](https://www.home-assistant.io/dashboards/statistics-graph/)
for salt, for example (replace the ID with the one from Developer tools):

```yaml
type: statistics-graph
title: Hourly salt consumption
chart_type: bar
period: hour
days_to_show: 2
stat_types:
  - change
entities:
  - bwt_best_water_home:your_config_entry_id_salt_consumption
```

Only completed hours are imported; the daily sensors include the partial current
day. Each poll rereads a rolling 48-hour window and recalculates overlapping sums,
so repeated polls, restarts, and corrections within that window do not double
count. Water is converted from litres to m³, and salt from grams to kg. UTC hour
boundaries avoid daylight-saving ambiguity; daily values use the device's time
zone. Unknown units are rejected, and missing readings are not filled with zeros.

Cloud updates can arrive late. Updates older than the 48-hour lookback and gaps
after outages longer than 48 hours are not backfilled. The cumulative statistic
is consumption collected by this integration, not a device lifetime counter.
Hourly retrieval/import failures leave daily sensors working and are retried on
the next scheduled or manual poll. No firmware or extra device diagnostics are
polled for this feature.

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

On Skyline devices, each poll refreshes today's daily water/salt values and the
hourly statistics. The default daily schedule also imports hourly buckets, but
the dashboard receives them only at the daily poll. BWT's cloud reporting delay
still applies; changing the cron does not make the device report instantly.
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
