import requests
from django.conf import settings
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = ("Dit au faux serveur (fake_providers) comment s'est termine le DERNIER paiement demande depuis le portail. "
            "Fonctionne sur tous les systemes (Windows compris).")

    def add_arguments(self, parser):
        parser.add_argument("result", choices=["orange-success", "mtn-success", "failed"])
        parser.add_argument("--port", type=int, default=8899)
        parser.add_argument("--amount", type=int, default=900, help="Prix net de l'abonnement (defaut 900)")

    def handle(self, *args, result, port, amount, **options):
        if not settings.DEBUG:
            raise CommandError("fake_result ne tourne qu'en developpement (DJANGO_DEBUG=1).")
        payload = {
            "orange-success": {"state": "SUCCESS", "net": f"{amount}.00", "charged": f"{round(amount * 1.07)}.00"},
            "mtn-success": {"state": "SUCCESSFUL", "charged": amount},
            "failed": {"state": "FAILED"},
        }[result]
        try:
            response = requests.post(f"http://127.0.0.1:{port}/control/latest", json=payload, timeout=5)
        except requests.RequestException:
            raise CommandError("Faux serveur injoignable : lance d'abord `python manage.py fake_providers`.")
        if response.status_code != 200:
            raise CommandError("Aucun paiement n'a encore ete demande depuis le portail : clique d'abord sur « Payer ».")
        self.stdout.write(self.style.SUCCESS(f"Dernier paiement : {result}. Le portail va le detecter dans quelques secondes."))
