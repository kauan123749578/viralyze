"""Configurações da aplicação (carregadas de variáveis de ambiente / .env)."""
from __future__ import annotations

import logging
from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("app.config")

_INSECURE_SECRET_KEYS = frozenset({
    "change-me",
    "troque-isto-por-uma-chave-aleatoria-bem-longa",
    "secret",
    "dev",
})


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_env: Literal["development", "production"] = "development"
    secret_key: str = "change-me"
    allow_registration: bool = True
    trust_proxy: bool = True
    # Código único de convite (env). Se vazio, cadastro exige código inválido.
    invite_code: str = ""
    # Segredo HMAC das chaves IGC- do Zayon Creator (igual ao do exe do Creator).
    creator_access_secret: str = ""

    database_url: str = "sqlite:///./app.db"
    # Com PgBouncer (transaction mode): migrations/advisory locks usam esta URL
    # direta no Postgres. Railway injeta DATABASE_UNPOOLED_URL automaticamente.
    database_unpooled_url: str = ""
    redis_url: str = "redis://localhost:6379/0"

    storage_backend: Literal["local", "s3"] = "local"
    local_storage_path: str = "./storage"

    s3_bucket: str = ""
    s3_endpoint_url: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"

    # Segunda conta R2 (opcional) — DualS3Storage distribui mídia ~50/50
    s3_bucket_2: str = ""
    s3_endpoint_url_2: str = ""
    s3_access_key_id_2: str = ""
    s3_secret_access_key_2: str = ""

    # Instagram Graph API (versão global; credenciais do app ficam em Meus Apps por usuário)
    meta_instagram_graph_version: str = "v25.0"
    # Quantos publishes Meta podem rodar ao mesmo tempo (tokens diferentes).
    # 18 sustenta ~50–70 users × ~1 Reel/h com folga (clamp 1–20 no claim).
    # Com submit+poll, o teto limita containers em voo (não workers dormindo).
    meta_global_max_concurrent: int = 18
    # Teto por usuário Instablack: power users com muitas contas.
    meta_user_max_concurrent: int = 5
    # Submit → poll Celery (worker não dorme 40–90s no processamento Meta).
    # Desligue (false) para voltar ao wait sync local.
    meta_async_submit_poll: bool = True
    # Timeout total submit→READY/publish (segundos).
    meta_poll_timeout_sec: int = 600
    # Stress test: stub Graph API (sem Instagram real). Nunca ligar em prod real.
    meta_http_mock: bool = False
    meta_http_mock_delay_ms: int = 150
    public_base_url: str = ""

    ffmpeg_bin: str = "ffmpeg"
    # Limite de overlays de camuflagem simultâneos (Redis). 0 = sem limite.
    ffmpeg_max_concurrent: int = 2
    beat_tick_seconds: int = 60
    # Máx. automações despachadas por tick (evita pico de 500+ tasks de uma vez).
    beat_tick_max_dispatch: int = 150
    # Retenção de publish_logs (dias). 0 = não apaga automaticamente.
    publish_logs_retention_days: int = 90

    bootstrap_admin_username: str = ""
    bootstrap_admin_password: str = ""
    bootstrap_admin_is_admin: bool = True
    # Se true, reseta a senha do usuário bootstrap já existente (recuperação de acesso).
    bootstrap_admin_reset: bool = False
    # Sócio / segundo admin (ex.: caue) — cria ou promove is_admin, nunca is_owner.
    bootstrap_partner_admin_username: str = ""
    bootstrap_partner_admin_password: str = ""
    bootstrap_partner_admin_reset: bool = False
    # Username do dono da plataforma (único com painel Owner no /admin).
    # Deve ser EXATAMENTE o @ de login (ex.: kauawqi). Errado = você vira só Admin.
    owner_username: str = "kauawqi"
    default_account_limit: int = 0
    default_proxy: str = ""

    # Web Push (VAPID) — gere em https://vapidkeys.com/
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    vapid_subject: str = "mailto:kauawqii@gmail.com"

    # Google OAuth (login / criar conta). Console: https://console.cloud.google.com/apis/credentials
    google_client_id: str = ""
    google_client_secret: str = ""
    # Opcional. Se vazio, usa PUBLIC_BASE_URL + /auth/google/callback (ou host do request).
    google_redirect_uri: str = ""

    # E-mail (convites aprovados, etc.) — ex.: Gmail com senha de app
    smtp_host: str = ""
    smtp_port: int = 587
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from: str = ""
    smtp_use_tls: bool = True

    # Resend (API transacional) — preferido sobre SMTP quando configurado
    resend_api_key: str = ""
    email_from: str = ""  # ex.: ZayonFlow <onboarding@seu-dominio.com>
    app_base_url: str = ""  # ex.: https://zayonflow.com (links nos e-mails)

    # SyncPay (PIX planos, prioridade sobre WiinPay) — https://docs.syncpayments.com.br
    syncpay_client_id: str = ""
    syncpay_client_secret: str = ""
    syncpay_base_url: str = "https://api.syncpayments.com.br"
    # Token do webhook `transaction` (HMAC). Mostrado uma vez ao cadastrar o webhook.
    syncpay_webhook_secret: str = ""
    # Chave pública (pk_live_…) do iFrame de cartão. Vazia = só PIX.
    syncpay_public_key: str = ""

    # WiinPay (PIX planos) — https://api-v2.wiinpay.com.br
    wiinpay_api_key: str = ""
    wiinpay_base_url: str = "https://api-v2.wiinpay.com.br"
    # Opcional e nunca suficiente sozinho. Vazio não abre o webhook.
    wiinpay_webhook_token: str = ""
    # PIX criados antes do segredo por cobrança: janela em que a URL antiga ainda é aceita.
    wiinpay_legacy_webhook_hours: int = 48

    # TichuPay (legado; só se WIINPAY_API_KEY vazia)
    # Webhook legado fica desligado até esta flag ser ligada de propósito.
    tichupay_webhook_enabled: bool = False
    tichupay_api_key: str = ""
    tichupay_webhook_secret: str = ""
    tichupay_base_url: str = "https://tichupay.com"

    # Sem gateway que aceite valores altos: planos pagos e contas extras vão para o WhatsApp.
    # Ignorado quando a SyncPay está configurada.
    checkout_via_whatsapp: bool = True
    support_whatsapp: str = "5511960453298"

    @field_validator("app_env", mode="before")
    @classmethod
    def _strip_app_env(cls, v: object) -> object:
        if isinstance(v, str):
            return v.strip()
        return v

    @field_validator("database_url", "database_unpooled_url", mode="before")
    @classmethod
    def normalize_database_url(cls, value: str) -> str:
        if not isinstance(value, str) or not value:
            return value
        if value.startswith("postgres://"):
            return value.replace("postgres://", "postgresql+psycopg2://", 1)
        if value.startswith("postgresql://") and "+psycopg2" not in value:
            return value.replace("postgresql://", "postgresql+psycopg2://", 1)
        return value

    @property
    def direct_database_url(self) -> str:
        """URL sem PgBouncer (migrations / advisory locks)."""
        return (self.database_unpooled_url or self.database_url).strip()

    @model_validator(mode="after")
    def assemble_database_url_from_railway(self) -> Self:
        """Railway Postgres: DATABASE_URL no plugin costuma vazio; usa PRIVATE ou PGHOST…"""
        if (self.database_url or "").strip():
            return self
        import os
        from urllib.parse import quote_plus

        def _norm(url: str) -> str:
            if url.startswith("postgres://"):
                return url.replace("postgres://", "postgresql+psycopg2://", 1)
            if url.startswith("postgresql://") and "+psycopg2" not in url:
                return url.replace("postgresql://", "postgresql+psycopg2://", 1)
            return url

        for key in ("DATABASE_PRIVATE_URL", "DATABASE_PUBLIC_URL"):
            raw = (os.getenv(key) or "").strip()
            if raw:
                object.__setattr__(self, "database_url", _norm(raw))
                return self

        host = os.getenv("PGHOST", "").strip()
        user = os.getenv("PGUSER", "").strip()
        db = os.getenv("PGDATABASE", "").strip()
        port = (os.getenv("PGPORT") or "5432").strip()
        if host and user and db:
            pwd = quote_plus(os.getenv("PGPASSWORD") or "")
            object.__setattr__(
                self,
                "database_url",
                f"postgresql+psycopg2://{user}:{pwd}@{host}:{port}/{db}",
            )
        return self

    @model_validator(mode="after")
    def warn_production(self) -> Self:
        """Em produção: SECRET_KEY fraca derruba o boot (fail-closed)."""
        if self.app_env != "production":
            return self

        if not (self.database_url or "").strip():
            raise RuntimeError(
                "DATABASE_URL vazio em produção. No Railway: no service viralyze, "
                "referencie PGHOST/PGUSER/PGPASSWORD/PGDATABASE/PGPORT do Postgres "
                "ou monte DATABASE_URL (veja RAILWAY.md)."
            )

        if (
            not self.secret_key
            or self.secret_key.strip().lower() in _INSECURE_SECRET_KEYS
            or len(self.secret_key.strip()) < 32
        ):
            raise RuntimeError(
                "SECRET_KEY insegura ou ausente em produção. "
                "Defina uma chave aleatória com 32+ caracteres "
                '(ex.: python -c "import secrets; print(secrets.token_urlsafe(48))").'
            )

        if self.storage_backend == "s3":
            missing = [
                name
                for name, val in (
                    ("S3_BUCKET", self.s3_bucket),
                    ("S3_ENDPOINT_URL", self.s3_endpoint_url),
                    ("S3_ACCESS_KEY_ID", self.s3_access_key_id),
                    ("S3_SECRET_ACCESS_KEY", self.s3_secret_access_key),
                )
                if not val
            ]
            if missing:
                log.warning("Variáveis R2/S3 faltando: %s", ", ".join(missing))
        elif self.storage_backend == "local" and not self.local_storage_path.startswith("/"):
            log.warning(
                "LOCAL_STORAGE_PATH relativo (%s): em produção use um Railway Volume "
                "com caminho absoluto (ex: /data/storage) para não perder as mídias.",
                self.local_storage_path,
            )

        return self

    @property
    def production_issues(self) -> list[str]:
        """Lista de problemas de config para exibir em /readyz."""
        issues: list[str] = []
        if not self.is_production:
            return issues
        if self.secret_key.strip().lower() in _INSECURE_SECRET_KEYS or len(self.secret_key) < 32:
            issues.append("SECRET_KEY fraca (use 32+ caracteres aleatórios)")
        if self.is_sqlite:
            issues.append("Usando SQLite (efêmero no Railway) — configure DATABASE_URL do Postgres")
        if self.storage_backend == "local" and not self.local_storage_path.startswith("/"):
            issues.append("LOCAL_STORAGE_PATH não é absoluto (use /data/storage com Volume ou STORAGE_BACKEND=s3 com R2)")
        elif self.storage_backend == "s3":
            for name, val in (
                ("S3_BUCKET", self.s3_bucket),
                ("S3_ENDPOINT_URL", self.s3_endpoint_url),
                ("S3_ACCESS_KEY_ID", self.s3_access_key_id),
                ("S3_SECRET_ACCESS_KEY", self.s3_secret_access_key),
            ):
                if not val:
                    issues.append(f"{name} não configurado (obrigatório para R2)")
        return issues

    @property
    def base_dir(self) -> Path:
        return Path(__file__).resolve().parent.parent

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_production(self) -> bool:
        return self.app_env == "production"

    @property
    def google_oauth_enabled(self) -> bool:
        return bool(self.google_client_id.strip() and self.google_client_secret.strip())


@lru_cache
def get_settings() -> Settings:
    return Settings()


try:
    settings = get_settings()
except Exception:
    log.exception("Falha ao carregar Settings; o processo não sobe com segredo padrão.")
    get_settings.cache_clear()
    raise
