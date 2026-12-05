"""API REST dédiée au tableau de bord admin personnalisé (/dashboard/).

Toutes les vues héritent de AdminAPIView (IsAdminUser).
Endpoints :
  GET  /api/admin2/stats/              — KPIs & résumé financier
  GET  /api/admin2/clients/            — liste paginée
  GET  /api/admin2/clients/<id>/       — détail client
  GET  /api/admin2/payments/           — liste paginée (filtres: status, provider, operator)
  GET  /api/admin2/gateway-status/     — routage paiement + connectivité providers
  GET/POST /api/admin2/services/       — CRUD services
  PATCH/DELETE /api/admin2/services/<id>/
  GET/POST /api/admin2/plans/          — CRUD plans
  PATCH/DELETE /api/admin2/plans/<id>/
  GET/POST /api/admin2/accounts/       — CRUD comptes
  PATCH/DELETE /api/admin2/accounts/<id>/
  GET/POST /api/admin2/profiles/       — CRUD profils
  PATCH/DELETE /api/admin2/profiles/<id>/
  GET/POST /api/admin2/offers/         — CRUD offres
  PATCH/DELETE /api/admin2/offers/<id>/
  GET/POST /api/admin2/trending/       — CRUD tendances
  PATCH/DELETE /api/admin2/trending/<id>/
"""
import json
import logging
import urllib.error
import urllib.request
from datetime import timedelta, date

from django.conf import settings
from django.db.models import Count, Sum, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework import serializers
from rest_framework.authentication import SessionAuthentication, TokenAuthentication
from rest_framework.permissions import IsAdminUser
from rest_framework.response import Response
from rest_framework.views import APIView

from . import models as m
from . import crypto, device_import
from .payments.routing import PROVIDERS, OPERATORS, get_payment_routing
from .services import ServiceError

logger = logging.getLogger(__name__)


class AdminAPIView(APIView):
    """Vue de base pour le dashboard admin — accepte la session Django ET les tokens DRF."""
    permission_classes = [IsAdminUser]
    authentication_classes = [SessionAuthentication, TokenAuthentication]


# ---------------------------------------------------------------- KPIs / Stats

