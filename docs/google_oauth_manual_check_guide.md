# Google OAuth 認証による手動ヘルスチェック保護 設計書 & 導入手順書

**対象システム:** `Apex-Sentinel` (Oracle APEX Uptime & Cloud-Native Observability Dashboard)  
**作成日:** 2026-11-29  
**ステータス:** 設計確定・実装準備中

---

## 1. 概要と確定方針

本ドキュメントは、公開ダッシュボードの閲覧性は維持したまま、**「⚡ 今すぐ手動チェック」機能のみを特定の管理者（Google アカウント）に限定する**ための設計・セキュリティ対策・実装手順をまとめたものです。

### 1.1 確定した仕様・要件

| 項目 | 決定方針 |
| :--- | :--- |
| **ダッシュボード閲覧 (`/`, `/api/status/`)** | これまで通り未ログインのまま公開閲覧可能 |
| **手動チェック実行 (`POST /api/check-apex/`)** | Google ログイン済み、かつ**許可リストに含まれる特定のメールアドレスのみ**実行可能 |
| **認証方式** | `django-allauth[socialaccount]` による Google OAuth 2.0 / OIDC 認証（Neon PostgreSQL のセッション・認証基盤を活用し **\$0 運用を維持**） |
| **未ログイン時の挙動** | 手動チェック押下時に Google ログイン画面へ遷移させる |
| **ログイン後の手動チェック挙動** | Google ログイン完了後はダッシュボード (`/`) へ戻り、**もう一度手動チェックボタンを押して実行**する（GET での副作用実行や誤爆を防止） |
| **第三者がログインを試みた場合の挙動（方針 A）** | **入口でログイン自体を拒否**し、Neon DB に第三者のユーザーレコードを作成しない（さらに GCP OAuth 同意画面も「テスト」モードとして Google 側でもブロック） |

### 1.2 認証・実行フロー（シーケンス図）

```mermaid
sequenceDiagram
    actor User as 管理者 / 閲覧者
    participant Browser as ブラウザ (dashboard.html)
    participant Web as Cloud Run (Django)
    participant Google as Google OAuth (OIDC)
    participant Neon as Neon PostgreSQL
    participant APEX as Oracle APEX
    participant FS as Cloud Firestore

    Note over User,Browser: 1. 未ログイン状態で「今すぐ手動チェック」を押下
    User->>Browser: ボタン押下
    Browser->>Web: POST /accounts/google/login/?next=/ (CSRF トークン付)
    Web-->>Browser: 302 Redirect (Google 認可画面へ / PKCE + state)
    Browser->>Google: Google アカウント選択 & 認証

    alt 許可外ユーザー (第三者)
        Note over Google: [第1防御] GCP テストモードで拒否
        Google-->>Browser: アクセスブロック画面
        Note over Web: 仮に通過しても [第2防御] Adapter が拒否 (DB未作成)
    else 許可された管理者アカウント (email_verified=True)
        Google-->>Browser: 302 Redirect (/accounts/google/login/callback/)
        Browser->>Web: GET /accounts/google/login/callback/ (code, state)
        Web->>Google: トークン交換 & ID トークン検証
        Web->>Neon: セッション確立 (django_session) & ユーザー同期
        Web-->>Browser: 302 Redirect (/) + Secure Cookie
    end

    Note over User,Browser: 2. ログイン完了後、もう一度「今すぐ手動チェック」を押下
    User->>Browser: ボタン押下
    Browser->>Web: POST /api/check-apex/ (Session Cookie + CSRF トークン)
    Note over Web: [第3防御] 認証済み & email_verified & 許可メール検証
    Web->>APEX: HTTP GET (ORDS /sentinel/ping)
    APEX-->>Web: 200 OK (ms)
    Web->>FS: ヘルスチェック結果保存 (※メールアドレスは保存しない)
    Web-->>Browser: 200 OK JSON (結果表示 & リロード)
```

---

## 2. セキュリティ設計（多層防御アーキテクチャ）

単一のチェックに依存せず、**3 層の防御（Defense in Depth）**とクラウド実行環境特有の対策を組み込みます。

