import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from . import crypto

User = settings.AUTH_USER_MODEL


# ---------------------------------------------------------------- Catalogue

class Service(models.Model):
    name = models.CharField(max_length=60, unique=True)  # Crunchyroll, Netflix...
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return self.name


class Plan(models.Model):
    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="plans")
    name = models.CharField(max_length=60)  # Fan, Mega Fan...
    price_usd = models.DecimalField(max_digits=8, decimal_places=2)
    max_streams = models.PositiveSmallIntegerField(help_text="Ecrans simultanes autorises")
    max_profiles = models.PositiveSmallIntegerField(help_text="Profils maximum par compte")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["service", "name"], name="uniq_plan_per_service"),
        ]

    def __str__(self):
        return f"{self.service} - {self.name}"


class Offer(models.Model):
    class OfferType(models.TextChoices):
        CRUNCHYROLL = "crunchyroll", "Crunchyroll"
        NETFLIX = "netflix", "Netflix"
        MIXTE = "mixte", "Offre mixte"
        OTHER = "other", "Autre"

    slug = models.SlugField(max_length=60, unique=True)
    offer_type = models.CharField(max_length=20, choices=OfferType.choices, default=OfferType.MIXTE)
    category = models.CharField(max_length=60, default="Offre Mixte")
    badge = models.CharField(max_length=40, blank=True, help_text="Ex. Populaire, -12% Economie, 4K Ultra HD")
    title = models.CharField(max_length=120)
    subtitle = models.CharField(max_length=200, blank=True)
    services = models.ManyToManyField(Service, related_name="offers", help_text="Services inclus dans cette offre")
    price_fcfa = models.PositiveIntegerField(help_text="Prix mensuel net en FCFA")
    original_price_fcfa = models.PositiveIntegerField(null=True, blank=True, help_text="Ancien prix barre (facultatif)")
    features = models.JSONField(default=list, blank=True, help_text="Liste JSON des avantages affiches sur la carte")
    duration_discounts = models.JSONField(
        default=dict, blank=True,
        help_text='Remises par duree en JSON, ex. {"1": 0, "3": 5, "6": 10} (en %)'
    )
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["sort_order", "id"]
        verbose_name = "Offre"
        verbose_name_plural = "Offres"

    def __str__(self):
        return f"{self.title} ({self.price_fcfa} FCFA/mois)"


class TrendingItem(models.Model):
    class Category(models.TextChoices):
        ANIME = "anime", "Animé du moment"
        SERIES = "series", "Film & Série"

    rank = models.PositiveSmallIntegerField(default=1, help_text="Position dans le classement (1, 2, 3...)")
    title = models.CharField(max_length=120)
    category = models.CharField(max_length=20, choices=Category.choices, default=Category.ANIME)
    platform = models.CharField(max_length=60, default="Crunchyroll", help_text="Ex. Crunchyroll, Netflix")
    subtitle = models.CharField(max_length=80, blank=True, help_text="Ex. Simulcast, 4K HDR, VOSTFR/VF")
    badge = models.CharField(max_length=30, blank=True, help_text="Ex. En cours, Top 1, Nouveau")
    badge_hot = models.BooleanField(default=False, help_text="Mettre le badge en rose vif")
    offer_target = models.CharField(
        max_length=20, choices=Offer.OfferType.choices, default=Offer.OfferType.CRUNCHYROLL,
        help_text="Type d'offre mis en avant au clic"
    )
    poster_file = models.FileField(
        upload_to="trending/", blank=True, null=True,
        help_text="Téléverse une nouvelle affiche (JPG/PNG/WebP)"
    )
    poster_path = models.CharField(
        max_length=255, blank=True,
        help_text="Ou chemin statique/URL (ex. /static/portal/img/posters/black-clover.jpg)"
    )
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["rank", "id"]
        verbose_name = "Tendance du moment"
        verbose_name_plural = "Tendances du moment"

    def get_poster_url(self) -> str:
        if self.poster_file:
            return self.poster_file.url
        return self.poster_path or ""

    def __str__(self):
        return f"#{self.rank} {self.title}"


# ------------------------------------------------- Ce que tu achetes

