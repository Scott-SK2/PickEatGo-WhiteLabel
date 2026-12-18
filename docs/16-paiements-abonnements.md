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
| Derniers paiements par carte | Date, commande, montant, état |

- Les trois offres livrées (**Essentiel 39 €, Pro 69 €, Premium 119 €** par mois) sont des **exemples fictifs** à
  ajuster. Elles ne brident pas encore les fonctions : un restaurant à jour a accès à tout.
- Les restaurants inscrits avant cette version sont **considérés à jour, sans échéance**, sur l'offre mise en avant.
- « Abonnement obligatoire » est **décoché par défaut** : rien n'est bloqué tant que l'éditeur ne le décide pas.
- Déclarer à jour ou suspendre un restaurant abonné par carte arrête d'abord son abonnement chez Stripe.
- L'éditeur ne voit ni les cartes, ni le détail des versements des restaurants.

## Mise en place (éditeur)

**Aucune clé ne doit circuler par e-mail ou messagerie** : elles vont de Stripe vers Render.

### 1. Compte Stripe de l'éditeur

1. Créer un compte Stripe au nom de l'entreprise : <https://dashboard.stripe.com/register>. Le pays choisi à
   l'inscription ne se change plus. Les essais sont possibles tout de suite, avant la vérification de l'entreprise.
