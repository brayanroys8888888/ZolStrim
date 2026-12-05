"""Cycle d'un paiement : demarrer, verifier aupres du fournisseur, creditez l'abonnement (une seule fois)."""
import logging
import uuid
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

from core.models import Account, Client, ClientDevice, Payment, Profile, Subscription
from core.services import ServiceError, add_months, extend_subscription

from .base import ProviderError, Status, cameroon_local_number
from .routing import get_payment_routing, provider_by_name, provider_for

logger = logging.getLogger(__name__)
LIVE = (Subscription.Status.ACTIVE, Subscription.Status.SUSPENDED)


def start_payment(client: Client, subscription: Subscription | None, operator: str, raw_phone: str,
                  amount_net_fcfa: int | None = None, metadata: dict | None = None):
    """Cree le paiement local (en attente) puis demande au fournisseur de l'operateur. Renvoie (paiement, Initiated)."""
    if client.status != Client.Status.ACTIVE:
        raise ServiceError("Compte client inactif.")

    sub = None
    if subscription is not None:
        sub = Subscription.objects.get(pk=subscription.pk)
        if sub.client_id != client.pk:
            raise ServiceError("Abonnement introuvable.")
        if sub.status not in LIVE:
            raise ServiceError("Cet abonnement est termine : contacte-nous pour un nouveau profil.")

    if operator not in get_payment_routing():
        raise ServiceError("Cet operateur n'est pas disponible pour le moment.")
    phone = cameroon_local_number(raw_phone)
    if phone is None:
        raise ServiceError("Numero invalide : 9 chiffres commencant par 6 (ex. 677123456).")

    # Evite d'envoyer deux demandes coup sur coup sur le telephone du client.
    since = timezone.now() - timedelta(seconds=settings.PAYMENT_PENDING_SECONDS)
    if sub is not None:
        pending = Payment.objects.filter(subscription=sub, status=Payment.Status.PENDING, created_at__gte=since)
    else:
        pending = Payment.objects.filter(
            client=client, subscription__isnull=True, status=Payment.Status.PENDING, created_at__gte=since
        )
    for previous in pending:
        refresh_payment(previous)           # il a peut-etre abouti ou echoue entre-temps
    if pending.filter(status=Payment.Status.PENDING).exists():
        raise ServiceError("Un paiement est deja en cours. Valide-le sur ton telephone, "
                           "ou reessaie dans une ou deux minutes.")

    net_amount = amount_net_fcfa if amount_net_fcfa is not None else (sub.monthly_price_fcfa if sub else 0)
    provider = provider_for(operator)
    charge = provider.charge_for(net_amount)
    payment = Payment.objects.create(
        client=client, subscription=sub, provider=provider.name, operator=operator,
        amount_net_fcfa=net_amount, provider_fee_fcfa=charge - net_amount,
        total_paid_fcfa=charge, provider_reference=f"pending-{uuid.uuid4().hex}",
        raw_payload=metadata or {},
        status=Payment.Status.PENDING)
    try:
        initiated = provider.initiate(payment=payment, client=client, operator=operator, phone=phone,
                                      amount_charge=charge, return_url=settings.PAYMENT_RETURN_URL)
    except ProviderError as exc:
        payment.status = Payment.Status.FAILED
        payment.note = str(exc)[:300]
        payment.save(update_fields=["status", "note"])
        raise
    payment.provider_reference = initiated.provider_reference
    payment.save(update_fields=["provider_reference"])
    return payment, initiated


