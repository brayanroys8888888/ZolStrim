"""Controle des appareils d'un compte a partir du texte colle de la page
« Gestion des appareils » (aucune connexion automatique a Crunchyroll).

Un appareil observe est "connu" s'il porte le meme nom ET la meme date d'activation
qu'un appareil enrole sur ce compte (le modele de telephone seul n'identifie rien).
Meme nom mais autre date : inconnu, severite faible (reinstallation possible).
"""
import re
import unicodedata
from datetime import date

from django.db import transaction
from django.utils import timezone

from . import models as m
from .services import ServiceError

LOC = re.compile(r"^(?:localisation|location)\s*:\s*(.*)$", re.I)
ACT = re.compile(r"^(?:date d.activation|activation date)\s*:\s*(.*)$", re.I)
USED = re.compile(r"^(?:derni[eè]re utilisation|last (?:used|use|activity))\s*:\s*(.*)$", re.I)
COUNT = re.compile(r"^(\d+)\s*/\s*(\d+)\s+(?:appareils?|devices?)\b", re.I)
NOISE = re.compile(
    r"^(?:d[ée]sactiver\b.*|deactivate\b.*|activer l.appareil.*|gestion des appareils|manage devices"
    r"|g[ée]rez les appareils.*|manage the devices.*|vous devez connecter.*|need to connect.*"
    r"|cliquez simplement.*)$", re.I)
CURRENT = re.compile(r"\s*\((?:current device|appareil actuel|appareil actif)\)\s*$", re.I)
DATE = re.compile(r"(\d{1,2})[/\-](\d{1,2})[/\-](\d{4})")
ISO_DATE = re.compile(r"(\d{4})[/\-](\d{1,2})[/\-](\d{1,2})")
MONTHS = {
    "jan": 1, "janv": 1, "janvier": 1, "january": 1,
    "feb": 2, "fev": 2, "fevr": 2, "fevrier": 2, "february": 2,
    "mar": 3, "mars": 3, "march": 3,
    "apr": 4, "avr": 4, "avril": 4, "april": 4,
    "may": 5, "mai": 5,
    "jun": 6, "juin": 6, "june": 6,
    "jul": 7, "juil": 7, "juillet": 7, "july": 7,
    "aug": 8, "aout": 8, "august": 8,
    "sep": 9, "sept": 9, "septembre": 9, "september": 9,
    "oct": 10, "octobre": 10, "october": 10,
    "nov": 11, "novembre": 11, "november": 11,
    "dec": 12, "decembre": 12, "december": 12,
}
TEXT_DATE_DMY = re.compile(r"(\d{1,2})\s+([a-zA-Zéèêûîôàç.]+)\s+(\d{4})", re.I)
TEXT_DATE_MDY = re.compile(r"([a-zA-Zéèêûîôàç.]+)\s+(\d{1,2}),?\s+(\d{4})", re.I)
HOME_COUNTRY = ("cameroun", "cameroon")


