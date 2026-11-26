"""Couche service : toute la logique metier passe par ici (vues, admin, webhooks).

Chaque fonction qui modifie plusieurs lignes est atomique et verrouille les
lignes concernees (select_for_update) pour eviter deux operations simultanees.
"""
import calendar
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from .models import (
    Account, AccountPurchase, Client, ClientDevice, CredentialAccessLog,
    PasswordRotation, Payment, Profile, Subscription,
)


class ServiceError(Exception):
    """Operation refusee pour une raison metier (message affichable)."""


def add_one_month(d: date) -> date:
    year = d.year + d.month // 12
    month = d.month % 12 + 1
    day = min(d.day, calendar.monthrange(year, month)[1])
    return date(year, month, day)


def add_months(d: date, months: int) -> date:
    for _ in range(max(1, months)):
        d = add_one_month(d)
    return d


# ------------------------------------------------------------ Abonnements

@transaction.atomic
def assign_profile(client: Client, profile: Profile, monthly_price_fcfa: int,
                   start: date | None = None) -> Subscription:
    """Attribue un profil libre a un client."""
    account = Account.objects.select_for_update().get(pk=profile.account_id)
    profile = Profile.objects.select_for_update().get(pk=profile.pk)
    client = Client.objects.get(pk=client.pk)

    if client.status != Client.Status.ACTIVE:
        raise ServiceError("Ce client n'est pas actif.")
    if account.status != Account.Status.ACTIVE:
        raise ServiceError("Ce compte n'est pas actif.")
    if profile.status != Profile.Status.FREE:
        raise ServiceError("Ce profil n'est pas libre.")

    start = start or timezone.localdate()
    sub = Subscription(
        client=client, profile=profile, monthly_price_fcfa=monthly_price_fcfa,
        started_at=start, next_due_date=add_one_month(start),
    )
    try:
        sub.full_clean()  # limite d'ecrans simultanes + contraintes d'unicite
    except ValidationError as exc:
        raise ServiceError(" ".join(exc.messages)) from exc
    sub.save()
    profile.status = Profile.Status.OCCUPIED
    profile.save(update_fields=["status"])
    return sub


@transaction.atomic
def end_subscription(subscription: Subscription, status: str, reason: str) -> Subscription:
    """Termine un abonnement (expire ou annule) et libere le profil."""
    if status not in (Subscription.Status.EXPIRED, Subscription.Status.CANCELLED):
        raise ServiceError("Statut de fin invalide.")
    sub = Subscription.objects.select_for_update().get(pk=subscription.pk)
    if sub.status in (Subscription.Status.EXPIRED, Subscription.Status.CANCELLED):
        raise ServiceError("Abonnement deja termine.")
    sub.status = status
    sub.terminated_reason = reason
    sub.terminated_at = timezone.now()
    sub.save(update_fields=["status", "terminated_reason", "terminated_at"])
    Profile.objects.filter(pk=sub.profile_id).update(status=Profile.Status.FREE)
    return sub


# --------------------------------------------------------------- Appareils

def enroll_device(account: Account, client: Client | None, device_label: str,
                  activated_at: date | None = None, device_type: str = "",
                  location: str = "", model: str = "",
                  is_admin_device: bool = False) -> ClientDevice:
    """Lie un appareil vu sur la liste du compte a un client (ou a toi)."""
    if client is None and not is_admin_device:
        raise ServiceError("Un appareil doit avoir un client ou etre marque administrateur.")
    return ClientDevice.objects.create(
        account=account, client=client, is_admin_device=is_admin_device,
        device_label=device_label, activated_at=activated_at, device_type=device_type,
        location_at_enrollment=location, model=model,
    )


# ------------------------------------------------------ Mots de passe

