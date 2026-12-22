# Agent guide

## Project overview

`ha-tricount` is a Home Assistant custom integration distributed through HACS and the Home Assistant Marketplace. It connects existing Tricount groups using sharing links, adds expenses through native Home Assistant actions, and exposes participant balances as sensors.

The integration uses the synchronous, unofficial `tricount-api` Python library. Its pinned version is declared in `custom_components/tricount/manifest.json`. The minimum Home Assistant version is declared in `hacs.json`. CI uses Python 3.14.

## Architecture and responsibilities

All integration code lives in `custom_components/tricount/`.

| File | Responsibility |
| --- | --- |
| `__init__.py` | Register actions, set up and unload configuration entries, initialize one coordinator and service device per Tricount, and forward setup to the sensor platform. |
| `config_flow.py` | Validate a sharing link, discover the group, prevent duplicate configuration, select the default payer, and configure optional sensor types. |
| `api.py` | Encapsulate synchronous Tricount client operations, authentication, participant resolution, balance calculation, category expense aggregation, expense creation, currency conversion, and exact minor-unit allocation. Use `ExpenseRequest` for writes and reject inconsistent ledgers. |
| `coordinator.py` | Own each entry's API credentials and shared group data, serialize refreshes and expense writes, persist authentication changes, own shielded executor operations, drain them before unloading, and handle refresh failures. |
| `sensor.py` | Create the group status sensor and optional participant balance and category expense sensors, discover new participants and categories, and maintain stable entity identifiers. |
| `history.py` | Import daily cumulative expenses through Recorder's external statistics API and preserve the category catalog and earliest imported date for historical reconciliation. Verify imports in Recorder before caching them and remove entry-specific data on entry deletion. |
| `services.py` | Validate action inputs, register device-targeted actions, dispatch typed expense requests to the coordinator, and translate errors. |
| `services.yaml` | Define Home Assistant action fields, target selectors, and input selectors. |
| `translations/en.json`, `translations/fr.json` | Localize configuration flows, options, actions, selectors, and entity names and states. |
| `const.py`, `manifest.json` | Define integration constants and Home Assistant integration metadata. |

### Runtime behavior

- Each configured Tricount has an independent `ConfigEntry`, installation identity, and `TricountCoordinator` stored in `entry.runtime_data`.
- The setup wizard discovers the group from its sharing link, stores its default payer by participant UUID, and saves the selected optional sensor types as configuration entry options. The group ID is the configuration entry's unique identifier.
- All network calls use the synchronous adapter in `api.py` through Home Assistant's executor. Preserve the coordinator's per-entry lock and credential persistence when changing the read or write paths.
- The coordinator refreshes balances hourly and on demand. A successful expense creation triggers an immediate group refresh.
- Each Tricount owns a service device registered independently of its sensors. Both actions resolve device IDs to loaded coordinators directly. Expense creation requires exactly one device and updates may target several devices. The expense response is keyed by device ID. The `TricountSensor` exposes the enum states `active`, `archived`, or `offline` for monitoring.
- `BalanceSensor` uses the group currency and participant UUID. Positive balances indicate money owed to the participant. Negative balances indicate money owed by the participant. Optional balance sensors are enabled by default and participants are discovered automatically.
- Tricount supplies the reference currency, exposed by the group sensor's `currency` attribute. The optional `currency` field of `tricount.add_expense` defaults to this currency. Balance and category statistics use the converted amounts returned by Tricount.
- `ExpenseCategorySensor` is optional and disabled by default. It uses `SensorStateClass.TOTAL` because corrections, category changes, and deletions can decrease a cumulative total. Only active normal expenses contribute. Custom category keys are hashed for stable identity. The separate Recorder statistic IDs are exposed by each sensor's `history_statistic_id` attribute.
- Historical expenses are rebuilt from Tricount transaction dates, grouped by calendar day. Preserve the zero baseline and previously imported date range, including empty days and categories removed from Tricount, so the Recorder upserts correct previous statistics without duplicate expenditure.
- `tricount.add_expense` accepts a single optional `category` field. Standard identifiers are recognized case-insensitively. Other strings are passed to the library as custom categories. Keep action validation, the UI selectors, translations, and the adapter consistent.
- Calculate money with `Decimal` and distribute expense allocations in whole minor units for each currency. The library's custom-split method only supports the reference currency. For foreign expenses, use the same authenticated transaction endpoint with an exact original amount, converted amount, exchange rate, and matching allocations in both currencies. Resolve participants by UUID or unambiguous exact display name. Preserve handling of inactive transactions, income, and reimbursements.
- Expense creation sends a single write request. Avoid automatic retries of ambiguous writes, which could create duplicate expenses.