class Account(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Actif"
        SUSPENDED = "suspended", "Suspendu"
        EXPIRED = "expired", "Expire"

    service = models.ForeignKey(Service, on_delete=models.PROTECT, related_name="accounts")
    plan = models.ForeignKey(Plan, on_delete=models.PROTECT, related_name="accounts")
    email = models.EmailField(help_text="E-mail dedie, controle par toi")
    password_enc = models.TextField(help_text="Mot de passe chiffre, jamais en clair")
    key_version = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.ACTIVE)
    renewal_date = models.DateField(null=True, blank=True)
    last_password_change_at = models.DateTimeField(null=True, blank=True)
    next_rotation_due = models.DateField(null=True, blank=True)
    last_device_audit_at = models.DateTimeField(null=True, blank=True)
    max_profiles_observed = models.PositiveSmallIntegerField(null=True, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["service", "email"], name="uniq_account_email_per_service"),
        ]

    def set_password(self, raw: str) -> None:
        self.password_enc = crypto.encrypt(raw)
        self.key_version = settings.FERNET_KEY_VERSION
        self.last_password_change_at = timezone.now()

    def get_password(self) -> str:
        return crypto.decrypt(self.password_enc)

    def __str__(self):
        return f"{self.service} - {self.email}"


class Profile(models.Model):
    class Status(models.TextChoices):
        FREE = "free", "Libre"
        OCCUPIED = "occupied", "Occupe"
        PLACEHOLDER = "placeholder", "Reserve (bloque la place)"

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="profiles")
    name = models.CharField(max_length=60, help_text="Nom exact tel qu'affiche chez le service")
    pin = models.CharField(max_length=10, blank=True, default="",
                         help_text="Mot de passe / code PIN du profil (1 a 5 chiffres)")
    device = models.ForeignKey("ClientDevice", null=True, blank=True, on_delete=models.SET_NULL,
                               related_name="profiles",
                               help_text="Appareil unique associe a ce profil")
    status = models.CharField(max_length=12, choices=Status.choices, default=Status.FREE)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["account", "name"], name="uniq_profile_name_per_account"),
        ]

    def __str__(self):
        return f"{self.account} / {self.name}"


class AccountPurchase(models.Model):
    """Chaque paiement que tu fais au service pour un compte."""
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="purchases")
    purchased_at = models.DateField()
    amount_usd = models.DecimalField(max_digits=8, decimal_places=2)
    exchange_rate_fcfa = models.DecimalField(max_digits=8, decimal_places=2)
    amount_fcfa = models.PositiveIntegerField()
    note = models.CharField(max_length=120, blank=True)


# ------------------------------------------------------ Ce que tu vends

class Client(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Actif"
        SUSPENDED = "suspended", "Suspendu"
        BANNED = "banned", "Banni"

    user = models.OneToOneField(User, null=True, blank=True, on_delete=models.SET_NULL,
                                related_name="client", help_text="Compte de connexion a la plateforme")
    full_name = models.CharField(max_length=120)
    whatsapp = models.CharField(max_length=20, unique=True)
    phone_verified = models.BooleanField(default=False)
    email = models.EmailField(blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    status_reason = models.CharField(max_length=200, blank=True)
    referred_by = models.ForeignKey("self", null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="referrals")
    terms_accepted_at = models.DateTimeField(null=True, blank=True)
    terms_version = models.CharField(max_length=20, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.full_name


class ClientDevice(models.Model):
    """Appareil observe sur un compte et rattache (ou non) a un client.

    L'activation est propre a chaque compte, d'ou la cle etrangere vers Account.
    client=None et is_admin_device=True pour tes propres appareils.
    """
    class Status(models.TextChoices):
        ACTIVE = "active", "Actif"
        REMOVED = "removed", "Retire"

    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.CASCADE,
                               related_name="devices")
    account = models.ForeignKey(Account, null=True, blank=True, on_delete=models.CASCADE,
                                related_name="enrolled_devices")
    is_admin_device = models.BooleanField(default=False)
    device_type = models.CharField(max_length=40, blank=True)
    device_label = models.CharField(max_length=120, help_text="Nom tel qu'affiche chez le service")
    model = models.CharField(max_length=60, blank=True, help_text="Facultatif, non identifiant")
    activated_at = models.DateField(null=True, blank=True, help_text="Date d'activation vue chez le service")
    enrolled_at = models.DateTimeField(default=timezone.now)
    location_at_enrollment = models.CharField(max_length=120, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(client__isnull=False) | Q(is_admin_device=True),
                name="device_has_client_or_is_admin",
            ),
        ]

    def __str__(self):
        return f"{self.device_label} ({self.activated_at})"


class Subscription(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "active", "Actif"
        SUSPENDED = "suspended", "Suspendu"
        EXPIRED = "expired", "Expire"
        CANCELLED = "cancelled", "Annule"

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="subscriptions")
    profile = models.ForeignKey(Profile, on_delete=models.PROTECT, related_name="subscriptions")
    monthly_price_fcfa = models.PositiveIntegerField(help_text="Prix net par mois")
    started_at = models.DateField()
    next_due_date = models.DateField()
    grace_period_until = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.ACTIVE)
    terminated_reason = models.CharField(max_length=200, blank=True)
    terminated_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            # Un profil ne peut avoir qu'un seul abonnement en cours a la fois.
            models.UniqueConstraint(
                fields=["profile"],
                condition=Q(status__in=["active", "suspended"]),
                name="one_live_subscription_per_profile",
            ),
        ]

    def clean(self):
        # Jamais plus de profils occupes que d'ecrans simultanes du plan.
        # (A completer avec un verrou select_for_update dans la couche service.)
        if not self.profile_id:
            return
        if self.status in (self.Status.ACTIVE, self.Status.SUSPENDED):
            account = self.profile.account
            others = Subscription.objects.filter(
                profile__account=account,
                status__in=[self.Status.ACTIVE, self.Status.SUSPENDED],
            ).exclude(pk=self.pk)
            if others.count() >= account.plan.max_streams:
                raise ValidationError("Ce compte a deja atteint son nombre d'ecrans simultanes.")

    def __str__(self):
        return f"{self.client} -> {self.profile}"


