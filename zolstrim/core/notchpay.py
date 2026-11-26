"""Integration NotchPay : initialisation du paiement et webhook.

settings.py doit definir :
    NOTCHPAY_PUBLIC_KEY   = os.environ["NOTCHPAY_PUBLIC_KEY"]
    NOTCHPAY_WEBHOOK_HASH = os.environ["NOTCHPAY_WEBHOOK_HASH"]   # "Hash Key" du dashboard
                                                                  # (test_hash en sandbox, live_hash en production)
urls.py :
    path("webhooks/notchpay/", notchpay.notchpay_webhook)

Verifie dans la doc NotchPay : signature HMAC-SHA256 (hex) du corps BRUT, en-tete
x-notch-signature, evenements payment.complete / payment.failed / ..., enveloppe {type, data}.
A verifier avec un vrai paiement sandbox : les noms exacts des champs dans `data`
(voir _find_our_reference et _amounts) et l'URL d'initialisation.
"""
import hashlib
import hmac
import json
import logging
import re
import uuid

from django.conf import settings
from django.http import JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

from . import services
from .models import Subscription, WebhookEvent

logger = logging.getLogger(__name__)

API_URL = "https://api.notchpay.co/payments"
REFERENCE_RE = re.compile(r"^SUB(\d+)-[0-9a-f]{12}$")
SIGNATURE_HEADERS = (  # la doc cite plusieurs noms ; la signature doit de toute facon etre valide
    "HTTP_X_NOTCH_SIGNATURE", "HTTP_X_NOTCHPAY_SIGNATURE", "HTTP_NOTCHPAY_SIGNATURE",
)


def verify_signature(raw_body: bytes, signature: str | None, hash_key: str) -> bool:
    """HMAC-SHA256 du corps brut, compare en temps constant."""
    if not signature or not hash_key:
        return False
    expected = hmac.new(hash_key.encode(), raw_body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, signature.strip().lower())


def initialize_payment(subscription: Subscription, amount_fcfa: int, callback_url: str,
                       email: str | None = None) -> dict:
    """Cree un paiement chez NotchPay et renvoie {reference, authorization_url}.

    Non teste contre l'API reelle. La reference contient l'id de l'abonnement,
    ce qui permet de retrouver l'abonnement quand le webhook arrive.
    """
    import requests

    reference = f"SUB{subscription.pk}-{uuid.uuid4().hex[:12]}"
    payload = {
        "amount": amount_fcfa,
        "currency": "XAF",
        "reference": reference,
        "description": f"Abonnement {subscription.profile.account.service.name}",
        "callback": callback_url,
    }
    if email:
        payload["email"] = email
    resp = requests.post(API_URL, json=payload, timeout=15,
                         headers={"Authorization": settings.NOTCHPAY_PUBLIC_KEY})
    resp.raise_for_status()
    return {"reference": reference, "authorization_url": resp.json().get("authorization_url")}


# ------------------------------------------------------------------ Webhook

def _find_our_reference(data: dict) -> str:
    """Cherche NOTRE reference (SUB<id>-xxxx) dans data, y compris un sous-objet."""
    candidates = [data] + [v for v in data.values() if isinstance(v, dict)]
    for obj in candidates:
        for value in obj.values():
            if isinstance(value, str) and REFERENCE_RE.match(value):
                return value
    return ""


def _amounts(data: dict) -> tuple[int, int]:
    """(montant, frais) en FCFA. Hypothese a confirmer en sandbox : `amount` = montant
    recu pour l'abonnement, `fee` = frais de l'agregateur."""
    obj = data.get("transaction") if isinstance(data.get("transaction"), dict) else data
    return int(float(obj.get("amount") or 0)), int(float(obj.get("fee") or 0))


@csrf_exempt
@require_POST
def notchpay_webhook(request):
    raw = request.body
    signature = next((request.META[h] for h in SIGNATURE_HEADERS if h in request.META), None)
    if not verify_signature(raw, signature, settings.NOTCHPAY_WEBHOOK_HASH):
        logger.warning("Webhook NotchPay rejete : signature invalide")
        return JsonResponse({"error": "Invalid signature"}, status=403)

    try:
        event = json.loads(raw)
        if not isinstance(event, dict):
            raise ValueError
    except ValueError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    event_type = str(event.get("type", ""))
    data = event.get("data") if isinstance(event.get("data"), dict) else {}
    reference = _find_our_reference(data)
    log = WebhookEvent.objects.create(event_type=event_type, our_reference=reference, payload=event)

    if event_type == "payment.complete":
        try:
            match = REFERENCE_RE.match(reference)
            if not match:
                raise services.ServiceError("Reference introuvable dans le webhook.")
            subscription = Subscription.objects.get(pk=int(match.group(1)))
            amount, fee = _amounts(data)
            services.record_payment(
                subscription, amount_net_fcfa=amount, provider_fee_fcfa=fee,
                provider_reference=reference, raw_payload=event, signature_verified=True,
            )
            log.processed = True
        except (services.ServiceError, Subscription.DoesNotExist, ValueError) as exc:
            log.error = str(exc)
            logger.error("Webhook %s non traite : %s", reference or "?", exc)
        log.save(update_fields=["processed", "error"])

    # 200 des que la signature est valide : NotchPay ne doit pas rejouer a l'infini
    # un evenement que nous avons deja journalise (les erreurs sont dans WebhookEvent.error).
    return JsonResponse({"status": "received"})