### 2.1 3 層の防御設計
1. **第 1 防御（IdP 層 / Google Cloud Console）**:
   - OAuth 同意画面の公開ステータスを **「テスト（Testing）」** に設定し、テストユーザーに自分の Google アカウントのみを登録。Google 側の入口で第三者の認可をブロックします。
2. **第 2 防御（アプリ入口層 / `CustomSocialAccountAdapter`）**:
   - `allauth` のコールバック処理（`pre_social_login`）で、`email_verified == True` かつ環境変数 `MANUAL_CHECK_ALLOWED_EMAILS` に一致しないアカウントのログイン・サインアップを即座に拒否（`ImmediateHttpResponse`）します。
   - これにより、第三者の不要な `auth_user` レコードが Neon DB に蓄積するのを防ぎます。
   - 通常のパスワード新規登録も `is_open_for_signup() -> False` で全面無効化します。
3. **第 3 防御（API 出口層 / `manual_check_view`）**:
   - フロントエンドの制御だけに頼らず、`POST /api/check-apex/` の実行直前に毎回以下を検証します。
     - 未ログイン → **`401 Unauthorized`**（JSON 返却）
     - ログイン済みだが権限なし → **`403 Forbidden`**（JSON 返却、許可メールアドレス等の内部情報は一切露出しない）
     - 許可ユーザー（認証済み・`EmailAddress.verified=True`・許可リスト一致）のみ `ApexClient` を実行。

### 2.2 シークレット・個人情報保護の厳守事項

> [!CAUTION]
> **公開リポジトリおよび公開 API への情報漏洩防止**
> - 本リポジトリは公開ポートフォリオのため、自分のメールアドレスや OAuth シークレットを**コードおよび `.github/workflows/deploy.yml` の `--set-env-vars` に直書きしないこと**。
> - `GOOGLE_OAUTH_CLIENT_ID`、`GOOGLE_OAUTH_CLIENT_SECRET`、`MANUAL_CHECK_ALLOWED_EMAILS` は、ローカルでは `.env`、本番では **GCP Secret Manager（`--set-secrets`）** で管理する。
> - **Firestore の公開ドキュメント（`apex_health_logs`）に実行者のメールアドレスを絶対に保存しないこと**（`status_api_view` やダッシュボード経由で外部に公開されるため）。監査ログが必要な場合は Cloud Run のサーバーログ（`logger.info`）に留める。

### 2.3 Cloud Run（リバースプロキシ配下）特有の保護設定
- **`SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")`**: Cloud Run は HTTPS 終端後に内部へ HTTP 転送するため、未設定だと OAuth のリダイレクト URI が `http://` になり認証エラー（`redirect_uri_mismatch`）になります。
- **本番 Cookie 保護（`DEBUG=False` 時）**:
  - `SESSION_COOKIE_SECURE = True` / `CSRF_COOKIE_SECURE = True`
  - `SESSION_COOKIE_HTTPONLY = True`
  - `SESSION_COOKIE_SAMESITE = "Lax"`（※ `Strict` にすると Google からのコールバック復帰時にセッションが切れるため **`Lax` が必須**）
  - `SESSION_COOKIE_AGE = 3600`（管理セッションの有効期限を 1 時間に短縮）
- **`ALLOWED_HOSTS` の限定**: 本番では `*` をやめ、Cloud Run の実ホスト名（`apex-sentinel-web-961312396366.asia-northeast1.run.app`）に限定して `Host` ヘッダーインジェクションによるコールバック URL 改ざんを防ぎます。
- **CSRF 保護とワンクリック遷移の両立**: `SOCIALACCOUNT_LOGIN_ON_GET = False` を維持し、未ログイン時にボタンを押した場合はフロントエンドの隠し `<form method="post" action="/accounts/google/login/">`（`csrfmiddlewaretoken` 付き）を submit します。

---

## 3. 事前準備：Google Cloud Console 設定手順（Google Auth Platform）

実装と並行、または事前に GCP コンソール上の **Google Auth Platform** で以下を設定します。

### Step A: Google Auth Platform の構成・スコープ・テストユーザー設定
- [ ] 1. Google Cloud Console で本プロジェクト（`project-9d27efe9-82c4-45c0-abc`）を開き、**「API とサービス」→「OAuth 同意画面」**（または **「Google Auth Platform」**）を開く。
- [ ] 2. 初回の OAuth 構成ウィザード（**概要 / ブランディング**）で以下を入力して作成：
  - アプリ名: `Apex-Sentinel`
  - ユーザーサポートメール・連絡先情報: 自分のメールアドレス
  - 対象（User Type）: **「外部（External）」**
