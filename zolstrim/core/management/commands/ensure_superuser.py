import base64
import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = (
        "Cree un superuser et son appareil TOTP de facon idempotente a partir des variables "
        "d'environnement DJANGO_SUPERUSER_USERNAME, DJANGO_SUPERUSER_EMAIL, "
        "DJANGO_SUPERUSER_PASSWORD et optionnellement DJANGO_SUPERUSER_TOTP_SECRET (Base32)."
    )

    def _ensure_totp(self, user):
        secret_b32 = os.environ.get("DJANGO_SUPERUSER_TOTP_SECRET", "").strip().replace(" ", "").upper()
        if not secret_b32:
            return
        try:
            key_hex = base64.b32decode(secret_b32, casefold=True).hex()
        except Exception:
            self.stderr.write(self.style.ERROR("ensure_superuser: DJANGO_SUPERUSER_TOTP_SECRET invalide (Base32 attendu)."))
            return

        existing = TOTPDevice.objects.filter(user=user, confirmed=True)
        if existing.filter(key=key_hex).exists():
            self.stdout.write(f"ensure_superuser: appareil TOTP deja configure pour '{user.username}'.")
            return

        TOTPDevice.objects.filter(user=user).delete()
        TOTPDevice.objects.create(user=user, name="telephone", confirmed=True, key=key_hex)
        self.stdout.write(self.style.SUCCESS(f"ensure_superuser: appareil TOTP configure pour '{user.username}'."))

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
            self._ensure_totp(user)
            return

        user = User.objects.create_superuser(username=username, email=email, password=password)
        self.stdout.write(self.style.SUCCESS(f"ensure_superuser: superuser '{username}' cree avec succes."))
        self._ensure_totp(user)
