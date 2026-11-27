"""Reglages de zolstrim.

Tout ce qui varie selon la machine vient de l'environnement (fichier .env). En production
(DJANGO_DEBUG absent ou faux), une variable obligatoire manquante arrete le demarrage :
mieux vaut un echec visible qu'un site qui tourne avec une cle de test.
"""
import base64
import os
from pathlib import Path

import dj_database_url
from cryptography.fernet import Fernet
from django.core.exceptions import ImproperlyConfigured

BASE_DIR = Path(__file__).resolve().parent.parent


def _load_dotenv():
    """Lit un fichier de configuration (KEY=VALEUR) pour le developpement local. Cherche `.env.local`
    puis `.env` (un FICHIER : un dossier portant ce nom, comme un environnement virtuel, est ignore),
    a cote de manage.py puis dans le dossier au-dessus. Les variables deja definies (Docker, serveur)
    gagnent toujours. Aucune dependance : le format est volontairement simple."""
    for name in (".env.local", ".env"):
        for folder in (BASE_DIR, BASE_DIR.parent):
            candidate = folder / name
            if not candidate.is_file():
                continue
            for line in candidate.read_text(encoding="utf-8-sig").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip("'\""))
            return


_load_dotenv()


def env(name, default=None, required=False):
    value = os.environ.get(name, default)
    if required and not value:
        raise ImproperlyConfigured(
            f"Variable d'environnement manquante : {name}. En developpement local, cree un fichier "
            f"`.env.local` a cote de manage.py contenant la ligne DJANGO_DEBUG=1 (voir LOCAL.md).")
    return value


def env_bool(name, default=False):
    return str(os.environ.get(name, default)).strip().lower() in {"1", "true", "yes", "on"}


def env_list(name, default=""):
    return [item.strip() for item in env(name, default).split(",") if item.strip()]


DEBUG = env_bool("DJANGO_DEBUG", False)

SECRET_KEY = env("DJANGO_SECRET_KEY", "cle-de-developpement-non-securisee" if DEBUG else None, required=not DEBUG)
ALLOWED_HOSTS = env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
CSRF_TRUSTED_ORIGINS = env_list("DJANGO_CSRF_TRUSTED_ORIGINS")
_RENDER_HOST = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if _RENDER_HOST:
    if _RENDER_HOST not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(_RENDER_HOST)
    _render_origin = f"https://{_RENDER_HOST}"
    if _render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(_render_origin)

# ------------------------------------------------------------------ Applications
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_otp",
    "django_otp.plugins.otp_totp",
    "rest_framework",
    "rest_framework.authtoken",
    "core",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django_otp.middleware.OTPMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "core.middleware.PortalCSPMiddleware",
]

ROOT_URLCONF = "zolstrim.urls"
WSGI_APPLICATION = "zolstrim.wsgi.application"

TEMPLATES = [{
    "BACKEND": "django.template.backends.django.DjangoTemplates",
    "DIRS": [],
    "APP_DIRS": True,
    "OPTIONS": {"context_processors": [
        "django.template.context_processors.request",
        "django.contrib.auth.context_processors.auth",
        "django.contrib.messages.context_processors.messages",
    ]},
}]

# ---------------------------------------------------------------- Base de donnees
# Sur Vercel (serveur sans etat), chaque requete peut ouvrir sa propre connexion : la base doit etre
# jointe par un "pooler" (Neon : adresse avec -pooler ; PgBouncer...). Dans ce mode on ne garde pas
# de connexion ouverte et on desactive ce qui suppose une session stable (curseurs et requetes
# preparees cote serveur).
ON_VERCEL = env_bool("VERCEL", False)
DATABASE_POOLED = env_bool("DATABASE_POOLED", ON_VERCEL)

_database = dj_database_url.config(
    env="DATABASE_URL", default=f"sqlite:///{BASE_DIR / 'db.sqlite3'}",
    conn_max_age=0 if DATABASE_POOLED else 60, conn_health_checks=not DATABASE_POOLED)
if DATABASE_POOLED and _database.get("ENGINE") == "django.db.backends.postgresql":
    _database["DISABLE_SERVER_SIDE_CURSORS"] = True
    _database.setdefault("OPTIONS", {})["prepare_threshold"] = None
