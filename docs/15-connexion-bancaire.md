# 15 · Connexion bancaire (Ponto)

Le restaurateur peut relier le compte bancaire professionnel de son établissement à son tableau de bord. Il y
retrouve ses soldes et ses mouvements à côté de ses ventes, et exporte un relevé PDF pour son comptable.

La connexion passe par **Ponto Connect**, un service d'Isabel (Belgique), établissement agréé pour l'accès aux
comptes. L'application est en **lecture seule** : elle ne peut initier aucun paiement, et les codes bancaires
du restaurateur ne passent jamais par elle.

> **État au 13 décembre 2026.** Le code est vérifié par 34 tests automatiques et par un parcours complet dans un
> navigateur face à un faux serveur Ponto local. L'éditeur a ensuite réussi l'essai avec le **vrai bac à sable de
> Ponto** sur l'instance de démonstration. **Aucun essai n'a encore eu lieu en réel** (vraie banque, vrai compte) :
> il demande l'activation par Isabel décrite à l'étape 5.

**Guide imprimable** (éditeur, avec la fiche à remettre au restaurateur et une check-list par client) :
[guides/guide-connexion-bancaire-ponto.pdf](guides/guide-connexion-bancaire-ponto.pdf).

## Pour le restaurateur

**Tableau de bord → Ventes → onglet « Banque »** (l'onglet n'apparaît que si l'éditeur a activé la connexion
bancaire sur l'instance ; seul le titulaire du restaurant y a accès, ni l'équipe en mode caissier ni l'éditeur).

1. **Connecter ma banque** ouvre Ponto. Le restaurateur y crée son compte Ponto (ou s'y connecte), ajoute son
   compte bancaire en donnant son accord chez sa banque, puis accepte de le partager avec l'application.
2. De retour dans le tableau de bord, les comptes et les mouvements disponibles sont importés.
3. À l'écran : solde de chaque compte, mouvements par période (ce mois, mois dernier, 90 jours, dates libres),
   filtre entrées / sorties, recherche, totaux de la période.
4. **PDF** : relevé de la période affichée (totaux puis détail), à transmettre au comptable.
5. **Actualiser** : demande à Ponto de relire la banque et importe ce qui est disponible. La relecture prend un
   instant chez Ponto : un mouvement tout récent peut n'apparaître qu'à l'actualisation suivante. Ponto relit de
   lui-même les banques plusieurs fois par jour, et l'application importe chaque jour (tâche `bank_sync`).
6. **Renouveler l'accord** : les banques redemandent périodiquement l'accord de leur client. L'application
   prévient à l'écran 14 jours avant, et par e-mail 7 jours avant.
7. **Reconnecter ma banque** : si l'autorisation a été retirée dans Ponto ou a expiré. Les mouvements déjà
   importés restent affichés entre-temps.
8. **Déconnecter ma banque** : coupe l'accès, demande à Ponto de supprimer le lien et efface de l'application
   les soldes et les mouvements importés.

## Pour l'éditeur : mise en place

Rien n'est à saisir dans le code. Tout se règle dans le portail développeur d'Isabel et dans Render.
**Aucun secret ne doit circuler par e-mail ou messagerie** : identifiant secret, certificat, clé privée et phrase
secrète vont directement du portail d'Isabel vers Render.

### 1. Portail développeur d'Isabel (bac à sable)

Documentation officielle : <https://documentation.isabel.eu/ponto-connect/2/>

1. Créer un compte sur le portail développeur d'Isabel API Hub.
2. Créer une **application bac à sable** (« sandbox application »), puis y **activer le produit Ponto Connect**.
3. Onglet des identifiants de l'application (« credentials ») : générer le **certificat** du bac à sable. Le
   portail demande de choisir une **phrase secrète** et fournit deux fichiers : le certificat et sa clé privée.
4. Onglet sécurité du produit Ponto Connect :
   - déclarer l'**adresse de retour** (« redirect URI ») : `https://<domaine de l'instance>/dashboard/banque`.
     La valeur exacte attendue est affichée dans la console éditeur, carte de l'instance, ligne « Banque (Ponto) » ;
   - relever le **client_id** et le **client_secret**.

### 2. Render (service web de l'instance)

**Secret Files** (Environment → Secret Files) — le contenu des deux fichiers téléchargés :

| Nom du fichier | Contenu |
|---|---|
| `certificate.pem` | le certificat |
| `private_key.pem` | la clé privée |

**Variables d'environnement**

| Variable | Valeur |
|---|---|
| `PONTO_CLIENT_ID` | client_id du portail |
| `PONTO_CLIENT_SECRET` | client_secret du portail |
| `PONTO_CERT_PATH` | `/etc/secrets/certificate.pem` |
| `PONTO_KEY_PATH` | `/etc/secrets/private_key.pem` |
| `PONTO_KEY_PASSPHRASE` | la phrase secrète choisie à l'étape 1.3 |
| `PONTO_ENV` | `sandbox` (bac à sable) ou `live` (réel) |
| `BANK_TOKEN_KEY` | *(conseillé)* une longue chaîne aléatoire : clé de chiffrement des jetons bancaires. Sans elle, la clé est dérivée de `SECRET_KEY`. **Ne plus la changer ensuite** : les connexions existantes deviendraient illisibles et seraient à refaire. |
| `PONTO_REDIRECT_URI` | *(facultatif)* à ne renseigner que si l'adresse de retour diffère de `<FRONTEND_URL>/dashboard/banque` |

Après le redéploiement, la console éditeur affiche « Banque (Ponto) : bac à sable · 0 connexion(s) », ou la
liste des réglages manquants. L'onglet « Banque » apparaît alors chez le restaurateur.

**« fichier introuvable ».** La console indique alors, en rouge sous la ligne, le chemin que le serveur a cherché
et les fichiers réellement présents dans le dossier. La variable doit valoir `/etc/secrets/` suivi du nom exact
du Secret File (mêmes minuscules, même extension). Le contenu du certificat ne va jamais dans la variable.

**Import quotidien et rappels.** Ajouter la commande `bank_sync` à une tâche planifiée quotidienne existante
pour ne pas en créer une nouvelle, par exemple :

```
pip install -r requirements.txt && python manage.py stock_digest ; python manage.py bank_sync
```

La tâche planifiée doit avoir les mêmes variables `PONTO_*` et les mêmes Secret Files que le service web.
`python manage.py bank_sync --dry-run` affiche l'état des connexions sans rien appeler. Cet appel quotidien
garde aussi la connexion vivante : sans aucun usage pendant 90 jours, Ponto l'invalide.

### 3. Essai dans le bac à sable

1. Se connecter au tableau de bord de l'instance avec le compte titulaire → Ventes → Banque → « Connecter ma banque ».
2. Dans Ponto (bac à sable) : créer un compte Ponto d'essai et son organisation, ajouter un compte bancaire
   fictif (banques fictives fournies par Ponto ; **la réponse du digipass est toujours `123456`**), accepter le partage.
3. Vérifier au retour : comptes et mouvements fictifs affichés, filtres, PDF, « Actualiser », « Déconnecter ».

Aucune donnée de facturation ni compte réel n'est nécessaire dans le bac à sable.

### 4. Ce que cela coûte

Isabel facture l'usage de Ponto Connect **par compte bancaire relié et par mois**, au prorata, soit à l'éditeur,
soit directement à ses clients : le choix se fait à l'activation du produit en réel. Les tarifs ne figurent pas
dans la documentation publique : ils sont à demander à Isabel. Chaque restaurateur a son propre compte Ponto.
La déconnexion depuis l'application supprime l'intégration chez Ponto, ce qui arrête la facturation ; si Ponto
ne le confirme pas, l'application invite le restaurateur à retirer le lien dans son espace Ponto.

### 5. Passage en réel : une seule fois, chez Isabel

Une seule application réelle suffit pour tous vos clients : chaque client y ajoute simplement son adresse de retour.

1. Dans le portail : créer une **équipe** (« team ») avec une **application réelle** (« live ») et demander l'accès
   à Ponto Connect. Isabel prend contact pour la procédure d'activation. Trois points à régler avec eux :
   - l'usage : lecture des comptes uniquement (aucun paiement) ;
   - **qui paie** : vous, ou Isabel facture directement chaque restaurateur ; et à quel tarif ;
   - **la signature des requêtes** : la page « Security » de leur documentation la demande pour les applications
     réelles, la page « Go Live » de Ponto Connect ne l'exige que pour créer des paiements. L'application sait
     signer ; il faut seulement savoir si c'est requis pour la lecture.
2. Générer le **certificat réel** : contrairement au bac à sable, la clé privée se crée sur votre ordinateur. Le
   portail fournit les commandes ; on y dépose la demande de certificat (CSR) et il rend le certificat. Conserver
   la clé privée et sa phrase secrète dans un gestionnaire de mots de passe.
3. Si Isabel demande la signature : générer de la même façon un **certificat de signature** et noter son identifiant.
4. Relever le `client_id` et le `client_secret` de l'application réelle.
5. Donner l'accès à l'équipe du portail à une seconde personne et conserver les codes de récupération.
6. **Noter l'échéance** : un certificat généré dans le portail est valable un an. Isabel prévient par e-mail 61, 30,
   7 et 1 jours avant. Un certificat expiré coupe la banque chez tous les clients à la fois : il faut alors en
   générer un nouveau et remplacer le Secret File de chaque instance.

### 6. Installation chez un client

À refaire pour chaque instance. Compter un quart d'heure.

1. **Portail d'Isabel** → application réelle → Ponto Connect → sécurité : ajouter l'adresse de retour du client,
   `https://<domaine du client>/dashboard/banque`. La valeur exacte se copie depuis la fiche d'instance de sa console.
2. **Render, service web du client** → Secret Files :

   | Nom du fichier | Contenu |
   |---|---|
   | `certificate.pem` | le certificat réel |
   | `private_key.pem` | sa clé privée |
   | `signature_private_key.pem` | *(si signature)* la clé privée du certificat de signature |

3. **Render, même service** → variables d'environnement :

   | Variable | Valeur |
   |---|---|
   | `PONTO_CLIENT_ID` / `PONTO_CLIENT_SECRET` | ceux de l'application réelle |
   | `PONTO_CERT_PATH` | `/etc/secrets/certificate.pem` |
   | `PONTO_KEY_PATH` | `/etc/secrets/private_key.pem` |
   | `PONTO_KEY_PASSPHRASE` | la phrase secrète de la clé |
   | `PONTO_ENV` | `live` |
   | `BANK_TOKEN_KEY` | une longue chaîne aléatoire **propre à ce client**, à ne plus changer |
   | `PONTO_SIGNATURE_CERT_ID` | *(si signature)* l'identifiant du certificat de signature |
   | `PONTO_SIGNATURE_KEY_PATH` | *(si signature)* `/etc/secrets/signature_private_key.pem` |
   | `PONTO_SIGNATURE_KEY_PASSPHRASE` | *(si signature)* la phrase secrète de cette clé |

4. **Tâche quotidienne du client** : ajouter `; python manage.py bank_sync` à la fin de la commande de sa tâche
   planifiée quotidienne, et lui donner les mêmes variables `PONTO_*`, `BANK_TOKEN_KEY` et les mêmes Secret Files.
5. **Vérifier** dans la console du client, fiche d'instance : « Banque (Ponto) : réel · 0 connexion(s) » en vert
   (avec « requêtes signées » si la signature est réglée). En rouge, la fiche dit ce qui manque.
6. **Prévenir le restaurateur** : l'onglet « Banque » est apparu dans Ventes. Lui remettre la marche à suivre
   (« Pour le restaurateur », plus haut). Il lui faut son accès à sa banque en ligne et quelques minutes.
7. Après sa connexion, la fiche d'instance affiche « 1 connexion(s) ». L'éditeur ne voit jamais ses comptes.

### 7. Suivi et incidents

| Situation | Que faire |
|---|---|
| Le restaurateur voit « Reconnecter ma banque » | L'autorisation a expiré ou a été retirée dans Ponto. Il clique et redonne son accord ; ses mouvements déjà importés sont conservés. |
| Avis « votre banque redemandera votre accord » | Normal et périodique. Il clique sur « Renouveler l'accord » ; un e-mail le lui rappelle 7 jours avant. |
| « Ponto ne répond pas » chez un seul client | Réessayer plus tard ; vérifier la fiche d'instance. |
| « Ponto ne répond pas » chez tous les clients | Certificat expiré ou révoqué : en générer un nouveau et remplacer les Secret Files. |
| Le client arrête son contrat | Lui faire cliquer « Déconnecter ma banque » avant la fermeture : cela supprime le lien chez Ponto et arrête sa facturation. À défaut, il le retire dans son espace Ponto. |
| `BANK_TOKEN_KEY` (ou `SECRET_KEY` s'il n'y a pas de `BANK_TOKEN_KEY`) a changé | Les connexions sont illisibles : chaque restaurateur doit reconnecter sa banque. |
| Les mouvements du jour n'apparaissent pas | Ponto relit les banques plusieurs fois par jour ; « Actualiser » demande une relecture, visible une minute plus tard. |

À prévoir aussi dans votre contrat de licence : l'application conserve, pour le compte du restaurateur, des données
bancaires de son établissement (soldes, mouvements, noms des contreparties). Faites relire cette clause par un juriste.

## Fonctionnement et sécurité

- **Autorisation** : OAuth2 « authorization code » avec PKCE. La demande est liée au compte titulaire, valable
  20 minutes et utilisable une seule fois. Le code d'autorisation est retiré de la barre d'adresse dès le retour.
- **Transport** : toutes les requêtes vers `api.ibanity.com` utilisent TLS avec authentification mutuelle
  (certificat client). Les liens de pagination ne sont suivis que vers ce même hôte.
- **Jetons** : chiffrés en base (Fernet). Le jeton de rafraîchissement, à usage unique, est remplacé à chaque
  échange sous verrou pour éviter qu'un double appel ne l'invalide. Ils ne sortent jamais de l'API.
- **Accès** : réservé au titulaire du restaurant. Le compte éditeur (admin) reçoit un refus : il ne voit que
  l'état du service (configuré ou non, nombre de connexions).
- **Données conservées** : soldes, références de compte, mouvements (date, montant, contrepartie, communication).
  Tout est effacé à la déconnexion. En mode plateforme, chaque restaurant ne voit que sa connexion.
- **Sans réglages Ponto**, l'application se comporte exactement comme avant : pas d'onglet, et les actions
  de l'API répondent que la connexion bancaire n'est pas activée.
- **Limites** : appels manuels à « Actualiser » limités à 20 par heure ; Ponto accepte 50 relectures par jour
  et par compte.

## API

Toutes les routes sont sous `/api/v1/banking/`, authentifiées, réservées au titulaire.

| Méthode et route | Rôle |
|---|---|
| `GET /` | État : `available`, `environment`, `connected`, `connection` (comptes, échéances, dernier import) |
| `POST /connect/` | Prépare l'autorisation ; rend `authorization_url` |
| `POST /callback/` | `{code, state}` reçus de Ponto : enregistre la connexion et fait le premier import |
| `POST /sync/` | Relecture et import ; rend l'état et `result.new_transactions` |
| `POST /reauthorize/` | `{account}` : rend `redirect_url` pour renouveler l'accord de la banque |
| `GET /transactions/` | `from`, `to`, `account`, `direction` (`in`/`out`), `q`, `page` ; rend `results`, `count`, `totals` |
| `GET /statement/?type=pdf` | Relevé PDF de la période |
| `POST /disconnect/` | Révoque, supprime l'intégration chez Ponto, efface les données ; rend `confirmed` |

En mode plateforme, ajouter `restaurant=<id>`. Une autorisation expirée ou retirée rend `409` avec
`reconnect: true`.

## Code et tests

| Fichier | Rôle |
|---|---|
| `backend/apps/banking/ponto.py` | Client HTTP de Ponto Connect (certificat, PKCE, jetons, comptes, mouvements) |
| `backend/apps/banking/services.py` | Autorisation, renouvellement des jetons, import, déconnexion |
| `backend/apps/banking/statement.py` | Filtres, totaux, relevé PDF |
| `backend/apps/banking/views.py`, `urls.py` | API |
| `backend/apps/banking/management/commands/bank_sync.py` | Import quotidien et rappels par e-mail |
| `frontend/app/dashboard/bank.jsx` | Onglet « Banque » |
| `frontend/app/dashboard/banque/page.jsx` | Page de retour de Ponto |
| `backend/tests/test_banking.py` | 34 tests, dont un serveur TLS local avec certificat client, clé protégée et requêtes signées |

Non couvert à ce jour : les notifications automatiques de Ponto (« webhooks »), l'initiation de paiements
(volontairement hors périmètre). La signature HTTP des requêtes est écrite et vérifiée localement, mais n'a pas
été essayée face à Isabel.