def _norm(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold().strip()


def _strip_accents(text: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn")


def _parse_date(value: str, dayfirst: bool):
    iso = ISO_DATE.search(value)
    if iso:
        y, m_val, d = (int(x) for x in iso.groups())
        try:
            return date(y, m_val, d)
        except ValueError:
            return None
    found = DATE.search(value)
    if found:
        first, second, year = (int(x) for x in found.groups())
        day, month = (first, second) if dayfirst else (second, first)
        try:
            return date(year, month, day)
        except ValueError:
            return None
    for pat, d_idx, m_idx in ((TEXT_DATE_DMY, 0, 1), (TEXT_DATE_MDY, 1, 0)):
        tm = pat.search(value)
        if tm:
            groups = tm.groups()
            m_key = _strip_accents(groups[m_idx]).lower().rstrip(".")
            month = MONTHS.get(m_key)
            if month:
                try:
                    return date(int(groups[2]), month, int(groups[d_idx]))
                except ValueError:
                    return None
    return None


def _parse_crunchyroll_devices(text: str, dayfirst: bool = True):
    """Parseur pour la page « Gestion des appareils » de Crunchyroll."""
    lines = [re.sub(r"\s+", " ", raw.replace("\u00a0", " ")).strip() for raw in text.splitlines()]
    lines = [line for line in lines if line]

    announced = None
    kinds = []
    for line in lines:
        counted = COUNT.match(line)
        if counted:
            announced = int(counted.group(1))
            kinds.append(("noise", line))
        elif LOC.match(line):
            kinds.append(("loc", LOC.match(line).group(1).strip()))
        elif ACT.match(line):
            kinds.append(("act", ACT.match(line).group(1).strip()))
        elif USED.match(line):
            kinds.append(("used", USED.match(line).group(1).strip()))
        elif NOISE.match(line):
            kinds.append(("noise", line))
        else:
            kinds.append(("text", line))

    devices, current = [], None
    for idx, (kind, value) in enumerate(kinds):
        if kind == "loc":
            # Le nom (et le type facultatif, ex. "iPhone") sont les 1 ou 2 lignes de texte au-dessus.
            candidates, j = [], idx - 1
            while j >= 0 and len(candidates) < 2:
                previous_kind, previous_value = kinds[j]
                if previous_kind in ("loc", "act", "used"):
                    break
                if previous_kind == "text":
                    candidates.append(previous_value)
                j -= 1
            if not candidates:
                current = None
                continue
            raw_name = candidates[-1]
            current = {
                "device_label": CURRENT.sub("", raw_name).strip(),
                "device_type": candidates[0] if len(candidates) == 2 else "",
                "location": value, "activated_at": None, "last_used_at": None,
                "is_current": bool(CURRENT.search(raw_name)),
            }
            devices.append(current)
        elif kind == "act" and current is not None:
            current["activated_at"] = _parse_date(value, dayfirst)
        elif kind == "used" and current is not None:
            current["last_used_at"] = _parse_date(value, dayfirst)
    return devices, announced


DEVICE_PARSERS = {
    "crunchyroll": _parse_crunchyroll_devices,
}


def parse_devices_text(text: str, dayfirst: bool = True, platform: str = "crunchyroll"):
    """Point d'entree modulaire : selectionne le parseur adapte a la plateforme."""
    key = (platform or "crunchyroll").strip().lower()
    parser = DEVICE_PARSERS.get(key)
    if parser is None:
        raise ServiceError(
            f"Le parseur pour « {platform} » n'est pas encore configure (en attente d'un exemple de page)."
        )
    return parser(text, dayfirst)


def parse_profile_names(text: str) -> list[str]:
    """Un nom par ligne (ou separes par des virgules)."""
    names = []
    for line in re.split(r"[\n,;]", text):
        cleaned = line.strip().lstrip("-*• ").strip()
        if cleaned:
            names.append(cleaned)
    return names


def _device_incident(account, audit, device, same_label_device):
    """Renvoie l'incident (cree, ou deja ouvert pour ce meme appareil) et sa severite."""
    previous = (m.AccountDeviceObserved.objects
                .filter(audit__account=account, device_label=device["device_label"],
                        activated_at=device["activated_at"], result=m.AccountDeviceObserved.Result.UNKNOWN,
                        incident__isnull=False, incident__resolved_at__isnull=True)
                .exclude(audit=audit).order_by("-id").first())
    if previous:
        return previous.incident, False

    location = _norm(device["location"])
    if same_label_device is not None:
        severity = m.Incident.Severity.LOW
    elif location and not any(country in location for country in HOME_COUNTRY):
        severity = m.Incident.Severity.HIGH
    else:
        severity = m.Incident.Severity.MEDIUM

    parts = [f"Active le {device['activated_at'] or '?'}", device["location"] or "lieu inconnu",
             f"derniere utilisation {device['last_used_at'] or '?'}"]
    if same_label_device is not None:
        owner = same_label_device.client or "toi"
        if same_label_device.activated_at is None:
            parts.append(f"Appareil enrole ({owner}) sans date d'activation en base : renseigne sa date d'activation")
        else:
            parts.append(f"Meme nom qu'un appareil enrole ({owner}) mais autre date d'activation : "
                         "reinstallation possible")
    incident = m.Incident.objects.create(
        account=account, type=m.Incident.Type.UNKNOWN_DEVICE, severity=severity,
        device_label_seen=device["device_label"][:120], details=" | ".join(parts))
    return incident, True


@transaction.atomic
def record_device_audit(account, text: str, user, profile_names=None, dayfirst: bool = True,
                        platform: str = "crunchyroll") -> dict:
    devices, announced = parse_devices_text(text, dayfirst, platform=platform)
    if not devices:
        raise ServiceError("Aucun appareil reconnu dans le texte colle.")
    if announced is not None and announced != len(devices):
        raise ServiceError(
            f"Texte incomplet : la page annonce {announced} appareil(s), {len(devices)} reconnu(s). "
            "Copie toute la page (Ctrl+A) et recommence.")

    account = m.Account.objects.select_for_update().get(pk=account.pk)
    enrolled = list(m.ClientDevice.objects.filter(
        account=account, status=m.ClientDevice.Status.ACTIVE).select_related("client"))
    audit = m.DeviceAudit.objects.create(account=account, audited_by=user, devices_seen_count=len(devices))

    taken, unknown_devices, incident_ids = set(), [], []
    for device in devices:
        match, same_label = None, None
        for candidate in enrolled:
            if candidate.pk in taken or _norm(candidate.device_label) != _norm(device["device_label"]):
                continue
            if candidate.activated_at and candidate.activated_at == device["activated_at"]:
                match = candidate
                break
            same_label = same_label or candidate
        fields = dict(audit=audit, device_label=device["device_label"][:120],
                      device_type=device["device_type"][:40], location=device["location"][:120],
                      activated_at=device["activated_at"], last_used_at=device["last_used_at"])
        if match:
            taken.add(match.pk)
            m.AccountDeviceObserved.objects.create(
                **fields, matched_device=match, result=m.AccountDeviceObserved.Result.KNOWN,
                action=m.AccountDeviceObserved.Action.KEPT)
            continue
        incident, created = _device_incident(account, audit, device, same_label)
        m.AccountDeviceObserved.objects.create(
            **fields, incident=incident, result=m.AccountDeviceObserved.Result.UNKNOWN)
        incident_ids.append(incident.pk)
        unknown_devices.append({
            "label": device["device_label"], "location": device["location"],
            "activated_at": device["activated_at"], "severity": incident.severity,
            "incident": incident.pk, "new_incident": created,
            "missing_activation_date": bool(same_label is not None and same_label.activated_at is None),
        })

    missing = [str(e) for e in enrolled if e.pk not in taken]

    unknown_profiles = []
    profiles_seen = 0
    if profile_names is not None:
        known = {_norm(p.name) for p in account.profiles.all()}
        seen = [name for name in profile_names if name.strip()]
        profiles_seen = len(seen)
        for name in seen:
            if _norm(name) in known:
                continue
            details = f"Profil « {name} » absent de la base"
            incident = m.Incident.objects.filter(
                account=account, type=m.Incident.Type.UNKNOWN_PROFILE,
                resolved_at__isnull=True, details=details).first()
            created = incident is None
            if created:
                incident = m.Incident.objects.create(
                    account=account, type=m.Incident.Type.UNKNOWN_PROFILE,
                    severity=m.Incident.Severity.MEDIUM, details=details)
            incident_ids.append(incident.pk)
            unknown_profiles.append({"name": name, "incident": incident.pk, "new_incident": created})

    audit.unknown_devices_count = len(unknown_devices)
    audit.profiles_seen_count = profiles_seen
    audit.unknown_profiles_count = len(unknown_profiles)
    if missing:
        audit.notes = "Appareils enroles absents de la liste : " + ", ".join(missing)
    audit.save()
    account.last_device_audit_at = audit.audited_at
    account.save(update_fields=["last_device_audit_at"])

    summary = {
        "audit_id": audit.pk, "devices_seen": len(devices), "unknown_devices": unknown_devices,
        "missing_enrolled": missing, "profiles_seen": profiles_seen, "unknown_profiles": unknown_profiles,
    }
    return {"audit": audit, "unknown_devices": unknown_devices, "unknown_profiles": unknown_profiles,
            "missing_enrolled": missing, "incident_ids": incident_ids, "summary": summary}
