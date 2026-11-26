"""URLs du tableau de bord admin personnalisé."""
from django.urls import path
from . import admin_api as v

urlpatterns = [
    path("stats/",             v.StatsView.as_view()),
    path("clients/",           v.ClientListView.as_view()),
    path("clients/<int:pk>/",  v.ClientDetailView.as_view()),
    path("payments/",          v.PaymentListView.as_view()),
    path("accounting/",        v.AccountingView.as_view()),
    path("purchases/",         v.PurchaseListView.as_view()),
    path("purchases/<int:pk>/", v.PurchaseDetailView.as_view()),
    path("gateway-status/",    v.GatewayStatusView.as_view()),
    path("services/",          v.ServiceListView.as_view()),
    path("services/<int:pk>/", v.ServiceDetailView.as_view()),
    path("plans/",             v.PlanListView.as_view()),
    path("plans/<int:pk>/",    v.PlanDetailView.as_view()),
    path("accounts/",          v.AccountListView.as_view()),
    path("accounts/<int:pk>/", v.AccountDetailView.as_view()),
    path("accounts/<int:pk>/device-audit/", v.AccountDeviceAuditView.as_view()),
    path("profiles/",          v.ProfileListView.as_view()),
    path("profiles/<int:pk>/", v.ProfileDetailView.as_view()),
    path("offers/",            v.OfferListView.as_view()),
    path("offers/<int:pk>/",   v.OfferDetailView.as_view()),
    path("trending/",          v.TrendingListView.as_view()),
    path("trending/<int:pk>/", v.TrendingDetailView.as_view()),
]
