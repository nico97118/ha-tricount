# Changelog

## [0.3.0](https://github.com/nico97118/ha-tricount/compare/v0.2.0...v0.3.0) (2026-12-22)


### Features

* add Tricount integration branding ([3fe38a1](https://github.com/nico97118/ha-tricount/commit/3fe38a1c3eca8ab9eabc420a59cbfcc5c12078c3))
* record confirmed expenses in Home Assistant activity ([e71d2b4](https://github.com/nico97118/ha-tricount/commit/e71d2b42dbf5a6203419b937f85df454089f7102))

## [0.2.0](https://github.com/nico97118/ha-tricount/compare/v0.1.0...v0.2.0) (2026-12-22)


### ⚠ BREAKING CHANGES

* add_expense and update require device IDs instead of status entity IDs. Expense creation requires exactly one device, and responses are keyed by device ID.
* replace category_custom with category in existing actions.
* use target.entity_id to select the Tricount status sensor instead of config_entry_id. Expense responses are keyed by the targeted entity ID.

### Features

* accept standard and custom expense categories in one field ([e40376d](https://github.com/nico97118/ha-tricount/commit/e40376df61e092cbfc8a5051fa2b432842ccbca2))
* add configurable category sensors and historical statistics ([bb18c3b](https://github.com/nico97118/ha-tricount/commit/bb18c3b8d0a03b2028dc9e4e1894f3aed9c57a54))
* add structured integration logging and safe API diagnostics ([8ab7b1d](https://github.com/nico97118/ha-tricount/commit/8ab7b1dc285c9f5bbf5b635067dcf70051a998e2))
* record expenses in foreign currencies ([7340bd6](https://github.com/nico97118/ha-tricount/commit/7340bd64801b153cc3253398baaa909d5ff0fd23))
* target actions by Tricount entity ([9de13d8](https://github.com/nico97118/ha-tricount/commit/9de13d83f312cc636174cc1230fb4a532597f351))
* target Tricount devices directly in actions ([25c1cfd](https://github.com/nico97118/ha-tricount/commit/25c1cfd668f835511e745d020ce8fef2e2d6832d))


### Bug Fixes

* comply with Home Assistant manifest and config validation ([f39b6b9](https://github.com/nico97118/ha-tricount/commit/f39b6b9ad598e6321ddae4cc3215179d07991722))
* reject inconsistent financial ledgers and preserve valid balances ([1fd56a8](https://github.com/nico97118/ha-tricount/commit/1fd56a80880466d99e02672de2324d1ab25a264c))
* remove history and category data when deleting a Tricount ([252ef12](https://github.com/nico97118/ha-tricount/commit/252ef12debfd5f04e19a5b4caaf7f09534370830))
* serialize API operations across cancellation and entry reload ([633a82d](https://github.com/nico97118/ha-tricount/commit/633a82db98f55cdc78a72d515293a1cb5b9b1203))
* verify Recorder history imports and retry failed synchronization ([c433181](https://github.com/nico97118/ha-tricount/commit/c4331812e79e8655032cb720d2f3870c029360ae))

## [0.1.0](https://github.com/nico97118/ha-tricount/releases/tag/v0.1.0) (2026-12-21)

### Features

- Guided Tricount configuration using a sharing link.
- Expense creation with standard and custom categories, payer and beneficiaries.
- Participant balance sensors with hourly and manual refresh.
- HACS and Marketplace custom repository installation.
