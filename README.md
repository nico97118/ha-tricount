# Tricount for Home Assistant

[![CI](https://github.com/nico97118/ha-tricount/actions/workflows/ci.yml/badge.svg)](https://github.com/nico97118/ha-tricount/actions/workflows/ci.yml)

Custom integration for adding expenses to an existing Tricount from Home Assistant scripts and automations, and monitoring participant balances.

<!-- ha-marketplace:exclude-start -->

## Installation

### HACS

1. Open HACS in Home Assistant and select **Custom repositories** from the menu.
2. Add `https://github.com/nico97118/ha-tricount` with the **Integration** category.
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

## Action `tricount.add_expense`

In **Developer tools > Actions**, select **Tricount: Add expense**. The form lets you choose the configured group, description, and amount. It also generates the YAML for use in an automation.

```yaml
action: tricount.add_expense
data:
  config_entry_id: TRICOUNT_CONFIG_ENTRY_ID
  description: Groceries
  amount: 25.50
  category: groceries
```

The configured default payer is used, and the expense is split equally among all active participants. The amount is expressed in the group's currency, with up to two decimal places.

### Categorization

The form offers the ten standard Tricount categories. In YAML, their identifiers are `travel` (accommodation), `entertainment`, `groceries`, `healthcare`, `insurance`, `rent_and_utilities`, `food_and_drink`, `shopping`, `transport`, and `other`. Uppercase identifiers are also accepted.

To use a custom category, set `category_custom` to its label and emoji, for example `category_custom: "Electricity ⚡"`. The `category` and `category_custom` fields are optional and mutually exclusive.

### Payer and beneficiaries

You can also override the default payer and limit the expense to selected beneficiaries.

```yaml
action: tricount.add_expense
data:
  config_entry_id: TRICOUNT_CONFIG_ENTRY_ID
  description: Electric vehicle charging
  amount: "{{ states('sensor.charging_cost') | float }}"
  category_custom: "EV charging ⚡"
  payer: Alice
  beneficiaries:
    - Alice
    - Bob
response_variable: expense
```

Names must exactly match their names in Tricount. If participants share the same name, you can use their unique participant UUIDs. If `response_variable` is provided, the action returns `transaction_id` and `currency`.

## Balance sensors

By default, the integration creates a monetary `sensor` entity for every known participant in each Tricount, including previously configured groups. The sensors are grouped under the Tricount name in Home Assistant and use the group's currency.

In **Settings > Devices & services > Tricount**, open the relevant instance's options to choose which sensor types to maintain (currently participant balances). Participants are discovered automatically. Deselecting a sensor type removes its entities from Home Assistant. You can deselect every sensor type to use the integration for its actions only.

| Balance | Meaning |
| ---: | --- |
| +25.50 EUR | The participant is owed 25.50 EUR. |
| -25.50 EUR | The participant owes 25.50 EUR. |
| 0 EUR | The participant is settled up. |

Balances are calculated from active expenses, income, and reimbursements. All sensors for a group are refreshed together every hour and after each expense added through Home Assistant. New participants are discovered automatically. If Tricount is unavailable, the sensors become unavailable until the next successful update.

### Action `tricount.update`

This action immediately refreshes all sensors for the selected Tricount from Developer tools, a script, or an automation.

```yaml
action: tricount.update
data:
  config_entry_id: TRICOUNT_CONFIG_ENTRY_ID
```

## How it works

The setup wizard uses the sharing link to retrieve the group and its participants. Home Assistant stores a separate Tricount installation identity for each group. When an expense is added, that identity joins the group, refreshes the participants, and sends a single expense creation request.

The integration uses [tricount-api 0.1.6](https://pypi.org/project/tricount-api/0.1.6/), an unofficial Python library based on Tricount's internal application API. Changes to that API may affect the integration. If a network failure leaves the result of an expense creation uncertain, check Tricount before retrying to avoid duplicate expenses.

## Development and releases

Use Conventional Commits for commit subjects and pull request titles. For example, `fix: correct a balance` and `feat: add a sensor`. Include `!` in the subject or a `BREAKING CHANGE:` footer for incompatible changes. Squash merges preserve the pull request title as the commit subject.

The CI runs Ruff, Black, HACS, Hassfest, and the tests against the minimum supported Home Assistant release and the latest release compatible with the configured Python version. To run the Python quality checks and tests locally, in an environment with Home Assistant and the integration requirements installed:

```bash
python -m pip install -r requirements-dev.txt
ruff check custom_components tests
black --check custom_components tests
python -m unittest discover -s tests -v
```

Release Please prepares the release pull request, updates `CHANGELOG.md` and the Home Assistant integration manifest, and publishes a GitHub Release only when its merged commit has passed CI on `main`.

| Change | Before 1.0.0 | From 1.0.0 |
| --- | --- | --- |
| `fix` | Patch | Patch |
| `feat` | Minor | Minor |
| Breaking change | Minor | Major |

Use a `Release-As: 1.0.0` footer when explicitly promoting the project to its first stable version. Release Please owns the versions in `.release-please-manifest.json` and `custom_components/tricount/manifest.json`.

## License

This project is licensed under the [GNU General Public License version 3](LICENSE) (GPL-3.0-only).
