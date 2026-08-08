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
from base_app.dashboard_views import home, dashboard, call_history, delete_student, logout_view
from base_app.report_views import group_matrix_report
from base_app.exam_views import exam_analysis
from base_app.miniapp_views import coins_miniapp

urlpatterns = [
    path("", home, name="home"),
    path("dashboard/", dashboard, name="dashboard"),
    path("calls/", call_history, name="call-history"),
    path("delete-student/<int:student_id>/", delete_student, name="delete-student"),
    path("logout/", logout_view, name="logout"),
    path("mng-panel/", admin.site.urls),
    path("api/", include("base_app.urls")),
    path("followup/", include((followup_urlpatterns, "followup"))),
    path("payments/", include((payment_urlpatterns, "payments"))),
    path("xarajatlar/", include((expense_urlpatterns, "expenses"))),
    path("accounts/", include("django.contrib.auth.urls")),
    path("report/matrix/<str:token>/", group_matrix_report, name="report-matrix"),
    path("imtihon-tahlili/", exam_analysis, name="exam-analysis"),
    path("miniapp/coins/", coins_miniapp, name="coins-miniapp"),
]