class Payment(models.Model):
    class Status(models.TextChoices):
        PENDING = "pending", "En attente"
        SUCCESS = "success", "Reussi"
        FAILED = "failed", "Echoue"

    class Operator(models.TextChoices):
        MTN = "mtn", "MTN MoMo"
        ORANGE = "orange", "Orange Money"

    client = models.ForeignKey(Client, on_delete=models.PROTECT, related_name="payments", null=True, blank=True)
    subscription = models.ForeignKey(
        Subscription, on_delete=models.SET_NULL, related_name="payments", null=True, blank=True
    )
    amount_net_fcfa = models.PositiveIntegerField()
    provider_fee_fcfa = models.PositiveIntegerField(default=0)
    total_paid_fcfa = models.PositiveIntegerField()
    operator = models.CharField(max_length=10, choices=Operator.choices, blank=True)
    provider = models.CharField(max_length=20, blank=True)   # fapshi, saspay, notchpay
    provider_reference = models.CharField(max_length=120)    # identifiant de la transaction chez le fournisseur
    idempotency_key = models.UUIDField(default=uuid.uuid4, editable=False)
    note = models.CharField(max_length=300, blank=True)
    status = models.CharField(max_length=10, choices=Status.choices, default=Status.PENDING)
    signature_verified = models.BooleanField(default=False)
    raw_payload = models.JSONField(default=dict, blank=True)
    paid_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(total_paid_fcfa=F("amount_net_fcfa") + F("provider_fee_fcfa")),
                name="payment_total_equals_net_plus_fee",
            ),
            models.UniqueConstraint(fields=["provider", "provider_reference"], name="uniq_provider_reference"),
        ]


# ------------------------------------------------ Securite et suivi

class Incident(models.Model):
    class Type(models.TextChoices):
        BLOCKED = "blocked", "Blocage"
        VERIFICATION = "verification", "Demande de verification"
        SUSPENSION = "suspension", "Suspension"
        UNKNOWN_DEVICE = "unknown_device", "Appareil inconnu"
        UNKNOWN_PROFILE = "unknown_profile", "Profil inconnu"
        PASSWORD_CHANGED = "password_changed", "Mot de passe modifie"

    class Severity(models.TextChoices):
        LOW = "low", "Faible"
        MEDIUM = "medium", "Moyenne"
        HIGH = "high", "Elevee"

    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="incidents")
    profile = models.ForeignKey(Profile, null=True, blank=True, on_delete=models.SET_NULL)
    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.SET_NULL,
                               help_text="Client suspecte, peut rester vide")
    type = models.CharField(max_length=20, choices=Type.choices)
    severity = models.CharField(max_length=8, choices=Severity.choices, default=Severity.LOW)
    device_label_seen = models.CharField(max_length=120, blank=True)
    action_taken = models.TextField(blank=True)
    details = models.TextField(blank=True)
    detected_at = models.DateTimeField(default=timezone.now)
    resolved_at = models.DateTimeField(null=True, blank=True)


class Refund(models.Model):
    class Kind(models.TextChoices):
        REFUND = "refund", "Remboursement"
        REPLACEMENT = "replacement", "Remplacement"

    payment = models.ForeignKey(Payment, on_delete=models.PROTECT, related_name="refunds")
    kind = models.CharField(max_length=12, choices=Kind.choices)
    amount_fcfa = models.PositiveIntegerField(default=0)
    reason = models.CharField(max_length=200)
    created_at = models.DateTimeField(auto_now_add=True)


