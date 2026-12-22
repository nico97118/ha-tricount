# Tricount for Home Assistant

<img src="custom_components/tricount/brand/icon@2x.png" alt="Tricount integration icon" width="112">

[![License](https://img.shields.io/github/license/nico97118/ha-tricount)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/nico97118/ha-tricount?include_prereleases)](https://github.com/nico97118/ha-tricount/releases/latest)
![Repo Size](https://img.shields.io/github/repo-size/nico97118/ha-tricount)
[![CI](https://github.com/nico97118/ha-tricount/actions/workflows/ci.yml/badge.svg)](https://github.com/nico97118/ha-tricount/actions/workflows/ci.yml)

Custom integration for adding expenses to an existing Tricount from Home Assistant scripts and automations, monitoring participant balances, and charting expenses by category.

<!-- ha-marketplace:exclude-start -->

[![Open your Home Assistant instance and add this repository to HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=nico97118&repository=ha-tricount&category=integration)
[![Open your Home Assistant instance and set up Tricount.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tricount)

<!-- ha-marketplace:exclude-end -->

## Features

- Connect multiple Tricount groups using their sharing links through the setup wizard.
- Add categorized expenses from Home Assistant actions, scripts, and automations.
- Record expenses in the Tricount's reference currency or a foreign currency using Tricount's exchange rates.
- Select the payer and beneficiaries, with equal splitting of the expense.
- Create a group status sensor as the action target and monetary balance sensors for each participant automatically.
- Optionally create cumulative expense sensors for standard and custom categories, with historical daily expenses imported into Home Assistant statistics.
- Refresh balances hourly, after adding expenses, or on demand.
- English and French interface translations, with English as the fallback language.

<!-- ha-marketplace:exclude-start -->

## Installation

Requires Home Assistant 2026.10.0 or later.

### HACS

1. Use the HACS installation badge above, or open HACS in Home Assistant and select **Custom repositories** from the menu.
2. If adding manually, enter `https://github.com/nico97118/ha-tricount` with the **Integration** category.
3. Select **Tricount**, download the available version, and restart Home Assistant.

### Marketplace (Home Assistant 2026.11 and later)

1. Open **Settings > Marketplace > Add from link**.
2. Add `https://github.com/nico97118/ha-tricount` and install **Tricount**.
3. Restart Home Assistant if prompted.

### Manual installation

1. Copy the `custom_components/tricount` directory into your Home Assistant configuration's `custom_components` directory.
2. Restart Home Assistant. The Python dependency is installed automatically.

<!-- ha-marketplace:exclude-end -->

## Configuration

1. In **Settings > Devices & services > Add integration**, search for **Tricount**.
2. In the Tricount app, open the group you want to connect, use its share or invite option, and copy its link (for example, `https://tricount.com/tABC123xyz`).
3. Paste the link into the Home Assistant setup wizard. The wizard validates the link and displays the group name, currency, and participant count.
4. Choose the default payer for expense actions and which optional sensors to create. Participant balances are selected by default, and expenses by category can be enabled for each group. The integration creates the selected sensors and automatically sets up its API access credentials.

Repeat the setup for each group you want to connect. The sharing link grants access to the group's expenses, so keep it confidential.

### Options

Open **Settings > Devices & services > Tricount**, then open the options for the group you want to configure.

- **Sensors to create** — select participant balance sensors (enabled by default) and expenses by category (disabled by default). The group status sensor is always created and remains the target for actions.

Participants are discovered automatically, including members added after setup.

## Actions

| Action | Description |
| --- | --- |
| `tricount.add_expense` | Add a categorized expense to the selected Tricount device. |
| `tricount.update` | Immediately refresh the selected Tricount devices and all their sensors. |

### Add an expense

In **Developer tools > Actions**, select **Tricount: Add expense**. Select the Tricount device by its group name, then enter the description and amount. The form generates the YAML for use in an automation, including the Home Assistant device ID.

```yaml
action: tricount.add_expense
data:
  device_id: TRICOUNT_DEVICE_ID
  description: Groceries
  amount: 25.50
  category: groceries
```

The configured default payer is used, and the expense is split equally among all active participants. By default, the amount is expressed in the group's reference currency.

#### Currency

Tricount determines the reference currency of each group. Home Assistant discovers it during setup, displays it in the wizard, and exposes it through the group sensor's `currency` attribute. Balance sensors and category expense statistics always use this reference currency.

To record an expense in another currency, supply its three-letter ISO 4217 currency code in `currency`.

```yaml
action: tricount.add_expense
data:
  device_id: TRICOUNT_DEVICE_ID
  description: Taxi
  amount: 25.50
  currency: USD
  category: transport
```

The integration fetches the exchange rate from Tricount, records the original amount and the converted amount, and distributes the remaining minor units so the participant allocations sum to the exact totals in both currencies. Enter an amount valid for the selected currency's decimal precision. If no exchange rate is available, the expense cannot be created.

#### Categorization

The form offers the ten standard Tricount categories. In YAML, their identifiers are `travel` (accommodation), `entertainment`, `groceries`, `healthcare`, `insurance`, `rent_and_utilities`, `food_and_drink`, `shopping`, `transport`, and `other`. Uppercase identifiers are also accepted.

The optional `category` field also accepts custom labels. Values that do not match a standard identifier are sent to Tricount as custom categories, for example `category: "Electricity ⚡"`. If you used `category_custom` in an existing automation, rename it to `category`.

#### Payer and beneficiaries

You can also override the default payer and limit the expense to selected beneficiaries.

```yaml
action: tricount.add_expense
data:
  device_id: TRICOUNT_DEVICE_ID
  description: Electric vehicle charging
  amount: "{{ states('sensor.charging_cost') | float }}"
  category: "EV charging ⚡"
  payer: Alice
  beneficiaries:
    - Alice
    - Bob
response_variable: expense
```

Names must exactly match their names in Tricount. If participants share the same name, you can use their unique participant UUIDs. If `response_variable` is provided, the response contains the transaction ID and the group's reference currency keyed by the selected device ID, for example `expense['TRICOUNT_DEVICE_ID']['transaction_id']`.

### Refresh balances on demand

This action immediately refreshes all sensors for the selected Tricount from Developer tools, a script, or an automation.

```yaml
action: tricount.update
data:
  device_id: TRICOUNT_DEVICE_ID
```

## Entities and usage

Each configured group is registered as a Home Assistant service device containing its sensors. The status sensor indicates whether the group is active, archived, or offline. `tricount.add_expense` requires exactly one Tricount device. To add expenses to several groups, call the action once per group. `tricount.update` supports one or more devices. Both actions work independently of the enabled sensors. Existing automations using `entity_id` or `config_entry_id` must be updated to use the device ID. The expense response is also keyed by device ID.

By default, the integration creates a monetary `sensor` entity for every known participant in each Tricount, including previously configured groups. The sensors are grouped under the Tricount name in Home Assistant and use the group's currency.

| Balance | Meaning |
| ---: | --- |
| +25.50 EUR | The participant is owed 25.50 EUR. |
| -25.50 EUR | The participant owes 25.50 EUR. |
| 0 EUR | The participant is settled up. |

Balances are calculated from active expenses, income, and reimbursements. All sensors for a group are refreshed together every hour and after each expense added through Home Assistant. New participants are discovered automatically. If Tricount is unavailable, the sensors become unavailable until the next successful update.

You can add these sensors to a Home Assistant dashboard or use their numeric states in templates and automations. For example, a balance sensor can trigger a notification when a participant's outstanding balance exceeds a threshold.

### Expense activity

Every confirmed expense created through Home Assistant appears in the Activity
(Logbook) panel, associated with its Tricount device and group status sensor.
The entry includes the description, amount and original expense currency.

The integration also fires a `tricount_expense_added` event for automations.
Its data contains `device_id`, `entity_id`, `group_name`, `transaction_id`,
`description`, `amount` (an exact decimal string), `currency` and `category`.
The event preserves the action's original Home Assistant context.

Activity entries and event data are subject to Recorder's retention and filtering
settings. Expense descriptions and amounts are stored in Recorder when enabled.
Expenses created directly in Tricount and unconfirmed writes do not generate these events.

### Expense categories and historical graphs

Enable **Expenses by category** during initial setup or in the integration options. The integration creates monetary sensors in the group's currency for the categories found in the Tricount, including custom labels and uncategorized expenses. New categories are discovered automatically. Each sensor holds the cumulative total of active expenses in its category, and its value can decrease if a transaction is corrected, moved to another category, or removed. Reimbursements and income are excluded.

When Home Assistant's Recorder is available, the integration also imports cumulative daily totals based on the original dates of the expenses, including dates before the integration was installed. Backdated changes update the corresponding historical statistics. The historical dates use the Home Assistant time zone at the first import. Expenses dated in the future or missing a valid date contribute to the current sensor total and appear in historical statistics only when their date is valid and reached.

Home Assistant stores two kinds of history for these categories:

| Data | Identifier | Coverage |
| --- | --- | --- |
| Sensor state history | `sensor.household_groceries_expenses` (example) | Current totals recorded by Home Assistant from the time the sensor is created. |
| Imported daily statistics | `tricount:example_entry_expenses_groceries` (example) | Cumulative totals reconstructed from the original Tricount transaction dates, including before installation. |

Participant balance sensors use Home Assistant's regular state history. The integration currently reconstructs historical expenses by category.

For the full imported history, use the `history_statistic_id` attribute of each category sensor in the native [Statistics Graph card](https://www.home-assistant.io/dashboards/statistics-graph/). You can find this attribute under **Developer tools > States**, or select the external statistics by their group and category name in the card editor. Replace the example statistic IDs below with your own.

```yaml
type: statistics-graph
title: Monthly expenses by category
chart_type: bar-stack
period: month
days_to_show: 180
stat_types:
  - change
entities:
  - entity: tricount:example_entry_expenses_groceries
    name: Groceries
  - entity: tricount:example_entry_expenses_transport
    name: Transport
```

For a stacked cumulative view, use `chart_type: line-stack` and `stat_types: [sum]`. The entity history panel and Mini Graph Card use sensor state history, so they show the current totals recorded since installation.

#### Dynamic monthly stacked chart

Install [Auto-Entities](https://github.com/thomasloven/lovelace-auto-entities) through HACS or the Home Assistant Marketplace. It automatically adds the statistics for all discovered categories of a selected Tricount device, including custom categories.

![Monthly stacked expenses chart with example categories and simulated values](docs/images/monthly-expenses.png)

*Illustrative chart using simulated expenses, including the custom category EV charging.*

1. Open the Tricount device in **Settings > Devices & services** and copy its device ID from the device page URL.
2. In **Developer tools > Template**, replace `TRICOUNT_DEVICE_ID` and run the following template to obtain one existing historical statistic ID.

```jinja
{{ states.sensor
  | selectattr('entity_id', 'in', device_entities('TRICOUNT_DEVICE_ID'))
  | selectattr('attributes.history_statistic_id', 'defined')
  | map(attribute='attributes.history_statistic_id')
  | first | default('') }}
```

3. Add a manual dashboard card with the YAML below. Replace `TRICOUNT_DEVICE_ID` with the device ID and `TRICOUNT_HISTORY_STATISTIC_ID` with the result from step 2.

```yaml
type: custom:auto-entities
card:
  type: statistics-graph
  title: Monthly expenses by category
  chart_type: bar-stack
  period: month
  days_to_show: 365
  stat_types:
    - change
entities:
  - TRICOUNT_HISTORY_STATISTIC_ID
unique: entity
filter:
  template: |
    {{ states.sensor
      | selectattr('entity_id', 'in', device_entities('TRICOUNT_DEVICE_ID'))
      | selectattr('attributes.history_statistic_id', 'defined')
      | map(attribute='attributes.history_statistic_id')
      | list }}
show_empty: false
```

Each bar shows the total expenses for that month using the historical daily changes. Newly discovered categories appear automatically. The initial statistic prevents an empty graph configuration on startup in Auto-Entities 1.16.1, and `unique: entity` prevents duplicates ([known issue](https://github.com/thomasloven/lovelace-auto-entities/issues/555)).

If the template returns an empty result, enable **Expenses by category** and verify that the Tricount has transactions and the category sensors have a `history_statistic_id` attribute.

#### Inspect historical statistics

To inspect the historical import directly, open **Developer tools > Actions**, select `recorder.get_statistics`, and enter the actual `history_statistic_id` from the category sensor. Choose a start date before installing the integration, the `day` period and the `sum` and `change` types. The response includes the dated cumulative totals and daily changes available to statistics cards.

The imported statistics remain in Recorder when the expense sensor option is disabled and resume synchronization when the option is enabled again. Removing a Tricount integration entry deletes its imported statistics and category catalog. If Recorder is unavailable, the statistics cleanup is retried during the next Tricount setup.

## Troubleshooting

If the integration cannot connect, check that the group sharing link is valid. For unavailable balance sensors, use the `tricount.update` action to retry the connection.

To enable debug logging, add the following to `configuration.yaml`:

```yaml
logger:
  default: info
  logs:
    custom_components.tricount: debug
```

Check **Settings > System > Logs** for integration messages. The integration uses Home Assistant's standard logging system. `INFO` records setup, unload, confirmed expenses, and recovery after an outage. `WARNING` records rejected operations and credential renewal. `ERROR` records failed updates or unconfirmed expense creation. `DEBUG` adds details about configuration, authentication, synchronization, sensor discovery, and API operations.

Tricount entries are identified in the logs by their internal Home Assistant configuration entry IDs. The integration's diagnostic messages exclude sharing links, authentication credentials, expense descriptions, amounts, participant names, and raw API responses.

If you report a problem, include the Home Assistant version, integration version, and relevant log entries. Remove any Tricount sharing links and API credentials from the report.

## How it works

The setup wizard uses the sharing link to retrieve the group and its participants. Home Assistant stores a separate Tricount installation identity for each group. When an expense is added, that identity joins the group, refreshes the participants, and sends a single expense creation request.

The integration uses [tricount-api 0.1.6](https://pypi.org/project/tricount-api/0.1.6/), an unofficial Python library based on Tricount's internal application API. Changes to that API may affect the integration. If a network failure leaves the result of an expense creation uncertain, check Tricount before retrying to avoid duplicate expenses.

## Contributing

Bug reports and feature requests are welcome in [GitHub Issues](https://github.com/nico97118/ha-tricount/issues), and improvements can be submitted as [pull requests](https://github.com/nico97118/ha-tricount/pulls).

See the [contribution guide](CONTRIBUTING.md) for development and releases, and the [testing guide](TESTING.md) for local tests, continuous integration, and the daily live API checks.

## License

This project is licensed under the [GNU General Public License version 3](LICENSE) (GPL-3.0-only).

The Tricount mark in the integration icon is sourced from the [official Tricount media kit](https://press.bunq.com/assets/236174/).
