import re
from dataclasses import dataclass, field


class ProviderError(Exception):
    """Echec cote fournisseur ou reseau. Le message est ecrit par nous : sans secret, affichable."""


@dataclass
class Initiated:
    provider_reference: str
    mode: str                  # "redirect" : rediriger le client ; "push" : il valide sur son telephone
    url: str = ""
    instructions: str = ""
    charged: int | None = None   # montant exact demande au client (None : frais ajoutes par le fournisseur)


@dataclass
class Status:
    state: str                 # "pending" | "success" | "failed"
    net: int | None = None     # ce que nous recevons
    charged: int | None = None  # ce que le client a paye
    raw: dict = field(default_factory=dict)


class Provider:
    name = ""

    def charge_for(self, net: int) -> int:
        """Montant a demander au client pour que `net` FCFA nous reviennent."""
        return net

    def initiate(self, *, payment, client, operator: str, phone: str, amount_charge: int,
                 return_url: str) -> Initiated:
        raise NotImplementedError

    def fetch_status(self, provider_reference: str) -> Status:
        raise NotImplementedError


def cameroon_local_number(raw: str) -> str | None:
    """Numero camerounais a 9 chiffres commencant par 6, ou None. Accepte +237, 237, 00237."""
    digits = re.sub(r"\D", "", raw or "")
    for prefix in ("00237", "237"):
        if digits.startswith(prefix) and len(digits) == len(prefix) + 9:
            digits = digits[len(prefix):]
            break
    return digits if re.fullmatch(r"6\d{8}", digits) else None


def to_int(value) -> int | None:
    """'25000.00' -> 25000 ; None -> None."""
    if value in (None, ""):
        return None
    try:
        return int(round(float(value)))
    except (TypeError, ValueError):
        return None
