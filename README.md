# Tricount pour Home Assistant

Intégration personnalisée permettant à un script ou à une automatisation Home Assistant d'ajouter une dépense à un Tricount existant.

<!-- ha-marketplace:exclude-start -->

## Installation

### HACS

1. Ouvrir HACS dans Home Assistant, puis le menu **Dépôts personnalisés**.
2. Ajouter `https://github.com/nico97118/ha-tricount` avec la catégorie **Intégration**.
3. Sélectionner **Tricount**, télécharger la version proposée et redémarrer Home Assistant.

### Marketplace (Home Assistant 2026.11 et versions ultérieures)

1. Ouvrir **Paramètres > Marketplace > Ajouter depuis un lien**.
2. Ajouter `https://github.com/nico97118/ha-tricount` et installer **Tricount**.
3. Redémarrer Home Assistant si demandé.

### Installation manuelle

1. Copier le dossier `custom_components/tricount` dans le dossier `custom_components` de la configuration Home Assistant.
2. Redémarrer Home Assistant. La dépendance Python est installée automatiquement.

<!-- ha-marketplace:exclude-end -->

## Configuration

1. Dans **Paramètres > Appareils et services > Ajouter une intégration**, rechercher **Tricount**.
2. Dans l'application Tricount, ouvrir le groupe à connecter, utiliser son option de partage ou d'invitation et copier son lien (par exemple `https://tricount.com/tABC123xyz`).
3. Coller le lien dans l'assistant Home Assistant. Celui-ci vérifie le lien et affiche le nom du groupe, sa devise et le nombre de participants.
4. Choisir le payeur par défaut pour les actions d'ajout de dépenses. L'intégration crée les capteurs et configure automatiquement son identité d'accès à l'API.

Il est possible de répéter la configuration pour plusieurs groupes. Le lien de partage donne accès aux dépenses du groupe et doit rester confidentiel.

## Action `tricount.add_expense`

Depuis **Outils de développement > Actions**, sélectionner **Tricount : Ajouter une dépense**. Le formulaire permet de choisir le groupe configuré, le libellé et le montant. Il génère également le YAML à utiliser dans une automatisation.

```yaml
action: tricount.add_expense
data:
  config_entry_id: ID_CONFIGURATION_TRICOUNT
  description: Courses
  amount: 25.50
  category: GROCERIES
```

Le payeur par défaut est utilisé et la dépense est répartie équitablement entre les participants actifs. Le montant est exprimé dans la devise du groupe, avec deux décimales au maximum.

### Catégorisation

Le formulaire propose les dix catégories standard de Tricount. En YAML, leurs identifiants sont `TRAVEL` (hébergement), `ENTERTAINMENT`, `GROCERIES`, `HEALTHCARE`, `INSURANCE`, `RENT_AND_UTILITIES`, `FOOD_AND_DRINK`, `SHOPPING`, `TRANSPORT` et `OTHER`.

Pour utiliser une catégorie personnalisée, renseigner `category_custom` avec son libellé et son emoji, par exemple `category_custom: "Électricité ⚡"`. Les champs `category` et `category_custom` sont facultatifs et mutuellement exclusifs.

### Payeur et bénéficiaires

On peut également choisir un autre payeur et limiter la dépense à certains bénéficiaires.

```yaml
action: tricount.add_expense
data:
  config_entry_id: ID_CONFIGURATION_TRICOUNT
  description: Recharge de la voiture
  amount: "{{ states('sensor.cout_recharge') | float }}"
  category_custom: "Recharge électrique ⚡"
  payer: Alice
  beneficiaries:
    - Alice
    - Bob
response_variable: expense
```

Les noms doivent correspondre exactement aux noms dans Tricount. En cas d'homonymes, un UUID de participant peut être utilisé. Si `response_variable` est renseigné, l'action retourne `transaction_id` et `currency`.

## Capteurs de solde

Par défaut, l'intégration crée automatiquement une entité `sensor` monétaire pour chaque participant connu du Tricount, y compris les groupes déjà configurés. Les capteurs sont regroupés sous le nom du Tricount dans Home Assistant et utilisent sa devise.

Dans **Paramètres > Appareils et services > Tricount**, ouvrir les options de l'instance concernée pour choisir les types de capteurs à maintenir (actuellement le solde de chaque participant). Les participants sont toujours détectés automatiquement. Les capteurs désélectionnés sont retirés de Home Assistant. Désélectionner tous les types de capteurs permet d'utiliser l'intégration uniquement pour ses actions.

| Solde | Signification |
| ---: | --- |
| +25,50 EUR | Le participant doit recevoir 25,50 EUR. |
| -25,50 EUR | Le participant doit rembourser 25,50 EUR. |
| 0 EUR | Le participant est à l'équilibre. |

Les balances sont calculées à partir des dépenses, des revenus et des remboursements actifs. Tous les capteurs d'un groupe sont actualisés ensemble toutes les heures, ainsi qu'après chaque ajout de dépense effectué via Home Assistant. Les nouveaux participants sont détectés automatiquement. Si le service Tricount est inaccessible, les capteurs deviennent indisponibles jusqu'à la prochaine lecture réussie.

### Action `tricount.update`

L'action permet de rafraîchir immédiatement tous les capteurs du Tricount sélectionné, depuis les outils de développement, un script ou une automatisation.

```yaml
action: tricount.update
data:
  config_entry_id: ID_CONFIGURATION_TRICOUNT
```

## Fonctionnement

La configuration utilise le lien partagé pour récupérer le groupe et ses participants. Home Assistant conserve une identité d'installation Tricount propre à chaque groupe. À chaque action, cette identité rejoint le groupe, actualise les participants et transmet une seule demande de création de dépense.

Cette première version utilise [tricount-api 0.1.6](https://pypi.org/project/tricount-api/0.1.6/), une bibliothèque non officielle basée sur l'API interne de l'application Tricount. Le fonctionnement peut évoluer avec cette API. En cas de retour réseau ambigu, vérifier Tricount avant de relancer une action pour éviter une dépense en double.
