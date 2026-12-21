# Tricount for Home Assistant

[![License](https://img.shields.io/github/license/nico97118/ha-tricount)](LICENSE)
[![Latest Release](https://img.shields.io/github/v/release/nico97118/ha-tricount?include_prereleases)](https://github.com/nico97118/ha-tricount/releases/latest)
![Repo Size](https://img.shields.io/github/repo-size/nico97118/ha-tricount)
[![CI](https://github.com/nico97118/ha-tricount/actions/workflows/ci.yml/badge.svg)](https://github.com/nico97118/ha-tricount/actions/workflows/ci.yml)

Custom integration for adding expenses to an existing Tricount from Home Assistant scripts and automations, and monitoring participant balances.

<!-- ha-marketplace:exclude-start -->

[![Open your Home Assistant instance and add this repository to HACS.](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=nico97118&repository=ha-tricount&category=integration)
[![Open your Home Assistant instance and set up Tricount.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=tricount)

<!-- ha-marketplace:exclude-end -->

## Features

- Connect multiple Tricount groups using their sharing links through the setup wizard.
- Add categorized expenses from Home Assistant actions, scripts, and automations.
- Select the payer and beneficiaries, with equal splitting of the expense.
- Create a group status sensor as the action target and monetary balance sensors for each participant automatically.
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
4. Choose the default payer for expense actions. The integration creates the sensors and automatically sets up its API access credentials.

Repeat the setup for each group you want to connect. The sharing link grants access to the group's expenses, so keep it confidential.

### Options

Open **Settings > Devices & services > Tricount**, then open the options for the group you want to configure.

- **Sensors to create** — select which optional participant sensor types to maintain. Balance sensors are enabled by default. The group status sensor is always created and remains the target for actions.

Participants are discovered automatically, including members added after setup.

## Actions

| Action | Description |
| --- | --- |
| `tricount.add_expense` | Add a categorized expense to the selected Tricount entity. |
| `tricount.update` | Immediately refresh the selected Tricount and its participant sensors. |

### Add an expense

In **Developer tools > Actions**, select **Tricount: Add expense**. Choose the group status sensor as the action target, then enter the description and amount. The form also generates the YAML for use in an automation. For a group named Household, the entity ID may be `sensor.household`.

```yaml
action: tricount.add_expense
target:
  entity_id: sensor.household
data:
  description: Groceries
  amount: 25.50
  category: groceries
```

The configured default payer is used, and the expense is split equally among all active participants. The amount is expressed in the group's currency, with up to two decimal places.

#### Categorization

The form offers the ten standard Tricount categories. In YAML, their identifiers are `travel` (accommodation), `entertainment`, `groceries`, `healthcare`, `insurance`, `rent_and_utilities`, `food_and_drink`, `shopping`, `transport`, and `other`. Uppercase identifiers are also accepted.

The optional `category` field also accepts custom labels. Values that do not match a standard identifier are sent to Tricount as custom categories, for example `category: "Electricity ⚡"`. If you used `category_custom` in an existing automation, rename it to `category`.

#### Payer and beneficiaries

You can also override the default payer and limit the expense to selected beneficiaries.

```yaml
action: tricount.add_expense
target:
  entity_id: sensor.household
data:
  description: Electric vehicle charging
  amount: "{{ states('sensor.charging_cost') | float }}"
  category: "EV charging ⚡"
  payer: Alice
  beneficiaries:
    - Alice
    - Bob
response_variable: expense
```

Names must exactly match their names in Tricount. If participants share the same name, you can use their unique participant UUIDs. If `response_variable` is provided, the response contains the transaction ID and currency for each targeted entity, for example `expense['sensor.household']['transaction_id']`.

### Refresh balances on demand

This action immediately refreshes all sensors for the selected Tricount from Developer tools, a script, or an automation.

```yaml
action: tricount.update
target:
  entity_id: sensor.household
```

## Entities and usage

Each configured group always has a Tricount status sensor. Its entity name is based on the group's name and its state indicates whether the group is active, archived, or offline. Select this entity when adding an expense or refreshing the group. If multiple Tricount entities are selected, the action runs once per group. Existing automations using `config_entry_id` must be updated to target the group entity.

By default, the integration creates a monetary `sensor` entity for every known participant in each Tricount, including previously configured groups. The sensors are grouped under the Tricount name in Home Assistant and use the group's currency.

| Balance | Meaning |
| ---: | --- |
| +25.50 EUR | The participant is owed 25.50 EUR. |
| -25.50 EUR | The participant owes 25.50 EUR. |
| 0 EUR | The participant is settled up. |

Balances are calculated from active expenses, income, and reimbursements. All sensors for a group are refreshed together every hour and after each expense added through Home Assistant. New participants are discovered automatically. If Tricount is unavailable, the sensors become unavailable until the next successful update.

You can add these sensors to a Home Assistant dashboard or use their numeric states in templates and automations. For example, a balance sensor can trigger a notification when a participant's outstanding balance exceeds a threshold.

## Troubleshooting

If the integration cannot connect, check that the group sharing link is valid. For unavailable balance sensors, use the `tricount.update` action to retry the connection.

To enable debug logging, add the following to `configuration.yaml`:

```yaml
logger:
  default: info
  logs:
    custom_components.tricount: debug
```

Check **Settings > System > Logs** for integration errors. If you report a problem, include the Home Assistant version, integration version, and relevant log entries. Remove any Tricount sharing links and API credentials from the report.

## How it works

The setup wizard uses the sharing link to retrieve the group and its participants. Home Assistant stores a separate Tricount installation identity for each group. When an expense is added, that identity joins the group, refreshes the participants, and sends a single expense creation request.

The integration uses [tricount-api 0.1.6](https://pypi.org/project/tricount-api/0.1.6/), an unofficial Python library based on Tricount's internal application API. Changes to that API may affect the integration. If a network failure leaves the result of an expense creation uncertain, check Tricount before retrying to avoid duplicate expenses.

## Contributing

Bug reports and feature requests are welcome in [GitHub Issues](https://github.com/nico97118/ha-tricount/issues), and improvements can be submitted as [pull requests](https://github.com/nico97118/ha-tricount/pulls).

### Development and releases

Use Conventional Commits for commit subjects and pull request titles. For example, `fix: correct a balance` and `feat: add a sensor`. Include `!` in the subject or a `BREAKING CHANGE:` footer for incompatible changes. Squash merges preserve the pull request title as the commit subject.

The CI runs Ruff, Black, HACS, Hassfest, and the tests against the minimum supported Home Assistant release and the latest release compatible with the configured Python version. To run the Python quality checks and tests locally, in an environment with Home Assistant and the integration requirements installed:

```bash
python -m pip install -r requirements-dev.txt
ruff check custom_components tests
black --check custom_components tests
python -m pytest -v
```

Release Please prepares the release pull request, updates `CHANGELOG.md` and the Home Assistant integration manifest, and publishes a GitHub Release only when its merged commit has passed CI on `main`.

| Change | Before 1.0.0 | From 1.0.0 |
| --- | --- | --- |
| `fix` | Patch | Patch |
| `feat` | Minor | Minor |
| Breaking change | Minor | Major |

Use a `Release-As: 1.0.0` footer when explicitly promoting the project to its first stable version. Release Please owns the versions in `.release-please-manifest.json` and `custom_components/tricount/manifest.json`.

### Live API smoke test

The [Live Tricount API workflow](https://github.com/nico97118/ha-tricount/actions/workflows/live-api.yml) runs daily at 03:17 UTC and can also be triggered manually from GitHub Actions. It uses a dedicated test Tricount named `ha-tricount CI test`, with its sharing link stored in the repository's `TRICOUNT_TEST_SHARE_LINK` Actions secret.

The test authenticates with Tricount, reads participant balances, creates temporary €1.00 expenses with standard and custom categories, verifies the expenses and updated balances, then deletes them and checks that the original balances are restored. It also removes expenses generated by interrupted smoke tests.

Regular CI and local pytest runs use simulated API calls. To opt in to the live test locally, set `TRICOUNT_TEST_SHARE_LINK` in the environment to the dedicated test group's sharing link and run:

```bash
python -m pytest -m live -q --tb=no --show-capture=no
```

## License

This project is licensed under the [GNU General Public License version 3](LICENSE) (GPL-3.0-only).
