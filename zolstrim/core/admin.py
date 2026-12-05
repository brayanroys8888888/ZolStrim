from django import forms
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Count, Q
from django.http import HttpResponseRedirect
from django.shortcuts import get_object_or_404
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils.html import format_html

from . import device_import
from . import models as m
from . import services

SECRET_FIELDS = {"new_password", "password_enc"}


# ------------------------------------------------------------------ Bases

class AuditedAdmin(admin.ModelAdmin):
    """Journalise qui a cree, modifie ou supprime quoi (jamais les valeurs secretes)."""

    def _log(self, request, action, obj, **changes):
        m.AuditLog.objects.create(
            user=request.user, action=action, model_name=obj._meta.model_name,
            object_id=str(obj.pk), changes=changes)

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        fields = [f for f in form.changed_data if f not in SECRET_FIELDS]
        self._log(request, "update" if change else "create", obj, fields=fields)

    def delete_model(self, request, obj):
        self._log(request, "delete", obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset:
            self._log(request, "delete", obj)
        super().delete_queryset(request, queryset)


class ReadOnlyAdmin(admin.ModelAdmin):
    """Tables de journaux : consultables, jamais modifiables depuis l'admin."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


# ------------------------------------------------------------- Catalogue

@admin.register(m.Service)
class ServiceAdmin(AuditedAdmin):
    list_display = ("name", "is_active")


@admin.register(m.Plan)
class PlanAdmin(AuditedAdmin):
    list_display = ("service", "name", "price_usd", "max_streams", "max_profiles")
    list_filter = ("service",)


@admin.register(m.Offer)
class OfferAdmin(AuditedAdmin):
    list_display = ("title", "offer_type", "price_fcfa", "original_price_fcfa", "badge", "sort_order", "is_active")
    list_filter = ("offer_type", "is_active")
    search_fields = ("title", "slug", "subtitle")
    filter_horizontal = ("services",)


@admin.register(m.TrendingItem)
class TrendingItemAdmin(AuditedAdmin):
    list_display = ("rank", "title", "category", "platform", "badge", "badge_hot", "is_active")
    list_display_links = ("title",)
    list_editable = ("rank", "badge", "badge_hot", "is_active")
    list_filter = ("category", "is_active")
    search_fields = ("title", "platform", "subtitle")


# --------------------------------------------------------------- Comptes

class AccountForm(forms.ModelForm):
    new_password = forms.CharField(
        required=False, label="Mot de passe du compte",
        widget=forms.PasswordInput(render_value=False),
        help_text="Ecrit seulement : il est chiffre, puis jamais reaffiche. "
                  "Laisse vide pour ne pas le changer.")

    class Meta:
        model = m.Account
        exclude = ("password_enc",)

    def clean(self):
        data = super().clean()
        if not self.instance.pk and not data.get("new_password"):
            raise ValidationError("Le mot de passe est obligatoire a la creation.")
        return data


class DeviceAuditForm(forms.Form):
    text = forms.CharField(
        label="Page « Gestion des appareils »", widget=forms.Textarea(attrs={"rows": 14, "cols": 90}),
        help_text="Ouvre la page dans ton navigateur, Ctrl+A, Ctrl+C, puis colle ici.")
    profiles_text = forms.CharField(
        label="Noms des profils (facultatif)", required=False,
        widget=forms.Textarea(attrs={"rows": 4, "cols": 90}),
        help_text="Un nom par ligne, tel qu'affiche sur la page de selection des profils.")


@admin.register(m.Account)
class AccountAdmin(AuditedAdmin):
    form = AccountForm
    readonly_fields = ("key_version", "last_password_change_at")
    list_display = ("service", "email", "plan", "status", "occupied", "renewal_date",
                    "next_rotation_due", "last_device_audit_at", "audit_link")
    list_filter = ("service", "status")
    search_fields = ("email",)

    def get_urls(self):
        custom = [path("<int:pk>/audit/", self.admin_site.admin_view(self.audit_view),
                       name="core_account_audit")]
        return custom + super().get_urls()

    @admin.display(description="Appareils")
    def audit_link(self, obj):
        return format_html('<a href="{}">Controler</a>', reverse("admin:core_account_audit", args=[obj.pk]))

    def audit_view(self, request, pk):
        account = get_object_or_404(m.Account, pk=pk)
        if not self.has_change_permission(request, account):
            raise PermissionDenied
        form = DeviceAuditForm(request.POST or None)
        if request.method == "POST" and form.is_valid():
            profiles_text = form.cleaned_data["profiles_text"]
            try:
                result = device_import.record_device_audit(
                    account, form.cleaned_data["text"], request.user,
                    device_import.parse_profile_names(profiles_text) if profiles_text.strip() else None)
            except services.ServiceError as exc:
                form.add_error(None, str(exc))
            else:
                self._log(request, "device_audit", result["audit"])
                flagged = len(result["unknown_devices"]) + len(result["unknown_profiles"])
                self.message_user(
                    request, f"{flagged} element(s) inconnu(s) : voir les incidents." if flagged
                    else "Controle termine : tout est connu.",
                    messages.WARNING if flagged else messages.SUCCESS)
                return HttpResponseRedirect(
                    reverse("admin:core_deviceaudit_change", args=[result["audit"].pk]))
        context = {**self.admin_site.each_context(request), "title": f"Controle des appareils : {account}",
                   "form": form, "opts": self.model._meta}
        return TemplateResponse(request, "admin/core/account/audit.html", context)

    def get_queryset(self, request):
        return super().get_queryset(request).annotate(
            _occupied=Count("profiles", filter=Q(profiles__status="occupied")))

    @admin.display(description="Profils occupes", ordering="_occupied")
    def occupied(self, obj):
        return f"{obj._occupied} / {obj.plan.max_streams} ecrans"

    def save_model(self, request, obj, form, change):
        password = form.cleaned_data.get("new_password")
        if password and not change:
            obj.set_password(password)  # creation : enregistre avec le compte
        super().save_model(request, obj, form, change)
        if password and change:
            services.rotate_password(obj, password, request.user, "Changement via l'admin")


@admin.register(m.Profile)
class ProfileAdmin(AuditedAdmin):
    list_display = ("account", "name", "status")
    list_filter = ("status", "account__service")


@admin.register(m.AccountPurchase)
class AccountPurchaseAdmin(AuditedAdmin):
    list_display = ("account", "purchased_at", "amount_usd", "exchange_rate_fcfa", "amount_fcfa")
    date_hierarchy = "purchased_at"


# --------------------------------------------------------------- Clients

@admin.register(m.Client)
class ClientAdmin(AuditedAdmin):
    list_display = ("full_name", "whatsapp", "phone_verified", "status", "terms_accepted_at", "referred_by")
    list_filter = ("status", "phone_verified")
    search_fields = ("full_name", "whatsapp")


@admin.register(m.ClientDevice)
class ClientDeviceAdmin(AuditedAdmin):
    list_display = ("device_label", "client", "account", "activated_at", "is_admin_device", "status")
    list_filter = ("status", "is_admin_device", "account")
    search_fields = ("device_label", "client__full_name")


class SubscriptionAddForm(forms.ModelForm):
    class Meta:
        model = m.Subscription
        fields = ("client", "profile", "monthly_price_fcfa", "started_at")

    def clean(self):
        data = super().clean()
        client, profile = data.get("client"), data.get("profile")
        if client and profile:
            if client.status != m.Client.Status.ACTIVE:
                raise ValidationError("Ce client n'est pas actif.")
            if profile.account.status != m.Account.Status.ACTIVE:
                raise ValidationError("Ce compte n'est pas actif.")
            if profile.status != m.Profile.Status.FREE:
                raise ValidationError("Ce profil n'est pas libre.")
        return data


@admin.register(m.Subscription)
class SubscriptionAdmin(AuditedAdmin):
    list_display = ("client", "profile", "monthly_price_fcfa", "next_due_date", "status")
    list_filter = ("status", "profile__account__service")
    search_fields = ("client__full_name",)
    actions = ("end_expired", "end_cancelled")

    def get_form(self, request, obj=None, **kwargs):
        if obj is None:
            kwargs["form"] = SubscriptionAddForm
        return super().get_form(request, obj, **kwargs)

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        # Le statut et le profil ne changent que par les actions (qui liberent le profil).
        return ("client", "profile", "status", "terminated_at", "terminated_reason")

    def save_model(self, request, obj, form, change):
        if change:
            return super().save_model(request, obj, form, change)
        sub = services.assign_profile(obj.client, obj.profile, obj.monthly_price_fcfa, obj.started_at)
        obj.pk, obj.next_due_date, obj.status = sub.pk, sub.next_due_date, sub.status
        obj._state.adding = False
        self._log(request, "create", obj, fields=["client", "profile", "monthly_price_fcfa", "started_at"])

    def _end(self, request, queryset, status, label):
        done = 0
        for sub in queryset:
            try:
                services.end_subscription(sub, status, f"{label} via l'admin")
                self._log(request, status, sub)
                done += 1
            except services.ServiceError as exc:
                self.message_user(request, f"{sub} : {exc}", messages.WARNING)
        self.message_user(request, f"{done} abonnement(s) termine(s), profils liberes.")

    @admin.action(description="Terminer : expire (libere le profil)")
    def end_expired(self, request, queryset):
        self._end(request, queryset, m.Subscription.Status.EXPIRED, "Expire")

    @admin.action(description="Terminer : annule (libere le profil)")
    def end_cancelled(self, request, queryset):
        self._end(request, queryset, m.Subscription.Status.CANCELLED, "Annule")

    def _free_profile(self, sub):
        prof = sub.profile
        other_live = m.Subscription.objects.filter(
            profile=prof, status__in=(m.Subscription.Status.ACTIVE, m.Subscription.Status.SUSPENDED)
        ).exclude(pk=sub.pk).exists()
        if not other_live:
            prof.status = m.Profile.Status.FREE
            prof.device = None
            prof.save(update_fields=["status", "device"])

    def delete_model(self, request, obj):
        self._free_profile(obj)
        super().delete_model(request, obj)

    def delete_queryset(self, request, queryset):
        for obj in queryset.select_related("profile"):
            self._free_profile(obj)
        super().delete_queryset(request, queryset)


@admin.register(m.Payment)
class PaymentAdmin(ReadOnlyAdmin):
    list_display = ("provider_reference", "provider", "subscription", "amount_net_fcfa", "provider_fee_fcfa",
                    "status", "operator", "paid_at")
    list_filter = ("status", "operator", "provider")
    search_fields = ("provider_reference", "subscription__client__full_name")
    exclude = ("raw_payload",)


# -------------------------------------------------- Securite et suivi

@admin.register(m.Incident)
class IncidentAdmin(AuditedAdmin):
    list_display = ("account", "type", "severity", "client", "device_label_seen", "detected_at", "resolved_at")
    list_filter = ("type", "severity")


@admin.register(m.Refund)
class RefundAdmin(AuditedAdmin):
    list_display = ("payment", "kind", "amount_fcfa", "reason", "created_at")


@admin.register(m.ClientSanction)
class ClientSanctionAdmin(AuditedAdmin):
    list_display = ("client", "kind", "incident", "created_at")


class ObservedInline(admin.TabularInline):
    model = m.AccountDeviceObserved
    extra = 0


@admin.register(m.DeviceAudit)
class DeviceAuditAdmin(AuditedAdmin):
    list_display = ("account", "audited_at", "devices_seen_count", "unknown_devices_count",
                    "profiles_seen_count", "unknown_profiles_count")
    inlines = (ObservedInline,)


# Journaux : lecture seule
@admin.register(m.CredentialAccessLog)
class CredentialAccessLogAdmin(ReadOnlyAdmin):
    list_display = ("accessed_at", "client", "account", "success", "ip_address")
    list_filter = ("success",)


@admin.register(m.PasswordRotation)
class PasswordRotationAdmin(ReadOnlyAdmin):
    list_display = ("account", "rotated_at", "rotated_by", "reason")


@admin.register(m.AuthEvent)
class AuthEventAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "identifier", "success", "ip_address")
    list_filter = ("success",)


@admin.register(m.AuditLog)
class AuditLogAdmin(ReadOnlyAdmin):
    list_display = ("created_at", "user", "action", "model_name", "object_id")
    list_filter = ("action", "model_name")


@admin.register(m.WebhookEvent)
class WebhookEventAdmin(ReadOnlyAdmin):
    list_display = ("received_at", "provider", "event_type", "our_reference", "processed", "error")
    list_filter = ("provider", "event_type", "processed")
