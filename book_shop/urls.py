from django.urls import path

from .operator_views import (
    order_list, order_detail, order_verify, order_mark_failed, order_set_shipping,
    order_edit, order_bulk_deliver, order_bulk_pdf, order_log_call, order_unlock_call, operator_stats,
)

book_order_urlpatterns = [
    path("", order_list, name="book-order-list"),
    path("bulk-deliver/", order_bulk_deliver, name="book-order-bulk-deliver"),
    path("bulk-pdf/", order_bulk_pdf, name="book-order-bulk-pdf"),
    path("operator-stats/", operator_stats, name="book-order-operator-stats"),
    path("<int:order_id>/", order_detail, name="book-order-detail"),
    path("<int:order_id>/verify/", order_verify, name="book-order-verify"),
    path("<int:order_id>/mark-failed/", order_mark_failed, name="book-order-mark-failed"),
    path("<int:order_id>/shipping/", order_set_shipping, name="book-order-set-shipping"),
    path("<int:order_id>/edit/", order_edit, name="book-order-edit"),
    path("<int:order_id>/log-call/", order_log_call, name="book-order-log-call"),
    path("<int:order_id>/unlock-call/", order_unlock_call, name="book-order-unlock-call"),
]
