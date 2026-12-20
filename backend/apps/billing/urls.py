from django.urls import path

from . import views

urlpatterns = [
    path("", views.BillingStateView.as_view(), name="billing-state"),
    path("payments/connect/", views.PaymentsConnectView.as_view(), name="billing-payments-connect"),
    path("payments/refresh/", views.PaymentsRefreshView.as_view(), name="billing-payments-refresh"),
    path("payments/settings/", views.PaymentsSettingsView.as_view(), name="billing-payments-settings"),
    path("subscription/checkout/", views.SubscriptionCheckoutView.as_view(), name="billing-subscription-checkout"),
    path("subscription/confirm/", views.SubscriptionConfirmView.as_view(), name="billing-subscription-confirm"),
    path("subscription/change/", views.SubscriptionChangeView.as_view(), name="billing-subscription-change"),
    path("subscription/cancel/", views.SubscriptionCancelView.as_view(), name="billing-subscription-cancel"),
    path("subscription/resume/", views.SubscriptionResumeView.as_view(), name="billing-subscription-resume"),
    path("subscription/portal/", views.SubscriptionPortalView.as_view(), name="billing-subscription-portal"),
    path("orders/<uuid:pk>/confirm/", views.OrderPaymentView.as_view(), name="billing-order-confirm"),
    path("orders/<uuid:pk>/abandon/", views.OrderPaymentAbandonView.as_view(), name="billing-order-abandon"),
    path("webhook/", views.WebhookView.as_view(), name="billing-webhook"),
    path("admin/", views.AdminOverviewView.as_view(), name="billing-admin"),
    path("admin/invoices/", views.AdminInvoicesView.as_view(), name="billing-admin-invoices"),
    path("admin/settings/", views.AdminSettingsView.as_view(), name="billing-admin-settings"),
    path("admin/plans/", views.AdminPlansView.as_view(), name="billing-admin-plans"),
    path("admin/plans/<uuid:pk>/", views.AdminPlanDetailView.as_view(), name="billing-admin-plan"),
    path("admin/restaurants/<uuid:pk>/subscription/", views.AdminSubscriptionView.as_view(), name="billing-admin-subscription"),
]
