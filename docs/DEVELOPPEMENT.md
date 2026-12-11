# Guide de développement

Comment travailler dans le code d'Integra. Lire d'abord [ARCHITECTURE.md](ARCHITECTURE.md).

## 1. Poste de travail

```bash
git clone git@github.com:jarmouz/smsi-prod.git && cd smsi-prod
git checkout develop && git checkout -b feat/mon-sujet
cp .env.example .env                       # SESSION_COOKIE_SECURE=0 en HTTP local
docker compose up -d --build
docker compose exec web flask upgrade-db
docker compose exec web flask demo-org     # organisation Fictivia, mot de passe Demo-ISO27001!
```

L'application écoute sur `http://127.0.0.1:5001`. Après une modification de code : `docker compose build web &&
docker compose up -d --no-deps web` (l'image embarque le code).

## 2. Conventions

- **Langue** : interface, messages, commentaires, docstrings et messages de commit en **français**. Pas
  d'anglicismes dans l'interface (« Enregistrer », « Aperçu », « Synchroniser »).
- **Textes d'interface** : phrases courtes, sans jargon ; un message d'erreur dit quoi faire.
- **Docstring de module** en tête de chaque service : le but, les règles métier, la version d'introduction
  (« (3.29) »). Elles servent de spécification : les tenir à jour.
- **Pas de filtre par organisation** dans les vues : le cloisonnement est automatique (voir ARCHITECTURE § 3).
- **Références** par `services/refs.py` (`next_ref(Model, "PFX", width=…, yearly=…)`).
- **Énumérations** dans `models/enums.py` avec libellés (`_labelled`) ; jamais de libellé codé en dur dans un
  gabarit.
- **Droits** : un décorateur de `services/access.py` sur chaque route d'écriture, plus les règles fines
  (`services/scope.py`, `services/doc_workflow.py`). Toute évolution d'un droit se reporte dans
  `services/roles_matrix.py` (matrice publiée dans l'application) ; un test vérifie la cohérence sur un
  échantillon.
- **Gabarits** : étendre `base.html`, réutiliser `partials/macros.html` ; couleurs par les variables CSS de
  `app.css` (`--teal-500`, `--sig-red`…) ; tableaux avec `class="grid"` (tri, recherche et pagination fournis par
  `lists.js`) ; graphiques en SVG serveur (`partials/charts.html`).
- **Liens d'export et formulaires** : jeton CSRF `{{ csrf_token() }}` dans chaque formulaire POST.
- **Journal** : les modifications d'objets sont tracées automatiquement ; un événement explicite (export,
  approbation, paramètre) s'enregistre par `audit_trail.log_event(...)`.

## 3. Recettes courantes

### Ajouter une colonne à une table existante

1. Déclarer la colonne dans le modèle (`nullable=True` ou valeur par défaut).
2. Ajouter à la fin de `UPGRADE_DDL` (`app/seed.py`) :
   `"ALTER TABLE <table> ADD COLUMN IF NOT EXISTS <colonne> <TYPE> NULL"`.
   `db.create_all()` ne crée que les tables **nouvelles** : sans cette ligne, la colonne n'existera pas sur les
   installations existantes.
3. Une reprise de données éventuelle s'écrit aussi dans `UPGRADE_DDL`, de façon **rejouable** (`WHERE NOT
   EXISTS`, `IF NOT EXISTS`).

### Ajouter une table

Créer le modèle (avec `TenantMixin` s'il appartient à une organisation), l'exporter dans
`app/models/__init__.py` (`import` et `__all__`). `flask upgrade-db` la crée.

### Ajouter un module

1. `app/blueprints/<module>/__init__.py` : `bp = Blueprint("<module>", __name__, url_prefix="/<adresse>")`.
2. L'enregistrer dans `_register_blueprints` (`app/__init__.py`).
3. Gabarits dans `app/templates/<module>/`.
4. Entrée de menu dans `base.html` (`nav_group`), et `nav_sections` / `NAV_MULTI` dans `app/__init__.py` si le
   blueprint a plusieurs entrées de menu.
5. Ligne dans la matrice des droits, export éventuel (`services/exports.py`), import éventuel
   (`services/importer.py`, `SPECS`), contenu de démonstration (`demo_content.py`, `services/demo.py`).

### Ajouter un réglage d'organisation

Lire par `settings.get(key, défaut)` / `get_bool`, écrire par `settings.set_many({...})`
(`services/settings.py`) ; ajouter le champ dans `admin/settings.html` et `admin.save_settings`.

### Ajouter un type d'import Excel

Déclarer une entrée dans `SPECS` (`services/importer.py`) : champs attendus avec leurs synonymes d'en-têtes,
fonctions `plan` (analyse et aperçu, sans écriture) et `apply`. La correspondance automatique des colonnes,
l'aperçu et le modèle de fichier sont fournis.

### Ajouter un connecteur d'inventaire

Créer `services/connectors/<source>.py` avec une fonction `fetch(cfg, secrets)` qui produit des dictionnaires
(`external_id`, `name`, `category`, `location`, `holder`, `status`…) et un `Kind` (paramètres, secrets, droits à
accorder) ; l'ajouter à `kinds()`. Le rapprochement, l'aperçu, le verrou et l'historique sont communs. Utiliser
`check_url` et `call` (protection SSRF, délais, pas de redirection).

## 4. Tests

Les tests fonctionnels vivent **hors du dépôt**, dans `/root/integra-outils-tests` sur le serveur de
développement (ils embarquent des données de clients et des outils d'exploitation). Ce sont des scripts Python
qui pilotent l'application par le client de test Flask, sur une base PostgreSQL jetable.

| Script | Rôle |
|---|---|
| `neuf.sh <image>` | base neuve : installation 3.20.2 + démo, puis migration avec l'image testée (= vraie migration) |
| `mk_test_org.py` | seconde organisation (`rssi@test.local`) pour les tests de cloisonnement |
| `suite.sh` | suite complète (≈ 1 270 vérifications, 15 à 20 min) : suites chaînées, puis `t_lotE`, `t_lotF`, `t_masse`, `t_conn` sur bases neuves |
| `t_<sujet>.py` | une suite par lot (ex. `t_roles`, `t_tdb`, `t_annuaire`, `t_conn`, `t_lotA`…`t_lotG`) |
| `t_ldap_reel.py` | annuaire réel : OpenLDAP en LDAPS et StartTLS (conteneur `ldap-test`) |
| `repetition_prod.sh <dump> <image>` + `t_copie_prod.py` | répétition d'une migration sur une copie de la production, parcours de toutes les pages de chaque organisation |

Lancement type :

```bash
docker build -t smsi-web:test-x .
docker network create lota-net
sh /root/integra-outils-tests/neuf.sh smsi-web:test-x
docker run --rm --network lota-net -e DATABASE_URL=postgresql://smsi:smsi@lota-db:5432/smsi \
  -e SECRET_KEY=t -e SESSION_COOKIE_SECURE=0 -e PYTHONPATH=/app \
  -v /root/integra-outils-tests:/t:ro smsi-web:test-x sh -c 'cd /app; python /t/t_roles.py'