- [ ] 3. 左メニュー **「データアクセス」（Data Access）** → **「スコープを追加または削除」** を開き、最小権限の非機密スコープ 3 つのみにチェックを入れて **「更新」→「保存」**：
  - `.../auth/userinfo.email`
  - `.../auth/userinfo.profile`
  - `openid`
- [ ] 4. 左メニュー **「対象」（Audience）** を開き、公開ステータスが **「テスト（Testing）」** になっていることを確認したうえで、テストユーザーの **「+ ADD USERS」** から自分の Google メールアドレスを追加して保存する。

> [!TIP]
> テストモードではリフレッシュトークンが 7 日で失効しますが、本システムはログイン時の本人確認（OIDC）のみに Google を使用し、以降の認証状態は Django セッション（Neon）で管理するため運用上の支障はありません。

### Step B: OAuth 2.0 クライアント ID の発行
- [ ] 1. Google Auth Platform の左メニュー **「クライアント」（Clients）** → **「+ クライアントを作成」** をクリック。
- [ ] 2. アプリケーションの種類: **「ウェブ アプリケーション」**。
- [ ] 3. 名前: `apex-sentinel-web`。
- [ ] 4. **承認済みの JavaScript 生成元**: 今回はサーバーサイド OAuth（認可コードフロー）のため**空のままで OK**。
- [ ] 5. **承認済みのリダイレクト URI** に以下を厳密に登録（末尾スラッシュ `/` まで一致させること）：
  - 本番 Cloud Run 用:
    ```text
    https://apex-sentinel-web-961312396366.asia-northeast1.run.app/accounts/google/login/callback/
    ```
  - ローカル開発用（`manage.py runserver`）:
    ```text
    http://localhost:8000/accounts/google/login/callback/
    http://127.0.0.1:8000/accounts/google/login/callback/
    ```
  - （任意）Docker Compose ローカル起動用（ポート 8080 を使う場合）:
    ```text
    http://localhost:8080/accounts/google/login/callback/
    http://127.0.0.1:8080/accounts/google/login/callback/
    ```
- [ ] 6. 作成後に表示される **クライアント ID** と **クライアント シークレット** を安全に控える。

### Step C: GCP Secret Manager へのシークレット登録（本番用）
- [ ] 1. GCP Secret Manager に以下の 3 つのシークレットを新規作成する：
  - `GOOGLE_OAUTH_CLIENT_ID`: Step B で発行したクライアント ID
  - `GOOGLE_OAUTH_CLIENT_SECRET`: Step B で発行したクライアントシークレット
  - `MANUAL_CHECK_ALLOWED_EMAILS`: 許可する自分のメールアドレス（複数ある場合はカンマ区切り）
- [ ] 2. Cloud Run 実行用サービスアカウント（`APP_SA`: `apex-sentinel-dev@...`）に、上記 3 シークレットへの `roles/secretmanager.secretAccessor` 権限があることを確認（プロジェクトレベルで付与済みなら追加不要）。

---

## 4. アプリケーション実装手順

### Step 1: パッケージの追加（`uv`）
- [ ] `django-allauth` のソーシャル認証パッケージを追加します。
  ```bash
  uv add "django-allauth[socialaccount]"
  ```

### Step 2: 環境変数テンプレートとローカル `.env` の設定
- [ ] [`.env.example`](../.env.example) にダミー値を追記します：
  ```env
  # Google OAuth 2.0 (django-allauth)
  GOOGLE_OAUTH_CLIENT_ID=your-google-client-id.apps.googleusercontent.com
  GOOGLE_OAUTH_CLIENT_SECRET=your-google-client-secret

  # 手動チェック実行を許可するメールアドレス（カンマ区切り・大文字小文字不問）
  MANUAL_CHECK_ALLOWED_EMAILS=admin@example.com
  ```
- [ ] ローカルの `.env`（Git 管理外）に実際のクライアント ID・シークレット・自分のメールアドレスを設定します。

