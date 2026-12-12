"""banking/urls.py"""
from django.urls import path

from . import views

urlpatterns = [
    path("",              views.BankStateView.as_view(),        name="bank-state"),
    path("connect/",      views.BankConnectView.as_view(),      name="bank-connect"),
    path("callback/",     views.BankCallbackView.as_view(),     name="bank-callback"),
    path("sync/",         views.BankSyncView.as_view(),         name="bank-sync"),
    path("reauthorize/",  views.BankReauthorizeView.as_view(),  name="bank-reauthorize"),
    path("transactions/", views.BankTransactionsView.as_view(), name="bank-transactions"),
    path("statement/",    views.BankStatementView.as_view(),    name="bank-statement"),
    path("disconnect/",   views.BankDisconnectView.as_view(),   name="bank-disconnect"),
]
