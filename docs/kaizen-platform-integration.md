# Integra et la plateforme Kaizen Intelligence (3.31, 3.32)

Integra se raccorde à la plateforme unifiée : identité **Kaizen ID** (Keycloak central,
`id.kaizen-intelligence.tn`), organisations, rôles et abonnements gérés dans **Nexus**. Le code est dans
`app/services/kaizen.py`, sur la bibliothèque `kaizen-auth` (dossier `vendor/`). Rien ne change tant que
`KZ_AUTH_MODE=local` (valeur par défaut).

## Modes
| Mode | Connexion | Ce que décide Nexus |
|---|---|---|
| `local` | Integra seule (mot de passe, double authentification, annuaire) | rien |
| `hybrid` | Kaizen ID **et** connexion Integra | pour les sessions Kaizen ID : accès, rôle, modules, suspension |
| `oidc` | Kaizen ID seul, sauf compte de secours | tout, y compris jetons d'API, tâches planifiées, création d'utilisateurs |

`KZ_OIDC_ORGS=slug1,slug2` passe des organisations en `oidc` pendant que le mode global reste `hybrid`
(bascule progressive). Le retour en `local` (ou en `hybrid`) est immédiat, sans modification de données.

## Mise en service d'une instance
1. Déployer 3.31.0 avec `KZ_AUTH_MODE=local` (schéma ajouté par `flask upgrade-db`, automatique au démarrage).
2. Secrets (jamais dans le dépôt ni dans `.env`) : dossier hôte `KZ_SECRETS_DIR` (défaut `/etc/kaizen/integra`,
   0711, root), fichiers `client_secret` (client OIDC `integra` ou `integra-bfi`) et `svc_client_secret`
   (`svc-integra` ou `svc-integra-bfi`) en 0400, propriétaire uid 999 (utilisateur `app` du conteneur). Un fichier
   lisible par tous est refusé.
3. Dans Nexus : organisation, abonnement Integra (référentiels déjà activés inclus), rôles Integra des membres, lien
   produit `integra` / instance / `product_tenant_id` = identifiant de l'organisation Integra, webhook
   `https://<hôte>/kz/webhooks`.
4. Dans Integra : `flask kaizen link-org <slug> <uuid Nexus>` puis `flask kaizen links`.
5. Variables `KZ_*` dans `.env` (voir `.env.example`), `KZ_AUTH_MODE=hybrid`, recréer le conteneur web.
6. Usage quotidien : `docker compose exec -T web flask kaizen usage-report` (cron de l'hôte, une fois par jour).

## Nouvelle organisation créée depuis Nexus (3.32, CR-PLATFORM-2)
Pour un nouveau client, plus besoin de créer l'organisation dans Integra ni de `link-org` : dans Nexus, « Créer
dans le produit » (Integra, instance `smsi` ou `ims`). Nexus envoie deux événements signés à `/kz/webhooks` ; il
faut que le webhook de l'instance soit abonné à `tenant.provision` et `product_tenant.linked`.

| Événement | Integra |
|---|---|
| `tenant.provision` (`data` : `request`, `instance`, `name`, `slug`, `locale`) | événement d'une autre instance : ignoré (journal). Organisation déjà reliée à cette organisation Nexus : réutilisée. Sinon créée comme l'écran « Plateforme » (ISO 27001, nom en paramètres, dossier Docs par défaut), **sans compte**, identifiant `slug` ou `slug-2`… et `platform_org_id` renseigné. Puis `POST /v1/provisioning-requests/{request}:complete` `{"product_tenant_id": "<id>"}` avec le compte de service. Échec réseau ou réponse 5xx : réponse 500, Nexus renvoie l'événement (sans doublon). 409 (Nexus refuse le lien) : journalisé, pas de renvoi. |
| `product_tenant.linked` (`product_tenant_id` = identifiant Integra) | organisation non reliée : reliée (journal « Organisation reliée à Kaizen par Nexus ») ; déjà reliée à la même : rien ; reliée à une autre, organisation Nexus déjà reliée ailleurs, organisation inconnue ou autre instance : rien, erreur journalisée, réponse 204. |

Les membres arrivent ensuite par « Se connecter avec Kaizen ID » : compte créé à la première connexion avec le
rôle Integra attribué dans Nexus (voir ci-dessous). `link-org` reste disponible pour les organisations existantes.

## Correspondance des comptes
1. Par identité Kaizen ID (`users.idp_subject`).
2. Sinon par e-mail **vérifié**, dans l'organisation reliée uniquement ; l'identité est alors enregistrée
   (journal : « Compte relié à Kaizen ID »).
3. Sinon création (`auth_source = kaizen`, aucun mot de passe utilisable) si Nexus attribue un rôle Integra et si
   `integra.max_users` n'est pas atteint.
Une adresse ne peut appartenir qu'à une organisation par instance : si elle existe ailleurs, la connexion est
refusée avec un message clair.

## Retour arrière
| De | Action | Données |
|---|---|---|
| organisation en `oidc` | la retirer de `KZ_OIDC_ORGS`, recréer `web` | aucune |
| `hybrid` / `oidc` | `KZ_AUTH_MODE=local`, recréer `web` ; les sessions Kaizen ID se ferment à la requête suivante | aucune (`idp_subject` et `platform_org_id` ignorés) |
| 3.31.0 | image précédente (3.30.0 fonctionne sur le schéma 3.31, vérifié) | aucune |

## Tests
`tests/` : 52 tests (PostgreSQL réel, plateforme simulée), à lancer dans l'image avec `pytest` et
`DATABASE_URL` pointant vers une base jetable.
