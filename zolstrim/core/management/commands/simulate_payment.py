import hashlib
import hmac
import json
import time

import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from core.models import Payment


class Command(BaseCommand):
    help = ("Envoie a ton serveur local un webhook SasPay SIGNE pour un paiement existant, comme le ferait SasPay. "
            "Le serveur verifiera ensuite l'etat aupres de l'API (le faux serveur : voir fake_providers).")

    def add_arguments(self, parser):
        parser.add_argument("payment_id", type=int)
        parser.add_argument("--event", default="transaction.success")
        parser.add_argument("--url", default="http://127.0.0.1:8000/webhooks/saspay/")
        parser.add_argument("--bad-signature", action="store_true", help="Signe avec une mauvaise cle")

    def handle(self, *args, payment_id, event, url, bad_signature, **options):
        if not settings.DEBUG:
            raise CommandError("simulate_payment ne tourne qu'en developpement (DJANGO_DEBUG=1).")
        if not settings.SASPAY_WEBHOOK_SECRET:
            raise CommandError("Ajoute SASPAY_WEBHOOK_SECRET dans ton .env (ex. whsec_test_secret), puis relance le serveur.")
        try:
            payment = Payment.objects.get(pk=payment_id, provider="saspay")
        except Payment.DoesNotExist:
            raise CommandError(f"Paiement SasPay {payment_id} introuvable (la commande ne concerne que le circuit Orange).")
        raw = json.dumps({"event": event, "data": {"id": payment.provider_reference, "status": "SUCCESS"}}).encode()
        timestamp = str(int(time.time()))
        key = b"mauvaise-cle" if bad_signature else settings.SASPAY_WEBHOOK_SECRET.encode()
        signature = hmac.new(key, timestamp.encode() + b"." + raw, hashlib.sha256).hexdigest()
        try:
            response = requests.post(url, data=raw, timeout=10, headers={
                "Content-Type": "application/json", "X-Webhook-Signature": signature,
                "X-Webhook-Timestamp": timestamp, "X-Webhook-Event": event})
        except requests.RequestException as exc:
            raise CommandError(f"Serveur injoignable ({exc}). Lance d'abord : python manage.py runserver")
        payment.refresh_from_db()
        self.stdout.write(f"Reponse du serveur : {response.status_code} {response.text.strip()}")
        self.stdout.write(f"Statut du paiement : {payment.status}")
