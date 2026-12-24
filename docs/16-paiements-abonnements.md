# 16 · Paiement par carte et abonnements (Stripe)

Deux circuits d'argent, qui ne se mélangent jamais :

| Circuit | Qui paie qui | Où arrive l'argent |
|---|---|---|
| **Commandes** | le client paie le restaurant | sur le compte Stripe **du restaurant** (compte « connecté ») |
| **Abonnement** | le restaurant paie l'éditeur | sur le compte Stripe **de l'éditeur** |

L'éditeur ne détient jamais l'argent des commandes : chaque paiement est créé directement sur le compte du
restaurant (« direct charge » de Stripe Connect). Les numéros de carte ne passent pas par l'application : la saisie
se fait sur la page de paiement de Stripe.

> **État au 18 décembre 2026.** Vérifié par 49 tests automatiques, par le simulateur officiel de Stripe
> (`stripe-mock`) et par deux parcours complets dans un navigateur face à un faux Stripe local.
> **Essais en mode test de Stripe, sur l'instance de démonstration, par l'éditeur : tous réussis.**
> Commandes : inscription du restaurant, paiement, remboursement, abandon, onglet fermé, carte refusée, paiement au
> choix, notifications reçues (réponses 200). Abonnement : souscription, changement d'offre (après correction :
> Stripe archive le produit créé par la page de paiement, un prix neuf est donc créé), résiliation et reprise,
> factures, suspension et remise à jour par l'éditeur.
> **Service de paiement central (19 et 20 décembre 2026)** : écrit et vérifié par 21 tests de plus et par un essai à
> trois programmes séparés (faux Stripe, service central, instance sans clé Stripe). **Essayé le 20 décembre en mode
> test de Stripe par l'éditeur**, la démonstration étant reliée au service central : paiement, remboursement et
> abonnement réussis ; notifications `checkout.session.completed` reçues par le service central et transmises à
> l'instance (réponses 200).
> **Rien n'a encore été fait en réel** (voir « Passage en réel »).

Sans clé Stripe, rien ne change : les commandes se règlent sur place comme avant, et l'éditeur peut déjà gérer les
offres et déclarer les abonnements à la main dans le back office.

## Pour le client

- Dans le panier, une rubrique **Paiement** apparaît quand le restaurant propose la carte :
  - paiement obligatoire : le bouton devient « Payer 24,50 € · retrait à 12:30 » ;
  - paiement au choix : « Payer maintenant par carte » ou « Payer au retrait ».
- Le client est envoyé sur la page de paiement de Stripe, puis ramené dans l'application. Le suivi s'ouvre avec la
  mention « Payée en ligne ».
