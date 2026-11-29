from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render
from django.urls import include, path
from django.views.generic import TemplateView

from core import notchpay
from core.payments import webhooks as payment_webhooks
from core import dashboard_view

if settings.ADMIN_REQUIRE_2FA:
    # L'admin exige un code a usage unique (application d'authentification) en plus du mot de passe.
    from django_otp.admin import OTPAdminSite
    admin.site.__class__ = OTPAdminSite

admin.site.site_header = "zolstrim"
admin.site.site_title = "zolstrim"


def healthz(request):
    """Sonde de sante : repond 200 si Django et la base repondent."""
    try:
        connection.ensure_connection()
    except Exception:
        return JsonResponse({"status": "database unavailable"}, status=503)
    return JsonResponse({"status": "ok"})


urlpatterns = [
    path("", TemplateView.as_view(template_name="portal.html")),
    path("conditions/", TemplateView.as_view(template_name="conditions.html"), name="conditions"),
    path("confidentialite/", TemplateView.as_view(template_name="confidentialite.html"), name="confidentialite"),
    path(settings.ADMIN_URL, admin.site.urls),
    path("api/", include("core.api_urls")),
    path("api/admin2/", include("core.admin_urls")),
    path(settings.DASHBOARD_URL, dashboard_view.dashboard),
    path("webhooks/notchpay/", notchpay.notchpay_webhook),
    path("webhooks/saspay/", payment_webhooks.saspay_webhook),
    path("webhooks/fapshi/", payment_webhooks.fapshi_webhook),
    path("healthz", healthz),
]

if settings.DEBUG:
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)


def _error_view(template_name, status):
    def view(request, exception=None):
        return render(request, template_name, status=status)
    return view


handler400 = _error_view("400.html", 400)
handler403 = _error_view("403.html", 403)
handler404 = _error_view("404.html", 404)
handler500 = _error_view("500.html", 500)