class StatsView(AdminAPIView):
    def get(self, request):
        now = timezone.now()
        today = timezone.localdate()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        prev_month_start = (month_start - timedelta(days=1)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        def _sum(qs, field):
            return qs.aggregate(t=Sum(field))["t"] or 0

        success_payments = m.Payment.objects.filter(status=m.Payment.Status.SUCCESS)
        # Use created_at as fallback when paid_at not set
        month_payments = success_payments.filter(created_at__gte=month_start)
        prev_payments = success_payments.filter(created_at__gte=prev_month_start, created_at__lt=month_start)

        revenue_month = _sum(month_payments, "amount_net_fcfa")
        revenue_prev = _sum(prev_payments, "amount_net_fcfa")
        revenue_total = _sum(success_payments, "amount_net_fcfa")

        try:
            refunds_month = _sum(m.Refund.objects.filter(created_at__gte=month_start), "amount_fcfa")
        except Exception:
            refunds_month = 0
        try:
            cost_month = _sum(m.AccountPurchase.objects.filter(purchased_at__gte=month_start.date()), "amount_fcfa")
            cost_total = _sum(m.AccountPurchase.objects.all(), "amount_fcfa")
        except Exception:
            cost_month = 0
            cost_total = 0
        try:
            refunds_total = _sum(m.Refund.objects.all(), "amount_fcfa")
        except Exception:
            refunds_total = 0

        active_subs = m.Subscription.objects.filter(status=m.Subscription.Status.ACTIVE)
        total_clients = m.Client.objects.count()
        new_clients_month = m.Client.objects.filter(user__date_joined__gte=month_start).count()
        pending_payments = m.Payment.objects.filter(status=m.Payment.Status.PENDING).count()
        profiles_free = m.Profile.objects.filter(
            account__status=m.Account.Status.ACTIVE, status=m.Profile.Status.FREE
        ).count()
        profiles_occupied = m.Profile.objects.filter(
            account__status=m.Account.Status.ACTIVE, status=m.Profile.Status.OCCUPIED
        ).count()
        profiles_total = m.Profile.objects.filter(account__status=m.Account.Status.ACTIVE).count()

        # Revenus vs Dépenses 6 derniers mois (mensuel)
        monthly_trend = []
        for i in range(5, -1, -1):
            ref = now - timedelta(days=30 * i)
            ms = ref.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            me_day = (ms + timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            rev = _sum(success_payments.filter(created_at__gte=ms, created_at__lt=me_day), "amount_net_fcfa")
            exp = _sum(m.AccountPurchase.objects.filter(purchased_at__gte=ms.date(), purchased_at__lt=me_day.date()), "amount_fcfa")
            ref_m = _sum(m.Refund.objects.filter(created_at__gte=ms, created_at__lt=me_day), "amount_fcfa")
            monthly_trend.append({
                "month": ms.strftime("%b %Y"),
                "revenue_fcfa": rev,
                "expenses_fcfa": exp,
                "refunds_fcfa": ref_m,
                "net_fcfa": rev - exp - ref_m,
            })

        # Répartition par provider
        provider_breakdown = list(
            success_payments.values("provider").annotate(total=Sum("amount_net_fcfa"), count=Count("id"))
        )

        # Abonnements actifs par service
        subs_by_service = []
        for svc in m.Service.objects.filter(is_active=True):
            count = active_subs.filter(profile__account__service=svc).count()
            subs_by_service.append({"service": svc.name, "count": count})

        # Paiements récents (10)
        recent_payments = []
        for p in m.Payment.objects.select_related("subscription__client", "client").order_by("-created_at")[:10]:
            client = p.subscription.client if p.subscription_id else p.client
            recent_payments.append({
                "id": p.pk,
                "client": client.full_name if client else "—",
                "amount_fcfa": p.amount_net_fcfa,
                "status": p.status,
                "provider": p.provider,
                "created_at": p.created_at.isoformat(),
            })

        # Nouveaux clients (5)
        recent_clients = []
        for c in m.Client.objects.select_related("user").order_by("-created_at")[:5]:
            recent_clients.append({
                "id": c.pk,
                "full_name": c.full_name,
                "email": (c.user.email if c.user_id else c.email) or "—",
                "status": c.status,
                "date_joined": (c.user.date_joined if c.user_id else c.created_at).isoformat(),
            })

        return Response({
            "kpis": {
                "revenue_month_fcfa": revenue_month,
                "revenue_prev_month_fcfa": revenue_prev,
                "revenue_total_fcfa": revenue_total,
                "refunds_month_fcfa": refunds_month,
                "cost_month_fcfa": cost_month,
                "margin_month_fcfa": revenue_month - refunds_month - cost_month,
                "cost_total_fcfa": cost_total,
                "net_total_fcfa": revenue_total - refunds_total - cost_total,
                "active_subscriptions": active_subs.count(),
                "total_clients": total_clients,
                "new_clients_month": new_clients_month,
                "pending_payments": pending_payments,
                "profiles_free": profiles_free,
                "profiles_occupied": profiles_occupied,
                "profiles_total": profiles_total,
            },
            "monthly_trend": monthly_trend,
            "provider_breakdown": provider_breakdown,
            "subs_by_service": subs_by_service,
            "recent_payments": recent_payments,
            "recent_clients": recent_clients,
        })


# ---------------------------------------------------------------- Clients

class ClientListView(AdminAPIView):
    def get(self, request):
        q = request.GET.get("q", "").strip()
        status = request.GET.get("status", "")
        page = max(int(request.GET.get("page", 1)), 1)
        per_page = 20

        qs = m.Client.objects.select_related("user").order_by("-user__date_joined")
        if q:
            qs = qs.filter(Q(full_name__icontains=q) | Q(user__email__icontains=q) | Q(whatsapp__icontains=q))
        if status:
            qs = qs.filter(status=status)

        total = qs.count()
        clients = qs[(page - 1) * per_page: page * per_page]

        data = []
        for c in clients:
            active_sub_count = m.Subscription.objects.filter(client=c, status=m.Subscription.Status.ACTIVE).count()
            total_paid = m.Payment.objects.filter(
                subscription__client=c, status=m.Payment.Status.SUCCESS
            ).aggregate(t=Sum("amount_net_fcfa"))["t"] or 0
            data.append({
                "id": c.pk,
                "full_name": c.full_name,
                "email": (c.user.email if c.user_id else c.email) or "—",
                "whatsapp": c.whatsapp,
                "status": c.status,
                "active_subscriptions": active_sub_count,
                "total_paid_fcfa": total_paid,
                "date_joined": (c.user.date_joined if c.user_id else c.created_at).isoformat(),
            })

        return Response({"total": total, "page": page, "per_page": per_page, "results": data})


class ClientDetailView(AdminAPIView):
    def get(self, request, pk):
        c = get_object_or_404(m.Client.objects.select_related("user"), pk=pk)
        subs = m.Subscription.objects.filter(client=c).select_related(
            "profile__account__service").order_by("-started_at")
        payments = m.Payment.objects.filter(subscription__client=c).order_by("-created_at")[:20]
        devices = m.ClientDevice.objects.filter(client=c)
        events = m.AuthEvent.objects.filter(client=c).order_by("-created_at")[:10]

        return Response({
            "id": c.pk,
            "full_name": c.full_name,
            "email": (c.user.email if c.user_id else c.email) or "—",
            "whatsapp": c.whatsapp,
            "status": c.status,
            "subscriptions": [{
                "id": s.pk,
                "service": s.profile.account.service.name if s.profile_id else "—",
                "profile": s.profile.name if s.profile_id else "—",
                "status": s.status,
                "start_date": s.started_at.isoformat() if s.started_at else None,
                "end_date": s.next_due_date.isoformat() if s.next_due_date else None,
                "monthly_price_fcfa": s.monthly_price_fcfa,
            } for s in subs],
            "payments": [{
                "id": p.pk,
                "amount_fcfa": p.amount_net_fcfa,
                "status": p.status,
                "provider": p.provider,
                "created_at": p.created_at.isoformat(),
            } for p in payments],
            "devices": [{
                "id": d.pk,
                "label": d.device_label,
                "type": d.device_type,
                "model": d.model,
            } for d in devices],
            "auth_events": [{
                "success": e.success,
                "ip": e.ip_address,
                "created_at": e.created_at.isoformat(),
            } for e in events],
        })


# ---------------------------------------------------------------- Payments

class PaymentListView(AdminAPIView):
    def get(self, request):
        status = request.GET.get("status", "")
        provider = request.GET.get("provider", "")
        page = max(int(request.GET.get("page", 1)), 1)
        per_page = 25

        qs = m.Payment.objects.select_related("subscription__client", "client").order_by("-created_at")
        if status:
            qs = qs.filter(status=status)
        if provider:
            qs = qs.filter(provider=provider)

        total = qs.count()
        items = qs[(page - 1) * per_page: page * per_page]

        return Response({
            "total": total,
            "page": page,
            "per_page": per_page,
            "results": [{
                "id": p.pk,
                "client": (p.subscription.client.full_name if p.subscription_id else (p.client.full_name if p.client_id else "—")),
                "client_id": p.subscription.client_id if p.subscription_id else p.client_id,
                "amount_fcfa": p.amount_net_fcfa,
                "status": p.status,
                "provider": p.provider,
                "provider_reference": p.provider_reference,
                "created_at": p.created_at.isoformat(),
                "paid_at": p.paid_at.isoformat() if getattr(p, "paid_at", None) else None,
            } for p in items],
        })


# ---------------------------------------------------------------- Accounting

class AccountingView(AdminAPIView):
    def get(self, request):
        now = timezone.now()
        month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)

        def _sum(qs, field):
            return qs.aggregate(t=Sum(field))["t"] or 0

        success_payments = m.Payment.objects.filter(status=m.Payment.Status.SUCCESS)

        rev_month = _sum(success_payments.filter(created_at__gte=month_start), "amount_net_fcfa")
        exp_month = _sum(m.AccountPurchase.objects.filter(purchased_at__gte=month_start.date()), "amount_fcfa")
        ref_month = _sum(m.Refund.objects.filter(created_at__gte=month_start), "amount_fcfa")

        rev_total = _sum(success_payments, "amount_net_fcfa")
        exp_total = _sum(m.AccountPurchase.objects.all(), "amount_fcfa")
        ref_total = _sum(m.Refund.objects.all(), "amount_fcfa")

        # 12 derniers mois (du plus récent au plus ancien pour le tableau)
        monthly = []
        for i in range(0, 12):
            y = now.year
            mo = now.month - i
            while mo <= 0:
                mo += 12
                y -= 1
            ms = now.replace(year=y, month=mo, day=1, hour=0, minute=0, second=0, microsecond=0)
            me_day = (ms + timedelta(days=32)).replace(day=1, hour=0, minute=0, second=0, microsecond=0)
            rev = _sum(success_payments.filter(created_at__gte=ms, created_at__lt=me_day), "amount_net_fcfa")
            exp = _sum(m.AccountPurchase.objects.filter(purchased_at__gte=ms.date(), purchased_at__lt=me_day.date()), "amount_fcfa")
            ref_m = _sum(m.Refund.objects.filter(created_at__gte=ms, created_at__lt=me_day), "amount_fcfa")
            monthly.append({
                "month": ms.strftime("%b %Y"),
                "revenue_fcfa": rev,
                "expenses_fcfa": exp,
                "refunds_fcfa": ref_m,
                "net_fcfa": rev - exp - ref_m,
            })

        purchases = m.AccountPurchase.objects.select_related("account__service").order_by("-purchased_at", "-id")[:50]
        return Response({
            "month": {
                "revenue_fcfa": rev_month,
                "expenses_fcfa": exp_month,
                "refunds_fcfa": ref_month,
                "net_fcfa": rev_month - exp_month - ref_month,
            },
            "total": {
                "revenue_fcfa": rev_total,
                "expenses_fcfa": exp_total,
                "refunds_fcfa": ref_total,
                "net_fcfa": rev_total - exp_total - ref_total,
            },
            "monthly": monthly,
            "purchases": [{
                "id": p.pk,
                "account_id": p.account_id,
                "account_label": f"{p.account.service.name} ({p.account.email})" if p.account_id else "—",
                "purchased_at": p.purchased_at.isoformat(),
                "amount_usd": str(p.amount_usd),
                "exchange_rate_fcfa": str(p.exchange_rate_fcfa),
                "amount_fcfa": p.amount_fcfa,
                "note": p.note,
            } for p in purchases],
        })


class PurchaseSerializer(serializers.ModelSerializer):
    account_label = serializers.SerializerMethodField()

    class Meta:
        model = m.AccountPurchase
        fields = ["id", "account", "account_label", "purchased_at", "amount_usd", "exchange_rate_fcfa", "amount_fcfa", "note"]

    def get_account_label(self, obj):
        return f"{obj.account.service.name} ({obj.account.email})" if obj.account_id else "—"


class PurchaseListView(AdminAPIView):
    def get(self, request):
        qs = m.AccountPurchase.objects.select_related("account__service").order_by("-purchased_at", "-id")[:100]
        return Response(PurchaseSerializer(qs, many=True).data)

    def post(self, request):
        ser = PurchaseSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        m.AuditLog.objects.create(
            user=request.user, action="create", model_name="AccountPurchase",
            object_id=str(obj.pk), changes={"amount_fcfa": obj.amount_fcfa, "note": obj.note},
        )
        return Response(PurchaseSerializer(obj).data, status=201)


class PurchaseDetailView(AdminAPIView):
    def delete(self, request, pk):
        obj = get_object_or_404(m.AccountPurchase, pk=pk)
        obj.delete()
        return Response(status=204)


# ---------------------------------------------------------------- Gateway status

_PROVIDER_KEY_NAMES = {
    "fapshi": ("FAPSHI_API_USER", "FAPSHI_API_KEY"),
    "saspay": ("SASPAY_API_KEY", "SASPAY_WEBHOOK_SECRET"),
    "notchpay": ("NOTCHPAY_PUBLIC_KEY", "NOTCHPAY_WEBHOOK_HASH"),
}


def _provider_keys_status(name):
    """Retourne le statut (configurée/manquante) de chaque clé d'un agrégateur, sans jamais exposer sa valeur."""
    return [
        {"key": k, "configured": bool(getattr(settings, k, ""))}
        for k in _PROVIDER_KEY_NAMES.get(name, ())
    ]


def _provider_credentials_ok(name):
    """Vérifie si toutes les clés API requises sont définies dans l'environnement."""
    keys = _provider_keys_status(name)
    return bool(keys) and all(item["configured"] for item in keys)


def _check_provider(name):
    """Teste la connectivité HTTP vers le provider (health ping)."""
    try:
        if name == "fapshi":
            base = getattr(settings, "FAPSHI_BASE_URL", "").rstrip("/")
            if not base:
                return {"reachable": False, "error": "URL non configurée"}
            req = urllib.request.Request(
                f"{base}/services",
                headers={
                    "apiuser": getattr(settings, "FAPSHI_API_USER", ""),
                    "apikey": getattr(settings, "FAPSHI_API_KEY", ""),
                },
            )
        elif name == "saspay":
            base = getattr(settings, "SASPAY_BASE_URL", "").rstrip("/")
            if not base:
                return {"reachable": False, "error": "URL non configurée"}
            req = urllib.request.Request(
                f"{base}/balance",
                headers={"Authorization": f"Bearer {getattr(settings, 'SASPAY_API_KEY', '')}"},
            )
        elif name == "notchpay":
            key = getattr(settings, "NOTCHPAY_PUBLIC_KEY", "")
            if not key:
                return {"reachable": False, "error": "Clé publique non configurée"}
            req = urllib.request.Request(
                "https://api.notchpay.co/payments",
                headers={"Authorization": key, "Accept": "application/json"},
            )
        else:
            return {"reachable": False, "error": "Inconnu"}

        try:
            with urllib.request.urlopen(req, timeout=4) as resp:
                return {"reachable": resp.status < 500, "http_status": resp.status}
        except urllib.error.HTTPError as http_err:
            # 4xx (ex: 404 sur fake_providers) prouve que le serveur répond
            return {"reachable": http_err.code < 500, "http_status": http_err.code}
    except Exception as exc:
        return {"reachable": False, "error": str(exc)[:120]}


class GatewayStatusView(AdminAPIView):
    def _build_payload(self):
        routing = get_payment_routing()
        rows = []
        for op_code, op_label in OPERATORS.items():
            provider_name = routing.get(op_code, "")
            ping = _check_provider(provider_name) if provider_name else {"reachable": False, "error": "Non routé"}
            last_wh = m.WebhookEvent.objects.filter(provider=provider_name).order_by("-received_at").first() if provider_name else None
            rows.append({
                "operator_code": op_code,
                "operator_label": op_label,
                "provider": provider_name,
                "reachable": ping.get("reachable"),
                "ping_error": ping.get("error"),
                "credentials_configured": _provider_credentials_ok(provider_name),
                "last_webhook_at": last_wh.received_at.isoformat() if last_wh else None,
                "webhooks_in_error": m.WebhookEvent.objects.filter(
                    provider=provider_name, processed=False).count() if provider_name else 0,
            })

        providers_status = []
        for prov in PROVIDERS.keys():
            ping = _check_provider(prov)
            providers_status.append({
                "name": prov,
                "credentials_configured": _provider_credentials_ok(prov),
                "keys": _provider_keys_status(prov),
                "reachable": ping.get("reachable"),
                "ping_error": ping.get("error"),
                "webhooks_in_error": m.WebhookEvent.objects.filter(provider=prov, processed=False).count(),
            })

        return {
            "routing": rows,
            "available_providers": list(PROVIDERS.keys()),
            "providers_status": providers_status,
        }

    def get(self, request):
        return Response(self._build_payload())

    def post(self, request):
        updates = {}
        if "routing" in request.data and isinstance(request.data["routing"], dict):
            updates = request.data["routing"]
        elif "operator" in request.data and "provider" in request.data:
            updates = {request.data["operator"]: request.data["provider"]}
        else:
            return Response({"detail": "Paramètres invalides."}, status=400)

        for op, prov in updates.items():
            op_clean = str(op).strip().lower()
            prov_clean = str(prov).strip().lower()
            if op_clean not in OPERATORS:
                return Response({"detail": f"Opérateur inconnu : {op_clean}"}, status=400)
            if prov_clean not in PROVIDERS:
                return Response({"detail": f"Agrégateur inconnu : {prov_clean}"}, status=400)
            m.PaymentRouting.objects.update_or_create(
                operator=op_clean,
                defaults={"provider": prov_clean, "updated_by": request.user},
            )
            m.AuditLog.objects.create(
                user=request.user,
                action="update_routing",
                model_name="PaymentRouting",
                object_id=op_clean,
                changes={"operator": op_clean, "provider": prov_clean},
            )

        return Response(self._build_payload())


# ---------------------------------------------------------------- Services CRUD

class ServiceSerializer(serializers.ModelSerializer):
    class Meta:
        model = m.Service
        fields = ["id", "name", "is_active"]


class ServiceListView(AdminAPIView):
    def get(self, request):
        return Response(ServiceSerializer(m.Service.objects.all(), many=True).data)

    def post(self, request):
        ser = ServiceSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(ServiceSerializer(obj).data, status=201)


class ServiceDetailView(AdminAPIView):
    def patch(self, request, pk):
        obj = get_object_or_404(m.Service, pk=pk)
        ser = ServiceSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ServiceSerializer(obj).data)

    def delete(self, request, pk):
        obj = get_object_or_404(m.Service, pk=pk)
        obj.delete()
        return Response(status=204)


