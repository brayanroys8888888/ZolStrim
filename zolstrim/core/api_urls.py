from django.urls import path

from . import api

urlpatterns = [
    path("offers/", api.PublicOffersView.as_view()),
    path("trending/", api.PublicTrendingView.as_view()),
    path("auth/login/", api.LoginView.as_view()),
    path("auth/register/", api.RegisterView.as_view()),
    path("auth/change-password/", api.ChangePasswordView.as_view()),
    path("auth/forgot-password/", api.ForgotPasswordView.as_view()),
    path("auth/reset-password/", api.ResetPasswordView.as_view()),
    path("auth/logout/", api.LogoutView.as_view()),
    path("me/", api.MeView.as_view()),
    path("me/payments/", api.MyPaymentsView.as_view()),
    path("me/devices/", api.MyDevicesView.as_view()),
    path("me/devices/<int:pk>/", api.MyDeviceDetailView.as_view()),
    path("me/offers/checkout/", api.OfferCheckoutView.as_view()),
    path("me/subscriptions/<int:pk>/credentials/", api.CredentialsView.as_view()),
    path("me/subscriptions/<int:pk>/pay/", api.PayView.as_view()),
    path("me/payments/<int:pk>/", api.PaymentStatusView.as_view()),
    path("admin/assign/", api.AssignView.as_view()),
    path("admin/subscriptions/<int:pk>/end/", api.EndView.as_view()),
    path("admin/accounts/<int:pk>/rotate-password/", api.RotatePasswordView.as_view()),
    path("admin/accounts/<int:pk>/enroll-device/", api.EnrollDeviceView.as_view()),
    path("admin/accounts/<int:pk>/device-audit/", api.DeviceAuditView.as_view()),
    path("admin/dashboard/", api.DashboardView.as_view()),
]
