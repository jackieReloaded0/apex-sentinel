"""
URL configuration for Apex-Sentinel project.
"""
from allauth.account import views as account_views
from django.conf import settings
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

from monitor import views as monitor_views

urlpatterns = [
    path("", include("monitor.urls")),
    # Google OAuth 2.0 / OIDC（必要最小限のエンドポイントのみ公開し、パスワード登録等を遮断）
    path("accounts/", include("allauth.socialaccount.providers.google.urls")),
    path("accounts/logout/", account_views.logout, name="account_logout"),
    path(
        "accounts/3rdparty/login/cancelled/",
        monitor_views.oauth_cancelled_view,
        name="socialaccount_login_cancelled",
    ),
    path(
        "accounts/3rdparty/login/error/",
        monitor_views.oauth_error_view,
        name="socialaccount_login_error",
    ),
    path(
        "accounts/login/",
        RedirectView.as_view(url="/", permanent=False),
        name="account_login",
    ),
]

# ローカル開発環境 (または ENABLE_DJANGO_ADMIN=True 時) のみ /admin/ を登録
# 本番環境ではルーティング自体を除外して 404 とし、管理画面の存在を隠蔽します
if getattr(settings, "ENABLE_DJANGO_ADMIN", False):
    urlpatterns.insert(0, path("admin/", admin.site.urls))
