import logging

import requests

from .base import ProviderError

logger = logging.getLogger(__name__)


def call(method: str, url: str, *, headers=None, json=None, timeout: int = 15):
    """Appel HTTP vers un fournisseur : renvoie (code HTTP, corps JSON ou {}). Ne journalise ni corps ni secrets."""
    try:
        response = requests.request(method, url, headers=headers, json=json, timeout=timeout)
    except requests.RequestException as exc:
        logger.warning("Fournisseur de paiement injoignable : %s %s (%s)", method, url, type(exc).__name__)
        raise ProviderError("Le service de paiement est injoignable.") from exc
    try:
        body = response.json()
    except ValueError:
        body = {}
    if not isinstance(body, dict):
        body = {}
    return response.status_code, body
