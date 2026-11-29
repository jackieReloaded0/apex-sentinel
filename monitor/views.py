import logging

from django.contrib import messages
from django.http import JsonResponse
from django.shortcuts import redirect, render
from django.urls import reverse
from django.views.decorators.http import require_POST

from monitor.permissions import can_execute_manual_check
from services.apex_client import ApexClient
from services.firestore_repo import FirestoreRepository

logger = logging.getLogger(__name__)


def dashboard_view(request):
    """
    ダッシュボード画面を表示するビュー。
    直近5日分のヘルスチェックログを取得してテンプレートに渡します。
    """
    recent_logs = []
    error_message = None

    try:
        repo = FirestoreRepository()
        recent_logs = repo.get_recent_logs(limit=5)
    except Exception as e:
        logger.warning(f"Could not fetch Firestore logs: {e}")
        error_message = "Firestore 接続待機中、または設定確認中"

    context = {
        "recent_logs": recent_logs,
        "latest_log": recent_logs[0] if recent_logs else None,
        "error_message": error_message,
        "can_manual_check": can_execute_manual_check(request.user),
    }
    return render(request, "monitor/dashboard.html", context)


def status_api_view(request):
    """
    最新のヘルスチェックステータスを返却する JSON API ビュー。
    """
    try:
        repo = FirestoreRepository()
        recent_logs = repo.get_recent_logs(limit=5)
        return JsonResponse({"status": "ok", "logs": recent_logs})
    except Exception as e:
        return JsonResponse({"status": "error", "message": str(e)}, status=500)


def oauth_cancelled_view(request):
    """Google ログインがキャンセルされた際にダッシュボードへ戻すビュー。"""
    messages.info(request, "Google ログインがキャンセルされました。")
    return redirect("monitor:dashboard")


def oauth_error_view(request):
    """Google ログインでエラーが発生した際にダッシュボードへ戻すビュー。"""
    messages.error(request, "Google ログイン処理中にエラーが発生しました。")
    return redirect("monitor:dashboard")


@require_POST
def manual_check_view(request):
    """
    手動で即時ヘルスチェックを実行し、結果を Firestore に保存して返却する API ビュー。
    Google ログイン済み、かつ許可リストに含まれる検証済みメールアドレスのみ実行可能。
    """
    if not request.user.is_authenticated:
        return JsonResponse(
            {
                "status": "unauthenticated",
                "message": "手動チェックを実行するには Google ログインが必要です。",
                "login_url": reverse("google_login"),
            },
            status=401,
        )

    if not can_execute_manual_check(request.user):
        logger.warning(
            "Forbidden manual health check attempt by user_id=%s",
            request.user.pk,
        )
        return JsonResponse(
            {
                "status": "forbidden",
                "message": "手動チェックの実行権限がありません。",
            },
            status=403,
        )

    try:
        client = ApexClient()
        result = client.check_health()

        repo = FirestoreRepository()
        doc_id = repo.save_log(result)
        result["id"] = doc_id

        logger.info(
            "Manual health check completed by user_id=%s (status_code=%s, response_time_ms=%s)",
            request.user.pk,
            result.get("status_code"),
            result.get("response_time_ms"),
        )

        return JsonResponse({
            "status": "ok",
            "message": "ヘルスチェックが正常に完了しました。",
            "result": result
        })
    except Exception as e:
        logger.error(f"Manual health check failed: {e}")
        return JsonResponse({
            "status": "error",
            "message": f"ヘルスチェック実行に失敗しました: {str(e)}"
        }, status=500)