DATABASES = {"default": _database}
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# Le cache sert aux limites de tentatives (connexion, identifiants). Il doit etre partage entre
# les processus du serveur, d'ou la table en base (creee par `createcachetable`).
if DEBUG:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache"}}
else:
    CACHES = {"default": {"BACKEND": "django.core.cache.backends.db.DatabaseCache", "LOCATION": "django_cache"}}

# ------------------------------------------------------------ Mots de passe, langue
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 12}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]
LANGUAGE_CODE = "fr"
TIME_ZONE = "Africa/Douala"   # les echeances d'abonnement suivent l'heure du Cameroun
USE_I18N = True
USE_TZ = True

# --------------------------------------------------------------------- Fichiers statiques
STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
MEDIA_URL = "/media/"
MEDIA_ROOT = BASE_DIR / "media"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage" if DEBUG
                    else "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}

# ------------------------------------------------------------ Chiffrement (Fernet)
# Plusieurs cles separees par des virgules, la plus recente en premier (voir DEPLOY.md).
# PERDRE CES CLES = PERDRE TOUS LES MOTS DE PASSE DES COMPTES. Sauvegarde-les a part.
FERNET_KEYS = env_list("FERNET_KEYS",
                       base64.urlsafe_b64encode(b"0" * 32).decode() if DEBUG else "")
if not FERNET_KEYS:
    raise ImproperlyConfigured("Variable d'environnement manquante : FERNET_KEYS")
for _key in FERNET_KEYS:
    try:
        Fernet(_key)
    except Exception as exc:
        raise ImproperlyConfigured("FERNET_KEYS contient une cle invalide.") from exc
FERNET_KEY_VERSION = int(env("FERNET_KEY_VERSION", "1"))

# ------------------------------------------------------------------------- Paiements
# Quel fournisseur encaisse quel operateur : "operateur=fournisseur,..." (modifiable sans toucher au code).
def _parse_routing(value):
    routing = {}
    for item in value.split(","):
        if "=" in item:
            operator, _, provider = item.partition("=")
            routing[operator.strip().lower()] = provider.strip().lower()
    return routing


PAYMENT_ROUTING = _parse_routing(env("PAYMENT_ROUTING", "mtn=fapshi,orange=saspay"))
_PROVIDER_VARS = {
    "saspay": ("SASPAY_API_KEY", "SASPAY_WEBHOOK_SECRET"),
    "fapshi": ("FAPSHI_API_USER", "FAPSHI_API_KEY"),
    "notchpay": ("NOTCHPAY_PUBLIC_KEY", "NOTCHPAY_WEBHOOK_HASH"),
}
for _provider in set(PAYMENT_ROUTING.values()):
    if _provider not in _PROVIDER_VARS:
        raise ImproperlyConfigured(f"Fournisseur de paiement inconnu dans PAYMENT_ROUTING : {_provider}")
    for _name in _PROVIDER_VARS[_provider]:
        env(_name, "" if DEBUG else None, required=not DEBUG)

SASPAY_API_KEY = env("SASPAY_API_KEY", "")                   # sk_test_... (sandbox) ou sk_live_...
SASPAY_WEBHOOK_SECRET = env("SASPAY_WEBHOOK_SECRET", "")     # signing_secret, affiche une seule fois
SASPAY_BASE_URL = env("SASPAY_BASE_URL", "https://api.saspay.me/api/v1")
FAPSHI_API_USER = env("FAPSHI_API_USER", "")
FAPSHI_API_KEY = env("FAPSHI_API_KEY", "")                   # FAK_TEST_... = sandbox
FAPSHI_BASE_URL = env("FAPSHI_BASE_URL", "https://sandbox.fapshi.com" if FAPSHI_API_KEY.startswith("FAK_TEST_")
                      else "https://live.fapshi.com")
