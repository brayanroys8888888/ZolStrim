"""Webhooks des fournisseurs. Un webhook n'est qu'un signal : on verifie toujours aupres de l'API du fournisseur."""
import json
import logging

from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST
from django.http import JsonResponse

from core.models import Payment, WebhookEvent

from . import saspay
from .flow import refresh_payment

logger = logging.getLogger(__name__)
SASPAY_PAYMENT_EVENTS = ("transaction.success", "transaction.failed", "transaction.cancelled")


def _json(raw: bytes):
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    return body if isinstance(body, dict) else None


@csrf_exempt
@require_POST
def saspay_webhook(request):
    raw = request.body
    if not saspay.verify_webhook(raw, request.META.get("HTTP_X_WEBHOOK_SIGNATURE"),
                                 request.META.get("HTTP_X_WEBHOOK_TIMESTAMP")):
        logger.warning("Webhook SasPay rejete : signature ou horodatage invalide")
        return JsonResponse({"error": "Invalid signature"}, status=403)
    body = _json(raw)
    if body is None:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    event = str(body.get("event", ""))
    data = body.get("data") if isinstance(body.get("data"), dict) else {}
    reference = str(data.get("id", ""))[:120]
    log = WebhookEvent.objects.create(provider="saspay", event_type=event, our_reference=reference, payload=body)

    if event == "webhook.test":
        log.processed = True
    elif event in SASPAY_PAYMENT_EVENTS:
        payment = Payment.objects.filter(provider="saspay", provider_reference=reference).first()
        if payment is None:
            log.error = "Paiement inconnu pour cet identifiant."
        else:
            payment = refresh_payment(payment)
            log.processed = payment.status != Payment.Status.PENDING
            if not log.processed:
                log.error = "Toujours en attente d'apres la verification aupres de SasPay."
    log.save(update_fields=["processed", "error"])
    return JsonResponse({"status": "received"})   # 200 : SasPay retente 5 fois sinon


@csrf_exempt
@require_POST
def fapshi_webhook(request):
    """Fapshi ne signe pas : on ne retient que les transactions que nous connaissons, puis on verifie par l'API."""
    body = _json(request.body)
    trans_id = str((body or {}).get("transId", ""))[:120]
    payment = Payment.objects.filter(provider="fapshi", provider_reference=trans_id).first() if trans_id else None
    if payment is None:
        return JsonResponse({"status": "ignored"})
    log = WebhookEvent.objects.create(provider="fapshi", event_type=f"status:{body.get('status', '')}"[:60],
                                      our_reference=trans_id, payload=body)
    payment = refresh_payment(payment)
    log.processed = payment.status != Payment.Status.PENDING
    if not log.processed:
        log.error = "Toujours en attente d'apres la verification aupres de Fapshi."
    log.save(update_fields=["processed", "error"])
    return JsonResponse({"status": "received"})