# ---------------------------------------------------------------- Plans CRUD

class PlanSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="service.name", read_only=True)

    class Meta:
        model = m.Plan
        fields = ["id", "service", "service_name", "name", "price_usd", "max_streams", "max_profiles"]


class PlanListView(AdminAPIView):
    def get(self, request):
        return Response(PlanSerializer(m.Plan.objects.select_related("service").all(), many=True).data)

    def post(self, request):
        ser = PlanSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(PlanSerializer(obj).data, status=201)


class PlanDetailView(AdminAPIView):
    def patch(self, request, pk):
        obj = get_object_or_404(m.Plan, pk=pk)
        ser = PlanSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(PlanSerializer(obj).data)

    def delete(self, request, pk):
        get_object_or_404(m.Plan, pk=pk).delete()
        return Response(status=204)


# ---------------------------------------------------------------- Accounts CRUD

class AccountSerializer(serializers.ModelSerializer):
    service_name = serializers.CharField(source="service.name", read_only=True)
    plan_name = serializers.CharField(source="plan.name", read_only=True)
    password_write = serializers.CharField(write_only=True, required=False, allow_blank=True)

    class Meta:
        model = m.Account
        fields = ["id", "service", "service_name", "plan", "plan_name", "email",
                  "password_write", "status", "next_rotation_due", "notes"]

    def create(self, validated_data):
        pw = validated_data.pop("password_write", "")
        obj = m.Account(**validated_data)
        if pw:
            obj.set_password(pw)
        else:
            obj.password_enc = ""
        obj.save()
        return obj

    def update(self, instance, validated_data):
        pw = validated_data.pop("password_write", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        if pw:
            instance.set_password(pw)
        instance.save()
        return instance


class AccountListView(AdminAPIView):
    def get(self, request):
        qs = m.Account.objects.select_related("service", "plan").order_by("service__name", "id")
        return Response(AccountSerializer(qs, many=True).data)

    def post(self, request):
        ser = AccountSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(AccountSerializer(obj).data, status=201)


class AccountDetailView(AdminAPIView):
    def get(self, request, pk):
        obj = get_object_or_404(m.Account.objects.select_related("service", "plan"), pk=pk)
        profiles = m.Profile.objects.filter(account=obj).select_related("device")
        data = AccountSerializer(obj).data
        data["profiles"] = [{
            "id": p.pk,
            "name": p.name,
            "pin": p.pin,
            "status": p.status,
            "device": p.device.device_label if p.device_id else None,
        } for p in profiles]
        return Response(data)

    def patch(self, request, pk):
        obj = get_object_or_404(m.Account, pk=pk)
        ser = AccountSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(AccountSerializer(obj).data)

    def delete(self, request, pk):
        get_object_or_404(m.Account, pk=pk).delete()
        return Response(status=204)


class AccountDeviceAuditView(AdminAPIView):
    def post(self, request, pk):
        account = get_object_or_404(m.Account, pk=pk)
        text = request.data.get("text", "")
        profiles_text = request.data.get("profiles_text", "")
        platform = request.data.get("platform", "crunchyroll")
        dayfirst = bool(request.data.get("dayfirst", True))
        if not str(text).strip():
            return Response({"detail": "Colle le texte de la page des appareils."}, status=400)
        profiles = device_import.parse_profile_names(profiles_text) if str(profiles_text).strip() else None
        try:
            result = device_import.record_device_audit(
                account, text, request.user, profiles, dayfirst=dayfirst, platform=platform
            )
        except ServiceError as exc:
            return Response({"detail": str(exc)}, status=400)
        m.AuditLog.objects.create(
            user=request.user, action="device_audit", model_name="DeviceAudit",
            object_id=str(result["audit"].pk), changes={"account": account.pk, "platform": platform},
        )
        return Response(result["summary"])


# ---------------------------------------------------------------- Profiles CRUD

class ProfileSerializer(serializers.ModelSerializer):
    account_email = serializers.SerializerMethodField()

    class Meta:
        model = m.Profile
        fields = ["id", "account", "account_email", "name", "pin", "status", "device"]

    def get_account_email(self, obj):
        try:
            return crypto.decrypt(obj.account.email_enc)
        except Exception:
            return "—"


class ProfileListView(AdminAPIView):
    def get(self, request):
        account_id = request.GET.get("account")
        qs = m.Profile.objects.select_related("account").order_by("account_id", "id")
        if account_id:
            qs = qs.filter(account_id=account_id)
        return Response(ProfileSerializer(qs, many=True).data)

    def post(self, request):
        ser = ProfileSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(ProfileSerializer(obj).data, status=201)


class ProfileDetailView(AdminAPIView):
    def patch(self, request, pk):
        obj = get_object_or_404(m.Profile, pk=pk)
        ser = ProfileSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(ProfileSerializer(obj).data)

    def delete(self, request, pk):
        get_object_or_404(m.Profile, pk=pk).delete()
        return Response(status=204)


# ---------------------------------------------------------------- Offers CRUD

class OfferSerializer(serializers.ModelSerializer):
    services_ids = serializers.PrimaryKeyRelatedField(
        source="services", queryset=m.Service.objects.all(), many=True, write_only=True, required=False)
    services_names = serializers.SerializerMethodField()

    class Meta:
        model = m.Offer
        fields = [
            "id", "slug", "offer_type", "category", "badge", "title", "subtitle",
            "services_ids", "services_names", "price_fcfa", "original_price_fcfa",
            "features", "duration_discounts", "sort_order", "is_active", "created_at",
        ]
        read_only_fields = ["id", "created_at"]

    def get_services_names(self, obj):
        return list(obj.services.values_list("name", flat=True))

    def create(self, validated_data):
        services = validated_data.pop("services", [])
        obj = m.Offer.objects.create(**validated_data)
        obj.services.set(services)
        return obj

    def update(self, instance, validated_data):
        services = validated_data.pop("services", None)
        for attr, val in validated_data.items():
            setattr(instance, attr, val)
        instance.save()
        if services is not None:
            instance.services.set(services)
        return instance


class OfferListView(AdminAPIView):
    def get(self, request):
        qs = m.Offer.objects.prefetch_related("services").order_by("sort_order", "id")
        return Response(OfferSerializer(qs, many=True).data)

    def post(self, request):
        ser = OfferSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(OfferSerializer(obj).data, status=201)


class OfferDetailView(AdminAPIView):
    def get(self, request, pk):
        obj = get_object_or_404(m.Offer.objects.prefetch_related("services"), pk=pk)
        return Response(OfferSerializer(obj).data)

    def patch(self, request, pk):
        obj = get_object_or_404(m.Offer, pk=pk)
        ser = OfferSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(OfferSerializer(obj).data)

    def delete(self, request, pk):
        get_object_or_404(m.Offer, pk=pk).delete()
        return Response(status=204)


# ---------------------------------------------------------------- Trending CRUD

class TrendingSerializer(serializers.ModelSerializer):
    poster_url = serializers.SerializerMethodField()

    class Meta:
        model = m.TrendingItem
        fields = [
            "id", "rank", "title", "category", "platform", "subtitle",
            "badge", "badge_hot", "offer_target", "poster_file", "poster_path",
            "poster_url", "is_active",
        ]

    def get_poster_url(self, obj):
        return obj.get_poster_url()


class TrendingListView(AdminAPIView):
    def get(self, request):
        qs = m.TrendingItem.objects.order_by("rank", "id")
        return Response(TrendingSerializer(qs, many=True).data)

    def post(self, request):
        ser = TrendingSerializer(data=request.data)
        ser.is_valid(raise_exception=True)
        obj = ser.save()
        return Response(TrendingSerializer(obj).data, status=201)


class TrendingDetailView(AdminAPIView):
    def patch(self, request, pk):
        obj = get_object_or_404(m.TrendingItem, pk=pk)
        # Support multipart (poster upload)
        ser = TrendingSerializer(obj, data=request.data, partial=True)
        ser.is_valid(raise_exception=True)
        ser.save()
        return Response(TrendingSerializer(obj).data)

    def delete(self, request, pk):
        get_object_or_404(m.TrendingItem, pk=pk).delete()
        return Response(status=204)