class PasswordRotation(models.Model):
    """Historique des changements. Le mot de passe lui-meme n'est jamais stocke ici."""
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="rotations")
    rotated_at = models.DateTimeField(default=timezone.now)
    rotated_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    reason = models.CharField(max_length=200, blank=True)
    incident = models.ForeignKey(Incident, null=True, blank=True, on_delete=models.SET_NULL)


class CredentialAccessLog(models.Model):
    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="credential_views")
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="credential_views")
    client_device = models.ForeignKey(ClientDevice, null=True, blank=True, on_delete=models.SET_NULL)
    accessed_at = models.DateTimeField(default=timezone.now)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    success = models.BooleanField(default=True)


class DeviceAudit(models.Model):
    """Un controle manuel d'un compte (liste des appareils et des profils)."""
    account = models.ForeignKey(Account, on_delete=models.CASCADE, related_name="audits")
    audited_at = models.DateTimeField(default=timezone.now)
    audited_by = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    devices_seen_count = models.PositiveSmallIntegerField(default=0)
    unknown_devices_count = models.PositiveSmallIntegerField(default=0)
    profiles_seen_count = models.PositiveSmallIntegerField(default=0)
    unknown_profiles_count = models.PositiveSmallIntegerField(default=0)
    notes = models.TextField(blank=True)


class AccountDeviceObserved(models.Model):
    """Une ligne par appareil vu pendant un controle."""
    class Result(models.TextChoices):
        KNOWN = "known", "Connu"
        UNKNOWN = "unknown", "Inconnu"

    class Action(models.TextChoices):
        KEPT = "kept", "Garde"
        DEACTIVATED = "deactivated", "Desactive"

    audit = models.ForeignKey(DeviceAudit, on_delete=models.CASCADE, related_name="observed_devices")
    device_label = models.CharField(max_length=120)
    device_type = models.CharField(max_length=40, blank=True)
    location = models.CharField(max_length=120, blank=True)
    activated_at = models.DateField(null=True, blank=True)
    last_used_at = models.DateField(null=True, blank=True)
    matched_device = models.ForeignKey(ClientDevice, null=True, blank=True, on_delete=models.SET_NULL)
    incident = models.ForeignKey(Incident, null=True, blank=True, on_delete=models.SET_NULL,
                                 related_name="observations")
    result = models.CharField(max_length=8, choices=Result.choices, default=Result.UNKNOWN)
    action = models.CharField(max_length=12, choices=Action.choices, blank=True)


class ClientSanction(models.Model):
    class Kind(models.TextChoices):
        WARNING = "warning", "Avertissement"
        SUSPENSION = "suspension", "Suspension"
        BAN = "ban", "Bannissement"

    client = models.ForeignKey(Client, on_delete=models.CASCADE, related_name="sanctions")
    incident = models.ForeignKey(Incident, null=True, blank=True, on_delete=models.SET_NULL)
    kind = models.CharField(max_length=12, choices=Kind.choices)
    note = models.CharField(max_length=200, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class AuthEvent(models.Model):
    """Connexions a TA plateforme (pas a Crunchyroll)."""
    client = models.ForeignKey(Client, null=True, blank=True, on_delete=models.SET_NULL)
    identifier = models.CharField(max_length=120)
    success = models.BooleanField()
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    user_agent = models.CharField(max_length=300, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class AuditLog(models.Model):
    """Qui a modifie quoi dans l'interface d'administration."""
    user = models.ForeignKey(User, null=True, on_delete=models.SET_NULL)
    action = models.CharField(max_length=40)
    model_name = models.CharField(max_length=60)
    object_id = models.CharField(max_length=40)
    changes = models.JSONField(default=dict, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)


class WebhookEvent(models.Model):
    """Chaque webhook authentifie recu de l'agregateur (audit et debogage)."""
    provider = models.CharField(max_length=20, default="notchpay")
    event_type = models.CharField(max_length=60)
    our_reference = models.CharField(max_length=120, blank=True)
    payload = models.JSONField(default=dict)
    processed = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    received_at = models.DateTimeField(auto_now_add=True)


class PaymentRouting(models.Model):
    """Routage dynamique operateur -> agregateur de paiement (modifiable depuis le dashboard)."""
    operator = models.CharField(max_length=20, unique=True)
    provider = models.CharField(max_length=20)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, null=True, blank=True, on_delete=models.SET_NULL)

    def __str__(self):
        return f"{self.operator}={self.provider}"