### Step 3: `config/settings.py` の設定追加
- [ ] [config/settings.py](../config/settings.py) に以下を組み込みます：
  1. **`INSTALLED_APPS`** に追加：
     - `"allauth"`
     - `"allauth.account"`
     - `"allauth.socialaccount"`
     - `"allauth.socialaccount.providers.google"`
  2. **`MIDDLEWARE`** に `"allauth.account.middleware.AccountMiddleware"` を追加（`AuthenticationMiddleware` の直後）。
  3. **`AUTHENTICATION_BACKENDS`** を定義：
     - `"django.contrib.auth.backends.ModelBackend"`
     - `"allauth.account.auth_backends.AuthenticationBackend"`
  4. **環境変数ベースの `SOCIALACCOUNT_PROVIDERS`**（本番 `/admin/` 隠蔽状態でも `SocialApp` の DB 登録不要で動作させるため）：
     ```python
     GOOGLE_OAUTH_CLIENT_ID = os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()
     GOOGLE_OAUTH_CLIENT_SECRET = os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()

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
     ```
  5. **`allauth` 挙動 & アダプター設定**：
     ```python
     ACCOUNT_ADAPTER = "monitor.adapters.RestrictedAccountAdapter"
     SOCIALACCOUNT_ADAPTER = "monitor.adapters.RestrictedSocialAccountAdapter"
     SOCIALACCOUNT_LOGIN_ON_GET = False
     SOCIALACCOUNT_AUTO_SIGNUP = True
     SOCIALACCOUNT_EMAIL_AUTHENTICATION = True
     SOCIALACCOUNT_EMAIL_AUTHENTICATION_AUTO_CONNECT = True
     LOGIN_REDIRECT_URL = "/"
     LOGOUT_REDIRECT_URL = "/"
     ```
  6. **許可メールアドレスの正規化読み込み**：
     ```python
     MANUAL_CHECK_ALLOWED_EMAILS = {
         email.strip().lower()
         for email in os.environ.get("MANUAL_CHECK_ALLOWED_EMAILS", "").split(",")
         if email.strip()
     }
     ```
  7. **Cloud Run リバースプロキシ & 本番 Cookie 保護**：
     ```python
     SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
     if not DEBUG:
         ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"
         SESSION_COOKIE_SECURE = True
         CSRF_COOKIE_SECURE = True
         SESSION_COOKIE_HTTPONLY = True
         SESSION_COOKIE_SAMESITE = "Lax"
         SESSION_COOKIE_AGE = 3600
     ```

### Step 4: 認可ヘルパーとカスタム Adapter の実装
- [ ] **`monitor/permissions.py`** を新規作成：
  - `is_allowed_email(email: str) -> bool`: 正規化したメールが `settings.MANUAL_CHECK_ALLOWED_EMAILS` に含まれるか判定。
  - `can_execute_manual_check(user) -> bool`:
    - `user.is_authenticated` であること
    - `is_allowed_email(user.email)` であること
    - `EmailAddress`（`allauth.account.models.EmailAddress`）上で該当メールが `verified=True` であること（またはローカルテスト/superuser 互換性の考慮を明示設計）
- [ ] **`monitor/adapters.py`** を新規作成：
  - `RestrictedAccountAdapter(DefaultAccountAdapter)`:
    - `is_open_for_signup(self, request)` → 常に `False`（パスワードによる通常アカウント登録を遮断）。
  - `RestrictedSocialAccountAdapter(DefaultSocialAccountAdapter)`:
    - `is_open_for_signup(self, request, sociallogin)`:
      - `sociallogin.account.extra_data.get("email_verified") is True` かつ `is_allowed_email(email)` の場合のみ `True`。
    - `pre_social_login(self, request, sociallogin)`:
      - `email_verified` が `True` でない、または許可リストに含まれない場合、Django `messages.error` で「このアカウントにはログイン権限がありません。」を設定し、`ImmediateHttpResponse(redirect("/"))` で**DB にユーザーを作成せず即座にダッシュボードへ戻す**（方針 A）。