# Fapshi ne sait pas ajouter ses frais au montant paye : on majore nous-memes le prix du pourcentage
# affiche dans ton tableau de bord Fapshi (0 = pas de majoration).
FAPSHI_FEE_PERCENT = float(env("FAPSHI_FEE_PERCENT", "0"))
PAYMENT_RETURN_URL = env("PAYMENT_RETURN_URL", "http://localhost:8000/?paiement=retour")
PAYMENT_PENDING_SECONDS = int(env("PAYMENT_PENDING_SECONDS", "120"))   # delai avant de pouvoir relancer
PAYMENT_FALLBACK_EMAIL_DOMAIN = env("PAYMENT_FALLBACK_EMAIL_DOMAIN", "clients.zolstrim.invalid")

# Ancien fournisseur : seul son webhook existe encore (plus aucun nouveau paiement NotchPay n'est lance).
NOTCHPAY_PUBLIC_KEY = env("NOTCHPAY_PUBLIC_KEY", "")
NOTCHPAY_WEBHOOK_HASH = env("NOTCHPAY_WEBHOOK_HASH", "")
NOTCHPAY_CALLBACK_URL = env("NOTCHPAY_CALLBACK_URL", PAYMENT_RETURN_URL)

# ------------------------------------------------------------------ E-mails (API / SMTP)
EMAIL_API_PROVIDER = env("EMAIL_API_PROVIDER", "resend")        # resend, brevo, sendgrid ou smtp
EMAIL_API_KEY = env("EMAIL_API_KEY", "")                        # Cle API (ex. re_..., xkeysib-..., SG....)
EMAIL_API_URL = env("EMAIL_API_URL", "")                        # Optionnel : surcharge l'URL API
DEFAULT_FROM_EMAIL = env("DEFAULT_FROM_EMAIL", "zolstrim <noreply@zolstrim.com>")
EMAIL_HOST = env("EMAIL_HOST", "")
EMAIL_PORT = int(env("EMAIL_PORT", "587"))
EMAIL_USE_TLS = env_bool("EMAIL_USE_TLS", True)
EMAIL_HOST_USER = env("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = env("EMAIL_HOST_PASSWORD", "")

# ------------------------------------------------------------------------ API REST
BEHIND_PROXY = env_bool("BEHIND_PROXY", not DEBUG)   # Caddy devant Django
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": ["rest_framework.authentication.TokenAuthentication"],
    "DEFAULT_PERMISSION_CLASSES": ["rest_framework.permissions.IsAuthenticated"],
    "DEFAULT_THROTTLE_RATES": {
        "login": env("THROTTLE_LOGIN", "10/min"),
        "credentials": env("THROTTLE_CREDENTIALS", "30/hour"),
        "pay": env("THROTTLE_PAY", "10/hour"),
        "payment_status": env("THROTTLE_PAYMENT_STATUS", "90/min"),
    },
    "NUM_PROXIES": 1 if BEHIND_PROXY else None,
}

# ---------------------------------------------------------------------- Administration
ADMIN_URL = env("ADMIN_URL", "admin-xyz-zolstrim-2026/").lstrip("/")
if not ADMIN_URL.endswith("/"):
    ADMIN_URL += "/"
DASHBOARD_URL = env("DASHBOARD_URL", "admin-YZ-Dashboard-Zolstrim-2026/").lstrip("/")
if not DASHBOARD_URL.endswith("/"):
    DASHBOARD_URL += "/"
ADMIN_REQUIRE_2FA = env_bool("ADMIN_REQUIRE_2FA", not DEBUG)
OTP_TOTP_ISSUER = "zolstrim"
SESSION_COOKIE_AGE = 60 * 60 * 12                # 12 h

# ------------------------------------------------------------------------- Securite HTTP
if BEHIND_PROXY:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", not DEBUG)
SECURE_REDIRECT_EXEMPT = [r"^healthz$"]          # la sonde de sante tourne en HTTP, dans le reseau interne
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
# Commence bas : une fois que tout marche en HTTPS, passe a 31536000 (un an) dans le .env.
SECURE_HSTS_SECONDS = int(env("DJANGO_HSTS_SECONDS", "0" if DEBUG else "3600"))
SECURE_REFERRER_POLICY = "same-origin"
X_FRAME_OPTIONS = "DENY"

# -------------------------------------------------------------------------------- Journaux
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"std": {"format": "%(asctime)s %(levelname)s %(name)s %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "std"}},
    "root": {"handlers": ["console"], "level": env("DJANGO_LOG_LEVEL", "INFO")},
}
