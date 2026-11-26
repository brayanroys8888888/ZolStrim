# Tester zolstrim en local (sans Docker)

Tout tourne avec SQLite, de **faux** SasPay et Fapshi, et sans compte ni clé. Ce n'est pas un test des vrais fournisseurs : pour cela, il faut leurs sandbox (voir `DEPLOY.md`, section 8).

## 1. Préparer

```bash
cd ton-projet                       # le dossier qui contient manage.py
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
```

Crée un fichier `.env` à côté de `manage.py` (ou dans le dossier au-dessus) :

```
DJANGO_DEBUG=1
SASPAY_API_KEY=sk_test_fake
SASPAY_WEBHOOK_SECRET=whsec_test_secret
FAPSHI_API_USER=user_fake
FAPSHI_API_KEY=FAK_TEST_fake
SASPAY_BASE_URL=http://127.0.0.1:8899/saspay
FAPSHI_BASE_URL=http://127.0.0.1:8899/fapshi
```

```bash
python manage.py makemigrations core
python manage.py migrate
python manage.py seed_demo          # administrateur + 2 clients de démonstration
```

Si `makemigrations` pose des questions ou `migrate` échoue à cause d'anciens essais, et seulement si tu n'as rien à garder en local : supprime `db.sqlite3` et les fichiers `0*.py` de `core/migrations/`, puis recommence.

## 2. Lancer (deux terminaux)

```bash
python manage.py fake_providers     # terminal 1 : faux SasPay + Fapshi sur le port 8899
python manage.py runserver          # terminal 2 : le site sur http://127.0.0.1:8000
```

## 3. Ce qu'il faut essayer

- **Portail** : `http://127.0.0.1:8000/`, connexion `670000001` / `clientpw1` (Alice). « Voir mes identifiants » doit afficher `MotDePasse-Demo-1`.
- **Admin** : `http://127.0.0.1:8000/admin/`, `admin` / `admin12345` (la double authentification est désactivée en développement).
- **Paiement MTN (attente sur le téléphone)** : dans le portail, « Payer », choisis MTN et entre `677123456`. Le faux Fapshi attend ; pour simuler la validation du client :
  `curl -X POST localhost:8899/control/latest -d '{"state":"SUCCESSFUL","charged":900}'`
  Le portail passe tout seul à « Paiement confirmé », l'échéance avance d'un mois.
- **Paiement Orange (redirection)** : choisis Orange. Le portail te redirige vers une adresse fictive (la page n'existe pas : normal). Reviens sur `http://127.0.0.1:8000/?paiement=retour`, puis simule la réussite :
  `curl -X POST localhost:8899/control/latest -d '{"state":"SUCCESS","net":"900.00","charged":"963.00"}'`
- **Échec** : même chose avec `'{"state":"FAILED"}'` : le portail rouvre le formulaire.
- **Webhook SasPay signé** (après un paiement Orange, avec son numéro dans l'admin, table Payments) :
  `python manage.py simulate_payment NUMERO`
  Sans `--bad-signature`, la réponse est 200 ; avec, c'est 403. Le paiement ne passe à « success » que si le faux SasPay dit « SUCCESS » (le serveur vérifie toujours auprès de l'API, jamais sur le seul webhook).
- **Double demande** : deux paiements d'affilée pour le même abonnement sont refusés pendant 2 minutes.
- **Limite de tentatives** : onze mauvais mots de passe d'affilée sur la page de connexion affichent « Trop de tentatives ».

## 4. Ce que ce test ne couvre pas

Les vrais serveurs de SasPay et de Fapshi, le HTTPS, la double authentification de l'admin, les en-têtes de sécurité de production et la base PostgreSQL. Ils se vérifient avec `DEPLOY.md` (et `DEPLOY_VERCEL.md` si tu choisis Vercel).
