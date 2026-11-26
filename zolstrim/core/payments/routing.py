from django.conf import settings

from .base import ProviderError
from .fapshi import Fapshi
from .notchpay_provider import NotchPay
from .saspay import SasPay

PROVIDERS = {"fapshi": Fapshi, "saspay": SasPay, "notchpay": NotchPay}
OPERATORS = {"mtn": "MTN MoMo", "orange": "Orange Money"}


def get_payment_routing() -> dict[str, str]:
    """Retourne le routage operateur -> fournisseur (base sur .env + surcharges en base)."""
    routing = dict(getattr(settings, "PAYMENT_ROUTING", {}))
    try:
        from core.models import PaymentRouting
        for row in PaymentRouting.objects.all():
            if row.operator in OPERATORS and row.provider in PROVIDERS:
                routing[row.operator] = row.provider
    except Exception:
        # Table pas encore migree au tout premier demarrage
        pass
    return routing


def provider_for(operator: str):
    name = get_payment_routing().get(operator)
    if name not in PROVIDERS:
        raise ProviderError("Cet operateur n'est pas disponible pour le moment.")
    return PROVIDERS[name]()


def provider_by_name(name: str):
    if name not in PROVIDERS:
        raise ProviderError(f"Fournisseur inconnu : {name}")
    return PROVIDERS[name]()


def available_operators():
    routing = get_payment_routing()
    return [{"code": code, "label": OPERATORS[code]} for code in routing if code in OPERATORS]