```

Règles : base **neuve** avant une suite complète ; chaque lot livre son script de test ; un test qui échoue parce
qu'un comportement a changé **volontairement** est adapté et le changement est signalé.

## 5. Livraison

1. Tag de sauvegarde poussé avant de commencer (`sauvegarde-avant-<sujet>-AAAAMMJJ`) et sauvegarde de la recette
   (`./backup.sh` sur le VPS).
2. Développement sur `feat/<sujet>`, `VERSION` incrémentée, section ajoutée en tête de `CHANGELOG.md`.
3. Script de test du lot, puis suite complète.
4. Commit (message en français, détaillé), fusion en avance rapide dans `develop`, tag annoté `vX.Y.Z`.
5. `./scripts/build-release.sh` → `dist/smsi-X.Y.Z.tar.gz` (+ `.sha256`), images Docker comprises.
6. `git push origin develop feat/<sujet> vX.Y.Z`.
7. Recette : copie du paquet sur le VPS, `tar xzf … --strip-components=1 -C /opt/smsi && ./update.sh` ; contrôle
   (conteneur sain, « Schéma mis à jour » dans les journaux, `/login` en 200). **Jamais** de réinitialisation de
   la démo.
8. Production, **sur décision explicite** : `pg_dump` de la base, étiquette de l'image courante
   (`smsi-web:prod-avant-vX`), répétition de la migration sur une copie (`repetition_prod.sh`), puis dans
   `/opt/smsi-prod` : `git merge --ff-only vX.Y.Z`, `docker compose build web`, `docker compose up -d --no-deps
   web`, contrôles, `git push origin main`.

Retour arrière en production : relancer l'image étiquetée et restaurer le dump (voir
[EXPLOITATION.md](EXPLOITATION.md)).
