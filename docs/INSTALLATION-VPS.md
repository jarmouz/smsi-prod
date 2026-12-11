# Installer Integra sur un VPS cloud

Ce guide installe Integra sur un **serveur virtuel loué chez un hébergeur** (OVHcloud, Scaleway, Hetzner,
AWS Lightsail, Azure, etc.), joignable sur internet par un nom de domaine, avec un certificat HTTPS public
Let's Encrypt. C'est la configuration de la recette `ims.kaizen-intelligence.tn`. Pour un poste ou un réseau
local : [INSTALLATION-LOCALE.md](INSTALLATION-LOCALE.md).

Durée : environ une heure, la propagation DNS comprise.

## 1. Ce qu'il faut avant de commencer

| Élément | Recommandation |
|---|---|
| VPS | Ubuntu Server 24.04 LTS, 2 vCPU, **4 Go de RAM**, 40 Go de disque SSD ; 8 Go de RAM au-delà de 100 utilisateurs actifs |
| Nom de domaine | un sous-domaine dédié, ex. `integra.entreprise.tn`, dont vous gérez la zone DNS |
| Accès | une clé SSH (`ssh-keygen -t ed25519`) déposée chez l'hébergeur à la création du VPS |
| Paquet | `smsi-<version>.tar.gz` et `smsi-<version>.tar.gz.sha256` (fournis par Kaizen Intelligence) |
| Informations | nom de l'organisation, e-mail du RSSI, serveur SMTP pour les e-mails (facultatif) |

Choisir de préférence un hébergement situé dans le pays ou la zone imposée par vos exigences de protection des
données (lois locales, contrats clients).

## 2. Déclarer le nom de domaine

Dans la zone DNS, créer un enregistrement **A** (et **AAAA** si le VPS a une adresse IPv6) :

```
integra.entreprise.tn.   300   IN   A   203.0.113.10
```