### Step 5: URL ルーティングとビューの改修
- [ ] [config/urls.py](../config/urls.py) に `allauth` の認証ルートを追加：
  - 不要なパスワードリセットやメール登録ページを露出しないよう、最小限のエンドポイント構成にするか、`path("accounts/", include("allauth.urls"))` としつつ `RestrictedAccountAdapter` で新規登録等を遮断します。
  - 最小構成で露出を減らす場合の例：
    - `accounts/google/login/` および `accounts/google/login/callback/`（`allauth.socialaccount.providers.google.urls`）
    - `accounts/logout/`（`allauth.account.views.logout`）
- [ ] [monitor/views.py](../monitor/views.py) を改修：
  - `dashboard_view`: コンテキストに `can_manual_check = can_execute_manual_check(request.user)` を追加。
  - `manual_check_view`:
    - 未ログイン → `JsonResponse({"status": "unauthenticated", "message": "Google ログインが必要です。", "login_url": reverse("google_login")}, status=401)`
    - ログイン済み・権限なし → `JsonResponse({"status": "forbidden", "message": "手動チェックの実行権限がありません。"}, status=403)`
    - 許可ユーザーのみ `ApexClient().check_health()` と `FirestoreRepository().save_log(result)` を実行。

### Step 6: フロントエンド（`dashboard.html`）の改修
- [ ] [monitor/templates/monitor/dashboard.html](../monitor/templates/monitor/dashboard.html) に以下を追加・改修：
  1. **ヘッダーの認証ステータス表示**:
     - ログイン済み（許可ユーザー）のときのみ、ヘッダーに「管理者ログイン中」バッジと **ログアウトボタン（`POST /accounts/logout/` + `{% csrf_token %}`）** を表示（※プライバシー保護のためメールアドレス生値は画面に出さないか、出してもログイン本人のブラウザのみ）。
  2. **フラッシュメッセージ（Django `messages`）の表示領域**:
     - 第三者がログイン拒否されて `/` に戻された際、「ログイン権限がありません」等のエラーバナーを表示できるようにする。
  3. **Google ログイン開始用の隠し POST フォーム**:
     ```html
     <form id="google-login-form" method="post" action="{% url 'google_login' %}?next=/" class="hidden">
       {% csrf_token %}
     </form>
     ```
  4. **手動チェックボタンの挙動**:
     - 未ログイン時: ボタン押下で `document.getElementById('google-login-form').submit()` を呼び出し、CSRF 保護付きで Google ログインへ遷移（ボタンラベルも「🔒 ログインして手動チェック」等にしておくと親切）。
     - ログイン完了後に `/` へ戻ってきたら、ユーザーは通常通り「⚡ 今すぐ手動チェック」ボタンを押下して `POST /api/check-apex/` を実行。
     - 万一セッション切れ等で API が `401` を返した場合は、同様に `google-login-form` を submit して再ログインへ誘導。`403` の場合はエラーメッセージを表示。

### Step 7: マイグレーションの適用（Docker 先行検証 → 本番 Neon）
- [ ] **1. Docker Compose 環境（ローカル PostgreSQL 16 + Firestore Emulator）で先行検証（推奨）**:
  - 本番 Neon / Firestore に一切触れず、本番と同じ PostgreSQL 16 エンジン上で自動マイグレーションおよび実ブラウザ E2E 確認を行います。
  ```bash
  docker compose up -d --build
  docker compose logs -f web
  ```
  - ブラウザで `http://localhost:8080/` を開き、Google ログイン → 手動チェック実行 → ログアウトを一通り確認します。
- [ ] **2.（任意）ホスト側のローカル SQLite のみで動作確認する場合**:
  - `.env` に Neon の `DATABASE_URL` が含まれていても影響しないよう、`DATABASE_URL` を明示指定して実行します。
  ```bash
  DATABASE_URL="sqlite:///db.sqlite3" uv run python manage.py migrate
  ```
- [ ] **3. 本番環境（Neon PostgreSQL）に適用**:
  - Docker での動作確認が完了したら、[docs/neon_integration_guide.md](./neon_integration_guide.md) の手順に従い、**Direct 接続 URL** を用いて `uv run python manage.py migrate` を実行します（`socialaccount_*` / `account_*` テーブルの作成）。

