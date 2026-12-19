from django.urls import path

from . import views

urlpatterns = [
    path("", views.HubInfoView.as_view(), name="hub-info"),
    path("status/", views.HubStatusView.as_view(), name="hub-status"),
    path("call/", views.HubCallView.as_view(), name="hub-call"),
    path("webhook/", views.HubWebhookView.as_view(), name="hub-webhook"),
]
