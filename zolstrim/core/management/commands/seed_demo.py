from datetime import timedelta
from django.conf import settings
from django.contrib.auth.models import User
from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from core import models as m
from core import services


class Command(BaseCommand):
    help = "Cree des donnees de demonstration enrichies pour tester en local (refuse de tourner hors DJANGO_DEBUG)."

    def handle(self, *args, **options):
        if not settings.DEBUG:
            raise CommandError("seed_demo ne tourne qu'en developpement (DJANGO_DEBUG=1).")

        # Nettoyage pour régénération propre si souhaité
        now = timezone.now()
        today = timezone.localdate()

        if not User.objects.filter(username="admin").exists():
            User.objects.create_superuser("admin", "admin@exemple.com", "admin12345")

        # 1. Crunchyroll
        service_cr, _ = m.Service.objects.get_or_create(name="Crunchyroll")
        plan_cr, _ = m.Plan.objects.get_or_create(
            service=service_cr, name="Mega Fan", defaults={"price_usd": "2.49", "max_streams": 4, "max_profiles": 5}
        )
        account_cr = m.Account.objects.filter(service=service_cr, email="demo@exemple.com").first()
        if not account_cr:
            account_cr = m.Account(service=service_cr, plan=plan_cr, email="demo@exemple.com")
            account_cr.set_password("MotDePasse-Demo-1")
            account_cr.save()

        # 2. Netflix (pour tester les filtres de type / catégorie de service)
        service_nf, _ = m.Service.objects.get_or_create(name="Netflix")
        plan_nf, _ = m.Plan.objects.get_or_create(
            service=service_nf, name="Standard HD", defaults={"price_usd": "4.99", "max_streams": 2, "max_profiles": 5}
        )
        account_nf = m.Account.objects.filter(service=service_nf, email="netflix-demo@exemple.com").first()
        if not account_nf:
            account_nf = m.Account(service=service_nf, plan=plan_nf, email="netflix-demo@exemple.com")
            account_nf.set_password("Nf-Pass-Secure99")
            account_nf.save()

        # Profils Crunchyroll (avec PIN 4 chiffres)
        prof_cr_1, _ = m.Profile.objects.get_or_create(account=account_cr, name="Profil 1 (Alice)", defaults={"pin": "1234"})
        prof_cr_2, _ = m.Profile.objects.get_or_create(account=account_cr, name="Profil 2 (Bob)", defaults={"pin": "4821"})
        prof_cr_3, _ = m.Profile.objects.get_or_create(account=account_cr, name="Profil 3 (Libre)", defaults={"pin": "9052"})
        prof_cr_4, _ = m.Profile.objects.get_or_create(account=account_cr, name="Profil 4 (Libre)", defaults={"pin": "6140"})

        # Deuxieme compte Crunchyroll pour disponibilite lors des commandes
        account_cr_2 = m.Account.objects.filter(service=service_cr, email="crunchy-stock2@exemple.com").first()
        if not account_cr_2:
            account_cr_2 = m.Account(service=service_cr, plan=plan_cr, email="crunchy-stock2@exemple.com")
            account_cr_2.set_password("Cr-Stock2-Pass77")
            account_cr_2.save()
        m.Profile.objects.get_or_create(account=account_cr_2, name="Anime Stock 1", defaults={"pin": "5511"})
        m.Profile.objects.get_or_create(account=account_cr_2, name="Anime Stock 2", defaults={"pin": "6622"})
        m.Profile.objects.get_or_create(account=account_cr_2, name="Anime Stock 3", defaults={"pin": "7733"})

        # Profils Netflix (avec PIN 4 chiffres)
        prof_nf_1, _ = m.Profile.objects.get_or_create(account=account_nf, name="Profil Alice NF", defaults={"pin": "7712"})
        prof_nf_2, _ = m.Profile.objects.get_or_create(account=account_nf, name="Profil Libre NF", defaults={"pin": "3309"})

        # Deuxieme compte Netflix pour disponibilite lors des commandes
        account_nf_2 = m.Account.objects.filter(service=service_nf, email="netflix-stock2@exemple.com").first()
        if not account_nf_2:
            account_nf_2 = m.Account(service=service_nf, plan=plan_nf, email="netflix-stock2@exemple.com")
            account_nf_2.set_password("Nf-Stock2-Pass88")
            account_nf_2.save()
        m.Profile.objects.get_or_create(account=account_nf_2, name="Profil Stock 1", defaults={"pin": "2468"})
        m.Profile.objects.get_or_create(account=account_nf_2, name="Profil Stock 2", defaults={"pin": "1357"})

        # Clients Alice et Bob
        alice_user, _ = User.objects.get_or_create(username="670000001")
        alice_user.set_password("clientpw1")
        alice_user.save()

        alice_client, _ = m.Client.objects.get_or_create(
            user=alice_user,
            defaults={"full_name": "Alice Dupont", "whatsapp": "670000001", "phone_verified": True}
        )

        bob_user, _ = User.objects.get_or_create(username="670000002")
        bob_user.set_password("clientpw2")
        bob_user.save()

        bob_client, _ = m.Client.objects.get_or_create(
            user=bob_user,
            defaults={"full_name": "Bob Martin", "whatsapp": "670000002", "phone_verified": True}
        )

        # Abonnements d'Alice (Crunchyroll + Netflix)
        sub_cr = m.Subscription.objects.filter(client=alice_client, profile=prof_cr_1).first()
        if not sub_cr:
            sub_cr = m.Subscription.objects.create(
                client=alice_client, profile=prof_cr_1, monthly_price_fcfa=900,
                started_at=today - timedelta(days=60), next_due_date=today + timedelta(days=12),
                status=m.Subscription.Status.ACTIVE
            )
            prof_cr_1.status = m.Profile.Status.OCCUPIED
            prof_cr_1.save()

        sub_nf = m.Subscription.objects.filter(client=alice_client, profile=prof_nf_1).first()
        if not sub_nf:
            sub_nf = m.Subscription.objects.create(
                client=alice_client, profile=prof_nf_1, monthly_price_fcfa=1500,
                started_at=today - timedelta(days=20), next_due_date=today + timedelta(days=3),  # Échéance proche pour tester l'alerte !
                status=m.Subscription.Status.ACTIVE
            )
            prof_nf_1.status = m.Profile.Status.OCCUPIED
            prof_nf_1.save()

        # Abonnement de Bob
        sub_bob = m.Subscription.objects.filter(client=bob_client, profile=prof_cr_2).first()
        if not sub_bob:
            sub_bob = m.Subscription.objects.create(
                client=bob_client, profile=prof_cr_2, monthly_price_fcfa=900,
                started_at=today - timedelta(days=30), next_due_date=today + timedelta(days=25),
                status=m.Subscription.Status.ACTIVE
            )
            prof_cr_2.status = m.Profile.Status.OCCUPIED
            prof_cr_2.save()

        # Historique des paiements d'Alice (Logs de paiement)
        if not m.Payment.objects.filter(subscription=sub_cr, status=m.Payment.Status.SUCCESS).exists():
            # 1. Paiement initial Crunchyroll réussi (MTN)
            m.Payment.objects.create(
                subscription=sub_cr, operator="mtn", provider="fapshi",
                amount_net_fcfa=900, provider_fee_fcfa=0, total_paid_fcfa=900,
                provider_reference="MOMO-TX-98421", status=m.Payment.Status.SUCCESS,
                signature_verified=True, paid_at=now - timedelta(days=30),
                created_at=now - timedelta(days=30)
            )

        if not m.Payment.objects.filter(subscription=sub_nf, status=m.Payment.Status.SUCCESS).exists():
            # 2. Paiement Netflix réussi (Orange avec frais)
            m.Payment.objects.create(
                subscription=sub_nf, operator="orange", provider="saspay",
                amount_net_fcfa=1500, provider_fee_fcfa=95, total_paid_fcfa=1595,
                provider_reference="OM-SAS-44120", status=m.Payment.Status.SUCCESS,
                signature_verified=True, paid_at=now - timedelta(days=20),
                created_at=now - timedelta(days=20)
            )

        # 3. Paiement récent échoué pour tester les filtres et le bouton réessayer
        if not m.Payment.objects.filter(subscription=sub_cr, status=m.Payment.Status.FAILED).exists():
            m.Payment.objects.create(
                subscription=sub_cr, operator="mtn", provider="fapshi",
                amount_net_fcfa=900, provider_fee_fcfa=0, total_paid_fcfa=900,
                provider_reference="MOMO-FAILED-771", status=m.Payment.Status.FAILED,
                note="Solde insuffisant ou rejet par l'utilisateur",
                created_at=now - timedelta(hours=2)
            )

        # Appareils sous contrôle pour Alice
        if not m.ClientDevice.objects.filter(client=alice_client).exists():
            dev_cr = m.ClientDevice.objects.create(
                account=account_cr, client=alice_client,
                device_label="iPhone 13 (Safari iOS)", device_type="Smartphone", model="A2633",
                activated_at=today - timedelta(days=50),
                location_at_enrollment="En ligne",
                status=m.ClientDevice.Status.ACTIVE
            )
            dev_nf = m.ClientDevice.objects.create(
                account=account_nf, client=alice_client,
                device_label="Smart TV salon (LG webOS)", device_type="Smart TV", model="LG OLED55",
                activated_at=today - timedelta(days=18),
                location_at_enrollment="En ligne",
                status=m.ClientDevice.Status.ACTIVE
            )
            prof_cr_1.device = dev_cr
            prof_cr_1.save(update_fields=["device"])
            prof_nf_1.device = dev_nf
            prof_nf_1.save(update_fields=["device"])
        for idx, p in enumerate(m.Profile.objects.filter(pin=""), start=1):
            p.pin = f"{(1000 + idx * 137) % 9000 + 1000}"
            p.save(update_fields=["pin"])

        # Catalogue des Offres (table Offer)
        demo_offers = [
            {
                "slug": "cr-mega-fan",
                "offer_type": m.Offer.OfferType.CRUNCHYROLL,
                "category": "Anime & Manga",
                "badge": "Populaire",
                "title": "Crunchyroll Mega Fan",
                "subtitle": "Tout l'anime en simulcast sans pub",
                "price_fcfa": 900,
                "original_price_fcfa": None,
                "sort_order": 1,
                "services": [service_cr],
                "features": [
                    "1 profil privé dédié & sécurisé",
                    "1 écran simultané en Full HD",
                    "Simulcasts J+0 en VOSTFR / VF",
                    "Renouvellement Mobile Money instantané",
                ],
                "duration_discounts": {"1": 0, "3": 5, "6": 10},
            },
            {
                "slug": "nf-standard-hd",
                "offer_type": m.Offer.OfferType.NETFLIX,
                "category": "Films & Séries",
                "badge": "Essentiel",
                "title": "Netflix Standard HD",
                "subtitle": "Films, séries et documentaires en 1080p",
                "price_fcfa": 1500,
                "original_price_fcfa": None,
                "sort_order": 2,
                "services": [service_nf],
                "features": [
                    "1 profil personnel dédié",
                    "1 écran simultané Full HD 1080p",
                    "Téléchargements hors-ligne sur mobile",
                    "Accès immédiat après paiement",
                ],
                "duration_discounts": {"1": 0, "3": 5, "6": 10},
            },
            {
                "slug": "nf-premium-4k",
                "offer_type": m.Offer.OfferType.NETFLIX,
                "category": "Films & Séries",
                "badge": "4K Ultra HD",
                "title": "Netflix Premium 4K",
                "subtitle": "Qualité cinéma Ultra HD + HDR",
                "price_fcfa": 2000,
                "original_price_fcfa": None,
                "sort_order": 3,
                "services": [service_nf],
                "features": [
                    "1 profil verrouillé par code PIN",
                    "Qualité Ultra HD 4K + Audio Spatial",
                    "1 écran simultané haute priorité",
                    "Support WhatsApp prioritaire",
                ],
                "duration_discounts": {"1": 0, "3": 5, "6": 10},
            },
            {
                "slug": "mix-duo-standard",
                "offer_type": m.Offer.OfferType.MIXTE,
                "category": "Offre Mixte",
                "badge": "-12% Économie",
                "title": "Pack Duo Anime + Ciné",
                "subtitle": "Crunchyroll Mega Fan + Netflix Standard HD",
                "price_fcfa": 2100,
                "original_price_fcfa": 2400,
                "sort_order": 4,
                "services": [service_cr, service_nf],
                "features": [
                    "2 profils privés (Crunchyroll + Netflix)",
                    "Économise 300 FCFA chaque mois",
                    "1 seule échéance unifiée",
                    "Paiement unique MTN MoMo ou Orange Money",
                ],
                "duration_discounts": {"1": 0, "3": 5, "6": 10},
            },
            {
                "slug": "mix-duo-ultra",
                "offer_type": m.Offer.OfferType.MIXTE,
                "category": "Offre Mixte",
                "badge": "Meilleure offre",
                "title": "Pack Duo Ultra 4K",
                "subtitle": "Crunchyroll Mega Fan + Netflix Premium 4K",
                "price_fcfa": 2500,
                "original_price_fcfa": 2900,
                "sort_order": 5,
                "services": [service_cr, service_nf],
                "features": [
                    "2 profils privés dont Netflix 4K HDR",
                    "Économise 400 FCFA chaque mois",
                    "Profil Netflix protégé par code PIN",
                    "Assistance prioritaire 7j/7",
                ],
                "duration_discounts": {"1": 0, "3": 5, "6": 10},
            },
        ]
        for spec in demo_offers:
            srvs = spec.pop("services")
            offer_obj, _ = m.Offer.objects.update_or_create(slug=spec["slug"], defaults=spec)
            offer_obj.services.set(srvs)

        # Tendances du moment (table TrendingItem)
        demo_trending = [
            (1, "Black Clover", "anime", "Crunchyroll", "Simulcast", "En cours", True, "crunchyroll", "/static/portal/img/posters/black-clover.jpg"),
            (2, "Dragon Ball", "anime", "Crunchyroll", "Full HD", "Culte", False, "crunchyroll", "/static/portal/img/posters/dragon-ball.jpg"),
            (3, "Squid Game", "series", "Netflix", "4K HDR", "Top 1", True, "netflix", "/static/portal/img/posters/squid-game.jpg"),
            (4, "Solo Leveling", "anime", "Crunchyroll", "VOSTFR/VF", "Nouveau", True, "crunchyroll", "/static/portal/img/posters/solo-leveling.jpg"),
            (5, "Stranger Things", "series", "Netflix", "Série 4K", "4K HDR", False, "netflix", "/static/portal/img/posters/stranger-things.jpg"),
            (6, "Demon Slayer", "anime", "Crunchyroll", "Sans pub", "Populaire", False, "crunchyroll", "/static/portal/img/posters/demon-slayer.jpg"),
            (7, "Mercredi", "series", "Netflix", "Série", "Tendance", False, "netflix", "/static/portal/img/posters/wednesday.jpg"),
            (8, "One Piece", "anime", "Crunchyroll", "Simulcast", "J+0", True, "crunchyroll", "/static/portal/img/posters/one-piece.jpg"),
        ]
        if not m.TrendingItem.objects.exists():
            for rank, title, cat, plat, sub_txt, badge, hot, target, p_path in demo_trending:
                m.TrendingItem.objects.create(
                    rank=rank, title=title, category=cat, platform=plat,
                    subtitle=sub_txt, badge=badge, badge_hot=hot,
                    offer_target=target, poster_path=p_path, is_active=True,
                )

        # Logs d'accès aux identifiants (Audit de sécurité)
        if not m.CredentialAccessLog.objects.filter(client=alice_client).exists():
            m.CredentialAccessLog.objects.create(
                client=alice_client, account=account_cr, ip_address="197.159.22.10",
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)",
                success=True, accessed_at=now - timedelta(days=1)
            )
            m.CredentialAccessLog.objects.create(
                client=alice_client, account=account_nf, ip_address="197.159.22.10",
                user_agent="Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)",
                success=True, accessed_at=now - timedelta(hours=5)
            )

        self.stdout.write(self.style.SUCCESS("Donnees de demonstration enrichies creees avec succes."))
        self.stdout.write("  Admin   : admin / admin12345        (http://127.0.0.1:8000/admin/)")
        self.stdout.write("  Client  : 670000001 / clientpw1     (Alice - 2 abonnements, logs paiements, appareils)")
        self.stdout.write("  Client  : 670000002 / clientpw2     (Bob)")
