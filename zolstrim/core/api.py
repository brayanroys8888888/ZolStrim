"""API REST. Les vues ne contiennent aucune logique metier : elles appellent services.py."""
import json
import logging
import secrets
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import authenticate
from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import Q, Sum
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authtoken.models import Token
from rest_framework.permissions import AllowAny, BasePermission, IsAdminUser
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView

from . import models as m
from . import device_import, services
from .payments import flow
from .payments.base import ProviderError
from .payments.routing import OPERATORS, available_operators

LIVE = (m.Subscription.Status.ACTIVE, m.Subscription.Status.SUSPENDED)


def client_ip(request):
    """Vraie adresse du client. Derriere Caddy (BEHIND_PROXY), c'est la derniere adresse de
    X-Forwarded-For, celle que le proxy de confiance a lui-meme ajoutee."""
    if getattr(settings, "BEHIND_PROXY", False):
        forwarded = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if forwarded:
            return forwarded.split(",")[-1].strip() or None
    return request.META.get("REMOTE_ADDR")


def audit(request, action, obj, **changes):
    """Jamais de mot de passe dans `changes`."""
    m.AuditLog.objects.create(user=request.user, action=action, model_name=obj._meta.model_name,
                              object_id=str(obj.pk), changes=changes)


def service_error(exc):
    return Response({"detail": str(exc)}, status=400)


class IsActiveClient(BasePermission):
    def has_permission(self, request, view):
        client = getattr(request.user, "client", None) if request.user.is_authenticated else None
        return bool(client and client.status == m.Client.Status.ACTIVE)


# ------------------------------------------------------------ Authentification

class LoginSerializer(serializers.Serializer):
    username = serializers.CharField(max_length=150, required=False, allow_blank=True)
    email = serializers.EmailField(max_length=150, required=False, allow_blank=True)
    password = serializers.CharField(max_length=128, trim_whitespace=False)


class LoginView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = LoginSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        identifier = (ser.validated_data.get("email") or ser.validated_data.get("username") or "").strip()
        if not identifier:
            return Response({"detail": "Entre ton adresse e-mail."}, status=400)

        auth_username = identifier
        if "@" in identifier:
            matched = (
                User.objects.filter(Q(email__iexact=identifier) | Q(username__iexact=identifier))
                .order_by("id")
                .first()
            )
            if matched:
                auth_username = matched.username

        user = authenticate(username=auth_username, password=ser.validated_data["password"])
        client = getattr(user, "client", None) if user else None
        ok = bool(client and client.status == m.Client.Status.ACTIVE)
        m.AuthEvent.objects.create(
            client=client, identifier=identifier[:120], success=ok, ip_address=client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:300])
        if not ok:  # meme message dans tous les cas : on ne dit pas ce qui a echoue
            return Response({"detail": "Identifiants invalides."}, status=401)
        Token.objects.filter(user=user).delete()  # une seule session active par client
        return Response({"token": Token.objects.create(user=user).key})


class LogoutView(APIView):
    def post(self, request):
        request.auth.delete()
        return Response(status=204)


class RegisterSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=150)
    password = serializers.CharField(min_length=6, max_length=128, trim_whitespace=False)
    first_name = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    last_name = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    phone = serializers.CharField(max_length=30, required=False, allow_blank=True, default="")


class RegisterView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = RegisterSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        email = d["email"].strip().lower()

        if User.objects.filter(Q(email__iexact=email) | Q(username__iexact=email)).exists() or m.Client.objects.filter(
            email__iexact=email
        ).exists():
            return Response({"detail": "Cette adresse e-mail est déjà inscrite. Connecte-toi."}, status=400)

        raw_phone = "".join(ch for ch in (d.get("phone") or "") if ch.isdigit())
        if raw_phone.startswith("237") and len(raw_phone) == 12:
            raw_phone = raw_phone[3:]
        whatsapp_val = raw_phone if len(raw_phone) >= 8 else f"e-{uuid.uuid4().hex[:16]}"

        first_name = (d.get("first_name") or "").strip()
        last_name = (d.get("last_name") or "").strip()
        full_name = f"{first_name} {last_name}".strip() or email.split("@")[0][:120]

        with transaction.atomic():
            user = User.objects.create_user(
                username=email[:150],
                email=email,
                password=d["password"],
                first_name=first_name[:30],
                last_name=last_name[:150],
            )
            client = m.Client.objects.create(
                user=user,
                full_name=full_name,
                whatsapp=whatsapp_val,
                email=email,
                phone_verified=False,
                status=m.Client.Status.ACTIVE,
            )
            token = Token.objects.create(user=user)
            m.AuthEvent.objects.create(
                client=client, identifier=email[:120], success=True,
                ip_address=client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", "")[:300],
            )
        return Response({"token": token.key, "full_name": client.full_name}, status=201)