- S'il renonce, il revient à son panier, intact, et rien n'est débité.
- Si la commande est annulée (par lui tant qu'elle est « nouvelle », ou par le restaurant), il est **remboursé
  intégralement et automatiquement**.

## Pour le restaurateur

**Paramètres → Paiement par carte** (carte visible seulement si l'éditeur a activé Stripe ; réservée au titulaire).

1. **Activer le paiement par carte** ouvre le formulaire de Stripe : identité, numéro d'entreprise, IBAN. Une seule
   fois, une dizaine de minutes. L'inscription peut être interrompue et reprise.
2. Une fois le compte validé :
   - *Proposer le paiement par carte à mes clients* ;
   - *Paiement obligatoire à la commande* (coché par défaut) ou au choix du client.
3. Une commande payée par carte n'arrive dans **Commandes** qu'une fois le paiement reçu, avec le badge
   « 💳 Payée en ligne ». À la remise, le mode de paiement n'est plus demandé.
4. **Annuler** une commande payée rembourse le client ; un message le rappelle avant de confirmer. Si Stripe refuse
   le remboursement, la commande n'est pas annulée.
5. Versements, relevés, frais et litiges se consultent dans l'espace Stripe du restaurant. Stripe retient ses frais
   sur chaque paiement.

**Paramètres → Abonnement** : offre en cours et échéance, offres proposées, « Choisir cette offre » (paiement mensuel
par carte), « Passer à cette offre » (prorata calculé par Stripe : la différence est reportée sur la facture suivante, sans remboursement sur la carte), « Résilier » (actif jusqu'à la fin de la période),
« Factures et moyen de paiement ».

Si l'éditeur exige l'abonnement et qu'il n'est plus à jour, un bandeau prévient de la date de suspension. Une fois
la tolérance dépassée, **les commandes en ligne sont suspendues** ; la caisse et le tableau de bord restent utilisables.

## Pour l'éditeur : le back office

**Console éditeur → Abonnements.**

| Rubrique | Ce qu'on y fait |
|---|---|
| Stripe | Voir si la clé est configurée, en test ou en réel, et si les notifications arrivent |
| Réglages d'activation | *Paiement par carte autorisé* · *Abonnement obligatoire* · jours de tolérance · jours d'essai offerts à un nouveau restaurant |
| Restaurant(s) | État de l'abonnement et du compte de paiement ; **Déclarer à jour** (offre, échéance, note : virement, offert…), **Suspendre**, **Arrêter l'abonnement par carte**, **Relire chez Stripe** |
| Offres | Créer, modifier, retirer de la vente, supprimer |
| Abonnements encaissés | Factures d'abonnement de chaque restaurant, lues chez Stripe : date, numéro (lien vers la facture), libellé, montant, état, total encaissé |
| Derniers paiements des commandes par carte | Date, commande, montant, état : **Payé**, **Remboursé**, **Paiement en cours** (le client est sur la page de paiement), **Abandonné par le client** (il l'a quittée sans payer : rien n'est débité, le restaurant ne voit jamais la commande) |

- Les trois offres livrées (**Essentiel 39 €, Pro 69 €, Premium 119 €** par mois) sont des **exemples fictifs** à
  ajuster. Elles ne brident pas encore les fonctions : un restaurant à jour a accès à tout.
- Les restaurants inscrits avant cette version sont **considérés à jour, sans échéance**, sur l'offre mise en avant.
- « Abonnement obligatoire » est **décoché par défaut** : rien n'est bloqué tant que l'éditeur ne le décide pas.
- Déclarer à jour ou suspendre un restaurant abonné par carte arrête d'abord son abonnement chez Stripe.
- L'éditeur ne voit ni les cartes, ni le détail des versements des restaurants.

## Le service de paiement central

Toutes les instances partagent **un seul service de paiement**, déployé à part (même code, autre mode). Lui seul
détient la clé Stripe de l'éditeur et reçoit les notifications de Stripe.

```
Instance A ─┐                                  ┌─ compte connecté du restaurant A
Instance B ─┼─► Service de paiement central ──► Stripe (compte de l'éditeur)
Instance C ─┘        ▲ notifications ◄──────────┘─ compte connecté du restaurant B …
```

| | Accès direct (ancien montage) | Service central |
|---|---|---|
| Clé Stripe de l'éditeur | copiée dans chaque instance | à un seul endroit |
| Notifications Stripe | une adresse par instance (16 au maximum) | une seule adresse pour toutes |
| Nouveau restaurant | 2 variables + 1 notification à créer dans Stripe | 1 variable sur le service central + 2 sur l'instance |
| Si une instance est compromise | la clé donne accès à tous les restaurants | son jeton ne donne accès qu'à son restaurant |

Ce que fait le service central :

- **Il exécute les opérations Stripe demandées par les instances**, après avoir vérifié qu'elles portent sur leur
  propre restaurant. Une instance ne peut ni lire, ni rembourser, ni résilier ce qui appartient à une autre.
- **Il marque chez Stripe tout ce qu'il crée** au nom de l'instance (`metadata.instance`). C'est ainsi qu'il sait à
  qui appartient un compte ou un abonnement : il n'a **pas de base de données**.
- **Il transmet chaque notification de Stripe à l'instance concernée**, signée avec le jeton de cette instance. Si
  l'instance ne répond pas, il répond en erreur à Stripe, qui renvoie la notification de lui-même.

Ce qu'il faut savoir :

- **Tous les paiements par carte en dépendent.** S'il est arrêté, aucun paiement ne peut démarrer (les commandes
  réglées sur place continuent). La console de chaque instance l'indique : « Service central injoignable ».
- **Il ne doit pas dormir** : sur un service Render gratuit, le premier paiement après une pause attendrait près
  d'une minute. Prévoir un service payant, toujours actif, pour le réel.
- L'accès direct (`STRIPE_SECRET_KEY` sur l'instance) reste possible ; si les deux sont réglés, le service central
  est prioritaire.

## Mise en place (éditeur)

**Aucune clé ni jeton ne doit circuler par e-mail ou messagerie** : ils vont de Stripe ou de Render vers Render.

### 1. Compte Stripe de l'éditeur

1. Créer un compte Stripe au nom de l'entreprise : <https://dashboard.stripe.com/register>. Un compte créé par une
   autre plateforme (Odoo, par exemple) ne convient pas : il ne peut pas utiliser Connect.
2. Rester dans l'**environnement de test** pour toute la mise en place.
3. Activer **Connect** (<https://dashboard.stripe.com/connect>) : les restaurants encaissent directement leurs
   clients, l'inscription est hébergée par Stripe, ils ont accès au tableau de bord Stripe complet.
4. Renseigner l'**image de l'inscription** (<https://dashboard.stripe.com/settings/connect/onboarding-interface>).
5. Activer le **portail client** (Paramètres → Facturation → Portail client).
6. Relever la **clé secrète** (`sk_test_…`, puis `sk_live_…`) sur <https://dashboard.stripe.com/apikeys>.

### 2. Créer le service central sur Render

New → **Web Service**, même dépôt que les instances, Root Directory `backend`.

- **Build Command** : la même que pour une instance.
- **Start Command** (pas de migration : ce service n'a pas de base) :
  ```
  uvicorn pickeatgo.asgi:application --host 0.0.0.0 --port $PORT --workers 1 --log-level info --lifespan off
  ```
- **Health Check Path** : `/api/v1/health/`

| Variable | Valeur |
|---|---|
| `PAYMENT_HUB_MODE` | `true` |
| `SECRET_KEY` | une longue chaîne aléatoire (bouton « Generate » de Render) |
| `STRIPE_SECRET_KEY` | la clé secrète de Stripe |
| `STRIPE_WEBHOOK_SECRET` | le ou les secrets de notification (étape 3), séparés par une virgule |
| `HUB_INSTANCE_<NOM>` | une variable **par instance** : `<adresse de l'API de l'instance>|<jeton>` |

Exemple : `HUB_INSTANCE_DEMO` = `https://nom-du-resto-api.onrender.com|` suivi d'un jeton d'au moins 32 caractères
aléatoires. `<NOM>` identifie l'instance chez Stripe : **ne plus le changer ensuite**. Pour rattacher un compte
Stripe de restaurant créé avant le service central, ajouter un troisième champ : `adresse|jeton|acct_…`.

Vérification : `https://<service central>.onrender.com/api/v1/hub/` affiche le mode de Stripe, le nombre d'instances
déclarées et les déclarations refusées (jamais un jeton).

Deux services sont à prévoir à terme : un pour les essais (clé de test, instance de démonstration), un pour le réel.

### 3. Notifications de Stripe (une seule fois)

Dans Stripe (Workbench → Webhooks → « Create an event destination »), type « Webhook endpoint », vers
`https://<service central>.onrender.com/api/v1/hub/webhook/`. **Format « Snapshot »**, et non « Thin ».

| Destination | « Événements de » | Événements |
|---|---|---|
| Paiements des commandes | **Comptes connectés** | `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.refunded`, `account.updated` |
| Abonnements | **Votre compte** | `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.paid`, `invoice.payment_failed` |

Les secrets de signature (`whsec_…`) vont dans `STRIPE_WEBHOOK_SECRET` du service central. Les destinations créées
auparavant vers une instance sont à supprimer une fois la bascule faite.

### 4. Relier une instance

Sur le service web de l'instance, dans Render :

| Variable | Valeur |
|---|---|
| `PAYMENT_HUB_URL` | `https://<service central>.onrender.com` |
| `PAYMENT_HUB_TOKEN` | le jeton de cette instance (le même que dans `HUB_INSTANCE_<NOM>`) |

Puis **retirer** `STRIPE_SECRET_KEY` et `STRIPE_WEBHOOK_SECRET` de l'instance : elle n'en a plus besoin.
Tâche quotidienne : ajouter `; python manage.py billing_sync` à une tâche planifiée existante, avec ces deux variables.

Après redéploiement, la console de l'instance indique « service central · mode test » sur la fiche d'instance, et
« Cette application passe par le service de paiement central » dans Abonnements.

### 5. Essai en mode test, sur la démonstration

1. Tableau de bord → Paramètres → **Activer le paiement par carte** (ou vérifier que le compte existant, rattaché
   par le troisième champ de `HUB_INSTANCE_<NOM>`, est toujours « actif »).
2. Commander comme un client et payer avec `4242 4242 4242 4242` ; annuler pour vérifier le remboursement.
3. Payer puis fermer l'onglet : la commande doit arriver quand même (notification transmise par le service central).
4. Paramètres → Abonnement : souscrire, changer d'offre, résilier, reprendre, factures.
5. Console → Abonnements : suspendre, déclarer à jour.

Un abonnement souscrit avant la bascule ne porte pas la marque de l'instance : le service central ne le reconnaît
pas. Sur la démonstration, le déclarer à jour à la main puis en souscrire un nouveau.

### 6. Passage en réel

Créer le service central de production avec la clé réelle (`sk_live_…`) et ses propres destinations de notification
en mode réel, puis relier l'instance du client (étape 4). Les comptes de test des restaurants ne sont pas repris :
chaque restaurateur refait son inscription en réel. À régler avant : **Bancontact** activé pour les comptes
connectés (<https://dashboard.stripe.com/settings/payment_methods/connected_accounts>), la **TVA sur l'abonnement**
(non calculée par l'application) et les conditions de vente.

## Fonctionnement et sécurité

- **Stripe est la référence.** Aucun état ne change sur la foi d'un retour de navigateur ou d'une notification seule :
  l'application relit toujours la page de paiement ou l'abonnement chez Stripe. Rejouer un retour ou une
  notification est sans effet.
- **Notifications signées** : signature vérifiée sur le corps brut, tolérance de 5 minutes ; plusieurs secrets acceptés.
  Les événements d'un compte connecté qui n'est pas celui de l'instance sont ignorés.
- **Commande en attente de paiement** : elle réserve le stock et le créneau pendant 31 minutes au plus, reste invisible
  du restaurant et des statistiques, puis est annulée si le paiement n'arrive pas (stock et code promo rendus).
  Si le même client repasse commande dans le restaurant, sa page de paiement précédente est fermée aussitôt (Stripe est
  relu d'abord : un paiement abouti reste valable). Dans la console, la ligne passe de « Paiement en cours » à
  « Abandonné par le client ».
- **Paiement arrivé après un abandon** : remboursé automatiquement.
- **Montants** : calculés par le serveur, jamais repris du navigateur. Sous 0,50 € (minimum de Stripe), la commande se
  règle sur place.
- **Clé Stripe** : détenue par le seul service central, lue dans son environnement, jamais renvoyée par une API.
- **Jeton d'instance** : au moins 32 caractères, comparé à temps constant ; il authentifie les demandes de l'instance
  et sert à signer les notifications qui lui sont transmises. Une instance refuse toute notification non signée
  avec son jeton.
- **Cloisonnement** : le service central refuse (réponse 404) toute opération sur un compte, une page de paiement ou
  un abonnement qui n'est pas marqué au nom de l'instance qui la demande, avant tout appel à Stripe.
- **Accès** : cartes « Paiement » et « Abonnement » réservées au titulaire ; back office réservé à l'éditeur.

## API

Sous `/api/v1/billing/`.

| Méthode et route | Accès | Rôle |
|---|---|---|
| `GET /` | titulaire | État : Stripe, compte de paiement, abonnement, offres |
| `POST payments/connect/` · `payments/refresh/` · `PATCH payments/settings/` | titulaire | Inscription Stripe, relecture, choix proposés au client |
| `POST subscription/checkout/` · `confirm/` · `change/` · `cancel/` · `resume/` · `portal/` | titulaire | Abonnement par carte |
| `POST orders/<id>/confirm/` · `orders/<id>/abandon/` | client (acheteur) | Retour de la page de paiement |
| `POST webhook/` | Stripe (signature) | Notifications |
| `GET admin/` · `GET admin/invoices/` · `PATCH admin/settings/` · `admin/plans/…` · `POST admin/restaurants/<id>/subscription/` | éditeur | Back office |

Service central, sous `/api/v1/hub/` (actif seulement avec `PAYMENT_HUB_MODE=true`) : `GET /` état public,
`POST status/` et `POST call/` pour les instances (jeton), `POST webhook/` pour Stripe (signature).

`POST /orders/` accepte `pay_online` ; la réponse contient alors `payment_url`. Une commande porte `payment_status` :
vide, `en_attente`, `payee`, `remboursee` ou `abandonnee`. La fiche publique d'un restaurant expose `online_payment`
(`enabled`, `required`) et `ordering_suspended`.

## Code et tests

| Fichier | Rôle |
|---|---|
| `backend/apps/billing/gateway.py` | Seul module qui parle à Stripe : en direct, ou par le service central (`RemoteGateway`) |
| `backend/apps/payhub/` | Service de paiement central : instances déclarées, règles d'accès, acheminement des notifications |
| `backend/apps/billing/services.py` | Règles : paiement, remboursement, rattrapage, abonnement |
| `backend/apps/billing/webhooks.py` · `views.py` | Notifications et API |
| `backend/apps/billing/management/commands/billing_sync.py` | Filet de sécurité quotidien |
| `backend/apps/orders/notify.py` | Annonce d'une commande (différée jusqu'au paiement) |
| `frontend/app/page.jsx` | Panier, redirection, retour vérifié |
| `frontend/app/dashboard/billing.jsx` · `frontend/app/admin/billing.jsx` | Cartes du restaurateur · back office |
| `backend/tests/test_billing.py` | 50 tests ; 3 de plus face à `stripe-mock` si `STRIPE_MOCK_URL` est défini |
| `backend/tests/test_payhub.py` | 21 tests : instance sans clé Stripe, cloisonnement, notifications |
| `tools/fake_stripe.py` | Faux Stripe pour les essais locaux à plusieurs programmes |

Non réalisé : back office central (voir tous les restaurants d'un seul écran), création automatique d'une instance, commission de l'éditeur sur chaque
paiement, TVA de l'abonnement, bridage des fonctions selon l'offre, remboursement partiel.
