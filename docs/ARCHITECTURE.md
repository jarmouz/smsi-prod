# Architecture technique d'Integra

Ce document décrit l'organisation du code et les choix techniques d'Integra (version 3.30). Il s'adresse aux
développeurs et aux exploitants. Pour écrire du code, voir aussi [DEVELOPPEMENT.md](DEVELOPPEMENT.md) ; pour
installer et exploiter, [EXPLOITATION.md](EXPLOITATION.md).

## 1. Vue d'ensemble

Integra est une application web **monolithique**, rendue côté serveur : Flask produit des pages HTML (gabarits
Jinja), sans framework JavaScript. Une seule base PostgreSQL contient toutes les organisations clientes, cloisonnées
par un identifiant d'organisation sur chaque ligne.

```mermaid
flowchart LR
    U[Navigateur] -->|HTTPS| P[Reverse proxy<br/>nginx ou Caddy]
    P --> W[Conteneur web<br/>Gunicorn + Flask]
    W --> DB[(PostgreSQL 16)]
    W --> FS[Pièces jointes<br/>volume local ou Nextcloud WebDAV]
    W -.-> OO[OnlyOffice<br/>édition en ligne]
    W -.-> SMTP[Messagerie SMTP]
    W -.-> AD[Annuaire AD / LDAP]
    W -.-> SRC[Sources d'inventaire<br/>GLPI, Intune, Entra ID, Azure, AWS]
    W -.-> AI[API Anthropic<br/>assistance IA facultative]
    T[Outils tiers] -->|API REST + jeton| W
    C[cron] -->|flask send-reminders<br/>sync-connectors / sync-directory| W
```

| Composant | Choix | Pourquoi |
|---|---|---|
| Langage, framework | Python 3.12, Flask 3 (application factory, blueprints) | simple, lisible, sans magie ; rendu serveur adapté à une application de gestion |
| Données | PostgreSQL 16, SQLAlchemy 2 (Flask-SQLAlchemy) | intégrité, transactions, verrous consultatifs (synchronisations), JSON |
| Serveur d'application | Gunicorn (`gunicorn.conf.py`) | processus multiples, délai de requête borné |
| Interface | Jinja, une feuille de style (`app/static/css/app.css`), un script de listes (`app/static/js/lists.js`) | identité Kaizen (angles droits, Montserrat), aucune dépendance front, fonctionne sans JavaScript pour l'essentiel |
| Graphiques | SVG calculé côté serveur (`services/charts.py`, `services/dashboard_charts.py`) | pas de bibliothèque, compatible avec une politique de contenu stricte, imprimable |
| Documents | `.docx` et `.xlsx` générés sans dépendance lourde (`services/docgen.py`, openpyxl) ; PDF par OnlyOffice si configuré | livrables d'audit (DdA, registres, manuel des processus) |
| Conteneurs | une image `smsi-web` ; Postgres officiel ; Caddy pour les installations sur site | même image en recette, en production et chez les clients |

## 2. Organisation du code

```
app/
├── __init__.py          application factory : configuration, extensions, blueprints, filtres Jinja, en-têtes
├── config.py            configuration lue dans les variables d'environnement
├── extensions.py        db (SQLAlchemy), login_manager, csrf
├── seed.py              commandes « flask … » et migrations de schéma (UPGRADE_DDL)
├── demo_content.py      contenu de l'organisation de démonstration Fictivia
├── models/              modèles SQLAlchemy, regroupés par domaine (24 fichiers)
├── services/            logique métier, sans dépendance aux vues (≈ 45 modules)
├── blueprints/          contrôleurs HTTP, un dossier par module (33)
├── templates/           gabarits Jinja (≈ 130), dont base.html et partials/
└── static/              css/app.css, js/lists.js, images
```

Règle de répartition :

- **blueprints** : lecture du formulaire, contrôle d'accès, appel des services, rendu ou redirection. Pas de
  calcul métier.
