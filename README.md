# BWT Best Water Home for Home Assistant

[![HACS](https://github.com/atulrnt/ha-bwt-best-water-home/actions/workflows/hacs.yml/badge.svg)](https://github.com/atulrnt/ha-bwt-best-water-home/actions/workflows/hacs.yml) [![Hassfest](https://github.com/atulrnt/ha-bwt-best-water-home/actions/workflows/hassfest.yml/badge.svg)](https://github.com/atulrnt/ha-bwt-best-water-home/actions/workflows/hassfest.yml)

HACS custom integration for BWT Best Water Home / AIDU-backed water softeners such as **BWT My Perla Optimum**.

![Demo: connecting a BWT account, the softener device and its sensors, and daily water use in the Energy dashboard](docs/images/demo.gif)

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

BWT reports consumption in daily buckets. Each water total accumulates readings independently, starting with the available history on its first poll.

## Entities

- `sensor.<device>_water_total`
  - unit: `m³`
  - `device_class: water`
  - `state_class: total_increasing`
  - includes completed days only
- `sensor.<device>_daily_water`
  - last completed day in litres
- `sensor.<device>_daily_salt`
  - last completed day in grams
- `sensor.<device>_water_total_hourly` (Skyline only)
  - cumulative litres including today's usage so far

For hourly tracking in Energy, select **Water total (hourly)** and set the polling schedule to `0 * * * *`. Select **only one water source per softener** to avoid double counting. Missed hours appear together at the next poll.

Devices reported as `SkylineShadow` (this includes a tested My Perla Optimum) also get status sensors, read from the product shadow on each scheduled refresh:

- Status (`Ok`, `Warning`, `Error`, `Offline`, `NotSet`; title, open notifications and standby mode in attributes)
- Last routine maintenance and last expert maintenance (timestamps)
- Diagnostic: water hardness in and out, softening capacity, regeneration start time, water pressure setting

The diagnostic values are installer settings from the device configuration, not live measurements. The BWT cloud does not expose salt level, remaining capacity, last regeneration or live pressure for these devices.

The device type is saved when the integration is set up or reconfigured, so the status sensors are created at setup. Entries created before this version learn the type on their first successful refresh. If the status query fails, the status sensors keep their previous values, also right after a restart, and the water sensors keep working. With the default daily schedule, alerts can be up to a day late.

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

This means once per day at 02:00 in the configured IANA time zone, defaulting to `UTC`. You can configure another standard five-field cron expression if needed, but conservative polling is recommended to avoid unnecessary BWT API calls and rate-limit/session issues.

The integration does not refresh immediately during Home Assistant startup; it waits for the next scheduled run. Until then, every sensor shows the value saved before the restart instead of unknown. Use **Force data polling** for fresh data.

If a fetch fails, the sensors keep their last values and the next scheduled run still happens. `sensor.<device>_last_successful_refresh` shows when data last came in.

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

`tests_ha/` runs the integration inside a real Home Assistant, with a fake BWT cloud. CI runs it on the minimum version from `hacs.json` (Python 3.12) and on a recent one (Python 3.14). Use one virtual environment per version:

```bash
pip install -r tests_ha/requirements-current.txt   # or requirements-minimum.txt
pytest tests_ha
```