### Step 8: CI/CD（`.github/workflows/deploy.yml`）の更新
- [ ] [.github/workflows/deploy.yml](../.github/workflows/deploy.yml) の `gcloud run deploy` コマンドを更新：
  - `--set-secrets` に以下を追加：
    ```text
    GOOGLE_OAUTH_CLIENT_ID=GOOGLE_OAUTH_CLIENT_ID:latest,GOOGLE_OAUTH_CLIENT_SECRET=GOOGLE_OAUTH_CLIENT_SECRET:latest,MANUAL_CHECK_ALLOWED_EMAILS=MANUAL_CHECK_ALLOWED_EMAILS:latest
    ```
  - `ALLOWED_HOSTS` を `*` から実際の Cloud Run ホスト名（`apex-sentinel-web-961312396366.asia-northeast1.run.app`）へ限定。
  - `CSRF_TRUSTED_ORIGINS` に本番の正確な `https://apex-sentinel-web-961312396366.asia-northeast1.run.app` が含まれていることを確認。

---

## 5. テスト・動作確認チェックリスト

### 5.1 自動テスト（`pytest`）
[tests/test_security.py](../tests/test_security.py) および [tests/test_views.py](../tests/test_views.py) に以下を追加し、`uv run pytest` で全件パスすることを確認します。

- [ ] **未ログインで `POST /api/check-apex/`** → `401 Unauthorized` が返り、`ApexClient.check_health` が呼ばれないこと。
- [ ] **非許可メールでログインした状態で `POST /api/check-apex/`** → `403 Forbidden` が返り、`ApexClient.check_health` が呼ばれないこと。
- [ ] **許可メールだが `EmailAddress.verified=False` の状態で `POST /api/check-apex/`** → `403 Forbidden` が返ること。
- [ ] **許可メールかつ `verified=True` で `POST /api/check-apex/`** → `200 OK` が返り、チェック結果が保存されること。
- [ ] **`RestrictedSocialAccountAdapter.pre_social_login`**:
  - 非許可メール → `ImmediateHttpResponse`（`/` へリダイレクト）が発生し、`User` レコードが作成されないこと。
  - `email_verified=False` → 同様に拒否されること。
  - 許可メール（大文字混在含む）かつ `email_verified=True` → 通過すること。
- [ ] **通常サインアップ遮断**: `RestrictedAccountAdapter.is_open_for_signup` が `False` を返すこと。

### 5.2 手動 E2E 確認（ローカル & 本番 Cloud Run）
- [ ] 未ログイン状態でダッシュボード閲覧が正常にできること。
- [ ] 未ログイン状態で「手動チェック」ボタンを押すと、Google ログイン画面へ遷移すること。
- [ ] 自分の許可済み Google アカウントでログインするとダッシュボードに戻り、もう一度「手動チェック」ボタンを押すと正常に実行・Firestore 記録されること。
- [ ] シークレットウィンドウで別の Google アカウントを試した際、ログインが拒否され、DB にユーザーが作成されず、手動チェックも実行できないこと。
- [ ] ログアウトボタンを押下するとセッションが破棄され、再度手動チェック時にログインを求められること。
- [ ] Firestore に保存された最新ログドキュメントに、メールアドレスが含まれていないこと。

---

## 6. トラブルシューティング（よくある注意点）

| 症状 | 主な原因と対処法 |
| :--- | :--- |
| **`Error 400: redirect_uri_mismatch`** | 1. Cloud Run で `SECURE_PROXY_SSL_HEADER` が未設定で `http://` になっている。<br>2. Google Cloud Console に登録したコールバック URI の末尾 `/` 抜け、または `localhost` と `127.0.0.1` の混同。 |
| **ログイン後にセッションが維持されない** | `SESSION_COOKIE_SAMESITE` が `"Strict"` になっている（`"Lax"` にする）。またはローカル HTTP 環境で `SESSION_COOKIE_SECURE = True` になっている（`if not DEBUG:` 内に限定する）。 |
| **`403 Forbidden (CSRF verification failed)`** | `CSRF_TRUSTED_ORIGINS` に本番の `https://<host>` が含まれていない。 |
| **テスト環境で `allauth` 設定がエラーになる** | [config/settings_test.py](../config/settings_test.py) にダミーの `MANUAL_CHECK_ALLOWED_EMAILS` やクライアント設定が引き継がれているか確認する。 |