@transaction.atomic
def rotate_password(account: Account, new_password: str, user, reason: str = "",
                    incident=None, interval_days: int = 30) -> PasswordRotation:
    """Enregistre le nouveau mot de passe (chiffre) et l'historique.

    Pense a changer le mot de passe chez le service et a cliquer sur
    'Desactiver tous les appareils' AVANT d'appeler cette fonction.
    """
    account = Account.objects.select_for_update().get(pk=account.pk)
    account.set_password(new_password)
    account.next_rotation_due = timezone.localdate() + timedelta(days=interval_days)
    account.save(update_fields=["password_enc", "key_version",
                                "last_password_change_at", "next_rotation_due"])
    return PasswordRotation.objects.create(
        account=account, rotated_by=user, reason=reason, incident=incident)


def reveal_credentials(client: Client, account: Account, ip: str | None = None,
                       user_agent: str = "", client_device: ClientDevice | None = None):
    """Renvoie (email, mot de passe) si le client y a droit. Chaque essai est journalise."""
    allowed = (
        client.status == Client.Status.ACTIVE
        and account.status == Account.Status.ACTIVE
        and Subscription.objects.filter(
            client=client, profile__account=account, status=Subscription.Status.ACTIVE,
        ).exists()
    )
    CredentialAccessLog.objects.create(
        client=client, account=account, client_device=client_device,
        ip_address=ip, user_agent=user_agent[:300], success=allowed,
    )
    if not allowed:
        raise ServiceError("Acces refuse : abonnement inactif.")
    return account.email, account.get_password()


# ---------------------------------------------------------------- Paiements

def extend_subscription(sub: Subscription, months: int = 1) -> None:
    """Prolonge un abonnement (a appeler dans une transaction, ligne verrouillee)."""
    if sub.status in (Subscription.Status.EXPIRED, Subscription.Status.CANCELLED):
        raise ServiceError("Abonnement termine : reattribue un profil au lieu de renouveler.")
    sub.next_due_date = add_months(max(sub.next_due_date, timezone.localdate()), months)
    sub.grace_period_until = None
    sub.status = Subscription.Status.ACTIVE
    sub.save(update_fields=["next_due_date", "grace_period_until", "status"])


@transaction.atomic
def record_payment(subscription: Subscription, amount_net_fcfa: int, provider_fee_fcfa: int,
                   provider_reference: str, operator: str = "", raw_payload: dict | None = None,
                   signature_verified: bool = False):
    """Enregistre un paiement recu de l'agregateur. Idempotent sur provider_reference.

    Renvoie (payment, created). Un webhook rejoue ne prolonge jamais deux fois.
    """
    if not signature_verified:
        raise ServiceError("Signature du webhook non verifiee.")

    sub = Subscription.objects.select_for_update().get(pk=subscription.pk)
    ok = amount_net_fcfa >= sub.monthly_price_fcfa
    payment, created = Payment.objects.get_or_create(
        provider="notchpay", provider_reference=provider_reference,
        defaults=dict(
            subscription=sub, amount_net_fcfa=amount_net_fcfa,
            provider_fee_fcfa=provider_fee_fcfa,
            total_paid_fcfa=amount_net_fcfa + provider_fee_fcfa,
            operator=operator, raw_payload=raw_payload or {}, signature_verified=True,
            status=Payment.Status.SUCCESS if ok else Payment.Status.FAILED,
            paid_at=timezone.now() if ok else None,
        ),
    )
    if not created or not ok:
        return payment, created

    extend_subscription(sub)
    return payment, created


# -------------------------------------------------------------------- Achats

def record_account_purchase(account: Account, purchased_at: date, amount_usd, exchange_rate_fcfa,
                            note: str = "") -> AccountPurchase:
    """Enregistre ce que tu paies au service pour un compte (sert au calcul de marge)."""
    amount_fcfa = round(float(amount_usd) * float(exchange_rate_fcfa))
    return AccountPurchase.objects.create(
        account=account, purchased_at=purchased_at, amount_usd=amount_usd,
        exchange_rate_fcfa=exchange_rate_fcfa, amount_fcfa=amount_fcfa, note=note)
