import base64

import qrcode
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django_otp.plugins.otp_totp.models import TOTPDevice


class Command(BaseCommand):
    help = "Cree l'appareil de double authentification (TOTP) d'un administrateur et affiche son QR code."

    def add_arguments(self, parser):
        parser.add_argument("username")
        parser.add_argument("--replace", action="store_true", help="Remplace l'appareil existant.")

    def handle(self, *args, username, replace, **options):
        user = get_user_model().objects.filter(username=username).first()
        if user is None:
            raise CommandError(f"Utilisateur introuvable : {username}")
        existing = TOTPDevice.objects.filter(user=user)
        if existing.exists() and not replace:
            raise CommandError("Cet utilisateur a deja un appareil. Utilise --replace pour le remplacer.")
        existing.delete()
        device = TOTPDevice.objects.create(user=user, name="telephone", confirmed=True)

        qr = qrcode.QRCode(border=1)
        qr.add_data(device.config_url)
        qr.print_ascii(invert=True)
        self.stdout.write("Scanne ce QR code avec ton application d'authentification (Google Authenticator, Aegis...).")
        self.stdout.write("Si le scan est impossible, entre cette cle a la main : "
                          + base64.b32encode(device.bin_key).decode())