@transaction.atomic
def settle(payment_id: int, status: Status):
    """Applique l'etat verifie chez le fournisseur. Idempotent : un paiement n'est credite qu'une fois.
    Renvoie (paiement, vient_d_etre_credite)."""
    payment = Payment.objects.select_for_update().get(pk=payment_id)
    if payment.status != Payment.Status.PENDING or status.state == "pending":
        return payment, False
    if status.state == "failed":
        payment.status = Payment.Status.FAILED
        payment.save(update_fields=["status"])
        return payment, False

    enough = ((status.net is not None and status.net >= payment.amount_net_fcfa)
              or (status.charged is not None and status.charged >= payment.total_paid_fcfa))
    if not enough:
        payment.status = Payment.Status.FAILED
        payment.note = f"Montant insuffisant (net {status.net}, debite {status.charged}) : a traiter a la main."
        payment.raw_payload = status.raw
        payment.save(update_fields=["status", "note", "raw_payload"])
        return payment, False

    charged = status.charged if status.charged is not None else payment.total_paid_fcfa
    meta = payment.raw_payload if isinstance(payment.raw_payload, dict) else {}
    payment.provider_fee_fcfa = max(charged - payment.amount_net_fcfa, 0)
    payment.total_paid_fcfa = payment.amount_net_fcfa + payment.provider_fee_fcfa
    payment.status = Payment.Status.SUCCESS
    payment.paid_at = timezone.now()
    payment.signature_verified = True
    if meta.get("purchase"):
        months = int(meta.get("months", 1))
        due = add_months(timezone.localdate(), months)
        sub_ids = meta.get("subscription_ids")
        if sub_ids:
            for sid in sub_ids:
                s = Subscription.objects.select_for_update().get(pk=sid)
                s.next_due_date = due
                s.grace_period_until = None
                s.status = Subscription.Status.ACTIVE
                s.save(update_fields=["next_due_date", "grace_period_until", "status"])
            payment.raw_payload = {**meta, "provider_raw": status.raw}
        else:
            # Nouvel achat : on alloue les profils et cree les abonnements UNIQUEMENT apres paiement valide.
            today = timezone.localdate()
            client = payment.client
            device = ClientDevice.objects.filter(pk=meta.get("device_id"), client=client).first()
            service_names = meta.get("service_names") or []
            per_service_price = int(meta.get("per_service_price") or payment.amount_net_fcfa or 1)
            created_subs = []
            for srv_name in service_names:
                candidates = (
                    Profile.objects.select_for_update()
                    .select_related("account__plan", "account__service")
                    .filter(
                        account__service__name__iexact=srv_name,
                        account__status=Account.Status.ACTIVE,
                        status=Profile.Status.FREE,
                    )
                    .order_by("id")
                )
                free_profile = None
                for cand in candidates:
                    live_count = Subscription.objects.filter(
                        profile__account=cand.account,
                        status__in=LIVE,
                    ).count()
                    if live_count < cand.account.plan.max_streams:
                        free_profile = cand
                        break
                if free_profile is None:
                    payment.note = f"Paiement recu mais aucun profil libre pour {srv_name} : a attribuer a la main."
                    continue
                sub = Subscription.objects.create(
                    client=client,
                    profile=free_profile,
                    monthly_price_fcfa=per_service_price,
                    started_at=today,
                    next_due_date=due,
                    status=Subscription.Status.ACTIVE,
                )
                free_profile.status = Profile.Status.OCCUPIED
                if device:
                    free_profile.device = device
                free_profile.save(update_fields=["status", "device"])
                created_subs.append(sub)
            if created_subs:
                payment.subscription = created_subs[0]
            payment.raw_payload = {
                **meta,
                "subscription_ids": [s.id for s in created_subs],
                "provider_raw": status.raw,
            }
    elif payment.subscription_id:
        payment.raw_payload = status.raw
        sub = Subscription.objects.select_for_update().get(pk=payment.subscription_id)
        try:
            extend_subscription(sub)
        except ServiceError as exc:   # argent recu mais abonnement termine : on garde la trace, sans perdre le paiement
            payment.note = str(exc)[:300]
    payment.save()
    return payment, True


def refresh_payment(payment: Payment) -> Payment:
    """Interroge le fournisseur (jamais de confiance dans un webhook seul) et applique le resultat."""
    if payment.status != Payment.Status.PENDING or not payment.provider:
        return payment
    try:
        status = provider_by_name(payment.provider).fetch_status(payment.provider_reference)
    except ProviderError:
        return payment
    settled, _ = settle(payment.pk, status)
    return settled