- **services** : règles métier, calculs (préparation par norme, écarts d'indicateurs, synchronisations), accès
  aux systèmes externes. Réutilisés par les vues, l'API et les commandes en ligne.
- **models** : tables, relations, propriétés dérivées simples (`is_overdue`, `state`, `next_due`).

### Blueprints et adresses

| Blueprint | Préfixe | Module |
|---|---|---|
| `dashboard` | `/tableau-de-bord`, `/direction` | tableau de bord, vue direction |
| `context` | `/contexte` | enjeux, parties intéressées, orientations, périmètre, interfaces, organigramme |
| `quality` | `/qualite` | processus, interactions, cartographie ; satisfaction, réclamations (ISO 9001) |
| `objectives` | `/objectifs` | objectifs, indicateurs, mesures, analyse des écarts |
| `requirements` | `/exigences` | exigences légales, réglementaires, contractuelles |
| `reviews` | `/revue-direction` | revue de direction |
| `assets` | `/actifs` | inventaire des actifs |
| `risks` | `/risques` | registre, plan de traitement, bibliothèque de scénarios |
| `soa` | `/dda` | déclaration d'applicabilité, conformité par norme |
| `suppliers` | `/fournisseurs` | fournisseurs |
| `incidents`, `changes` | `/incidents`, `/changements` | opérations |
| `continuity`, `bcplans` | `/continuite`, `/continuite/plans` | BIA, exercices, plans de continuité |
| `itsm` | `/services` | catalogue de services, problèmes, mises en production |
| `privacy`, `aisystems` | `/vie-privee`, `/systemes-ia` | ISO 27701, ISO 42001 |
| `documents`, `evidence`, `docs` | `/documents`, `/preuves`, `/docs` | gestion documentaire, preuves, espace Nextcloud |
| `competences`, `awareness` | `/competences`, `/sensibilisation` | support (7.2, 7.3) |
| `audits`, `nonconformities` | `/audits`, `/non-conformites` | évaluation et amélioration |
| `imports`, `bulk`, `attachments` | `/import`, `/masse`, `/pieces-jointes` | imports Excel, actions en masse, pièces jointes |
| `trust` | `/confiance` | page de confiance publique et sa gestion |
| `api` | `/api/v1` | API REST à jetons (OpenAPI : `/api/v1/openapi.json`) |
| `connectors` | `/admin/connecteurs` | connecteurs d'inventaire |
| `admin` | `/admin` | utilisateurs, annuaire, paramètres, référentiels, critères, journal, maintenance |
| `platform` | `/plateforme` | console du super-administrateur (organisations) |
| `account`, `auth` | `/compte`, `/login` | compte, double authentification, rôles et droits ; connexion |
| `onlyoffice` | `/office` | rappels du Document Server |

Sondes et accès publics : `/healthz` (application et base), `/login`, `/confiance/<slug>`.

## 3. Multi-organisation

Toutes les organisations partagent une base. Le cloisonnement est **automatique** (`app/services/tenancy.py`) :

- chaque modèle métier hérite de `TenantMixin` (`app/models/organization.py`), qui ajoute `organization_id` ;
- au début de chaque requête, l'organisation courante est fixée (`g.org_id`) à partir de l'utilisateur connecté
  (ou de l'organisation choisie par un super-administrateur) ;
- un écouteur SQLAlchemy ajoute le critère `organization_id = g.org_id` à **toutes** les requêtes ORM (lecture,
  mise à jour et suppression en masse, `Session.get`) et renseigne `organization_id` à l'insertion.

Conséquences pour le code : un blueprint ne filtre jamais lui-même par organisation. Une requête volontairement
transverse s'écrit `Model.query.execution_options(all_tenants=True)` (connexion, contrôle d'unicité d'un e-mail,
console de plateforme). Hors requête HTTP (commandes, tâches planifiées), on se place dans une organisation avec
`with tenancy.tenant_scope(org_id):`.

Les réglages propres à une organisation (`Setting`) suivent la même règle, avec repli sur la valeur de plateforme
(`services/settings.py`).

## 4. Modèle de données

Environ 88 tables. Principaux regroupements (fichiers de `app/models/`) :

| Domaine | Modèles principaux |
|---|---|
| Organisation, comptes | `Organization`, `User`, `Setting`, `ApiToken`, `Directory` (annuaire AD/LDAP), `ActivityLog` |
| Référentiels | `Framework`, `FrameworkItem`, `ItemMapping`, `OrgFramework`, `FrameworkLink` (rattachement d'un élément à des normes), `Control` (mesure ou exigence de l'organisation, socle commun via `common_id`) |
| Gouvernance (art. 4 à 6, 9.1) | `ContextIssue`, `InterestedParty`, `StrategicAxis`, `ScopeInterface`, `Requirement`, `Objective`, `Indicator`, `Measurement` |
| Risques | `Risk` (risques et opportunités, multi-domaines), `RiskAction`, `RiskLink`, bibliothèque `services/risk_library/` |
| Actifs | `Asset` (valeurs métier et biens supports, DIC+T hérités), `Connector`, `ConnectorRun` |
| Qualité et processus | `QmsProcess`, `ProcessInteraction`, `CustomerSurvey`, `Complaint` |
| Documents et preuves | `Document`, `DocumentVersion`, `DocumentCategory`, `DocumentDiffusion`, `PolicyAcceptance`, `Evidence`, `Attachment` |
| Audit et amélioration | `Audit`, `Finding`, `CorrectiveAction`, `NonConformity`, `ManagementReview`, `ReviewAction` |
| Opérations | `Incident`, `ChangeRequest`, `BusinessProcess` (BIA), `ContinuityTest`, `ContinuityPlan`, `CompetenceRequirement`, `AwarenessAction` |
| Services IT, vie privée, IA | `ItService`, `ServiceMeasure`, `Problem`, `Release` ; `ProcessingActivity`, `SubjectRequest` ; `AiSystem`, `AiImpactAssessment` |
| Confiance | `TrustRequest` |

Conventions :

- **références lisibles** par organisation (`RSK-2026-0001`, `KPI-001`, `PRC-01`) attribuées par
  `services/refs.py` (`next_ref`) ; contrainte d'unicité `(organization_id, ref)` ;
- **énumérations** à libellés français dans `models/enums.py` (`_labelled`), stockées en texte (pas d'ENUM
  PostgreSQL : ajouter une valeur ne demande pas de migration) ;
- **rattachement aux normes** : un élément sans lien `FrameworkLink` s'applique à toutes les normes actives ;
- **historique** : chaque création, modification et suppression est journalisée automatiquement
  (`services/audit_trail.py`, écouteur `after_flush`) avec l'auteur et les champs modifiés.

### Évolution du schéma

Pas d'outil de migration externe. Au démarrage du conteneur, `flask upgrade-db` (lancé par
`docker-entrypoint.sh`) :

