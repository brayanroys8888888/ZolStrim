from django.conf import settings
from django.core.management.base import BaseCommand
from django.db import transaction

from core import crypto
from core.models import Account


class Command(BaseCommand):
    help = ("Rechiffre tous les mots de passe de comptes avec la cle la plus recente de FERNET_KEYS "
            "(a lancer apres avoir ajoute une nouvelle cle en tete de la liste).")

    @transaction.atomic
    def handle(self, *args, **options):
        count = 0
        for account in Account.objects.select_for_update():
            account.password_enc = crypto.rotate_token(account.password_enc)
            account.key_version = settings.FERNET_KEY_VERSION
            account.save(update_fields=["password_enc", "key_version"])
            count += 1
        self.stdout.write(self.style.SUCCESS(
            f"{count} compte(s) rechiffre(s). Tu peux retirer les anciennes cles de FERNET_KEYS."))
