# Installer Integra en local

Ce guide installe Integra sur **un poste de travail ou un serveur du réseau local** : pour découvrir
l'application, la présenter, former des utilisateurs ou la tester avant un déploiement. Pour un serveur
exposé sur internet, suivre [INSTALLATION-VPS.md](INSTALLATION-VPS.md) ; pour une installation chez un client
sans accès internet, [deploy/onprem/README.md](../deploy/onprem/README.md).

Deux méthodes :

| Méthode | Pour qui | Ce qu'on obtient |
|---|---|---|
| **A. Paquet de livraison** (recommandée) | démonstration, formation, préproduction | la même installation qu'en production : HTTPS, sauvegardes, mises à jour par `update.sh` |
| **B. Code source** | développeurs | l'application construite depuis le dépôt Git, sur `http://127.0.0.1:5001` |

## 1. Prérequis

| Élément | Minimum |
|---|---|
| Système | Linux 64 bits (Ubuntu 22.04+, Debian 12…), macOS 13+ ou Windows 10/11 avec **WSL 2** |
| Mémoire et disque | 4 Go de RAM libres, 10 Go de disque |
| Docker | Docker Engine 24+ avec le plugin `docker compose` (Linux), ou **Docker Desktop** (macOS, Windows) |
| Outils | `openssl`, `tar`, `sha256sum` (présents sous Linux, macOS et WSL) |

Vérifier :

```bash
docker version && docker compose version
```

> **Windows** : installer Docker Desktop avec le moteur WSL 2, puis ouvrir un terminal **Ubuntu (WSL)**. Toutes
> les commandes de ce guide se lancent dans ce terminal, jamais dans PowerShell (les scripts sont en `sh`).
> Travailler dans le système de fichiers de WSL (`~/` ou `/opt`), pas dans `/mnt/c/…` (lent, droits incorrects).

## 2. Méthode A : avec le paquet de livraison

### 2.1 Récupérer le paquet

Le paquet `smsi-<version>.tar.gz` et son empreinte `smsi-<version>.tar.gz.sha256` sont fournis par Kaizen
Intelligence (ou construits avec `./scripts/build-release.sh` depuis le dépôt). Ils contiennent le kit
d'installation et les images Docker : aucun accès à internet n'est nécessaire.

```bash
sha256sum -c smsi-3.30.0.tar.gz.sha256          # doit afficher : OK
sudo mkdir -p /opt && sudo tar xzf smsi-3.30.0.tar.gz -C /opt
sudo mv /opt/smsi-3.30.0 /opt/smsi
cd /opt/smsi
```

Sous macOS, remplacer `/opt/smsi` par un dossier de l'utilisateur (ex. `~/integra`) et `sha256sum -c` par
`shasum -a 256 -c`.

### 2.2 Choisir le nom d'accès

L'application s'ouvre par un nom, pas par une adresse IP. En local :

- sur le poste lui-même : **`localhost`** suffit ;
- pour d'autres postes du réseau : un nom, ex. `integra.local`, déclaré dans le DNS interne ou dans le fichier
  *hosts* de chaque poste (`/etc/hosts` ; sous Windows `C:\Windows\System32\drivers\etc\hosts`) :

  ```
  192.168.1.50   integra.local
  ```

### 2.3 Lancer l'installation

```bash
sudo ./install.sh
```

Le script demande :

1. le **nom d'accès** (`localhost` ou `integra.local`) ;
2. s'il faut **générer un certificat auto-signé** (répondre `o` : le navigateur affichera un avertissement à
   accepter une fois) ; pour l'éviter, déposer avant le lancement un certificat de l'autorité interne dans
   `certs/smsi.crt` et `certs/smsi.key` ;
3. le **nom de l'organisation** ;
4. l'**e-mail** et le **mot de passe** du premier compte RSSI (12 caractères minimum, 3 types de caractères).

Il charge les images, génère des secrets uniques dans `.env` (fichier en `600`, à ne pas diffuser), démarre la
base, l'application et le proxy HTTPS, puis crée l'organisation et son compte RSSI.

**Ports 80 ou 443 déjà utilisés** (autre serveur web, Docker Desktop sur un poste chargé) : lancer avec d'autres
ports, puis les enregistrer dans `.env` pour les mises à jour suivantes :

