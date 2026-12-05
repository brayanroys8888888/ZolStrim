"""NotchPay (https://developer.notchpay.co). Paiement par redirection vers la page hebergee."""
import logging

from django.conf import settings

from .base import Initiated, Provider, ProviderError, Status, to_int
from .http import call

logger = logging.getLogger(__name__)

API_URL = "https://api.notchpay.co/payments"


class NotchPay(Provider):
    name = "notchpay"

    def _headers(self):
        return {
            "Authorization": settings.NOTCHPAY_PUBLIC_KEY,
            "Content-Type": "application/json",
            "Accept": "application/json",
        }

    def initiate(self, *, payment, client, operator, phone, amount_charge, return_url):
        if not settings.NOTCHPAY_PUBLIC_KEY:
            raise ProviderError("NotchPay n'est pas encore configure (NOTCHPAY_PUBLIC_KEY manquante).")
        ref = f"pay-{payment.pk}"
        email = client.email or f"client-{client.pk}@{settings.PAYMENT_FALLBACK_EMAIL_DOMAIN}"
        payload = {
            "amount": amount_charge,
            "currency": "XAF",
            "reference": ref,
            "email": email,
            "phone": f"+237{phone}",
            "description": "Abonnement zolstrim",
            "callback": return_url,
        }
        status, body = call("POST", API_URL, headers=self._headers(), json=payload)
        tx = body.get("transaction") if isinstance(body.get("transaction"), dict) else body
        auth_url = body.get("authorization_url") or tx.get("authorization_url") or ""
        prov_ref = tx.get("reference") or ref
        if status not in (200, 201) or not prov_ref:
            logger.warning("NotchPay : initiation refusee (HTTP %s)", status)
            raise ProviderError("Le paiement n'a pas pu demarrer. Reessaie dans un instant.")

        channel = "cm.mtn" if operator == "mtn" else "cm.orange"
        charge_status, charge_body = call(
            "PUT",
            f"{API_URL}/{prov_ref}",
            headers=self._headers(),
            json={"channel": channel, "data": {"phone": f"+237{phone}"}},
        )
        if charge_status in (200, 201, 202):
            return Initiated(
                str(prov_ref),
                "push",
                charged=amount_charge,
                instructions="Valide la demande de paiement sur ton telephone (code secret).",
            )
        logger.warning("NotchPay : charge directe refusee (HTTP %s, %s)", charge_status, charge_body)
        err_msg = ""
        if isinstance(charge_body, dict):
            err_msg = str(charge_body.get("message") or "").strip()
        raise ProviderError(
            err_msg or "Le paiement direct n'a pas pu demarrer. Verifie ton numero et reessaie."
        )

    def fetch_status(self, provider_reference: str) -> Status:
        if not settings.NOTCHPAY_PUBLIC_KEY:
            return Status("pending")
        status, body = call("GET", f"{API_URL}/{provider_reference}", headers=self._headers())
        if status != 200:
            return Status("pending", raw=body)
        tx = body.get("transaction") if isinstance(body.get("transaction"), dict) else body
        raw_state = str(tx.get("status", "")).lower()
        if raw_state in ("complete", "completed", "success", "paid"):
            return Status("success", net=to_int(tx.get("amount")), charged=to_int(tx.get("amount")), raw=body)
        if raw_state in ("failed", "cancelled", "canceled", "expired", "rejected"):
            return Status("failed", raw=body)
        return Status("pending", raw=body)
