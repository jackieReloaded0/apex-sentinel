"""
pytest 自動テスト用の Django 設定。
Neon (本番PostgreSQL) への接続を完全に遮断し、インメモリ SQLite を使用します。
"""
from .settings import *

# テスト実行時はインメモリ SQLite で高速・安全に実行
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": ":memory:",
    }
}

# パスワードハッシュを高速化
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.MD5PasswordHasher",
]

# テスト時は静的ファイルキャッシュを無効化
STATICFILES_STORAGE = "django.contrib.staticfiles.storage.StaticFilesStorage"

# テスト用に OAuth 設定・許可メールアドレスを明示的に固定（.env の影響を受けないようにする）
GOOGLE_OAUTH_CLIENT_ID = "test-google-client-id"
GOOGLE_OAUTH_CLIENT_SECRET = "test-google-client-secret"
SOCIALACCOUNT_PROVIDERS = {
    "google": {
        "APP": {
            "client_id": GOOGLE_OAUTH_CLIENT_ID,
            "secret": GOOGLE_OAUTH_CLIENT_SECRET,
            "key": "",
        },
        "SCOPE": ["profile", "email"],
        "AUTH_PARAMS": {"access_type": "online"},
        "OAUTH_PKCE_ENABLED": True,
    }
}
MANUAL_CHECK_ALLOWED_EMAILS = {"allowed-admin@example.com"}
