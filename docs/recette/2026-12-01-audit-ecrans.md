# Audit d'adaptation aux écrans — 1er décembre 2026

Point de départ : sur un iPad, en application installée, le bouton « Déconnexion » du
tableau de bord débordait en bas de l'écran. L'audit a été étendu à toute l'application.

## Méthode

- **47 écrans** : site client (accueil, carte, fenêtre d'un plat, panier, suivi de commande,
  profil, historique, à propos, mentions légales), connexion / inscription / mot de passe,
  tableau de bord (7 rubriques, leurs sous-onglets et 5 fenêtres), écran caissier, console
  éditeur (8 rubriques et la fiche utilisateur).
- **17 tailles** : téléphones 320, 360, 390 et 430 px ; téléphone en paysage (844 × 390) ;
  tablette 600 px ; iPad mini, iPad, iPad Air et iPad Pro 11" en portrait ; iPad, iPad mini,
  iPad Air et iPad Pro 13" en paysage ; ordinateurs 1280, 1440 et 1920 px.
- Chaque écran est contrôlé par `tools/audit-ecrans.js` en haut de page puis défilé jusqu'en
  bas (voir [09 · Tests et qualité](../09-tests-qualite.md)), et relu à l'œil sur des planches
  de captures pour 7 des 17 tailles.
- Environnement : instance locale mono-restaurant peuplée par `seed_demo`, Chromium émulé.

## Résultat

| | Avant | Après |
|---|---|---|
| Anomalies relevées par le robot | 31 éléments distincts sur 5 tailles (hors petites cibles tactiles), plus 7 familles de cibles trop petites | 0 sur 17 tailles |
| Étapes du parcours non atteintes | — | 0 |
| Erreurs JavaScript | 0 | 0 |

Le relevé « avant » a été interrompu après 5 tailles (320, 430, iPad mini portrait, iPad
paysage, 1280) ; le relevé « après » couvre les 17. Plusieurs défauts ci-dessous ont été
trouvés à la relecture des captures et non par le robot, qui a été complété en conséquence.

## Défauts corrigés

### Importants

1. **Fenêtres et boutons flottants ancrés à la page au lieu de l'écran (site client, toutes
   tailles).** L'animation d'entrée des pages restait appliquée après sa fin (`animation …
   both`) et laissait une transformation neutre sur le conteneur : celui-ci devenait le repère
   de ses descendants `position:fixed`. Mesuré sur un téléphone de 390 × 600 après défilement
   de la carte : le bouton panier flottant se trouvait à 22 px du haut au lieu du bas de
   l'écran, et la fenêtre d'un plat dépassait de 96 px au-dessus de l'écran. Sur une longue
   carte, la fenêtre s'ouvrait hors de vue. Correction : `animation … backwards`. Après
   correction : bouton à 26 px du bas, fenêtre et voile sur tout l'écran.
2. **Menu latéral du tableau de bord et de la console qui partait avec la page (iPad paysage,
   ordinateur).** `overflow-x:hidden` posé sur `html` et `body` à la fois faisait de `body` un
   conteneur de défilement : `position:sticky` ne tenait plus. Sur la page Paramètres
   (5 000 px de haut), le menu et « Déconnexion » restaient tout en haut. Correction :
   `overflow-x:clip` sur `body`. La barre du haut du tableau de bord et celle du site client
   restent désormais visibles comme prévu.
3. **Bas du menu latéral coupé sur iPad (le défaut signalé).** Le menu faisait `100vh`, qui
   dépasse la hauteur réellement visible sur iPad, en particulier en application installée.
   Correction : `100dvh`, marge basse tenant compte de la barre d'accueil, défilement interne
   si l'écran est trop bas, et menu resserré sur un grand téléphone en paysage.
4. **Site client sur tablette en portrait (600 à 1023 px).** La page restait une colonne
   « téléphone » de 480 px au milieu de l'écran, et les liens de la barre du haut se
   chevauchaient avec les boutons (« Mes commandes » sous l'icône Accueil). Correction : la
   mise en page large s'applique dès 700 px avec des marges et des titres à la mesure d'une
   tablette ; en dessous, la barre compacte suit la colonne.

### Mise en page

5. Tableau de bord, barre du haut sur iPad paysage : libellés coupés en deux dans leurs
   pastilles (« Ouvert · ferme à / 23:00 », « Mode / caissier »). Les libellés ne se coupent
   plus ; le groupe de boutons passe à la ligne s'il manque de place.
6. Quatre indicateurs affichés 3 + 1 orphelin (tableau de bord et console) : désormais
   4 de front sur grand écran, 2 × 2 sinon.
7. Fenêtre d'un plat alignée à gauche sur grand écran : centrée.
8. Vente au comptoir : le total et le bouton « Encaisser » sortaient de la fenêtre sur un
   écran de 768 px de haut ; la liste des plats s'adapte à la hauteur disponible.
9. Écran caissier à 430 px : la deuxième colonne sortait de l'écran ; une colonne sous 640 px.
10. Panier sur petit téléphone : le nom du plat était coupé syllabe par syllabe entre le
    compteur et le prix ; il occupe sa propre ligne sous 400 px.
11. Bannière d'installation à 320 px : texte écrasé en colonne, bloc plus large que l'écran ;
    le bouton passe sous le texte.
12. En-têtes de carte (« Stock par plat », « Activité de la semaine ») : titre écrasé sur
    trois lignes à côté de son texte ; ils passent l'un sous l'autre.
13. Lignes « texte + 3 boutons » (codes promo, équipe) : texte débordant dans une colonne
    étroite ; les boutons passent ensemble sous le texte.
14. Console, journal technique sur téléphone : message écrasé sur 19 px de large ; il passe
    sous la date. Fiche utilisateur : volet latéral sur tablette, plein écran sur téléphone.
15. Graphique des ventes sur 7 jours : tient sur 320 px sans défilement.
16. Bouton « Commander maintenant » de l'accueil : reste en bas du contenu. Il était déclaré
    collant ; une fois le point 2 corrigé, il aurait recouvert le haut de la page.

### Tactile

17. Cibles agrandies sur écran tactile : fermeture de la bannière d'installation, pastilles
    de type de cuisine, « Supprimer » la photo d'un plat, champs de recherche sans bordure
    (toute la hauteur du cadre répond au doigt).
18. Téléphone en paysage : le contenu ne passe plus sous l'encoche.

## Limites

- L'audit tourne sur Chromium émulé. Les marges de sécurité d'iOS, la hauteur réelle en
  application installée et le clavier virtuel ne s'y reproduisent pas : les points 3 et 18
  reposent sur les règles CSS prévues pour ces cas et restent à confirmer sur un iPad et un
  iPhone réels.
- Le mode plateforme (place de marché) partage les mêmes feuilles de style et bénéficie des
  corrections 1, 2, 4 et 7. Ses écrans propres (accueil, recherche, fiche restaurant) n'ont
  reçu qu'un contrôle rapide avec les mêmes détecteurs, sur 5 tailles et en visiteur non
  connecté : un champ de recherche agrandi pour le tactile, rien d'autre de relevé.
- Le robot ne juge pas l'esthétique : alignements, hiérarchie visuelle et contrastes n'ont été
  relus qu'à l'œil, sur 7 des 17 tailles.