1. crée les tables manquantes (`db.create_all`) ;
2. exécute la liste idempotente `UPGRADE_DDL` de `app/seed.py` (`ALTER TABLE … ADD COLUMN IF NOT EXISTS`, index,
   reprises de données) ;
3. synchronise les référentiels (`services/frameworks.py`, `migrate` : catalogues des normes, socle commun, mesures des organisations).

Chaque étape doit pouvoir être rejouée sans effet. Toute mise en production est précédée d'une répétition sur une
copie de la base de production.

## 5. Sécurité

| Sujet | Mise en œuvre |
|---|---|
| Authentification | mot de passe local (12 caractères, 3 types, `services/totp.py`), ou **annuaire d'entreprise** (liaison LDAP au nom de l'utilisateur, `services/directory.py`) ; verrouillage après échecs répétés (`LOGIN_MAX_ATTEMPTS`, `LOGIN_LOCKOUT_MINUTES`) |
| Double authentification | TOTP et codes de secours (empreintes), imposable par organisation |
| Session | cookies `Secure`, `HttpOnly`, `SameSite` ; **déconnexion après inactivité** réglable par organisation, avertissement partagé entre onglets (`services/session_idle.py`) |
| Autorisations | rôles (`models/enums.py` `Role`) et décorateurs (`services/access.py`) ; **périmètre du contributeur** (`services/scope.py`) ; règles particulières (séparation des tâches documentaire `services/doc_workflow.py`, acceptation d'un risque par son propriétaire) ; matrice publiée dans l'application (`services/roles_matrix.py`), à tenir à jour avec le code |
| Comptes de démonstration | `is_readonly` : toute requête d'écriture est refusée globalement |
| CSRF | Flask-WTF sur tous les formulaires ; l'API (jetons) et les rappels OnlyOffice (JWT) en sont exemptés |
| En-têtes | `X-Content-Type-Options`, `X-Frame-Options`, `Referrer-Policy` ; HSTS au niveau du proxy ; aperçus de fichiers déposés servis avec une politique de contenu `sandbox` |
| API | jetons aléatoires stockés hachés, portées (lecture / synchronisation), limite d'appels par minute, journal des appels |
| Secrets de tiers | mots de passe des connecteurs et du compte de service d'annuaire **chiffrés** (Fernet, clé dérivée de `SECRET_KEY`) ; jamais réaffichés |
| Appels sortants | pas de redirection suivie, délais bornés ; **adresses internes refusées** (protection SSRF) sauf installation qui l'autorise (`CONNECTORS_ALLOW_PRIVATE=1`) ; TLS vérifié (autorité interne en PEM possible) |
| Annuaire | TLS obligatoire (LDAPS ou StartTLS), filtres LDAP échappés, jamais de liaison sans mot de passe, mot de passe de l'utilisateur jamais conservé, compte local RSSI jamais rattaché (accès de secours) |
| Traçabilité | journal d'activité par organisation (connexions, exports, approbations, paramètres, modifications) |

## 6. Intégrations

| Intégration | Code | Principe |
|---|---|---|
| Annuaire AD / LDAP | `services/directory.py`, `admin/directory*.html` | connexion par liaison ; rôles par groupes (imbriqués, `memberOf` ou `member`) ; synchronisation avec aperçu ; `flask sync-directory` |
| Connecteurs d'inventaire | `services/connectors/` (`glpi.py`, `microsoft.py`, `aws.py`) | la source alimente les faits techniques (nom, lieu, détenteur, état) ; DIC+T, classification et propriétaire restent des décisions humaines ; un actif disparu est signalé, jamais supprimé ; verrou par connecteur ; `flask sync-connectors` |
| API REST | `blueprints/api` | lecture de l'inventaire, synchronisation d'actifs poussée par un outil (mêmes règles que les connecteurs) |
| Nextcloud | `services/storage.py`, `services/webdav.py` | pièces jointes et espace Docs par organisation (WebDAV) |
| OnlyOffice | `services/onlyoffice.py`, `blueprints/onlyoffice` | édition en ligne (JWT partagé), conversion PDF des exports |
| Messagerie | `services/mailer.py`, `services/reminders.py` | SMTP par organisation ; récapitulatif des échéances ; alertes d'écarts d'indicateurs ; domaines de test ignorés (`NOTIFY_SKIP_DOMAINS`) |
| Assistance IA | `services/ai.py` | facultative : clé de plateforme + activation par l'organisation ; extraction de tableaux depuis Word/PDF à l'import |

## 7. Interface

- `templates/base.html` : structure (menu latéral repliable, recherche de pages Ctrl K, messages, avertissement
  d'inactivité), icônes SVG en ligne ;
- `templates/partials/macros.html` : composants réutilisés (pastilles d'état, graphiques d'indicateurs, menus
  d'export, sélecteurs de normes) ; `partials/charts.html` : barres, anneaux et histogrammes du tableau de bord ;
- `static/js/lists.js` : tri, recherche libre, pagination et actions en masse des tableaux, côté navigateur ;
- jetons de couleur et composants dans `static/css/app.css` ; affichage adapté jusqu'à 320 px de large et à
  l'impression.

## 8. Déploiements

| Environnement | Hébergement | Proxy | Mise à jour |
|---|---|---|---|
| Production `smsi.kaizen-intelligence.tn` | serveur Kaizen, dossier `/opt/smsi-prod`, `docker-compose.yml` de la racine (web sur `127.0.0.1:5001`) | nginx | `git merge --ff-only <tag>` puis `docker compose build web && docker compose up -d --no-deps web` |
| Recette `ims.kaizen-intelligence.tn` | VPS, `/opt/smsi` (kit `deploy/onprem`) | Caddy | paquet `smsi-<version>.tar.gz` puis `./update.sh` (sauvegarde automatique) |
| Chez un client | VM du client, `/opt/smsi`, sans accès internet | Caddy (certificat du client) | même paquet, `./install.sh` puis `./update.sh` |

Au démarrage, le conteneur attend la base, met à jour le schéma (`AUTO_MIGRATE=1` par défaut) et lance Gunicorn
sous un utilisateur non privilégié.
