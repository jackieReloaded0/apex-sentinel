"""
手動ヘルスチェックの認可（Authorization）判定ロジック。
"""
from allauth.account.models import EmailAddress
from django.conf import settings


def normalize_email(email: str | None) -> str:
    """メールアドレスを前後空白除去・小文字化して正規化する。"""
    if not email:
        return ""
    return email.strip().lower()


def get_allowed_emails() -> set[str]:
    """設定から手動チェック許可メールアドレスの正規化済み集合を返す。"""
    raw = getattr(settings, "MANUAL_CHECK_ALLOWED_EMAILS", set())
    if isinstance(raw, str):
        return {normalize_email(e) for e in raw.split(",") if normalize_email(e)}
    return {normalize_email(e) for e in raw if normalize_email(e)}


def is_allowed_email(email: str | None) -> bool:
    """指定メールアドレスが許可リストに含まれるか判定する。"""
    normalized = normalize_email(email)
    if not normalized:
        return False
    return normalized in get_allowed_emails()


def can_execute_manual_check(user) -> bool:
    """
    手動ヘルスチェックの実行権限を厳密に判定する（第3防御 / API 出口層）。

    - 認証済みユーザーであること
    - メールアドレスが許可リスト（MANUAL_CHECK_ALLOWED_EMAILS）に含まれること
    - django-allauth の EmailAddress 上で verified=True として検証済みであること
    """
    if not user or not user.is_authenticated:
        return False

    normalized = normalize_email(getattr(user, "email", ""))
    if not is_allowed_email(normalized):
        return False

    return EmailAddress.objects.filter(
        user=user,
        email__iexact=normalized,
        verified=True,
    ).exists()
