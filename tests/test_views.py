"""
ビューおよび API エンドポイントのテスト
"""
import pytest
from allauth.account.models import EmailAddress
from django.contrib.auth import get_user_model
from django.urls import reverse

User = get_user_model()


def _create_verified_allowed_user(email="allowed-admin@example.com"):
    """許可リストに含まれる検証済みテストユーザーを作成するヘルパー。"""
    user = User.objects.create_user(
        username="allowed_admin",
        email=email,
        password="unused-test-password",
    )
    EmailAddress.objects.create(
        user=user,
        email=email,
        verified=True,
        primary=True,
    )
    return user


@pytest.mark.django_db
def test_dashboard_view_success(client, mocker):
    """未ログインでもダッシュボード画面が正常に表示され、ログイン誘導ボタンが出ること (HTTP 200)"""
    mock_repo = mocker.patch("monitor.views.FirestoreRepository")
    mock_repo.return_value.get_recent_logs.return_value = [
        {
            "id": "20261122-120000",
            "checked_at": "2026-11-22T12:00:00Z",
            "status_code": 200,
            "response_time_ms": 120,
            "is_healthy": True,
            "error_message": None,
        }
    ]

    response = client.get(reverse("monitor:dashboard"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "サービス管理画面" in body
    assert "120" in body
    assert "Google ログインして手動チェック" in body
    assert "管理者ログイン中" not in body


@pytest.mark.django_db
def test_dashboard_view_authenticated_admin(client, mocker):
    """許可済み管理者でログイン時、管理者バッジ・ログアウト・手動チェックボタンが表示されること"""
    mock_repo = mocker.patch("monitor.views.FirestoreRepository")
    mock_repo.return_value.get_recent_logs.return_value = []

    user = _create_verified_allowed_user()
    client.force_login(user)

    response = client.get(reverse("monitor:dashboard"))
    assert response.status_code == 200
    body = response.content.decode("utf-8")
    assert "管理者ログイン中" in body
    assert "ログアウト" in body
    assert "今すぐ手動チェック" in body


@pytest.mark.django_db
def test_dashboard_view_firestore_error_fallback(client, mocker):
    """Firestore 接続失敗時でもダッシュボードがクラッシュせず表示されること"""
    mock_repo = mocker.patch("monitor.views.FirestoreRepository")
    mock_repo.return_value.get_recent_logs.side_effect = Exception("Firestore unavailable")

    response = client.get(reverse("monitor:dashboard"))
    assert response.status_code == 200
    assert "Firestore 接続待機中" in response.content.decode("utf-8")


@pytest.mark.django_db
def test_status_api_view_success(client, mocker):
    """JSON API エンドポイント (/api/status/) が正常に JSON を返却すること"""
    mock_repo = mocker.patch("monitor.views.FirestoreRepository")
    mock_repo.return_value.get_recent_logs.return_value = [
        {"id": "test-1", "status_code": 200, "is_healthy": True}
    ]

    response = client.get(reverse("monitor:status_api"))
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert len(data["logs"]) == 1


@pytest.mark.django_db
def test_manual_check_view_success(client, mocker):
    """許可済み管理者による手動ヘルスチェック API (POST) が正常に動作し、結果が Firestore に保存されること"""
    user = _create_verified_allowed_user()
    client.force_login(user)

    mock_client = mocker.patch("monitor.views.ApexClient")
    mock_client.return_value.check_health.return_value = {
        "target_url": "https://apex.oracle.com/test",
        "status_code": 200,
        "response_time_ms": 130,
        "is_healthy": True,
        "error_message": None,
    }

    mock_repo = mocker.patch("monitor.views.FirestoreRepository")
    mock_repo.return_value.save_log.return_value = "manual-20261122-120000"

    response = client.post(reverse("monitor:manual_check"))
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["result"]["status_code"] == 200
    assert data["result"]["id"] == "manual-20261122-120000"
    mock_repo.return_value.save_log.assert_called_once()


@pytest.mark.django_db
def test_manual_check_view_method_not_allowed(client):
    """手動ヘルスチェック API に GET でアクセスした場合は 405 Method Not Allowed になること"""
    response = client.get(reverse("monitor:manual_check"))
    assert response.status_code == 405


@pytest.mark.django_db
def test_manual_check_view_failure(client, mocker):
    """APEX 通信で想定外の例外が発生した際、500 とエラーメッセージが返ること"""
    user = _create_verified_allowed_user()
    client.force_login(user)

    mock_client = mocker.patch("monitor.views.ApexClient")
    mock_client.return_value.check_health.side_effect = RuntimeError("Fatal connection error")

    response = client.post(reverse("monitor:manual_check"))
    assert response.status_code == 500
    data = response.json()
    assert data["status"] == "error"
    assert "Fatal connection error" in data["message"]


@pytest.mark.django_db
def test_oauth_cancelled_and_error_redirect_to_dashboard(client):
    """OAuth キャンセル・エラー用エンドポイントがダッシュボードへ安全にリダイレクトすること"""
    res_cancel = client.get(reverse("socialaccount_login_cancelled"))
    assert res_cancel.status_code == 302
    assert res_cancel["Location"] == reverse("monitor:dashboard")

    res_error = client.get(reverse("socialaccount_login_error"))
    assert res_error.status_code == 302
    assert res_error["Location"] == reverse("monitor:dashboard")
