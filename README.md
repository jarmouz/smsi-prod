# Integra — Integrated Management System Platform

Plateforme de pilotage des **systèmes de management ISO**, éditée par **Kaizen Intelligence**. Une seule application
pour la sécurité de l'information (ISO/IEC 27001, socle historique), la vie privée (ISO/IEC 27701), l'intelligence
artificielle (ISO/IEC 42001), la continuité d'activité (ISO 22301), les services informatiques (ISO/IEC 20000-1) et
la qualité (ISO 9001). Les modules sont reliés entre eux et pensés pour l'audit de certification : la valeur est dans
le **maillage** (un risque traité par des mesures, prouvées par des preuves, vérifiées en audit, suivies en revue de
direction), pas dans des listes séparées.

| | |
|---|---|
| Version | voir [`VERSION`](VERSION) — 3.30.0 · historique : [CHANGELOG.md](CHANGELOG.md) |
| Production | `smsi.kaizen-intelligence.tn` (branche `main`) |
| Recette / démonstration | `ims.kaizen-intelligence.tn` (branche `develop`) |
| Pile | Python 3.12 · Flask 3 · SQLAlchemy 2 · PostgreSQL 16 · Gunicorn · Docker |
| Langue | interface et documentation en français |

> Noms techniques conservés pour la compatibilité des installations : image Docker `smsi-web`, paquet
> `smsi-<version>.tar.gz`, dossier `/opt/smsi`, base `smsi`.

## Documentation

| Document | Contenu |
|---|---|
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | architecture technique : couches, multi-organisation, modèle de données, sécurité, intégrations, déploiements |
| [docs/DEVELOPPEMENT.md](docs/DEVELOPPEMENT.md) | guide du code : arborescence, conventions, ajouter un module ou une colonne, tests, livraison |
| [docs/EXPLOITATION.md](docs/EXPLOITATION.md) | exploitation : variables d'environnement, commandes, tâches planifiées, sauvegardes, mises à jour |
| [docs/INSTALLATION-LOCALE.md](docs/INSTALLATION-LOCALE.md) | installation en local : poste de travail ou serveur du réseau (paquet ou code source) |
| [docs/INSTALLATION-VPS.md](docs/INSTALLATION-VPS.md) | installation sur un VPS cloud : DNS, durcissement, Let's Encrypt, sauvegardes hors site |
| [deploy/onprem/README.md](deploy/onprem/README.md) | installation chez un client (sans accès internet) |
| [docs/retours-clients/BFI-2026-12.md](docs/retours-clients/BFI-2026-12.md) | réponse aux remarques de recette du client BFI |
| [docs/presentation/](docs/presentation/Integra_Presentation_v3.30.pdf) | présentation de l'application (PDF et PowerPoint, design system Kaizen Intelligence v2) |
| [CHANGELOG.md](CHANGELOG.md) | détail de chaque version |

Le détail des droits par rôle est publié dans l'application (Mon compte › Rôles et droits).

## Fonctionnalités

**Pilotage** — tableau de bord (préparation par norme, points à traiter, risques, pilotage graphique, tendances
sur 12 mois) · vue direction · contexte (enjeux, parties intéressées et leur surveillance, orientations
stratégiques, périmètre et interfaces, organigramme) · processus (fiches, interactions, cartographie, logigrammes,
manuel des processus) · objectifs et indicateurs (fréquence, prochaine mesure, écarts à analyser, non-conformité
automatique) · exigences légales · revue de direction.

**Risques et mesures** — inventaire des actifs (valeurs métier, biens supports, DIC+T) · registre des risques et
opportunités multi-normes, plan de traitement, bibliothèque de scénarios · déclaration d'applicabilité et
conformité par norme · fournisseurs.

**Opérations et support** — incidents · changements · continuité (BIA, plans, exercices) · services IT (catalogue,
niveaux de service, problèmes, mises en production) · qualité (satisfaction, réclamations) · vie privée (registre
des traitements, demandes des personnes) · systèmes d'IA · gestion documentaire (validation et approbation avec
séparation des tâches, diffusion tracée) · preuves · compétences · sensibilisation · espace Docs (Nextcloud,
OnlyOffice).