Treat sharing links, share tokens, and API installation credentials as confidential. Keep them out of source, logs, test fixtures, and public reports.

Use module-level Python loggers (`logging.getLogger(__name__)`) under the integration's Home Assistant logging namespace. Use debug for technical detail, info for successful lifecycle events and writes, warning for rejected operations or credential renewal, and error for failed operations. Let the data update coordinator log the first refresh failure and recovery. Use `describe_api_error` for safe API error details. Avoid logging raw exceptions, API payloads, and personal or financial data.

## Development and validation

- Write code, comments, documentation, and commit messages in English. Maintain the English and French interface translations together, with English as the fallback language.
- Follow the existing Home Assistant config entry, coordinator, entity, and action patterns.
- Use Ruff for linting, Black for formatting, and pytest with pytest-asyncio for tests. The configuration is in `pyproject.toml` and development dependencies are in `requirements-dev.txt`.
- Follow [CONTRIBUTING.md](CONTRIBUTING.md#development-setup) to set up a local environment from the declared integration requirements.

Run the relevant checks from the repository root.

```bash
ruff check custom_components tests
black --check custom_components tests
python -m pytest -v
```

The test files cover balance calculations, credential lifecycle, device targeting, and action/category validation. The normal pytest suite and CI use simulated API calls. See [TESTING.md](TESTING.md) for the test inventory and commands.

GitHub Actions runs Ruff, Black, Conventional Commit validation, HACS, Hassfest, and pytest against the minimum supported Home Assistant version and the latest version compatible with the configured Python version. A separate workflow runs the real Tricount API tests daily using the dedicated test group and the `TRICOUNT_TEST_SHARE_LINK` secret. Those tests are marked `live` and explicitly opted into. Preserve their cleanup of generated test expenses and use only the dedicated test group for live writes.

## Conventional Commits and Release Please

Use Conventional Commits for all commit subjects and pull request titles. The pull request title becomes the commit subject when squash merging. Examples include `feat: add a participant sensor`, `fix: correct balance calculation`, `docs: document expense categories`, and `test: cover custom categories`.

For incompatible changes, use `!` in the subject or the `BREAKING CHANGE:` footer. Document the migration for affected users in the relevant documentation.

Release Please derives versions from Conventional Commits landed on `main` and manages the release pull request, `CHANGELOG.md`, `.release-please-manifest.json`, and the version in the integration manifest. Leave those release-managed version and changelog updates to Release Please. A GitHub Release is published automatically after the release pull request is merged and CI on the merge commit succeeds.

| Change | Before 1.0.0 | From 1.0.0 |
| --- | --- | --- |
| `fix` | Patch | Patch |
| `feat` | Minor | Minor |
| Breaking change | Minor | Major |

The release configuration is in `release-please-config.json` and `.github/workflows/release-please.yml`. An explicit `Release-As: 1.0.0` footer promotes the project to its first stable version when requested.

## Documentation

- [README.md](README.md) is the user-facing guide for installation, configuration, actions, sensors, and troubleshooting.
- [CONTRIBUTING.md](CONTRIBUTING.md) covers development setup, contribution conventions, and release management.
- [TESTING.md](TESTING.md) covers local validation, test coverage, CI, and live API tests.

Update the relevant guide when changing user-visible behavior, development procedures, or workflows. Keep the README focused on the integration's users.
