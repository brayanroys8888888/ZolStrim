# Déployer zolstrim sur Vercel

## À savoir avant de commencer

1. **Vercel prend officiellement en charge Django** (détection automatique de `manage.py`, collecte des fichiers statiques, variables d'environnement). C'est donc faisable.
2. **Le plan gratuit (Hobby) est réservé à un usage personnel et non commercial.** Ton site encaisse des paiements : il te faut le plan **Pro** (20 $ par utilisateur et par mois d'après la page des tarifs de Vercel au moment où j'écris : vérifie le prix actuel).
3. **Vercel n'héberge pas de base de données** : on utilise **Neon (PostgreSQL)**, ajouté depuis la Marketplace de Vercel et facturé avec lui. Il existe une offre gratuite, avec des limites : vérifie qu'elle te suffit et qu'elle convient à un usage commercial.
4. **Vercel exécute ton application comme une fonction sans état** : pas de disque durable, pas de processus qui tourne en continu, connexions à la base passant par un pooler. Ton code n'écrit nulle part sur le disque et la base est le seul état, donc il est compatible, mais le comportement diffère d'un serveur classique (premier chargement parfois plus lent après une période d'inactivité).

**Comparé au serveur (VPS + Docker, `DEPLOY.md`)** : Vercel demande moins d'administration (pas de serveur à mettre à jour, HTTPS et déploiements automatiques) mais coûte plus cher chaque mois et te laisse moins de contrôle. Les deux fonctionnent avec le même code.

## Ce qui a été testé, et ce qui ne l'a pas été

**Testé** : les réglages de production avec une adresse de base « pooler » ; les 108 scénarios automatiques (paiements, API, admin, contrôle des appareils) derrière **PgBouncer en mode transaction avec seulement 2 connexions serveur**, pour reproduire ce que fait Neon (aucun échec) ; la politique de sécurité du contenu (CSP) envoyée par Django, dans un vrai navigateur, sans violation ; `vercel.json` (JSON valide).

**Non testé** : le déploiement lui-même (je n'ai pas accès à ton compte Vercel), Neon réel, la collecte des fichiers statiques par Vercel, et les vrais appels à SasPay et Fapshi. Lis les journaux de build au premier déploiement.

**Une précaution plutôt qu'un correctif prouvé** : sur Vercel, `settings.py` désactive les connexions persistantes, les curseurs côté serveur et les requêtes préparées. Mes tests passent aussi sans ce mode : je n'ai donc pas réussi à provoquer la panne qu'il prévient, mais c'est la configuration recommandée avec un pooler.

---

## 1. Préparer le code (sur ton ordinateur)

1. Dans ton projet, mets à jour : `zolstrim/settings.py`, `core/middleware.py` (nouveau), `Caddyfile`, `.gitignore`, et ajoute `vercel.json` et `.python-version`.
2. **`manage.py` doit être à la racine du dépôt Git.** Si tu envoies le dossier parent (celui qui contient `.env` et le dossier `zolstrim/`), choisis plutôt le dossier qui contient `manage.py` comme racine du dépôt, ou renseigne ce dossier dans « Root Directory » du projet Vercel et préfixe la clé de `functions` dans `vercel.json` par ce dossier.
3. Les migrations doivent être dans le dépôt (`python manage.py makemigrations core`, voir `DEPLOY.md` section 0).
4. Envoie le tout sur un dépôt GitHub **privé**. Vérifie que `.env` n'est pas dedans.

## 2. Créer le projet Vercel

1. Compte Vercel, passe au plan **Pro**.
2. *Add New → Project*, importe ton dépôt. Vercel reconnaît Django tout seul (Python 3.12, `requirements.txt`).
3. **Avant de cliquer sur Deploy**, ouvre « Environment Variables » et ajoute :

| Variable | Valeur |
|---|---|
| `DJANGO_SECRET_KEY` | `openssl rand -hex 32` |
| `FERNET_KEYS` | `openssl rand -base64 32 \| tr '+/' '-_'` (**sauvegarde-la hors Vercel**) |
| `FERNET_KEY_VERSION` | `1` |
| `PAYMENT_ROUTING` | `mtn=fapshi,orange=saspay` |
| `SASPAY_API_KEY` | clé `sk_test_…` (sandbox) |
| `SASPAY_WEBHOOK_SECRET` | signing secret du webhook SasPay |
| `FAPSHI_API_USER`, `FAPSHI_API_KEY` | clés **sandbox** de ton service Fapshi |
| `FAPSHI_FEE_PERCENT` | frais Fapshi en % (ou `0`) |
| `ADMIN_URL` | une adresse inventée, avec `/` final : `gestion-k8x2q/` |
| `DJANGO_ALLOWED_HOSTS` | `zolstrim.tondomaine.com,TON-PROJET.vercel.app` |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://zolstrim.tondomaine.com,https://TON-PROJET.vercel.app` |
| `PAYMENT_RETURN_URL` | `https://zolstrim.tondomaine.com/?paiement=retour` |
| `DJANGO_HSTS_SECONDS` | `3600` |

Applique-les aux environnements **Production et Preview** : au build, Vercel exécute `manage.py`, et mes réglages refusent de démarrer si une variable obligatoire manque. Si Vercel propose de marquer des valeurs comme *Sensitive* (clés, secret, Hash Key), fais-le.

4. Ne mets **jamais** `DJANGO_DEBUG` sur Vercel.
5. Lance le premier déploiement. Le site peut afficher une erreur tant que la base n'est pas branchée : c'est normal.

## 3. Brancher la base de données (Neon)

1. Dans le projet : *Storage* → Marketplace → **Neon (Postgres)** → crée la base.
2. Choisis une région proche de la fonction : `vercel.json` place la fonction à **Francfort (`fra1`)**, prends donc **AWS Europe (Francfort)** chez Neon. Si ta région Neon diffère, change `regions` dans `vercel.json` pour la plus proche.
3. Vercel ajoute automatiquement `DATABASE_URL` (adresse **avec pooler**, utilisée par le site) et `DATABASE_URL_UNPOOLED` (connexion directe, pour les migrations).

## 4. Créer les tables et ton administrateur (depuis ton ordinateur)

Les commandes se lancent sur ton ordinateur, contre la base de production. Fais attention : tu travailles sur les vraies données.

```bash
npm i -g vercel && vercel login && vercel link
vercel env pull .env.production.local --environment=production
set -a; source .env.production.local; set +a
export DATABASE_URL="$DATABASE_URL_UNPOOLED"      # connexion directe pour les migrations

python manage.py migrate
python manage.py createcachetable
python manage.py createsuperuser
python manage.py addtotp TON_IDENTIFIANT          # QR code de la double authentification
```

Ne commite jamais `.env.production.local` (le `.gitignore` fourni l'exclut). Puis relance un déploiement (*Deployments → Redeploy*), ou pousse un commit.

## 5. Le nom de domaine

*Settings → Domains* : ajoute `zolstrim.tondomaine.com` et crée l'enregistrement DNS que Vercel indique. Vérifie que `DJANGO_ALLOWED_HOSTS`, `DJANGO_CSRF_TRUSTED_ORIGINS` et `PAYMENT_RETURN_URL` contiennent bien ce domaine, puis redéploie.

## 6. Vérifier que tout marche

- `https://zolstrim.tondomaine.com/healthz` répond `{"status": "ok"}`.
- Le portail s'affiche avec ses styles (sinon, regarde le journal de build : la collecte des statiques).
- L'admin est à `https://zolstrim.tondomaine.com/TON_ADMIN_URL` (connexion en deux temps avec le code à 6 chiffres, voir `DEPLOY.md` section 6).
- Fais une fausse connexion client erronée, puis ouvre dans l'admin **Auth events** : l'adresse IP enregistrée doit être celle de ton téléphone ou de ton ordinateur, pas celle de Vercel. Si c'est une adresse de Vercel, dis-le-moi : je corrigerai la lecture de `X-Forwarded-For`.

## 7. Les paiements (SasPay et Fapshi)

Suis la section 8 de `DEPLOY.md` (webhooks `https://zolstrim.tondomaine.com/webhooks/saspay/` et `/webhooks/fapshi/`, paiements de test sandbox, lecture des tables « Payments » et « Webhook events »). Particularité Vercel : vérifie que la **protection des déploiements** de Vercel ne bloque pas ton domaine de production, sinon les fournisseurs recevront une page de connexion Vercel au lieu de ton site.

## 8. Sauvegardes

Neon conserve un historique de la base, dont la durée dépend de ton offre : **vérifie-la**. Ne t'y fie pas seul. Depuis ton ordinateur (`sudo apt install postgresql-client`), par exemple chaque semaine :

```bash
set -a; source .env.production.local; set +a
pg_dump "$DATABASE_URL_UNPOOLED" | gzip > zolstrim-$(date +%F).sql.gz
```

Garde ces fichiers à un autre endroit que ton ordinateur. Rappel : ils ne sont lisibles qu'avec la même clé `FERNET_KEYS`, à garder dans un gestionnaire de mots de passe.

## 9. Passer en production

Mêmes étapes que `DEPLOY.md` section 9 : paiements de test sandbox réussis (Orange et MTN), clés **live** de SasPay et Fapshi dans les variables Vercel, `DJANGO_HSTS_SECONDS=31536000` une fois HTTPS validé, sonde de disponibilité sur `/healthz`. Les journaux de Vercel ne sont conservés que peu de temps sur le plan Pro : c'est pourquoi les événements importants (webhooks, connexions, actions de l'admin) sont écrits dans **ta base**.

## 10. Mises à jour

Chaque `git push` sur la branche principale redéploie. Après un changement de modèles : génère la migration sur ton ordinateur, pousse-la, puis lance `python manage.py migrate` (section 4) **avant ou juste après** le déploiement.

## 11. Dépannage

| Symptôme | Cause probable |
|---|---|
| Le build échoue avec « Variable d'environnement manquante » | Une variable n'est pas définie pour cet environnement (Production **et** Preview) |
| Erreur 400 « Bad Request » | Le domaine utilisé n'est pas dans `DJANGO_ALLOWED_HOSTS` |
| Erreur 403 CSRF dans l'admin | `DJANGO_CSRF_TRUSTED_ORIGINS` incomplet |
| Erreur 500 « relation … does not exist » | Les migrations n'ont pas été appliquées à cette base (section 4) |
| « too many connections » | L'adresse utilisée n'est pas celle avec pooler (`DATABASE_URL`) |
| Page sans styles | Les fichiers statiques n'ont pas été collectés : journal de build, et `STATIC_ROOT` doit rester défini |
| Premier chargement lent après une pause | Démarrage à froid de la fonction ou de la base Neon (offre gratuite) |
| Un webhook n'arrive pas | Protection des déploiements, ou mauvaise adresse dans le tableau de bord du fournisseur |
