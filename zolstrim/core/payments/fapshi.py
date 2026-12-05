"""Fapshi (https://fapshi.com). Paiement direct : le client recoit une demande sur son telephone.

Fapshi ne signe pas ses webhooks : on ne leur fait jamais confiance, on interroge toujours leur API.
Fapshi n'ajoute pas ses frais au montant : on majore le prix de FAPSHI_FEE_PERCENT pour que le client les paie.
"""
import logging
import math

from django.conf import settings

from .base import Initiated, Provider, ProviderError, Status, to_int
from .http import call

logger = logging.getLogger(__name__)

MEDIUMS = {"mtn": "mobile money", "orange": "orange money"}


class Fapshi(Provider):
    name = "fapshi"

    def _headers(self):
        return {"apiuser": settings.FAPSHI_API_USER, "apikey": settings.FAPSHI_API_KEY,
                "Content-Type": "application/json"}

    def charge_for(self, net):
        rate = settings.FAPSHI_FEE_PERCENT / 100
        return net if rate <= 0 else math.ceil(net / (1 - rate))

    def initiate(self, *, payment, client, operator, phone, amount_charge, return_url):
        payload = {"amount": amount_charge, "phone": phone, "medium": MEDIUMS[operator],
                   "name": client.full_name, "externalId": f"pay-{payment.pk}",
                   "message": "Abonnement zolstrim"}
        if client.email:
            payload["email"] = client.email
        status, body = call("POST", f"{settings.FAPSHI_BASE_URL}/direct-pay", headers=self._headers(), json=payload)
        if status not in (200, 201) or not body.get("transId"):
            logger.warning("Fapshi : initiation refusee (HTTP %s, %s)", status, body)
            err_msg = str(body.get("message") or "").strip() if isinstance(body, dict) else ""
            raise ProviderError(err_msg or "Le paiement n'a pas pu demarrer. Reessaie dans un instant.")
        return Initiated(str(body["transId"]), "push", charged=amount_charge,
                         instructions="Valide la demande de paiement sur ton telephone (code secret).")

    def fetch_status(self, provider_reference):
        status, body = call("GET", f"{settings.FAPSHI_BASE_URL}/payment-status/{provider_reference}",
                            headers=self._headers())
        if status != 200:
            logger.warning("Fapshi : verification impossible (HTTP %s)", status)
            raise ProviderError("Verification impossible pour le moment.")
        raw_state = str(body.get("status", "")).upper()
        state = ("success" if raw_state == "SUCCESSFUL" else "failed" if raw_state in ("FAILED", "EXPIRED")
                 else "pending")
        return Status(state, charged=to_int(body.get("amount")), raw=body)
