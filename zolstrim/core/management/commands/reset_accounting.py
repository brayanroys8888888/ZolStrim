import os

from django.core.management.base import BaseCommand

from core.models import AccountPurchase, Payment, Refund, WebhookEvent


class Command(BaseCommand):
    help = (
        "Reinitialise la comptabilite (paiements, remboursements, depenses, webhooks) "
        "si RESET_ACCOUNTING_CONFIRM=YES est defini dans l'environnement (ou --yes)."
    )

    def add_arguments(self, parser):
        parser.add_argument("--yes", action="store_true", help="Confirme la suppression des donnees comptables.")

    def handle(self, *args, **options):
        confirmed = options["yes"] or os.environ.get("RESET_ACCOUNTING_CONFIRM", "").strip().upper() == "YES"
        if not confirmed:
            self.stdout.write("reset_accounting: RESET_ACCOUNTING_CONFIRM != YES, ignore.")
            return

        r_count, _ = Refund.objects.all().delete()
        p_count, _ = Payment.objects.all().delete()
        a_count, _ = AccountPurchase.objects.all().delete()
        w_count, _ = WebhookEvent.objects.all().delete()

        self.stdout.write(
            self.style.SUCCESS(
                f"reset_accounting: comptabilite reinitialisee "
                f"({p_count} paiements, {r_count} remboursements, {a_count} depenses, {w_count} webhooks supprimes)."
            )
        )