**Évaluation et amélioration** — audit interne et constats · non-conformités et actions correctives.

**Ouverture** — page de confiance publique · imports Excel (risques, actifs, DdA, fournisseurs, incidents,
processus, interactions) · exports Excel, Word et PDF · API REST à jetons · connecteurs d'inventaire (GLPI, Intune,
Entra ID, Azure, AWS) · **annuaire d'entreprise Active Directory / LDAP** · assistance IA facultative.

**Organisation** — multi-organisation (une base, données cloisonnées), cinq rôles (RSSI, Direction, Contributeur,
Auditeur, Lecteur), contributeur limité à son périmètre, double authentification, déconnexion après inactivité,
journal d'activité, rappels par e-mail.

## Démarrage rapide (développement)

```bash
cp .env.example .env              # SECRET_KEY, POSTGRES_PASSWORD, et SESSION_COOKIE_SECURE=0 en HTTP local
docker compose up -d --build      # base PostgreSQL + application sur 127.0.0.1:5001
docker compose exec web flask upgrade-db
docker compose exec web flask demo-org        # organisation de démonstration « Fictivia »
```

Comptes de démonstration : `rssi@fictivia.demo`, `dg@fictivia.demo` (Direction), `dsi@fictivia.demo`
(Contributeur), `audit@fictivia.demo` (Auditeur)… mot de passe `Demo-ISO27001!` ; compte de visite en lecture
seule `prospect@fictivia.demo` / `Visite-SMSI-2026`.

Installation réelle : guides [en local](docs/INSTALLATION-LOCALE.md) et [sur un VPS cloud](docs/INSTALLATION-VPS.md) ; chez un
client sans internet, le kit [deploy/onprem](deploy/onprem/README.md). Détails : [docs/EXPLOITATION.md](docs/EXPLOITATION.md).

> `docker-compose.yml` à la racine est celui de la **production** (`/opt/smsi-prod`) : en production, ne relancer
> que le service web (`docker compose up -d --no-deps web`), jamais la base.

## Organisation du dépôt et des branches

| Chemin | Rôle |
|---|---|
| `app/` | application (application factory, blueprints, services, modèles, gabarits) |
| `docs/` | documentation technique et réponses aux clients |
| `deploy/onprem/` | kit d'installation chez un client (Caddy, scripts install / update / backup / restore) |
| `scripts/build-release.sh` | construit le paquet de livraison `dist/smsi-<VERSION>.tar.gz` |
| `docker-compose.yml`, `Dockerfile`, `docker-entrypoint.sh`, `gunicorn.conf.py` | image et production |

| Branche | Rôle | Où elle tourne |
|---|---|---|
| `main` | reflet exact de la **production** | `smsi.kaizen-intelligence.tn` |
| `develop` | versions validées en **recette** | `ims.kaizen-intelligence.tn` |
| `feat/…`, `docs/…` | travail en cours, parti de `develop`, fusionné en avance rapide | — |
| `sauvegarde-avant-…` (tags) | point de retour posé avant chaque lot | — |
| `version-base-iso27001` | version de base mono-norme, figée | — |

Cycle d'une version (détail dans [docs/DEVELOPPEMENT.md](docs/DEVELOPPEMENT.md)) : branche de sujet → tests
fonctionnels sur base neuve → fusion dans `develop`, tag `vX.Y.Z`, paquet → installation sur la recette par
`update.sh` (sans réinitialiser la démo) → sur décision, répétition de la migration sur une copie de la base de
production, sauvegarde, puis fusion dans `main` et déploiement.

## Licence et normes

Logiciel propriétaire de Kaizen Intelligence. Les intitulés des mesures et exigences des normes sont fournis à
titre de **référence** ; le texte normatif reste celui des normes ISO, dont la possession est requise pour
exploiter un système de management certifié.