class ChangePasswordSerializer(serializers.Serializer):
    current_password = serializers.CharField(max_length=128, trim_whitespace=False)
    new_password = serializers.CharField(min_length=6, max_length=128, trim_whitespace=False)


class ChangePasswordView(APIView):
    permission_classes = [IsActiveClient]

    def post(self, request):
        ser = ChangePasswordSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        user = request.user
        if not user.check_password(d["current_password"]):
            return Response({"detail": "Mot de passe actuel incorrect."}, status=400)
        if d["current_password"] == d["new_password"]:
            return Response({"detail": "Le nouveau mot de passe doit être différent de l'ancien."}, status=400)

        user.set_password(d["new_password"])
        user.save(update_fields=["password"])
        Token.objects.filter(user=user).delete()
        new_token = Token.objects.create(user=user)
        m.AuthEvent.objects.create(
            client=user.client, identifier=user.username[:120], success=True,
            ip_address=client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:300],
        )
        return Response({"detail": "Mot de passe modifié avec succès.", "token": new_token.key})


def _send_reset_email(to_email: str, code: str) -> None:
    """Envoie le code de reinitialisation par API e-mail (Resend/Brevo/SendGrid) ou SMTP."""
    subject = "zolstrim — Code de réinitialisation de mot de passe"
    text_body = f"Voici ton code de réinitialisation : {code}\nCe code est valable pendant 15 minutes."
    api_key = getattr(settings, "EMAIL_API_KEY", "")
    provider = getattr(settings, "EMAIL_API_PROVIDER", "resend").lower()
    from_email = getattr(settings, "DEFAULT_FROM_EMAIL", "noreply@zolstrim.com")

    if api_key:
        try:
            if provider == "brevo":
                url = getattr(settings, "EMAIL_API_URL", "") or "https://api.brevo.com/v3/smtp/email"
                headers = {"api-key": api_key, "Content-Type": "application/json"}
                body = {
                    "sender": {"email": from_email.split("<")[-1].rstrip(">").strip(), "name": "zolstrim"},
                    "to": [{"email": to_email}],
                    "subject": subject,
                    "textContent": text_body,
                }
            elif provider == "sendgrid":
                url = getattr(settings, "EMAIL_API_URL", "") or "https://api.sendgrid.com/v3/mail/send"
                headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
                body = {
                    "personalizations": [{"to": [{"email": to_email}]}],
                    "from": {"email": from_email.split("<")[-1].rstrip(">").strip()},
                    "subject": subject,
                    "content": [{"type": "text/plain", "value": text_body}],
                }
            else:  # resend (par defaut)
                url = getattr(settings, "EMAIL_API_URL", "") or "https://api.resend.com/emails"
                headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
                body = {"from": from_email, "to": [to_email], "subject": subject, "text": text_body}

            req = urllib.request.Request(url, data=json.dumps(body).encode(), headers=headers, method="POST")
            urllib.request.urlopen(req, timeout=8)
            return
        except Exception as exc:
            logging.getLogger(__name__).warning("Echec envoi e-mail via API (%s): %s", provider, exc)

    if getattr(settings, "EMAIL_HOST", ""):
        try:
            send_mail(subject, text_body, from_email, [to_email], fail_silently=True)
        except Exception as exc:
            logging.getLogger(__name__).warning("Echec envoi e-mail SMTP: %s", exc)


class ForgotPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=150)


class ForgotPasswordView(APIView):
    """Genere un code a 6 chiffres (valide 15 min) et l'envoie par adresse e-mail."""
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = ForgotPasswordSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        email = ser.validated_data["email"].strip().lower()

        client = (
            m.Client.objects.select_related("user")
            .filter(Q(email__iexact=email) | Q(user__email__iexact=email), status=m.Client.Status.ACTIVE)
            .first()
        )

        payload = {"detail": "Si cette adresse e-mail correspond à un compte, un code a été envoyé."}
        if client and client.user:
            code = f"{secrets.randbelow(900000) + 100000}"
            cache.set(f"pwd_reset:{client.user.pk}", code, timeout=900)
            target_email = client.email or client.user.email or email
            _send_reset_email(target_email, code)
            if settings.DEBUG:
                payload["dev_code"] = code
        return Response(payload)


class ResetPasswordSerializer(serializers.Serializer):
    email = serializers.EmailField(max_length=150)
    code = serializers.CharField(min_length=6, max_length=10)
    new_password = serializers.CharField(min_length=6, max_length=128, trim_whitespace=False)


