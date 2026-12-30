"""
URL configuration for config project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/5.2/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import path, include
from base_app.urls import followup_urlpatterns, payment_urlpatterns, expense_urlpatterns
from base_app.region_views import region_rating
from base_app.dashboard_views import home, dashboard, call_history, delete_student, logout_view, dashboard_list, dashboard_bulk_send, adaptive_top_list
from base_app.student_base_views import student_base
from base_app.compose_views import compose, template_save, template_delete
from base_app.ai_views import ai_report_page, ai_report_run, ai_report_status
from base_app.report_views import group_matrix_report
from book_shop.payme_views import book_payme_callback, book_pay_redirect
from book_shop.click_views import book_click_callback, book_click_pay_redirect
from book_shop.urls import book_order_urlpatterns
from base_app.exam_views import exam_analysis
from base_app.miniapp_views import coins_miniapp, vazifa_webapp
from base_app.ai_mentor_views import ai_mentor_page
from base_app.course_pay_views import course_pay_redirect, course_pay_click_redirect
from base_app.stats_views import (
    staff_stats, staff_stats_detail, staff_stats_export, worklog_toggle_reject, pay_rates_update,
    payout_save, payout_delete,
)
from base_app.chats_views import chat_live, chat_overview
from base_app.books_views import book_bulk_sent, book_confirm, book_export, book_export_doc, book_list, book_mark_sent
from base_app.student_views import student_set_tier, price_tier_create
from base_app.student_views import (
    student_list, student_profile, student_membership_check, student_send_invite,
    student_add_payment, student_grant_grace, student_log_call, student_update,
    student_payment_update, student_payment_delete,
    student_messages, student_send_message, student_mark_read, student_message_file,
    student_create_task, task_start, task_close, task_list,
)
from base_app.lead_views import lead_list, lead_contact, lead_send
from base_app.tg_panel_views import (
    tg_panel_entry, tg_panel_auth, staff_list, staff_link, staff_unlink, staff_retry, staff_rename, staff_create, staff_deactivate,
)

urlpatterns = [
    path("", home, name="home"),
    path("dashboard/", dashboard, name="dashboard"),
    path("ai-tahlil/", ai_report_page, name="ai-report"),
    path("ai-tahlil/ishga-tushirish/", ai_report_run, name="ai-report-run"),
    path("ai-tahlil/holat/<int:report_id>/", ai_report_status, name="ai-report-status"),
    path("dashboard/xabar/", compose, name="dashboard-compose"),
    path("dashboard/xabar/shablon/", template_save, name="template-save"),
    path("dashboard/xabar/shablon/<int:template_id>/ochirish/", template_delete, name="template-delete"),
    path("dashboard/royxat/", dashboard_list, name="dashboard-list"),
    path("dashboard/hududlar/", region_rating, name="region-rating"),
    path("dashboard/yuborish/", dashboard_bulk_send, name="dashboard-bulk-send"),
    path("dashboard/70-foiz-talabalar/", adaptive_top_list, name="adaptive-top-list"),
    path("calls/", call_history, name="call-history"),
    path("delete-student/<int:student_id>/", delete_student, name="delete-student"),
    path("logout/", logout_view, name="logout"),
    path("tg-panel/", tg_panel_entry, name="tg-panel"),
    path("tg-panel/auth/", tg_panel_auth, name="tg-panel-auth"),
    path("baza/", student_base, name="student-base"),
    path("talabalar/", student_list, name="student-list"),
    path("talabalar/<int:student_id>/", student_profile, name="student-profile"),
    path("talabalar/<int:student_id>/azolik/", student_membership_check, name="student-membership-check"),
    path("talabalar/<int:student_id>/havola/", student_send_invite, name="student-send-invite"),
    path("talabalar/<int:student_id>/tolov/", student_add_payment, name="student-add-payment"),
    path("talabalar/<int:student_id>/imtiyoz/", student_grant_grace, name="student-grant-grace"),
    path("talabalar/<int:student_id>/tolov/<int:payment_id>/ozgartirish/", student_payment_update, name="student-payment-update"),
    path("talabalar/<int:student_id>/tolov/<int:payment_id>/ochirish/", student_payment_delete, name="student-payment-delete"),
    path("talabalar/<int:student_id>/narx/", student_set_tier, name="student-set-tier"),
    path("narx-turlari/qoshish/", price_tier_create, name="price-tier-create"),
    path("talabalar/<int:student_id>/tahrirlash/", student_update, name="student-update"),
    path("talabalar/<int:student_id>/qongiroq/", student_log_call, name="student-log-call"),
    path("talabalar/<int:student_id>/xabarlar/", student_messages, name="student-messages"),
    path("talabalar/<int:student_id>/yozish/", student_send_message, name="student-send-message"),
    path("talabalar/<int:student_id>/oqildi/", student_mark_read, name="student-mark-read"),
    path("talabalar/xabar-fayl/<int:message_id>/", student_message_file, name="student-message-file"),
    path("talabalar/<int:student_id>/vazifa/", student_create_task, name="student-create-task"),
    path("statistika/xodimlar/", staff_stats, name="staff-stats"),
    path("statistika/xodimlar/export/", staff_stats_export, name="staff-stats-export"),
    path("statistika/xodimlar/<int:user_id>/", staff_stats_detail, name="staff-stats-detail"),
    path("statistika/ish/<int:log_id>/rad/", worklog_toggle_reject, name="worklog-toggle-reject"),
    path("statistika/stavkalar/", pay_rates_update, name="pay-rates-update"),
    path("statistika/oylik/tolash/", payout_save, name="payout-save"),
    path("statistika/oylik/bekor/", payout_delete, name="payout-delete"),
    path("lidlar/", lead_list, name="lead-list"),
    path("lidlar/<int:lead_id>/aloqa/", lead_contact, name="lead-contact"),
    path("lidlar/<int:lead_id>/yozish/", lead_send, name="lead-send"),
    path("guruhlar/", chat_overview, name="chat-overview"),
    path("guruhlar/jonli/", chat_live, name="chat-live"),
    path("kitoblar/", book_list, name="book-list"),
    path("kitoblar/export/", book_export, name="book-export"),
    path("kitoblar/yuborildi-hammasi/", book_bulk_sent, name="book-bulk-sent"),
    path("kitoblar/royxat/", book_export_doc, name="book-export-doc"),
    path("kitoblar/<int:bonus_id>/yuborildi/", book_mark_sent, name="book-mark-sent"),
    path("kitoblar/<int:bonus_id>/tasdiq/", book_confirm, name="book-confirm"),
    path("vazifalar/", task_list, name="task-list"),
    path("vazifalar/<int:task_id>/boshlash/", task_start, name="task-start"),
    path("vazifalar/<int:task_id>/yopish/", task_close, name="task-close"),
    path("xodimlar/", staff_list, name="staff-list"),
    path("xodimlar/qoshish/", staff_create, name="staff-create"),
    path("xodimlar/<int:user_id>/ochirish/", staff_deactivate, name="staff-deactivate"),
    path("xodimlar/<int:user_id>/link/", staff_link, name="staff-link"),
    path("xodimlar/<int:user_id>/unlink/", staff_unlink, name="staff-unlink"),
    path("xodimlar/<int:user_id>/retry/", staff_retry, name="staff-retry"),
    path("xodimlar/<int:user_id>/rename/", staff_rename, name="staff-rename"),
    path("mng-panel/", admin.site.urls),
    path("api/", include("base_app.urls")),
    path("followup/", include((followup_urlpatterns, "followup"))),
    path("payments/", include((payment_urlpatterns, "payments"))),
    path("xarajatlar/", include((expense_urlpatterns, "expenses"))),
    path("kitob-buyurtmalar/", include((book_order_urlpatterns, "book_orders"))),
    path("accounts/", include("django.contrib.auth.urls")),
    path("report/matrix/<str:token>/", group_matrix_report, name="report-matrix"),
    path("book-payme/callback/", book_payme_callback, name="book-payme-callback"),
    path("kitob/pay/<int:order_id>/", book_pay_redirect, name="book-pay-redirect"),
    path("book-click/callback/", book_click_callback, name="book-click-callback"),
    path("kitob/pay-click/<int:order_id>/", book_click_pay_redirect, name="book-click-pay-redirect"),
    path("imtihon-tahlili/", exam_analysis, name="exam-analysis"),
    path("miniapp/coins/", coins_miniapp, name="coins-miniapp"),
    path("miniapp/ai/", ai_mentor_page, name="ai-mentor-page"),
    path("vazifa-test/", vazifa_webapp, name="vazifa-test-webapp"),
    path("vazifa-profile/", vazifa_webapp, name="vazifa-profile-webapp"),
    path("kurs-pay/<int:intent_id>/", course_pay_redirect, name="course-pay-redirect"),
    path("kurs-pay-click/<int:intent_id>/", course_pay_click_redirect, name="course-pay-click-redirect"),
]
