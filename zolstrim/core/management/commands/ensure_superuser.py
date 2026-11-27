import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand


class Command(BaseCommand):
    help = (
        "Cree un superuser de facon idempotente a partir des variables d'environnement "
        "DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL et DJANGO_SUPERUSER_PASSWORD."
    )

    def handle(self, *args, **options):
        username = os.environ.get("DJANGO_SUPERUSER_USERNAME", "").strip()
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "")
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "").strip()

        if not username or not password:
            self.stdout.write(
                "ensure_superuser: DJANGO_SUPERUSER_USERNAME ou DJANGO_SUPERUSER_PASSWORD non defini, ignore."
            )
            return

        User = get_user_model()
        user = User.objects.filter(username=username).first()
        if user is not None:
            changed = False
            if not user.is_superuser:
                user.is_superuser = True
                changed = True
            if not user.is_staff:
                user.is_staff = True
                changed = True
            if changed:
                user.save(update_fields=["is_superuser", "is_staff"])
                self.stdout.write(self.style.SUCCESS(f"ensure_superuser: droits admin mis a jour pour '{username}'."))
            else:
                self.stdout.write(f"ensure_superuser: superuser '{username}' deja existant.")
            return

        User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"ensure_superuser: superuser '{username}' cree avec succes."))
