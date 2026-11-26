"""SasPay (https://docs.saspay.me). Orange Money : le client est redirige vers la page hebergee ;
MTN : pousse sur le telephone si le reseau le permet (on teste toujours `checkout_url`).

Les frais sont ajoutes au montant paye par le client (fee_charge_mode = ADD_ON) : nous recevons le prix net.
"""
import hashlib
import hmac
import logging
import time

from django.conf import settings

from .base import Initiated, Provider, ProviderError, Status, to_int
from .http import call

logger = logging.getLogger(__name__)

NETWORKS = {"mtn": "mtn_cm", "orange": "orange_cm"}
TOLERANCE_SECONDS = 300


def verify_webhook(raw_body: bytes, signature: str | None, timestamp: str | None) -> bool:
    """Signature HMAC-SHA256 de "<horodatage>.<corps brut>" + horodatage a moins de 5 minutes."""
    secret = settings.SASPAY_WEBHOOK_SECRET
    if not (secret and signature and timestamp):
        return False
    try:
        if abs(time.time() - int(timestamp)) > TOLERANCE_SECONDS:
            return False
    except ValueError:
        return False
    expected = hmac.new(secret.encode(), timestamp.encode() + b"." + raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def _data(body: dict) -> dict:
    """La doc annonce une enveloppe {success, data, code}, ses exemples montrent des corps plats : on lit les deux."""
    inner = body.get("data")
    return inner if isinstance(inner, dict) else body


def _error_code(body: dict) -> str:
    error = body.get("error")
    if isinstance(error, dict):
        return str(error.get("code") or error.get("message") or "")[:80]
    return str(body.get("code") or body.get("message") or "")[:80]


class SasPay(Provider):
    name = "saspay"

    def _headers(self, idempotency_key=None):
        headers = {"Authorization": f"Bearer {settings.SASPAY_API_KEY}", "Content-Type": "application/json"}
        if idempotency_key:
            headers["Idempotency-Key"] = str(idempotency_key)
        return headers

    def initiate(self, *, payment, client, operator, phone, amount_charge, return_url):
        first, _, last = client.full_name.strip().partition(" ")
        payload = {
            "amount": f"{amount_charge}.00", "currency": "XAF", "country": "CM",
            "description": "Abonnement zolstrim", "network": NETWORKS[operator],
            "fee_charge_mode": "ADD_ON", "return_url": return_url,
            "customer": {
                "email": client.email or f"{client.whatsapp}@{settings.PAYMENT_FALLBACK_EMAIL_DOMAIN}",
                "first_name": first or "Client", "last_name": last.strip() or first or "zolstrim",
                "phone": f"+237{phone}",
            },
            "metadata": {"payment_id": payment.pk, "subscription_id": payment.subscription_id},
        }
        status, body = call("POST", f"{settings.SASPAY_BASE_URL}/payments/softpay/",
                            headers=self._headers(payment.idempotency_key), json=payload)
        data = _data(body)
        if status not in (200, 201) or not data.get("id"):
            logger.warning("SasPay : initiation refusee (HTTP %s, %s)", status, _error_code(body))
            raise ProviderError("Le paiement n'a pas pu demarrer. Reessaie dans un instant.")
        if data.get("checkout_url"):   # Orange Money : paiement sur la page hebergee
            return Initiated(str(data["id"]), "redirect", url=data["checkout_url"])
        return Initiated(str(data["id"]), "push",
                         instructions="Valide la demande de paiement sur ton telephone (code secret).")

    def fetch_status(self, provider_reference):
        status, body = call("GET", f"{settings.SASPAY_BASE_URL}/payments/{provider_reference}/verify/",
                            headers=self._headers())
        if status != 200:
            logger.warning("SasPay : verification impossible (HTTP %s, %s)", status, _error_code(body))
            raise ProviderError("Verification impossible pour le moment.")
        data = _data(body)
        raw_state = str(data.get("status", "")).upper()
        state = "success" if raw_state == "SUCCESS" else "failed" if raw_state in ("FAILED", "CANCELLED") else "pending"
        return Status(state, net=to_int(data.get("net_amount")), charged=to_int(data.get("debited_amount")), raw=data)