```bash
sudo HTTP_PORT=8080 HTTPS_PORT=8443 ./install.sh
sudo sed -i 's/^HTTP_PORT=.*/HTTP_PORT=8080/; s/^HTTPS_PORT=.*/HTTPS_PORT=8443/' .env
sudo sed -i 's|^APP_BASE_URL=.*|APP_BASE_URL=https://localhost:8443|' .env
sudo docker compose up -d
```

### 2.4 Vérifier

- `https://localhost` (ou `https://integra.local`, ou `https://localhost:8443`) affiche la page de connexion ;
- le RSSI se connecte et voit le tableau de bord ;
- `curl -k https://localhost/healthz` répond `{"status": "ok"}`.

### 2.5 Ajouter l'organisation de démonstration (facultatif)

Pour présenter l'application avec des données réalistes (organisation fictive « Fictivia ») :

```bash
sudo docker compose exec web flask demo-org
```

Comptes : `rssi@fictivia.demo`, `dg@fictivia.demo` (Direction), `dsi@fictivia.demo` (Contributeur),
`audit@fictivia.demo` (Auditeur)… mot de passe `Demo-ISO27001!`. Relancer la commande **réinitialise** la
démonstration ; elle ne touche jamais aux autres organisations.

> Les e-mails de démonstration (`.demo`) ne sont jamais envoyés.

### 2.6 Arrêter, relancer, mettre à jour

| Action | Commande (dans `/opt/smsi`) |
|---|---|
| Arrêter (données conservées) | `sudo docker compose down` |
| Relancer | `sudo docker compose up -d` |
| Journaux | `sudo docker compose logs -f web` |
| Sauvegarder | `sudo ./backup.sh` |
| Mettre à jour | décompresser le nouveau paquet **par-dessus** : `sudo tar xzf smsi-<version>.tar.gz --strip-components=1 -C /opt/smsi`, puis `sudo ./update.sh` |
| Tout supprimer (base et fichiers compris) | `sudo docker compose down -v` puis supprimer le dossier : **irréversible** |

Sur un poste portable, l'application redémarre seule avec Docker (`restart: unless-stopped`).

## 3. Méthode B : depuis le code source (développeurs)

```bash
git clone git@github.com:jarmouz/smsi-prod.git integra && cd integra
git checkout develop
cp .env.example .env
```

Dans `.env` : une valeur aléatoire pour `SECRET_KEY` (ex. `openssl rand -hex 32`), un mot de passe identique
dans `POSTGRES_PASSWORD` et `DATABASE_URL`, et **`SESSION_COOKIE_SECURE=0`** (sans HTTPS, sinon la connexion
échoue). Puis :

```bash
docker compose up -d --build                    # base + application
docker compose exec web flask upgrade-db        # schéma et référentiels
docker compose exec web flask demo-org          # données de démonstration
```

L'application répond sur **`http://127.0.0.1:5001`**. Après une modification du code :
`docker compose build web && docker compose up -d --no-deps web`.

Pour une organisation vide plutôt que la démonstration : `docker compose exec web flask init-platform` (demande
le nom de l'organisation et le compte RSSI). Conventions de code, tests et livraison :
[DEVELOPPEMENT.md](DEVELOPPEMENT.md).

> Ne jamais lancer `flask init-db` sur une base qui contient des données : cette commande de développement
> efface tout.

## 4. Problèmes fréquents

| Symptôme | Cause et solution |
|---|---|
| « Docker n'est pas installé » ou « plugin docker compose requis » | installer Docker Engine et le plugin `docker-compose-plugin`, ou Docker Desktop |
| `bind: address already in use` au démarrage | ports 80/443 occupés : voir § 2.3 (autres ports) |
| Le navigateur refuse la page (certificat) | certificat auto-signé : accepter l'exception, ou déposer un certificat de l'autorité interne dans `certs/` puis `sudo docker compose restart proxy` |
| La connexion revient sans cesse sur la page de connexion (méthode B) | `SESSION_COOKIE_SECURE=0` manquant dans `.env` |
| Un autre poste n'ouvre pas `integra.local` | nom absent du DNS ou du fichier *hosts* de ce poste ; pare-feu du serveur fermé sur 443 |
| Mot de passe du RSSI oublié | `sudo docker compose exec web flask reset-password <e-mail>` (mot de passe temporaire affiché) |
| L'application ne démarre pas | `sudo docker compose logs web` ; le journal doit contenir « Schéma mis à jour » |

Exploitation complète (variables, tâches planifiées, sauvegardes, annuaire) : [EXPLOITATION.md](EXPLOITATION.md).