Vérifier depuis votre poste avant de continuer (la réponse doit être l'adresse du VPS) :

```bash
dig +short integra.entreprise.tn
```

## 3. Préparer le serveur

Se connecter avec la clé : `ssh ubuntu@203.0.113.10` (l'utilisateur dépend de l'hébergeur : `ubuntu`,
`debian`, `root`).

### 3.1 Mises à jour et fuseau

```bash
sudo apt-get update && sudo apt-get -y upgrade
sudo timedatectl set-timezone Africa/Tunis
sudo apt-get install -y unattended-upgrades && sudo dpkg-reconfigure -plow unattended-upgrades
```

Les correctifs de sécurité s'appliquent ensuite automatiquement. Redémarrer quand le système le demande
(`/var/run/reboot-required` existe), de préférence hors des heures de travail.

### 3.2 Accès SSH par clé uniquement

Vérifier d'abord, dans un **second terminal**, que la connexion par clé fonctionne. Puis dans
`/etc/ssh/sshd_config` (ou un fichier de `/etc/ssh/sshd_config.d/`) :

```
PasswordAuthentication no
PermitRootLogin prohibit-password
```

```bash
sudo systemctl reload ssh
```

### 3.3 Pare-feu

Seuls SSH (22), HTTP (80, nécessaire au certificat Let's Encrypt et à la redirection) et HTTPS (443) restent
ouverts :

```bash
sudo ufw allow OpenSSH
sudo ufw allow 80/tcp
sudo ufw allow 443/tcp
sudo ufw enable
```

Si l'hébergeur propose un pare-feu réseau (groupe de sécurité), y appliquer les mêmes règles. Pour aller plus
loin : limiter le port 22 à vos adresses d'administration, et installer `fail2ban`.

> Docker publie ses ports en contournant `ufw` : ne publiez jamais d'autre port que ceux du kit (80 et 443). La
> base de données n'est jamais exposée : elle reste sur le réseau interne de Docker.

### 3.4 Docker

```bash
curl -fsSL https://get.docker.com | sudo sh
sudo docker version && sudo docker compose version
```

## 4. Certificat HTTPS Let's Encrypt

Le kit utilise un certificat déposé dans `certs/`. Sur un VPS, on l'obtient gratuitement auprès de Let's
Encrypt **avant** l'installation, tant que le port 80 est libre :

```bash
sudo apt-get install -y certbot
sudo certbot certonly --standalone -d integra.entreprise.tn -m admin@entreprise.tn --agree-tos -n
```

## 5. Installer Integra

### 5.1 Copier et vérifier le paquet

Depuis votre poste :

```bash
scp smsi-3.30.0.tar.gz smsi-3.30.0.tar.gz.sha256 ubuntu@203.0.113.10:/tmp/
```

Sur le VPS :

```bash
cd /tmp && sha256sum -c smsi-3.30.0.tar.gz.sha256      # doit afficher : OK
sudo tar xzf smsi-3.30.0.tar.gz -C /opt && sudo mv /opt/smsi-3.30.0 /opt/smsi
sudo cp -L /etc/letsencrypt/live/integra.entreprise.tn/fullchain.pem /opt/smsi/certs/smsi.crt
sudo cp -L /etc/letsencrypt/live/integra.entreprise.tn/privkey.pem   /opt/smsi/certs/smsi.key
```

### 5.2 Lancer l'installation

```bash
cd /opt/smsi && sudo ./install.sh
```

Répondre :

1. **nom d'accès** : `integra.entreprise.tn` (sans `https://`) ;
2. **nom de l'organisation** ;
3. **e-mail** et **mot de passe** du RSSI (12 caractères minimum, 3 types de caractères ; le mot de passe n'est
   conservé nulle part en clair : notez-le dans votre coffre de mots de passe).

Le script charge les images, crée `.env` avec des secrets uniques (`SECRET_KEY`, mot de passe de la base),
démarre la base, l'application et le proxy HTTPS (Caddy), puis crée l'organisation et le compte RSSI, qui est
aussi super-administrateur de la plateforme.

> `.env` contient les secrets de l'installation : il reste en `600`, n'est jamais copié dans un ticket ni un
> e-mail, et fait partie des sauvegardes protégées. Changer `SECRET_KEY` plus tard oblige à ressaisir les
> secrets des connecteurs et de l'annuaire.

### 5.3 Renouvellement automatique du certificat

Les certificats Let's Encrypt durent 90 jours ; certbot les renouvelle seul, mais il a besoin du port 80,
occupé par le proxy. Créer ces deux scripts :

`/etc/letsencrypt/renewal-hooks/pre/integra.sh`

```sh
#!/bin/sh
cd /opt/smsi && docker compose stop proxy
```

`/etc/letsencrypt/renewal-hooks/post/integra.sh`

```sh
#!/bin/sh
D=/etc/letsencrypt/live/integra.entreprise.tn
cp -L "$D/fullchain.pem" /opt/smsi/certs/smsi.crt
cp -L "$D/privkey.pem" /opt/smsi/certs/smsi.key
chmod 644 /opt/smsi/certs/smsi.crt; chmod 640 /opt/smsi/certs/smsi.key
cd /opt/smsi && docker compose start proxy
```

```bash
sudo chmod +x /etc/letsencrypt/renewal-hooks/pre/integra.sh /etc/letsencrypt/renewal-hooks/post/integra.sh
sudo certbot renew --dry-run           # test : quelques secondes de coupure
```

## 6. Vérifier

Depuis votre poste :

- `https://integra.entreprise.tn` affiche la page de connexion, **sans avertissement** de certificat ;
- le RSSI se connecte, voit le tableau de bord et active la **double authentification** (Mon compte) ;
- `curl https://integra.entreprise.tn/healthz` répond `{"status": "ok"}` ;
- `http://integra.entreprise.tn` redirige vers `https://`.

## 7. Configurer l'application

Connecté en RSSI :

1. **Administration › Paramètres** : nom de l'organisation, adresse publique
   (`https://integra.entreprise.tn`), **messagerie SMTP** puis « Envoyer l'e-mail de test », délai de
   déconnexion après inactivité, double authentification obligatoire.
2. **Administration › Référentiels** : activer les normes de l'organisation (ISO 27001 est active par défaut ;
   ISO 9001, 20000-1, 22301, 27701, 42001 au choix).
3. **Administration › Utilisateurs** : créer les comptes et leurs rôles, ou relier l'**annuaire de
   l'entreprise** (§ 9).
4. Pour une démonstration commerciale : `sudo docker compose exec web flask demo-org` crée l'organisation
   fictive Fictivia (à ne pas faire sur un serveur de production client).

> Beaucoup d'hébergeurs bloquent le port SMTP 25 sortant : utiliser le port **587** (STARTTLS) ou **465**
> (SSL) de votre fournisseur de messagerie.

## 8. Tâches planifiées

`sudo crontab -e` :

```
30 2 * * *   /opt/smsi/backup.sh >> /opt/smsi/backups/backup.log 2>&1
0  7 * * 1-5 cd /opt/smsi && docker compose exec -T web flask send-reminders >> backups/rappels.log 2>&1
0  3 * * *   cd /opt/smsi && docker compose exec -T web flask sync-directory  >> backups/sync.log 2>&1
15 3 * * *   cd /opt/smsi && docker compose exec -T web flask sync-connectors >> backups/sync.log 2>&1
```

Les deux dernières lignes ne servent que si un annuaire ou des connecteurs sont réglés en mode automatique.

### Sauvegardes hors du serveur

`backup.sh` écrit dans `/opt/smsi/backups/` (base, pièces jointes, `.env`, empreintes ; 30 jours de rétention).
Une sauvegarde restée sur le VPS ne protège pas contre la perte du VPS : copier ce dossier **chaque nuit**
ailleurs, de façon chiffrée, par exemple vers un stockage objet avec `rclone` ou vers un autre serveur avec
`rsync` sur SSH, et activer en plus les instantanés (*snapshots*) de l'hébergeur. Tester une restauration au
moins une fois par an (`./restore.sh backups/<dossier>`), idéalement sur un second VPS.

## 9. Annuaire d'entreprise et GLPI depuis le cloud

Un VPS sur internet ne voit pas le réseau interne de l'entreprise. Pour relier l'**Active Directory** ou un
**GLPI** interne :

| Solution | Mise en œuvre |
|---|---|
| VPN de site à site (recommandé) | tunnel WireGuard ou IPsec entre le VPS et le réseau de l'entreprise ; ajouter `CONNECTORS_ALLOW_PRIVATE=1` dans `.env`, puis `sudo docker compose up -d` |
| Publication filtrée | publier LDAPS (636) et GLPI (443) sur l'adresse publique de l'entreprise, **limités à l'adresse IP du VPS** par le pare-feu de l'entreprise ; certificat valide ou autorité interne collée dans Integra |

Jamais de LDAP non chiffré (389 sans StartTLS) à travers internet : Integra le refuse. Réglages détaillés :
[EXPLOITATION.md § 7](EXPLOITATION.md#7-annuaire-dentreprise-et-connecteurs--réseau).

## 10. Surveillance et maintenance

| Sujet | Action |
|---|---|
| Disponibilité | sonde externe (UptimeRobot, Uptime Kuma, supervision de l'hébergeur) sur `https://integra.entreprise.tn/healthz`, alerte si autre chose que 200 |
| Espace disque | `df -h /` chaque mois ; alerte au-delà de 80 % (images Docker anciennes : `sudo docker image prune`) |
| Journaux | `sudo docker compose logs --since 24h web` ; dans l'application, Administration › Journal d'activité |
| Système | correctifs automatiques (§ 3.1), redémarrage planifié quand il est demandé |
| Certificat | renouvellement automatique (§ 5.3) ; vérifier l'échéance avec `sudo certbot certificates` |

## 11. Mettre à jour Integra

```bash
scp smsi-<version>.tar.gz smsi-<version>.tar.gz.sha256 ubuntu@203.0.113.10:/tmp/     # depuis votre poste
cd /tmp && sha256sum -c smsi-<version>.tar.gz.sha256
sudo tar xzf smsi-<version>.tar.gz --strip-components=1 -C /opt/smsi
cd /opt/smsi && sudo ./update.sh
```

`update.sh` sauvegarde d'abord, charge les nouvelles images et redémarre ; le schéma de la base est mis à jour
au démarrage, sans perte. `.env`, `certs/` et `backups/` sont conservés. En cas de problème :
`sudo ./restore.sh backups/<sauvegarde faite par update.sh>`.

## 12. Liste de contrôle

- [ ] DNS du nom d'accès vers le VPS
- [ ] Accès SSH par clé uniquement, pare-feu limité à 22, 80 et 443
- [ ] Correctifs de sécurité automatiques
- [ ] Certificat Let's Encrypt et renouvellement testé (`certbot renew --dry-run`)
- [ ] Connexion RSSI avec double authentification
- [ ] SMTP testé
- [ ] Sauvegarde planifiée **et** copiée hors du VPS ; restauration testée
- [ ] Sonde de disponibilité sur `/healthz`
- [ ] Version installée (`cat /opt/smsi/VERSION`) notée dans la fiche du client

Accès perdu, commandes d'exploitation, restauration : [deploy/onprem/README.md](../deploy/onprem/README.md) et
[EXPLOITATION.md](EXPLOITATION.md).
