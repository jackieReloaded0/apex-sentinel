"""
セキュリティ・認証・認可およびルーティング制御のテスト
"""
from importlib import reload
from types import SimpleNamespace

import pytest
from allauth.account.models import EmailAddress
from allauth.core.exceptions import ImmediateHttpResponse
from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.messages.storage.fallback import FallbackStorage
from django.test import RequestFactory
from django.urls import clear_url_caches, reverse

import config.urls
from monitor.adapters import RestrictedAccountAdapter, RestrictedSocialAccountAdapter

User = get_user_model()


def _make_request_with_messages():
    request = RequestFactory().get("/")
    request.session = {}
    request._messages = FallbackStorage(request)
    return request


def _make_sociallogin(email: str, email_verified: bool):
    account = SimpleNamespace(
        extra_data={"email": email, "email_verified": email_verified}
    )
    return SimpleNamespace(account=account, email_addresses=[])


def test_admin_hidden_when_disabled(client, monkeypatch):
    """ENABLE_DJANGO_ADMIN=False のとき、/admin/ は 404 Not Found になること"""
    monkeypatch.setattr(settings, "ENABLE_DJANGO_ADMIN", False)
    clear_url_caches()
    reload(config.urls)

    response = client.get("/admin/")
    assert response.status_code == 404


def test_admin_accessible_when_enabled(client, monkeypatch):
    """ENABLE_DJANGO_ADMIN=True のとき、/admin/ は利用可能（リダイレクトまたは200）であること"""
    monkeypatch.setattr(settings, "ENABLE_DJANGO_ADMIN", True)
    clear_url_caches()
    reload(config.urls)

    response = client.get("/admin/")
    # 未ログイン時はログイン画面へリダイレクト (302) または 200
    assert response.status_code in [200, 302]


def test_password_signup_route_is_hidden(client):
    """不要な通常サインアップ経路 (/accounts/signup/) が 404 で隠蔽されていること"""
    response = client.get("/accounts/signup/")
    assert response.status_code == 404


@pytest.mark.django_db
def test_google_login_post_redirects_to_google(client):
    """POST /accounts/google/login/ が環境変数ベースの OAuth 設定 (PKCE 有効) で Google 認可画面へ 302 遷移すること"""
    response = client.post(reverse("google_login"))
    assert response.status_code == 302
    assert "accounts.google.com" in response["Location"]
    assert "client_id=test-google-client-id" in response["Location"]
    assert "code_challenge_method=S256" in response["Location"]


@pytest.mark.django_db
def test_manual_check_requires_authentication(client, mocker):
    """未ログインで POST /api/check-apex/ を叩くと 401 となり APEX 通信が実行されないこと"""
    mock_client = mocker.patch("monitor.views.ApexClient")

    response = client.post(reverse("monitor:manual_check"))
    assert response.status_code == 401
    data = response.json()
    assert data["status"] == "unauthenticated"
    assert data["login_url"] == reverse("google_login")
    mock_client.assert_not_called()


@pytest.mark.django_db
def test_manual_check_forbidden_for_unlisted_email(client, mocker):
    """許可リスト外の検証済みユーザーでログインしても 403 となり許可アドレスが露出しないこと"""
    mock_client = mocker.patch("monitor.views.ApexClient")

    user = User.objects.create_user(
        username="other_user",
        email="other@example.com",
        password="unused-password",
    )
    EmailAddress.objects.create(
        user=user,
        email="other@example.com",
        verified=True,
        primary=True,
    )
    client.force_login(user)

    response = client.post(reverse("monitor:manual_check"))
    assert response.status_code == 403
    data = response.json()
    assert data["status"] == "forbidden"
    assert "allowed-admin@example.com" not in data["message"]
    mock_client.assert_not_called()


@pytest.mark.django_db
def test_manual_check_forbidden_for_unverified_email(client, mocker):
    """許可メールアドレスでも verified=False なら 403 で拒否されること"""
    mock_client = mocker.patch("monitor.views.ApexClient")

    user = User.objects.create_user(
        username="unverified_admin",
        email="allowed-admin@example.com",
        password="unused-password",
    )
    EmailAddress.objects.create(
        user=user,
        email="allowed-admin@example.com",
        verified=False,
        primary=True,
    )
    client.force_login(user)

    response = client.post(reverse("monitor:manual_check"))
    assert response.status_code == 403
    mock_client.assert_not_called()


@pytest.mark.django_db
def test_manual_check_allows_case_insensitive_verified_email(client, mocker):
    """大文字混在の許可メールかつ verified=True なら正規化されて 200 OK で実行できること"""
    user = User.objects.create_user(
        username="mixed_case_admin",
        email="Allowed-Admin@Example.COM",
        password="unused-password",
    )
    EmailAddress.objects.create(
        user=user,
        email="Allowed-Admin@Example.COM",
        verified=True,
        primary=True,
    )
    client.force_login(user)

    mock_client = mocker.patch("monitor.views.ApexClient")
    mock_client.return_value.check_health.return_value = {
        "target_url": "https://apex.oracle.com/test",
        "status_code": 200,
        "response_time_ms": 110,
        "is_healthy": True,
        "error_message": None,
    }
    mock_repo = mocker.patch("monitor.views.FirestoreRepository")
    mock_repo.return_value.save_log.return_value = "manual-case-test"

    response = client.post(reverse("monitor:manual_check"))
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_restricted_account_adapter_blocks_signup():
    """通常のパスワードサインアップが常に拒否されること"""
    adapter = RestrictedAccountAdapter()
    request = _make_request_with_messages()
    assert adapter.is_open_for_signup(request) is False


@pytest.mark.django_db
def test_social_adapter_blocks_unauthorized_email_without_creating_user():
    """方針 A: 非許可メールは入口で拒否され、DB にユーザーが作成されないこと"""
    adapter = RestrictedSocialAccountAdapter()
    request = _make_request_with_messages()
    sociallogin = _make_sociallogin("intruder@example.com", email_verified=True)

    assert adapter.is_open_for_signup(request, sociallogin) is False
    with pytest.raises(ImmediateHttpResponse) as exc_info:
        adapter.pre_social_login(request, sociallogin)

    assert exc_info.value.response.status_code == 302
    assert exc_info.value.response["Location"] == "/"
    assert User.objects.count() == 0


@pytest.mark.django_db
def test_social_adapter_blocks_unverified_allowed_email():
    """許可メールであっても email_verified=False の場合は入口で拒否されること"""
    adapter = RestrictedSocialAccountAdapter()
    request = _make_request_with_messages()
    sociallogin = _make_sociallogin("allowed-admin@example.com", email_verified=False)

    assert adapter.is_open_for_signup(request, sociallogin) is False
    with pytest.raises(ImmediateHttpResponse):
        adapter.pre_social_login(request, sociallogin)


def test_social_adapter_allows_verified_allowed_email():
    """許可メール（大文字混在含む）かつ email_verified=True は通過すること"""
    adapter = RestrictedSocialAccountAdapter()
    request = _make_request_with_messages()
    sociallogin = _make_sociallogin("ALLOWED-ADMIN@example.com", email_verified=True)

    assert adapter.is_open_for_signup(request, sociallogin) is True
    # 例外が発生しないこと
    adapter.pre_social_login(request, sociallogin)
