"""tenant/urls.py"""
from django.urls import path

from .views import BrandingIconsView, BrandingView, InstanceInfoView, InstanceTestEmailView

urlpatterns = [
    path("",          BrandingView.as_view(),      name="branding"),
    path("icons/",    BrandingIconsView.as_view(), name="branding-icons"),
    path("instance/", InstanceInfoView.as_view(),  name="branding-instance"),
    path("instance/test-email/", InstanceTestEmailView.as_view(), name="branding-instance-test-email"),
]
