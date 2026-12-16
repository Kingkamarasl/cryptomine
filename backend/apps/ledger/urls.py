from django.urls import path

from .views import BalanceListView, StatementCsvView, StatementView

app_name = "ledger"

urlpatterns = [
    path("balances/", BalanceListView.as_view(), name="balances"),
    path("statement/", StatementView.as_view(), name="statement"),
    path("statement.csv", StatementCsvView.as_view(), name="statement-csv"),
]
