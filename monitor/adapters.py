"""
django-allauth カスタムアダプター（第2防御 / アプリ入口層）。

- 通常のパスワード新規登録を全面無効化
- Google OAuth ログイン時、email_verified=True かつ許可メール以外のアカウントを
  DB にユーザー作成する前の段階で即座に拒否する（方針 A）
"""
import logging

from allauth.account.adapter import DefaultAccountAdapter
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from django.contrib import messages
from django.shortcuts import redirect

from monitor.permissions import is_allowed_email, normalize_email

logger = logging.getLogger(__name__)


class RestrictedAccountAdapter(DefaultAccountAdapter):
    """通常アカウント（パスワード）の新規登録を完全に禁止するアダプター。"""

    def is_open_for_signup(self, request) -> bool:
        return False


class RestrictedSocialAccountAdapter(DefaultSocialAccountAdapter):
    """許可された検証済み Google アカウントのみサインイン・サインアップを許可するアダプター。"""

    @staticmethod
    def _extract_verified_email(sociallogin) -> tuple[str, bool]:
        """
        Google OIDC のレスポンスからメールアドレスと検証済みフラグを抽出する。
        email_verified が厳密に True の場合のみ検証済みとみなす。
        """
        extra_data = getattr(sociallogin.account, "extra_data", None) or {}
        email = normalize_email(extra_data.get("email"))
        email_verified = extra_data.get("email_verified") is True

        if not email:
            # extra_data に無い場合は email_addresses から検証済みメールを参照
            for addr in getattr(sociallogin, "email_addresses", []) or []:
                if getattr(addr, "verified", False) and normalize_email(addr.email):
                    return normalize_email(addr.email), True
            return "", False

        return email, email_verified

    def _is_permitted_social_login(self, sociallogin) -> bool:
        email, email_verified = self._extract_verified_email(sociallogin)
        return email_verified and is_allowed_email(email)

    def is_open_for_signup(self, request, sociallogin) -> bool:
        return self._is_permitted_social_login(sociallogin)

    def pre_social_login(self, request, sociallogin) -> None:
        if not self._is_permitted_social_login(sociallogin):
            email, email_verified = self._extract_verified_email(sociallogin)
            domain = email.split("@", 1)[1] if "@" in email else "unknown"
            logger.warning(
                "Blocked unauthorized Google login attempt (domain=%s, email_verified=%s)",
                domain,
                email_verified,
            )
            messages.error(request, "このアカウントには管理者ログイン権限がありません。")
            raise ImmediateHttpResponse(redirect("/"))

    def on_authentication_error(
        self,
        request,
        provider,
        error=None,
        exception=None,
        extra_context=None,
    ) -> None:
        logger.warning(
            "Google OAuth authentication error (provider=%s, error=%s)",
            getattr(provider, "id", "unknown"),
            error,
        )
        messages.error(request, "Google ログインに失敗またはキャンセルされました。")
        raise ImmediateHttpResponse(redirect("/"))
