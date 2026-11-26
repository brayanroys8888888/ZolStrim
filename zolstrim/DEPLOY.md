# Déployer zolstrim

Architecture : un petit serveur Linux (VPS) avec trois conteneurs Docker : **Caddy** (HTTPS automatique, seul exposé sur Internet), **Django + gunicorn** (l'application) et **PostgreSQL** (la base, jamais exposée).

## Ce qui a été testé, et ce qui ne l'a pas été

**Testé** (PostgreSQL 16, aussi derrière PgBouncer en mode transaction ; gunicorn à 2 processus, réglages de production) : migrations, 120 scénarios automatiques (paiements, admin, API, contrôle des appareils, double authentification), redirection HTTP vers HTTPS, en-têtes de sécurité, cookies sécurisés, hôtes refusés, limite de tentatives partagée entre processus, vraie IP du client derrière le proxy, politique CSP dans un vrai navigateur, rotation de la clé de chiffrement, sauvegarde puis restauration complètes, et le portail (choix de l'opérateur, attente de validation sur le téléphone, retour de paiement) dans un navigateur simulé.

**Non testé** : la construction de l'image Docker, `docker compose`, Caddy et l'obtention du certificat (Docker n'existe pas dans mon environnement), et les **vrais** appels à SasPay et Fapshi : mes tests utilisent de faux serveurs écrits d'après leurs documentations. Lors du premier déploiement, surveille `docker compose logs` : une petite correction peut être nécessaire.

---

## 0. Sur ton ordinateur, avant de déployer

1. Copie dans ton projet : `Dockerfile`, `docker-compose.yml`, `Caddyfile`, `entrypoint.sh`, `backup.sh`, `requirements.txt`, `.env.example`, `.gitignore`, `.dockerignore`, `zolstrim/settings.py`, `zolstrim/urls.py`, et le dossier `core/` (modèles, services, API, admin, front, commandes).
2. **Génère les migrations** (l'image n'exécute que `migrate`, jamais `makemigrations`) :
   ```bash
   pip install -r requirements.txt
   cp .env.example .env        # puis ajoute la ligne DJANGO_DEBUG=1 pour le travail local
   python manage.py makemigrations core
   python manage.py migrate
   python manage.py runserver  # vérifie que tout démarre
   ```
3. Ajoute `core/migrations/` à Git, mais **jamais** `.env` (le `.gitignore` fourni s'en charge).

## 1. Ce qu'il te faut

- Un **VPS Ubuntu 24.04**, 2 Go de RAM conseillés (1 Go suffit pour 10 clients). Les offres d'entrée de gamme chez les hébergeurs courants (Hetzner, OVH, DigitalOcean…) coûtent quelques dollars par mois : vérifie les prix. Un serveur en Europe répond correctement depuis le Cameroun.
- Un **nom de domaine** (les fournisseurs de paiement exigent une adresse HTTPS publique pour leurs webhooks).
- Un compte **SasPay** et un compte **Fapshi**, avec leurs clés **sandbox**.
- Une **application d'authentification** sur ton téléphone (Google Authenticator, Aegis…).
- Un **gestionnaire de mots de passe** (Bitwarden, KeePass…) pour garder les secrets hors du serveur.

## 2. Préparer le serveur

```bash
ssh root@IP_DU_SERVEUR
adduser deploy && usermod -aG sudo deploy        # un utilisateur normal
rsync --archive --chown=deploy:deploy ~/.ssh /home/deploy   # réutilise ta clé SSH
apt update && apt upgrade -y
apt install -y docker.io docker-compose-v2 ufw unattended-upgrades
usermod -aG docker deploy
ufw allow OpenSSH && ufw allow 80 && ufw allow 443 && ufw enable
```

Ensuite, dans `/etc/ssh/sshd_config`, mets `PasswordAuthentication no` et `PermitRootLogin no`, puis `systemctl restart ssh` (après avoir vérifié que tu peux te connecter en `deploy` avec ta clé). Seuls les ports 80 et 443 sont publiés par Docker : la base n'est pas accessible de l'extérieur.

## 3. Le domaine

Chez ton registrar, crée un enregistrement **A** : `zolstrim.tondomaine.com` → IP du serveur. Attends que `ping zolstrim.tondomaine.com` réponde avec cette IP **avant** de lancer Caddy, sinon il ne peut pas obtenir le certificat.

## 4. Envoyer le code et remplir `.env`

```bash
su - deploy
git clone URL_DE_TON_DEPOT zolstrim && cd zolstrim   # ou rsync depuis ton ordinateur
cp .env.example .env && nano .env
```

Génère les secrets sur le serveur (sans Python) et colle-les dans `.env` **et** dans ton gestionnaire de mots de passe :

```bash
openssl rand -hex 32                           # DJANGO_SECRET_KEY
openssl rand -hex 24                           # POSTGRES_PASSWORD
openssl rand -base64 32 | tr '+/' '-_'         # FERNET_KEYS
```

Remplis aussi `DOMAIN`, `ADMIN_URL` (invente une adresse, garde le `/` final) et les clés **sandbox** de SasPay et de Fapshi (section 8). **La clé `FERNET_KEYS` est la plus importante** : sans elle, les sauvegardes de la base sont inutilisables.

## 5. Démarrer

```bash
docker compose up -d --build
docker compose ps                  # les 3 services doivent être "running" / "healthy"
docker compose logs -f web         # Ctrl+C pour quitter
docker compose logs caddy          # pour voir l'obtention du certificat
```

Ouvre `https://zolstrim.tondomaine.com/` : le portail client doit s'afficher avec le cadenas.

## 6. Créer ton compte administrateur (avec double authentification)

```bash
docker compose exec web python manage.py createsuperuser
docker compose exec web python manage.py addtotp TON_IDENTIFIANT
```

Scanne le QR code affiché avec ton application d'authentification (ou entre la clé de secours à la main, et **garde-la dans ton gestionnaire de mots de passe**). Puis va sur `https://zolstrim.tondomaine.com/TON_ADMIN_URL`. La connexion se fait en **deux temps** : tu envoies d'abord l'identifiant et le mot de passe, la page te demande alors de choisir l'appareil, et tu envoies un second formulaire avec l'appareil et le code à 6 chiffres. Un code ne marche qu'une fois, et après un mauvais code il faut attendre quelques secondes.

Un administrateur sans appareil ne peut pas entrer : si tu crées un autre administrateur, lance `addtotp` pour lui. Pour changer de téléphone : `addtotp TON_IDENTIFIANT --replace`.

## 7. Saisir tes premières données (dans l'admin)

1. **Services** : Crunchyroll. **Plans** : Mega Fan (2,49 $, 4 écrans, 5 profils).
2. **Comptes** : e-mail du compte et mot de passe (chiffré dès l'enregistrement, jamais réaffiché), puis les **profils** du compte.
3. Crée l'**utilisateur Django** de chaque client (identifiant = son numéro WhatsApp, mot de passe provisoire), puis le **client** lié à cet utilisateur.
4. **Abonnements** : crée-les depuis l'admin (le profil devient occupé automatiquement).
5. Après chaque compte, fais un **contrôle des appareils** (liste des comptes, colonne « Appareils »).

## 8. Brancher les paiements (sandbox d'abord)

Les paiements sont aiguillés **par opérateur** grâce à `PAYMENT_ROUTING` dans `.env` (par défaut `mtn=fapshi,orange=saspay`) : MTN MoMo passe par **Fapshi** (le client valide sur son téléphone), Orange Money par **SasPay** (le client est redirigé vers la page de paiement). Pour changer le fournisseur d'un opérateur, ou en retirer un, modifie cette ligne puis `docker compose up -d`.

**SasPay** (documentation : https://docs.saspay.me)
1. Crée ton compte marchand et termine la vérification (KYC) : décris ton activité exactement telle qu'elle est.
2. Clé de test `sk_test_…` → `SASPAY_API_KEY`.
3. Dans le tableau de bord, crée un webhook : adresse `https://zolstrim.tondomaine.com/webhooks/saspay/`, événements `transaction.success`, `transaction.failed` et `transaction.cancelled`. Le **signing secret** n'est affiché qu'une fois : copie-le tout de suite dans `SASPAY_WEBHOOK_SECRET`.

**Fapshi**
1. Crée un service ; ses clés → `FAPSHI_API_USER` et `FAPSHI_API_KEY` (une clé qui commence par `FAK_TEST_` utilise automatiquement la sandbox).
2. Renseigne l'adresse de webhook `https://zolstrim.tondomaine.com/webhooks/fapshi/` dans les paramètres du service.
3. `FAPSHI_FEE_PERCENT` : le pourcentage de frais affiché dans ton tableau de bord. Le prix est majoré d'autant pour que le client les paie (0 = aucune majoration). SasPay, lui, ajoute ses frais tout seul.

Puis `docker compose up -d`.

**Comment un paiement est validé.** Jamais sur la seule foi d'un webhook (Fapshi ne signe même pas les siens) : avant de prolonger l'abonnement, le serveur interroge l'API du fournisseur. Si un webhook se perd, la page du client déclenche la même vérification pendant qu'il attend.

**Test.** Fais un paiement Orange et un paiement MTN avec les numéros de test de chaque sandbox (voir leur documentation), puis contrôle dans l'admin :
- **Payments** : `provider` correct, `status` = success, montant net et frais ;
- **Webhook events** : une ligne traitée (`processed` coché) ;
- l'abonnement : l'échéance a avancé d'un mois.

**À confirmer pendant ce premier test (je n'ai pas pu le vérifier) :**
- SasPay : l'adresse d'initiation du paiement. Leur documentation donne `/payments/softpay/` sur la page du paiement et `/payments/softpay/initialize/` dans l'introduction ; le code utilise la première. Les réponses peuvent être « à plat » ou dans une enveloppe `data` : les deux sont lues.
- Fapshi : les adresses `/direct-pay` et `/payment-status/<id>` et les en-têtes `apiuser` / `apikey`. Ils viennent de leur SDK et de ma connaissance de leur API, pas d'une page de documentation lue ici.
- La façon dont chaque sandbox simule une validation ou un refus.

## 9. Passer en production

- [ ] Paiement de test sandbox réussi de bout en bout, **pour Orange et pour MTN**
- [ ] Clés **live** de SasPay et de Fapshi dans `.env`, webhooks recréés en production (SasPay donne alors un **nouveau** signing secret), puis `docker compose up -d`
- [ ] `DJANGO_HSTS_SECONDS=31536000` dans `.env`, une fois sûr que tout marche en HTTPS
- [ ] Sauvegarde automatique en place **et restauration testée** (section 10)
- [ ] Sonde de disponibilité gratuite (UptimeRobot ou équivalent) sur `https://zolstrim.tondomaine.com/healthz`
- [ ] Clé `FERNET_KEYS`, mot de passe de la base et clé de secours 2FA enregistrés dans ton gestionnaire de mots de passe
- [ ] Règles d'utilisation acceptées par chaque client (date saisie dans sa fiche)

## 10. Sauvegardes

```bash
chmod +x backup.sh && ./backup.sh        # essai
crontab -e                               # puis ajoute la ligne :
0 3 * * * /home/deploy/zolstrim/backup.sh >> /home/deploy/zolstrim/backups/backup.log 2>&1
```

Le script garde 14 jours de sauvegardes dans `backups/`. **Copie-les aussi ailleurs** (autre serveur ou stockage externe, avec `rclone` ou `scp`), sinon la perte du serveur emporte tout.

**Restauration** (à essayer une fois à blanc) :

```bash
docker compose stop web
docker compose exec db psql -U $POSTGRES_USER -d postgres -c "DROP DATABASE $POSTGRES_DB;" -c "CREATE DATABASE $POSTGRES_DB OWNER $POSTGRES_USER;"
gunzip -c backups/zolstrim-AAAA-MM-JJ-HHMM.sql.gz | docker compose exec -T db psql -U $POSTGRES_USER -d $POSTGRES_DB
docker compose start web
```

(Remplace les variables par leurs valeurs ou fais d'abord `set -a; source .env; set +a`.) Une base restaurée n'est lisible qu'avec **la même `FERNET_KEYS`** : sans elle, les mots de passe de comptes sont perdus.

## 11. Changer la clé de chiffrement

À faire si tu penses qu'elle a fuité, ou par précaution une fois par an :

1. Génère une nouvelle clé, mets-la **devant** l'ancienne dans `.env` : `FERNET_KEYS=NOUVELLE,ANCIENNE`, et augmente `FERNET_KEY_VERSION`.
2. `docker compose up -d` puis `docker compose exec web python manage.py rotate_fernet`
3. Retire l'ancienne clé de `.env`, `docker compose up -d`. Garde l'ancienne dans ton gestionnaire pour les anciennes sauvegardes.

## 12. Mises à jour

```bash
git pull
docker compose up -d --build      # applique aussi les nouvelles migrations
```

Si tu as modifié les modèles, génère la migration sur ton ordinateur et envoie-la avec le code (section 0).

## 13. Dépannage

| Symptôme | Cause probable |
|---|---|
| Le site ne répond pas, `docker compose logs caddy` parle de certificat | Le DNS ne pointe pas encore vers le serveur, ou les ports 80/443 sont fermés |
| Erreur 400 « Bad Request » | `DOMAIN` ne correspond pas au nom utilisé dans le navigateur |
| Erreur 502 de Caddy | Le conteneur `web` n'a pas démarré : `docker compose logs web` |
| `web` s'arrête avec « Variable d'environnement manquante » | Une valeur de `.env` est vide |
| Erreur « Missing staticfiles manifest » | L'image n'a pas été reconstruite : `docker compose up -d --build` |
| Erreur 403 CSRF dans l'admin | `DJANGO_CSRF_TRUSTED_ORIGINS` ou `DOMAIN` incorrect |
| Les clients voient « Trop de tentatives » | Limite de 10 connexions par minute et par adresse : attendre une minute |
| Webhook non traité | Voir la table « Webhook events » dans l'admin (colonne erreur) |
| Un paiement reste « pending » | Le client n'a pas validé sur son téléphone, ou le fournisseur n'a pas encore confirmé : la vérification se refait à chaque consultation du client et à chaque webhook |
| Paiement en échec avec la note « Montant insuffisant » | Le client a payé moins que demandé (souvent `FAPSHI_FEE_PERCENT` mal renseigné) : à régler à la main, la note indique les montants |
| Plus de place sur le disque | `docker system prune` et suppression des anciennes sauvegardes |

Journaux utiles : `docker compose logs --tail=100 web`, `docker compose logs --tail=100 caddy`.

## 14. Limites à connaître

Un seul serveur, sans redondance : une panne coupe le service jusqu'à sa réparation. C'est acceptable pour démarrer, mais ça justifie la sauvegarde hors serveur et la sonde de disponibilité.