2. Rester dans l'**environnement de test** (bac à sable) pour toute la mise en place : clé, notifications, essais.
3. Activer **Connect** (<https://dashboard.stripe.com/connect>) et compléter le profil de plateforme
   (<https://dashboard.stripe.com/connect/settings/profile>) : les restaurants encaissent directement leurs clients,
   l'inscription est hébergée par Stripe, ils ont accès au tableau de bord Stripe complet.
4. Renseigner l'**image de l'inscription** (<https://dashboard.stripe.com/settings/connect/onboarding-interface>) :
   nom, icône et couleur. Stripe l'exige pour afficher son formulaire d'inscription aux restaurants.
5. Activer le **portail client** (Paramètres → Facturation → Portail client), sans quoi « Factures et moyen de
   paiement » répond que l'espace n'est pas disponible.
6. Relever la **clé secrète de test** (`sk_test_…`) sur <https://dashboard.stripe.com/apikeys>. La clé réelle (`sk_live_…`) viendra après les essais.

### 2. Notifications de Stripe (webhooks)

Dans Stripe (Workbench → Webhooks → « Create an event destination »), créer une destination de type « Webhook
endpoint » vers `https://<adresse de l'API de l'instance>/api/v1/billing/webhook/`.

**Format à choisir : « Snapshot »** (et non « Thin », que Stripe propose par défaut). L'application lit le contenu
complet de l'événement ; avec le format « Thin », les notifications seraient reçues mais ignorées.

| Destination | « Événements de » | Événements |
|---|---|---|
| Paiements des commandes | **Comptes connectés** | `checkout.session.completed`, `checkout.session.async_payment_succeeded`, `checkout.session.async_payment_failed`, `checkout.session.expired`, `charge.refunded`, `account.updated` |
| Abonnements *(facultative)* | **Votre compte** | `checkout.session.completed`, `customer.subscription.created`, `customer.subscription.updated`, `customer.subscription.deleted`, `invoice.paid`, `invoice.payment_failed` |

Chaque destination a son **secret de signature** (`whsec_…`).

**Limite à connaître :** Stripe accepte **16 destinations par compte**. Chaque instance en consomme une (ou deux avec
celle des abonnements). La seconde est facultative : l'abonnement est aussi relu au retour du restaurateur et chaque
jour par `billing_sync`. Au-delà de 16 instances, il faudra un relais central des notifications (non réalisé).

Sans notification, l'application fonctionne quand même : le paiement est vérifié au retour du client, et un paiement
dont le client a fermé la page est rattrapé dans les deux minutes quand le restaurateur consulte ses commandes.

### 3. Render (service web de l'instance)

| Variable | Valeur |
|---|---|
| `STRIPE_SECRET_KEY` | la clé secrète (`sk_test_…` pour les essais, `sk_live_…` en réel) |
| `STRIPE_WEBHOOK_SECRET` | le ou les secrets de signature, séparés par une virgule |
| `STRIPE_COUNTRY` | *(facultatif)* pays des comptes créés pour les restaurants, `BE` par défaut |

Tâche quotidienne : ajouter `; python manage.py billing_sync` à la commande d'une tâche planifiée existante, avec
les mêmes variables. Elle relit les abonnements, les comptes de paiement et les paiements restés en attente.

Après redéploiement : la fiche d'instance affiche « Paiements (Stripe) : mode test », et Console → Abonnements
indique l'état des notifications.

### 4. Essai en mode test, sur la démonstration

1. Tableau de bord → Paramètres → **Activer le paiement par carte** : suivre le formulaire de Stripe (en mode test,
   Stripe propose des données d'essai).
2. Commander comme un client et payer avec la carte d'essai `4242 4242 4242 4242`, date future, code au choix.
3. Vérifier : commande reçue avec « Payée en ligne » ; annulation → remboursement visible dans Stripe.
4. Paramètres → Abonnement → **Choisir cette offre**, même carte d'essai ; puis changer d'offre, résilier, reprendre.
5. Console → Abonnements : suspendre, déclarer à jour, cocher « Abonnement obligatoire » et observer le client.

Points à vérifier pendant cet essai, que je n'ai pas pu contrôler sans vrai compte : la création du compte du
restaurant en Belgique, l'affichage de **Bancontact** sur la page de paiement (il s'active dans les moyens de
paiement de Stripe), et le libellé des factures d'abonnement.

### 5. Passage en réel

Remplacer `STRIPE_SECRET_KEY` par la clé réelle et recréer les destinations de notification en mode réel (leurs
secrets changent). Les comptes de test des restaurants ne sont pas repris : chaque restaurateur refait son
inscription en réel. À régler avant : la **TVA sur l'abonnement** (non calculée par l'application ; Stripe Tax ou
prix affichés hors TVA, à voir avec le comptable) et les conditions de vente de l'abonnement.

## Fonctionnement et sécurité

- **Stripe est la référence.** Aucun état ne change sur la foi d'un retour de navigateur ou d'une notification seule :
  l'application relit toujours la page de paiement ou l'abonnement chez Stripe. Rejouer un retour ou une
  notification est sans effet.
- **Notifications signées** : signature vérifiée sur le corps brut, tolérance de 5 minutes ; plusieurs secrets acceptés.
  Les événements d'un compte connecté qui n'est pas celui de l'instance sont ignorés.
- **Commande en attente de paiement** : elle réserve le stock et le créneau pendant 31 minutes au plus, reste invisible
  du restaurant et des statistiques, puis est annulée si le paiement n'arrive pas (stock et code promo rendus).
- **Paiement arrivé après un abandon** : remboursé automatiquement.
- **Montants** : calculés par le serveur, jamais repris du navigateur. Sous 0,50 € (minimum de Stripe), la commande se
  règle sur place.
- **Clé Stripe** : lue dans l'environnement, jamais renvoyée par l'API. C'est la clé de l'éditeur : elle donne accès à
  tous les comptes connectés. À terme, préférer une clé restreinte.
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
| `GET admin/` · `PATCH admin/settings/` · `admin/plans/…` · `POST admin/restaurants/<id>/subscription/` | éditeur | Back office |

`POST /orders/` accepte `pay_online` ; la réponse contient alors `payment_url`. Une commande porte `payment_status` :
vide, `en_attente`, `payee`, `remboursee` ou `abandonnee`. La fiche publique d'un restaurant expose `online_payment`
(`enabled`, `required`) et `ordering_suspended`.

## Code et tests

| Fichier | Rôle |
|---|---|
| `backend/apps/billing/gateway.py` | Seul module qui parle à Stripe (bibliothèque officielle) |
| `backend/apps/billing/services.py` | Règles : paiement, remboursement, rattrapage, abonnement |
| `backend/apps/billing/webhooks.py` · `views.py` | Notifications et API |
| `backend/apps/billing/management/commands/billing_sync.py` | Filet de sécurité quotidien |
| `backend/apps/orders/notify.py` | Annonce d'une commande (différée jusqu'au paiement) |
| `frontend/app/page.jsx` | Panier, redirection, retour vérifié |
| `frontend/app/dashboard/billing.jsx` · `frontend/app/admin/billing.jsx` | Cartes du restaurateur · back office |
| `backend/tests/test_billing.py` | 49 tests ; 3 de plus face à `stripe-mock` si `STRIPE_MOCK_URL` est défini |

Non réalisé : relais central des notifications (au-delà de 16 instances), commission de l'éditeur sur chaque
paiement, TVA de l'abonnement, bridage des fonctions selon l'offre, remboursement partiel.
