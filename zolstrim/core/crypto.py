"""Chiffrement des mots de passe de comptes (Fernet / MultiFernet).

settings.py doit definir :
    FERNET_KEYS = os.environ["FERNET_KEYS"].split(",")   # la cle la plus recente en premier
    FERNET_KEY_VERSION = 1                               # a incrementer a chaque nouvelle cle
"""
from cryptography.fernet import Fernet, MultiFernet
from django.conf import settings


def _fernet() -> MultiFernet:
    return MultiFernet([Fernet(k.strip()) for k in settings.FERNET_KEYS])


def encrypt(text: str) -> str:
    return _fernet().encrypt(text.encode()).decode()


def decrypt(token: str) -> str:
    return _fernet().decrypt(token.encode()).decode()


def rotate_token(token: str) -> str:
    """Rechiffre un jeton avec la cle la plus recente."""
    return _fernet().rotate(token.encode()).decode()