class ResetPasswordView(APIView):
    """Valide le code recu par e-mail et met a jour le mot de passe."""
    authentication_classes = []
    permission_classes = [AllowAny]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "login"

    def post(self, request):
        ser = ResetPasswordSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        email = d["email"].strip().lower()

        client = (
            m.Client.objects.select_related("user")
            .filter(Q(email__iexact=email) | Q(user__email__iexact=email), status=m.Client.Status.ACTIVE)
            .first()
        )
        if not client or not client.user:
            return Response({"detail": "Code invalide ou expiré."}, status=400)

        key = f"pwd_reset:{client.user.pk}"
        expected = cache.get(key)
        if not expected or expected != d["code"].strip():
            return Response({"detail": "Code invalide ou expiré."}, status=400)

        cache.delete(key)
        user = client.user
        user.set_password(d["new_password"])
        user.save(update_fields=["password"])
        Token.objects.filter(user=user).delete()
        token = Token.objects.create(user=user)
        m.AuthEvent.objects.create(
            client=client, identifier=user.username[:120], success=True,
            ip_address=client_ip(request),
            user_agent=request.META.get("HTTP_USER_AGENT", "")[:300],
        )
        return Response({"detail": "Mot de passe réinitialisé avec succès.", "token": token.key})


class PublicOffersView(APIView):
    """Catalogue public des offres pour la landing page."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        return Response(build_offers(set()))


STATIC_TRENDING = [
    {
        "id": 1,
        "rank": 1,
        "title": "Black Clover (Saison 2)",
        "category": "anime",
        "platform": "Crunchyroll",
        "subtitle": "Le grand retour d'Asta et Yuno",
        "badge": "Top 1",
        "badge_hot": True,
        "offer_target": "crunchyroll",
        "poster_url": "/static/portal/img/posters/black-clover-s2.webp",
    },
    {
        "id": 2,
        "rank": 2,
        "title": "Stranger Things",
        "category": "series",
        "platform": "Netflix",
        "subtitle": "Série phare · 4K HDR",
        "badge": "Événement",
        "badge_hot": True,
        "offer_target": "netflix",
        "poster_url": "/static/portal/img/posters/stranger-things.jpg",
    },
    {
        "id": 3,
        "rank": 3,
        "title": "Les Carnets de l'apothicaire (Saison 3)",
        "category": "anime",
        "platform": "Crunchyroll",
        "subtitle": "Nouvelles intrigues au palais impérial",
        "badge": "Nouveau",
        "badge_hot": True,
        "offer_target": "crunchyroll",
        "poster_url": "/static/portal/img/posters/apothecary-diaries.jpg",
    },
    {
        "id": 4,
        "rank": 4,
        "title": "Squid Game",
        "category": "series",
        "platform": "Netflix",
        "subtitle": "Série culte · 4K Ultra HD",
        "badge": "Top 1",
        "badge_hot": False,
        "offer_target": "netflix",
        "poster_url": "/static/portal/img/posters/squid-game.jpg",
    },
    {
        "id": 5,
        "rank": 5,
        "title": "Overgeared",
        "category": "anime",
        "platform": "Crunchyroll",
        "subtitle": "L'adaptation du webtoon culte",
        "badge": "En cours",
        "badge_hot": False,
        "offer_target": "crunchyroll",
        "poster_url": "/static/portal/img/posters/overgeared.jpg",
    },
    {
        "id": 6,
        "rank": 6,
        "title": "Mercredi",
        "category": "series",
        "platform": "Netflix",
        "subtitle": "Fantastique · Comédie noire",
        "badge": "Populaire",
        "badge_hot": False,
        "offer_target": "netflix",
        "poster_url": "/static/portal/img/posters/wednesday.jpg",
    },
    {
        "id": 7,
        "rank": 7,
        "title": "Firefly Wedding",
        "category": "anime",
        "platform": "Crunchyroll",
        "subtitle": "Les Noces des lucioles · Romance sombre",
        "badge": "Populaire",
        "badge_hot": False,
        "offer_target": "crunchyroll",
        "poster_url": "/static/portal/img/posters/firefly-wedding.jpg",
    },
]


class PublicTrendingView(APIView):
    """Liste modulaire des tendances du moment pour la landing page."""
    authentication_classes = []
    permission_classes = [AllowAny]

    def get(self, request):
        items = m.TrendingItem.objects.filter(is_active=True).order_by("rank", "id")
        if items.exists():
            return Response([{
                "id": t.id,
                "rank": t.rank,
                "title": t.title,
                "category": t.category,
                "platform": t.platform,
                "subtitle": t.subtitle,
                "badge": t.badge,
                "badge_hot": t.badge_hot,
                "offer_target": t.offer_target,
                "poster_url": t.get_poster_url(),
            } for t in items])
        return Response(STATIC_TRENDING)


# ------------------------------------------------------------------ Portail client

def service_category(service_name: str) -> str:
    name = (service_name or "").lower()
    if any(k in name for k in ("crunchyroll", "adn", "anime")):
        return "Anime & Manga"
    if any(k in name for k in ("netflix", "prime", "disney", "canal", "hbo", "apple")):
        return "Films & Séries"
    if any(k in name for k in ("spotify", "deezer", "music")):
        return "Musique & Audio"
    return "Streaming Vidéo"


def build_offers(active_service_names: set[str]) -> list[dict]:
    """Catalogue des offres depuis la table Offer (individuelles & mixtes)."""
    db_offers = (
        m.Offer.objects.filter(is_active=True)
        .prefetch_related("services")
        .order_by("sort_order", "id")
    )
    result = []
    for o in db_offers:
        srv_names = [s.name for s in o.services.all()]
        srv_lower = {s.lower() for s in srv_names}
        already = bool(srv_lower) and srv_lower.issubset(active_service_names)
        result.append({
            "id": o.slug,
            "type": o.offer_type,
            "category": o.category,
            "badge": o.badge,
            "title": o.title,
            "subtitle": o.subtitle,
            "services": srv_names,
            "price_fcfa": o.price_fcfa,
            "original_price_fcfa": o.original_price_fcfa,
            "features": o.features or [],
            "duration_discounts": o.duration_discounts or {"1": 0, "3": 5, "6": 10},
            "already_subscribed": already,
        })
    return result


def _serialize_payment(p):
    meta = p.raw_payload if isinstance(p.raw_payload, dict) else {}
    if p.subscription_id and p.subscription:
        srv_name = p.subscription.profile.account.service.name
        prof_name = p.subscription.profile.name
    else:
        srv_name = meta.get("offer_title") or "Nouvel abonnement"
        prof_name = "En attente de validation" if p.status == m.Payment.Status.PENDING else "Non activé"
    return {
        "id": p.id,
        "subscription_id": p.subscription_id,
        "service": srv_name,
        "profile": prof_name,
        "amount_net_fcfa": p.amount_net_fcfa,
        "provider_fee_fcfa": p.provider_fee_fcfa,
        "total_paid_fcfa": p.total_paid_fcfa,
        "operator": p.operator,
        "operator_label": OPERATORS.get(p.operator, p.operator.upper()) if p.operator else "",
        "provider_reference": p.provider_reference,
        "status": p.status,
        "status_label": dict(m.Payment.Status.choices).get(p.status, p.status),
        "paid_at": p.paid_at.isoformat() if p.paid_at else None,
        "created_at": p.created_at.isoformat() if p.created_at else None,
        "note": p.note,
    }


class MeView(APIView):
    permission_classes = [IsActiveClient]

    def get(self, request):
        client = request.user.client
        subs = (m.Subscription.objects.filter(client=client)
                .select_related("profile__account__service", "profile__account__plan")
                .order_by("-started_at"))

        payments = (m.Payment.objects.filter(Q(subscription__client=client) | Q(client=client))
                    .select_related("subscription__profile__account__service")
                    .order_by("-created_at")[:50])

        devices = (m.ClientDevice.objects.filter(client=client, status=m.ClientDevice.Status.ACTIVE)
                   .select_related("account__service")
                   .prefetch_related("profiles__account__service")
                   .order_by("-enrolled_at"))

        security_logs = (m.CredentialAccessLog.objects.filter(client=client)
                         .select_related("account__service")
                         .order_by("-accessed_at")[:10])

        total_spent = (m.Payment.objects.filter(
            Q(subscription__client=client) | Q(client=client), status=m.Payment.Status.SUCCESS
        ).aggregate(total=Sum("total_paid_fcfa"))["total"] or 0)

        categories = sorted(list(set(service_category(s.profile.account.service.name) for s in subs)))
        active_service_names = {
            s.profile.account.service.name.lower()
            for s in subs if s.status == m.Subscription.Status.ACTIVE
        }
        all_services = list(m.Service.objects.filter(is_active=True).order_by("name").values_list("name", flat=True))

        def serialize_device(d):
            linked_profiles = [
                {"id": p.id, "name": p.name, "service": p.account.service.name}
                for p in d.profiles.all()
            ]
            srv_set = {lp["service"] for lp in linked_profiles}
            if d.account_id and d.account.service_id:
                srv_set.add(d.account.service.name)
            srv_list = sorted(srv_set)
            return {
                "id": d.id,
                "service": ", ".join(srv_list) if srv_list else "Non lié",
                "services": srv_list,
                "profiles": linked_profiles,
                "device_label": d.device_label,
                "device_type": d.device_type or "Appareil",
                "model": d.model,
                "activated_at": d.activated_at.isoformat() if d.activated_at else None,
                "enrolled_at": d.enrolled_at.isoformat() if d.enrolled_at else None,
                "status": d.status,
            }

        return Response({
            "full_name": client.full_name,
            "client": {
                "full_name": client.full_name,
                "whatsapp": client.whatsapp,
                "email": client.email,
                "phone_verified": client.phone_verified,
                "status": client.status,
                "created_at": client.created_at.isoformat() if client.created_at else None,
            },
            "stats": {
                "active_subscriptions": sum(1 for s in subs if s.status == m.Subscription.Status.ACTIVE),
                "total_subscriptions": len(subs),
                "total_spent_fcfa": total_spent,
                "devices_count": len(devices),
            },
            "operators": available_operators(),
            "service_categories": categories,
            "device_services": all_services,
            "subscriptions": [{
                "id": s.id,
                "service": s.profile.account.service.name,
                "service_category": service_category(s.profile.account.service.name),
                "plan_name": s.profile.account.plan.name,
                "max_streams": s.profile.account.plan.max_streams,
                "profile_id": s.profile_id,
                "profile": s.profile.name,
                "device_id": s.profile.device_id,
                "device_label": s.profile.device.device_label if s.profile.device_id else None,
                "status": s.status,
                "monthly_price_fcfa": s.monthly_price_fcfa,
                "started_at": s.started_at.isoformat() if s.started_at else None,
                "next_due_date": s.next_due_date.isoformat() if s.next_due_date else None,
                "grace_period_until": s.grace_period_until.isoformat() if s.grace_period_until else None,
                "terminated_reason": s.terminated_reason,
            } for s in subs],
            "payments": [_serialize_payment(p) for p in payments],
            "devices": [serialize_device(d) for d in devices],
            "security_logs": [{
                "id": l.id,
                "service": l.account.service.name,
                "accessed_at": l.accessed_at.isoformat() if l.accessed_at else None,
                "success": l.success,
            } for l in security_logs],
            "offers": build_offers(active_service_names),
        })


class CredentialsView(APIView):
    """POST (pas GET) pour qu'aucun cache ni prechargement ne declenche l'affichage."""
    permission_classes = [IsActiveClient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "credentials"

    def post(self, request, pk):
        sub = get_object_or_404(
            m.Subscription.objects.select_related("profile__account"), pk=pk, client=request.user.client)
        try:
            email, password = services.reveal_credentials(
                sub.client, sub.profile.account, ip=client_ip(request),
                user_agent=request.META.get("HTTP_USER_AGENT", ""))
        except services.ServiceError as exc:
            return Response({"detail": str(exc)}, status=403)
        response = Response({
            "email": email,
            "password": password,
            "profile": sub.profile.name,
            "pin": sub.profile.pin or "",
        })
        response["Cache-Control"] = "no-store"
        return response


class PaySerializer(serializers.Serializer):
    operator = serializers.ChoiceField(choices=list(OPERATORS))
    phone = serializers.CharField(max_length=30)


class PayView(APIView):
    """Demarre un paiement : le fournisseur depend de l'operateur choisi (PAYMENT_ROUTING)."""
    permission_classes = [IsActiveClient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pay"

    def post(self, request, pk):
        client = request.user.client
        data = PaySerializer(data=request.data)
        data.is_valid(raise_exception=True)
        sub = get_object_or_404(m.Subscription, pk=pk, client=client, status__in=LIVE)
        try:
            payment, initiated = flow.start_payment(
                client, sub, data.validated_data["operator"], data.validated_data["phone"])
        except services.ServiceError as exc:
            return service_error(exc)
        except ProviderError as exc:
            return Response({"detail": str(exc)}, status=502)
        return Response({"payment_id": payment.pk, "mode": initiated.mode, "url": initiated.url,
                         "instructions": initiated.instructions, "amount_fcfa": initiated.charged}, status=201)


class PaymentStatusView(APIView):
    """Etat d'un paiement du client. Interroge le fournisseur s'il est encore en attente."""
    permission_classes = [IsActiveClient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "payment_status"

    def get(self, request, pk):
        payment = get_object_or_404(
            m.Payment.objects.select_related("subscription"),
            Q(subscription__client=request.user.client) | Q(client=request.user.client),
            pk=pk,
        )
        payment = flow.refresh_payment(payment)
        next_due = None
        if payment.subscription_id:
            sub = m.Subscription.objects.filter(pk=payment.subscription_id).first()
            if sub:
                next_due = sub.next_due_date
        payload = {"status": payment.status, "next_due_date": next_due}
        meta = payment.raw_payload if isinstance(payment.raw_payload, dict) else {}
        if payment.status == m.Payment.Status.SUCCESS and meta.get("purchase"):
            sub_ids = meta.get("subscription_ids") or ([payment.subscription_id] if payment.subscription_id else [])
            creds_list = []
            for sid in sub_ids:
                s = (m.Subscription.objects.select_related("profile__account__service")
                     .filter(pk=sid, client=request.user.client).first())
                if s:
                    try:
                        email, password = services.reveal_credentials(
                            s.client, s.profile.account, ip=client_ip(request),
                            user_agent=request.META.get("HTTP_USER_AGENT", ""),
                            client_device=s.profile.device)
                        creds_list.append({
                            "subscription_id": s.id,
                            "service": s.profile.account.service.name,
                            "profile": s.profile.name,
                            "pin": s.profile.pin or "",
                            "email": email,
                            "password": password,
                        })
                    except services.ServiceError:
                        pass
            payload["credentials"] = creds_list
        response = Response(payload)
        if "credentials" in payload:
            response["Cache-Control"] = "no-store"
        return response


class MyPaymentsView(APIView):
    """Historique complet des paiements du client connecte."""
    permission_classes = [IsActiveClient]

    def get(self, request):
        client = request.user.client
        payments = (m.Payment.objects.filter(Q(subscription__client=client) | Q(client=client))
                    .select_related("subscription__profile__account__service")
                    .order_by("-created_at")[:100])
        return Response([_serialize_payment(p) for p in payments])


class ClientDeviceCreateSerializer(serializers.Serializer):
    device_label = serializers.CharField(max_length=120)
    device_type = serializers.CharField(max_length=40, required=False, allow_blank=True, default="Smartphone")
    model = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    profile_id = serializers.IntegerField(required=False, allow_null=True)


class MyDevicesView(APIView):
    """Appareils enregistres et gestion par le client connecte."""
    permission_classes = [IsActiveClient]

    def get(self, request):
        client = request.user.client
        devices = (m.ClientDevice.objects.filter(client=client, status=m.ClientDevice.Status.ACTIVE)
                   .select_related("account__service")
                   .prefetch_related("profiles__account__service")
                   .order_by("-enrolled_at"))
        res = []
        for d in devices:
            linked = [{"id": p.id, "name": p.name, "service": p.account.service.name} for p in d.profiles.all()]
            srv_set = {lp["service"] for lp in linked}
            if d.account_id and d.account.service_id:
                srv_set.add(d.account.service.name)
            srv_list = sorted(srv_set)
            res.append({
                "id": d.id,
                "service": ", ".join(srv_list) if srv_list else "Non lié",
                "services": srv_list,
                "profiles": linked,
                "device_label": d.device_label,
                "device_type": d.device_type or "Appareil",
                "model": d.model,
                "activated_at": d.activated_at.isoformat() if d.activated_at else None,
                "enrolled_at": d.enrolled_at.isoformat() if d.enrolled_at else None,
                "status": d.status,
            })
        return Response(res)

    def post(self, request):
        client = request.user.client
        ser = ClientDeviceCreateSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        d = ser.validated_data
        profile = None
        if d.get("profile_id"):
            sub = m.Subscription.objects.filter(
                client=client, profile_id=d["profile_id"], status__in=LIVE
            ).select_related("profile").first()
            if not sub:
                return Response({"detail": "Profil introuvable pour votre compte."}, status=400)
            profile = sub.profile

        device = m.ClientDevice.objects.create(
            client=client,
            account=profile.account if profile else None,
            device_label=d["device_label"].strip(),
            device_type=(d.get("device_type") or "Smartphone").strip(),
            model=(d.get("model") or "").strip(),
            activated_at=timezone.localdate(),
            status=m.ClientDevice.Status.ACTIVE,
        )
        if profile:
            profile.device = device
            profile.save(update_fields=["device"])
        return Response({
            "id": device.id,
            "device_label": device.device_label,
            "device_type": device.device_type,
            "model": device.model,
            "status": device.status,
        }, status=201)


class MyDeviceDetailView(APIView):
    """Suppression d'un appareil par le client connecte."""
    permission_classes = [IsActiveClient]

    def delete(self, request, pk):
        client = request.user.client
        device = get_object_or_404(
            m.ClientDevice, pk=pk, client=client, status=m.ClientDevice.Status.ACTIVE
        )
        m.Profile.objects.filter(device=device).update(device=None)
        device.status = m.ClientDevice.Status.REMOVED
        device.save(update_fields=["status"])
        return Response(status=204)


class NewDeviceInlineSerializer(serializers.Serializer):
    device_label = serializers.CharField(max_length=120)
    device_type = serializers.CharField(max_length=40, required=False, allow_blank=True, default="Smartphone")
    model = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")


class OfferCheckoutSerializer(serializers.Serializer):
    offer_id = serializers.CharField(max_length=60)
    months = serializers.ChoiceField(choices=[1, 3, 6])
    operator = serializers.ChoiceField(choices=list(OPERATORS))
    phone = serializers.CharField(max_length=30)
    device_id = serializers.IntegerField(required=False, allow_null=True)
    new_device = NewDeviceInlineSerializer(required=False, allow_null=True)


class OfferCheckoutView(APIView):
    """Achat direct d'une offre (individuelle ou mixte) avec choix duree + appareil + paiement."""
    permission_classes = [IsActiveClient]
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = "pay"

    def post(self, request):
        client = request.user.client
        ser = OfferCheckoutSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        data = ser.validated_data

        offer_obj = (
            m.Offer.objects.prefetch_related("services")
            .filter(slug=data["offer_id"], is_active=True)
            .first()
        )
        if not offer_obj:
            return Response({"detail": "Offre introuvable."}, status=400)

        if not data.get("device_id") and not data.get("new_device"):
            return Response({"detail": "Sélectionne un appareil existant ou crée-en un nouveau."}, status=400)

        months = int(data["months"])
        discounts = offer_obj.duration_discounts or {"1": 0, "3": 5, "6": 10}
        disc_pct = float(discounts.get(str(months), 0))
        total_net = round(offer_obj.price_fcfa * months * (1.0 - disc_pct / 100.0))
        service_names = [s.name for s in offer_obj.services.all()]
        if not service_names:
            return Response({"detail": "Cette offre n'est associée à aucun service."}, status=400)
        today = timezone.localdate()

        try:
            with transaction.atomic():
                if data.get("device_id"):
                    device = m.ClientDevice.objects.filter(
                        pk=data["device_id"], client=client, status=m.ClientDevice.Status.ACTIVE
                    ).first()
                    if not device:
                        raise services.ServiceError("Appareil introuvable.")
                else:
                    nd = data["new_device"]
                    device = m.ClientDevice.objects.create(
                        client=client,
                        device_label=nd["device_label"].strip(),
                        device_type=(nd.get("device_type") or "Smartphone").strip(),
                        model=(nd.get("model") or "").strip(),
                        activated_at=today,
                        status=m.ClientDevice.Status.ACTIVE,
                    )

                per_service_price = max(1, round(offer_obj.price_fcfa / len(service_names)))
                for srv_name in service_names:
                    candidates = (
                        m.Profile.objects.select_related("account__plan", "account__service")
                        .filter(
                            account__service__name__iexact=srv_name,
                            account__status=m.Account.Status.ACTIVE,
                            status=m.Profile.Status.FREE,
                        )
                        .order_by("id")
                    )
                    has_free = False
                    for cand in candidates:
                        live_count = m.Subscription.objects.filter(
                            profile__account=cand.account,
                            status__in=LIVE,
                        ).count()
                        if live_count < cand.account.plan.max_streams:
                            has_free = True
                            break
                    if not has_free:
                        raise services.ServiceError(
                            f"Aucun profil libre disponible pour {srv_name} pour le moment."
                        )

                payment, initiated = flow.start_payment(
                    client,
                    None,
                    data["operator"],
                    data["phone"],
                    amount_net_fcfa=total_net,
                    metadata={
                        "purchase": True,
                        "offer_id": offer_obj.slug,
                        "offer_title": offer_obj.title,
                        "months": months,
                        "device_id": device.id,
                        "service_names": service_names,
                        "per_service_price": per_service_price,
                    },
                )
        except services.ServiceError as exc:
            return service_error(exc)
        except ProviderError as exc:
            return Response({"detail": str(exc)}, status=502)

        return Response({
            "payment_id": payment.pk,
            "mode": initiated.mode,
            "url": initiated.url,
            "instructions": initiated.instructions,
            "amount_fcfa": initiated.charged,
        }, status=201)


# ------------------------------------------------------------- Operations admin

class AssignSerializer(serializers.Serializer):
    client_id = serializers.IntegerField()
    profile_id = serializers.IntegerField()
    monthly_price_fcfa = serializers.IntegerField(min_value=1)


class EndSerializer(serializers.Serializer):
    status = serializers.ChoiceField(choices=["expired", "cancelled"])
    reason = serializers.CharField(max_length=200)


class RotateSerializer(serializers.Serializer):
    new_password = serializers.CharField(min_length=8, max_length=128, write_only=True)
    reason = serializers.CharField(max_length=200, required=False, allow_blank=True, default="")


class EnrollSerializer(serializers.Serializer):
    client_id = serializers.IntegerField(required=False, allow_null=True)
    device_label = serializers.CharField(max_length=120)
    device_type = serializers.CharField(max_length=40, required=False, allow_blank=True, default="")
    activated_at = serializers.DateField(required=False, allow_null=True)
    location = serializers.CharField(max_length=120, required=False, allow_blank=True, default="")
    model = serializers.CharField(max_length=60, required=False, allow_blank=True, default="")
    is_admin_device = serializers.BooleanField(required=False, default=False)


class AdminView(APIView):
    permission_classes = [IsAdminUser]


class AssignView(AdminView):
    def post(self, request):
        d = AssignSerializer(data=request.data)
        d.is_valid(raise_exception=True)
        client = get_object_or_404(m.Client, pk=d.validated_data["client_id"])
        profile = get_object_or_404(m.Profile, pk=d.validated_data["profile_id"])
        try:
            sub = services.assign_profile(client, profile, d.validated_data["monthly_price_fcfa"])
        except services.ServiceError as exc:
            return service_error(exc)
        audit(request, "assign", sub, client=client.pk, profile=profile.pk)
        return Response({"id": sub.id, "next_due_date": sub.next_due_date}, status=201)


class EndView(AdminView):
    def post(self, request, pk):
        d = EndSerializer(data=request.data)
        d.is_valid(raise_exception=True)
        sub = get_object_or_404(m.Subscription, pk=pk)
        try:
            services.end_subscription(sub, d.validated_data["status"], d.validated_data["reason"])
        except services.ServiceError as exc:
            return service_error(exc)
        audit(request, "end", sub, status=d.validated_data["status"])
        return Response({"id": sub.id, "status": d.validated_data["status"]})


class RotatePasswordView(AdminView):
    def post(self, request, pk):
        d = RotateSerializer(data=request.data)
        d.is_valid(raise_exception=True)
        account = get_object_or_404(m.Account, pk=pk)
        services.rotate_password(account, d.validated_data["new_password"], request.user,
                                 d.validated_data["reason"])
        audit(request, "rotate_password", account)
        account.refresh_from_db()
        return Response({"next_rotation_due": account.next_rotation_due})


class EnrollDeviceView(AdminView):
    def post(self, request, pk):
        d = EnrollSerializer(data=request.data)
        d.is_valid(raise_exception=True)
        v = d.validated_data
        account = get_object_or_404(m.Account, pk=pk)
        client = get_object_or_404(m.Client, pk=v["client_id"]) if v.get("client_id") else None
        try:
            device = services.enroll_device(
                account, client, v["device_label"], v.get("activated_at"), v["device_type"],
                v["location"], v["model"], v["is_admin_device"])
        except services.ServiceError as exc:
            return service_error(exc)
        audit(request, "enroll_device", device)
        return Response({"id": device.id}, status=201)


class DashboardView(AdminView):
    def get(self, request):
        now = timezone.now()
        today = timezone.localdate()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        def total(qs, field):
            return qs.aggregate(t=Sum(field))["t"] or 0

        revenue = total(m.Payment.objects.filter(status=m.Payment.Status.SUCCESS, paid_at__gte=month_start),
                        "amount_net_fcfa")
        refunds = total(m.Refund.objects.filter(created_at__gte=month_start), "amount_fcfa")
        cost = total(m.AccountPurchase.objects.filter(purchased_at__gte=month_start.date()), "amount_fcfa")
        active_subs = m.Subscription.objects.filter(status=m.Subscription.Status.ACTIVE)
        live_accounts = m.Account.objects.filter(status=m.Account.Status.ACTIVE)
        stale = now - timedelta(days=7)
        return Response({
            "month": {"revenue_fcfa": revenue, "refunds_fcfa": refunds, "cost_fcfa": cost,
                      "margin_fcfa": revenue - refunds - cost},
            "active_subscriptions": active_subs.count(),
            "due_within_3_days": [
                {"subscription": s.id, "client": s.client.full_name, "due": s.next_due_date}
                for s in active_subs.filter(next_due_date__lte=today + timedelta(days=3))
                .select_related("client")],
            "rotations_due": list(live_accounts.filter(next_rotation_due__lte=today)
                                  .values_list("id", flat=True)),
            "accounts_to_audit": [a.id for a in live_accounts
                                  if a.last_device_audit_at is None or a.last_device_audit_at < stale],
            "webhooks_in_error": m.WebhookEvent.objects.filter(
                event_type="payment.complete", processed=False).count(),
        })


class DeviceAuditSerializer(serializers.Serializer):
    text = serializers.CharField(max_length=20000)
    profiles_text = serializers.CharField(required=False, allow_blank=True, default="", max_length=5000)
    dayfirst = serializers.BooleanField(required=False, default=True)


class DeviceAuditView(AdminView):
    def post(self, request, pk):
        d = DeviceAuditSerializer(data=request.data)
        d.is_valid(raise_exception=True)
        v = d.validated_data
        account = get_object_or_404(m.Account, pk=pk)
        profiles = device_import.parse_profile_names(v["profiles_text"]) if v["profiles_text"].strip() else None
        try:
            result = device_import.record_device_audit(account, v["text"], request.user, profiles, v["dayfirst"])
        except services.ServiceError as exc:
            return service_error(exc)
        audit(request, "device_audit", result["audit"])
        return Response(result["summary"], status=201)
