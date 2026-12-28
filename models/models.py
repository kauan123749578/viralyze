"""Schemas do banco (SQLAlchemy 2.x)."""
from __future__ import annotations

import datetime as dt
from typing import List, Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Table,
    Column,
    Text,
    UniqueConstraint,
    event,
    func,
)
from sqlalchemy.orm import Mapped, Session, mapped_column, relationship

from core.database import Base


# --------- Tabela de jun\u00e7\u00e3o: automa\u00e7\u00e3o <-> contas Instagram ---------
automation_accounts = Table(
    "automation_accounts",
    Base.metadata,
    Column("automation_id", ForeignKey("automations.id", ondelete="CASCADE"), primary_key=True),
    Column("account_id", ForeignKey("instagram_accounts.id", ondelete="CASCADE"), primary_key=True),
)

EXPIRED_ACCOUNT_STATUSES = ("expired", "needs_login")


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    email: Mapped[Optional[str]] = mapped_column(String(255), unique=True, nullable=True, index=True)
    google_sub: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True, index=True)
    display_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    avatar_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    is_admin: Mapped[bool] = mapped_column(Boolean, default=False)
    is_owner: Mapped[bool] = mapped_column(Boolean, default=False)  # dono da plataforma
    # Se true, só o owner vê este usuário no /admin e no rank (outros admins não)
    owner_private: Mapped[bool] = mapped_column(Boolean, default=False)
    # Conta demo de marketing (Top do Dia / prints) — só o owner cria/apaga.
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    # Cobrança: trava o painel (popup) até o suporte liberar. Não é ban (ainda entra).
    billing_blocked: Mapped[bool] = mapped_column(Boolean, default=False)
    # Plano ativo via TichuPay (starter|pro|agency) e validade do período pago.
    plan_id: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    plan_paid_until: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Anti-abuso do trial (cadastro)
    signup_ip: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    signup_fp_hash: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Incrementa no login e na troca de senha — 1 sessão ativa por conta.
    session_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    # Dono pode liberar o usuário para manter múltiplas sessões simultâneas.
    allow_multi_session: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    account_limit: Mapped[Optional[int]] = mapped_column(Integer, nullable=True, default=None)
    # Contas compradas além do plano. Somam no limite efetivo e sobrevivem à renovação.
    extra_accounts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    notification_prefs_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    anti_farm_prefs_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Esconde logs da aba /logs sem apagar PublishLog (rank/insights continuam).
    logs_cleared_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    # 2FA do painel (Authenticator) — obrigatório no login quando ativo.
    totp_enabled: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    encrypted_totp_secret: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Conta criada no checkout guest: só libera login após definir senha pelo e-mail.
    must_set_password: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

    instagram_accounts: Mapped[List["InstagramAccount"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    automations: Mapped[List["Automation"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    proxy_orders: Mapped[List["ProxyOrder"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    plan_payments: Mapped[List["PlanPayment"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    meta_apps: Mapped[List["UserMetaApp"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    account_notes: Mapped[List["AccountNote"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    authenticator_entries: Mapped[List["AuthenticatorEntry"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )
    account_folders: Mapped[List["AccountFolder"]] = relationship(
        back_populates="user", cascade="all, delete-orphan"
    )


class AccountFolder(Base):
    """Pasta do usuário para agrupar contas Instagram (ex.: clientes, farm)."""

    __tablename__ = "account_folders"
    __table_args__ = (
        UniqueConstraint("user_id", "name", name="uq_account_folders_user_name"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(40))
    sort_order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="account_folders")
    accounts: Mapped[List["InstagramAccount"]] = relationship(
        back_populates="folder", foreign_keys="InstagramAccount.folder_id"
    )


class UserMetaApp(Base):
    """App Meta do usuário — Login Unificado (config_id) ou Instagram Login legado."""

    __tablename__ = "user_meta_apps"
    __table_args__ = (
        UniqueConstraint("user_id", "ig_app_id", name="uq_user_meta_app_ig_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    ig_app_id: Mapped[str] = mapped_column(String(64))
    encrypted_ig_app_secret: Mapped[str] = mapped_column(Text)
    # Facebook Login for Business / Instagram API with Unified Login
    config_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="meta_apps")
    instagram_accounts: Mapped[List["InstagramAccount"]] = relationship(
        back_populates="meta_app"
    )


class PlatformSetting(Base):
    """Configurações globais da plataforma (KV)."""

    __tablename__ = "platform_settings"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    value: Mapped[str] = mapped_column(Text, default="")


class CreatorAccessKey(Base):
    """Histórico das chaves IGC- do Zayon Creator geradas no painel admin."""

    __tablename__ = "creator_access_keys"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    key_id: Mapped[str] = mapped_column(String(32), index=True)
    access_key: Mapped[str] = mapped_column(String(255))
    days: Mapped[int] = mapped_column(Integer, default=30)
    note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    # Opcional: conta do ZayonFlow que ficou com a chave (só organização).
    assigned_user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # Fim fixo da chave (ex.: vencimento do plano pago do cliente). None = só dias após 1º login.
    expires_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class InviteCode(Base):
    __tablename__ = "invite_codes"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True, index=True)
    created_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    used_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    max_uses: Mapped[int] = mapped_column(Integer, default=1)
    use_count: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    used_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    created_by: Mapped[Optional["User"]] = relationship(foreign_keys=[created_by_id])
    used_by: Mapped[Optional["User"]] = relationship(foreign_keys=[used_by_id])


class SignupRequest(Base):
    """Pedido de cadastro — aguarda aprovação no /admin."""

    __tablename__ = "signup_requests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    username: Mapped[str] = mapped_column(String(255), index=True)
    email: Mapped[str] = mapped_column(String(255), index=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(20), default="pending", index=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    reviewed_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    reviewed_by_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )

    reviewed_by: Mapped[Optional["User"]] = relationship(foreign_keys=[reviewed_by_id])


class MemberLessonProgress(Base):
    __tablename__ = "member_lesson_progress"

    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    lesson_id: Mapped[str] = mapped_column(String(255), primary_key=True)
    position_seconds: Mapped[float] = mapped_column(Float, default=0)
    last_viewed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True))


class InstagramAccount(Base):
    __tablename__ = "instagram_accounts"
    __table_args__ = (
        UniqueConstraint("user_id", "username", name="uq_user_ig_username"),
        Index("ix_instagram_accounts_user_status", "user_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    username: Mapped[str] = mapped_column(String(255))
    # instagrapi = sessão privada/proxy; meta = Instagram API oficial.
    provider: Mapped[str] = mapped_column(String(24), default="instagrapi")
    meta_ig_user_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    encrypted_meta_access_token: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    meta_token_expires_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    user_meta_app_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("user_meta_apps.id", ondelete="SET NULL"), nullable=True, index=True
    )
    followers_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    followers_updated_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # URL pública da foto de perfil (Graph profile_picture_url).
    profile_pic_url: Mapped[Optional[str]] = mapped_column(String(1024), nullable=True)

    # password \u00e9 opcional: se vier null, n\u00e3o conseguimos re-logar automaticamente.
    encrypted_password: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # Segredo TOTP do Authenticator (Base32), cifrado — gera código 2FA no painel/login.
    encrypted_totp_secret: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Email de login da conta IG (cofre / organização).
    login_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)

    proxy: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    proxy_ip: Mapped[Optional[str]] = mapped_column(String(45), nullable=True)
    proxy_geo: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)  # ex: BR - Brasil

    status: Mapped[str] = mapped_column(String(32), default="active")  # active | paused | expired | proxy_down | banned | deleted
    last_login_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    last_health_check_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    last_error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    folder_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("account_folders.id", ondelete="SET NULL"), nullable=True, index=True
    )
    previous_folder_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("account_folders.id", ondelete="SET NULL"), nullable=True
    )
    auto_moved_to_expired_folder: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")

    user: Mapped["User"] = relationship(back_populates="instagram_accounts")
    folder: Mapped[Optional["AccountFolder"]] = relationship(back_populates="accounts", foreign_keys=[folder_id])
    meta_app: Mapped[Optional["UserMetaApp"]] = relationship(
        back_populates="instagram_accounts"
    )
    automations: Mapped[List["Automation"]] = relationship(
        secondary=automation_accounts, back_populates="accounts"
    )
    publish_logs: Mapped[List["PublishLog"]] = relationship(
        back_populates="account", cascade="all, delete-orphan"
    )


@event.listens_for(Session, "before_flush")
def sync_expired_account_folder(session, _flush_context, _instances):
    """Mantém a pasta virtual em sincronia com alterações de sessão feitas pelo app e pelos workers."""
    for account in session.new.union(session.dirty):
        if not isinstance(account, InstagramAccount):
            continue
        if account.status in EXPIRED_ACCOUNT_STATUSES:
            if not account.auto_moved_to_expired_folder:
                account.previous_folder_id = account.folder_id
                account.auto_moved_to_expired_folder = True
            account.status = "expired"
            account.folder_id = None
        elif account.auto_moved_to_expired_folder and account.status == "active":
            folder = session.get(AccountFolder, account.previous_folder_id) if account.previous_folder_id else None
            account.folder_id = folder.id if folder and folder.user_id == account.user_id else None
            account.previous_folder_id = None
            account.auto_moved_to_expired_folder = False
        elif account.auto_moved_to_expired_folder and account.status in ("deleted", "banned"):
            account.previous_folder_id = None
            account.auto_moved_to_expired_folder = False
        elif account.auto_moved_to_expired_folder:
            account.status = "expired"
            account.folder_id = None


class Automation(Base):
    __tablename__ = "automations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)

    name: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(16), default="reel")  # reel | story | photo
    caption: Mapped[str] = mapped_column(Text, default="")
    captions_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # legendas alternativas JSON
    caption_rotate_by_account: Mapped[bool] = mapped_column(Boolean, default=True)
    caption_rotate_by_reel: Mapped[bool] = mapped_column(Boolean, default=False)
    story_link: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    story_sticker_text: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    story_layout_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    video_key: Mapped[str] = mapped_column(String(512))  # mídia principal no storage
    video_original_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    thumb_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    thumb_original_name: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # Camuflagem no publish (overlay de imagem no Reel)
    camouflage_cover_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    camouflage_opacity: Mapped[float] = mapped_column(Float, default=0.10)
    videos_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # playlist: [{video_key, video_original_name}]
    current_index: Mapped[int] = mapped_column(Integer, default=0)
    # Ao terminar a playlist, volta ao 1º vídeo. loop_max = repetições (0 = sem parar).
    loop_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    loop_max: Mapped[int] = mapped_column(Integer, default=0)
    loop_count: Mapped[int] = mapped_column(Integer, default=0)

    interval_minutes: Mapped[int] = mapped_column(Integer, default=60)
    schedule_type: Mapped[str] = mapped_column(String(16), default="interval")  # interval | calendar
    start_mode: Mapped[str] = mapped_column(String(16), default="recurring")  # now | recurring | calendar
    interval_start_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    calendar_days: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # JSON [1,5,15]
    calendar_time: Mapped[Optional[str]] = mapped_column(Text, nullable=True)  # HH:MM ou JSON ["10:00","14:00"]
    status: Mapped[str] = mapped_column(String(16), default="active", index=True)  # active | paused | completed
    # True quando pausada automaticamente por plano/trial vencido (não por ação do usuário).
    # Só essas voltam a 'active' sozinhas ao renovar o plano.
    billing_paused: Mapped[bool] = mapped_column(Boolean, default=False)

    # Variação de horário (± minutos) para não ficar intervalo exato
    jitter_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    jitter_minutes: Mapped[int] = mapped_column(Integer, default=10)
    # Espaçamento entre contas no mesmo ciclo (anti-farm)
    stagger_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    stagger_min_minutes: Mapped[int] = mapped_column(Integer, default=2)
    stagger_max_minutes: Mapped[int] = mapped_column(Integer, default=8)
    # Posta N ciclos e descansa rest_minutes (0 = desligado)
    posts_per_batch: Mapped[int] = mapped_column(Integer, default=0)
    rest_minutes: Mapped[int] = mapped_column(Integer, default=0)
    posts_in_batch: Mapped[int] = mapped_column(Integer, default=0)
    # Resposta automática a comentários (API Meta) nos Reels/fotos feed desta automação.
    comment_auto_reply_enabled: Mapped[bool] = mapped_column(Boolean, default=False)
    comment_auto_reply_message: Mapped[Optional[str]] = mapped_column(String(500), nullable=True)
    comment_auto_reply_messages: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    comment_auto_reply_delay_seconds: Mapped[int] = mapped_column(Integer, default=5)

    next_run_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True, index=True
    )
    last_run_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    total_runs: Mapped[int] = mapped_column(Integer, default=0)

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="automations")
    accounts: Mapped[List["InstagramAccount"]] = relationship(
        secondary=automation_accounts, back_populates="automations"
    )
    publish_logs: Mapped[List["PublishLog"]] = relationship(
        back_populates="automation", cascade="all, delete-orphan"
    )

    __table_args__ = (
        Index("ix_automations_user_status", "user_id", "status"),
        Index("ix_automations_user_created", "user_id", "created_at"),
        Index("ix_automations_status_next_run", "status", "next_run_at"),
    )


class PublishLog(Base):
    __tablename__ = "publish_logs"
    __table_args__ = (
        Index("ix_publish_logs_account_created", "account_id", "created_at"),
        Index("ix_publish_logs_account_status", "account_id", "status"),
        Index("ix_publish_logs_status_created", "status", "created_at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    automation_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("automations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_id: Mapped[int] = mapped_column(
        ForeignKey("instagram_accounts.id", ondelete="CASCADE"), index=True
    )

    status: Mapped[str] = mapped_column(String(16))  # success | failed | skipped
    content_type: Mapped[Optional[str]] = mapped_column(String(16), nullable=True)  # reel | story | photo
    media_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    media_url: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    play_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    like_count: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    insights_fetched_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    video_key: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    # True = Meta confirmou caption; False = postou sem legenda; None = não verificado
    caption_ok: Mapped[Optional[bool]] = mapped_column(Boolean, nullable=True)
    metadata_fingerprint: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    raw_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    clean_sha256: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    clean_size: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Observabilidade de capacidade (schedule_lag = started_at - scheduled_at)
    scheduled_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    started_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    schedule_lag_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    duration_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)
    # Tempo na fila Celery (worker_started - enqueued_at, menos countdown intencional)
    queue_wait_seconds: Mapped[Optional[int]] = mapped_column(Integer, nullable=True)

    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    automation: Mapped[Optional["Automation"]] = relationship(back_populates="publish_logs")
    account: Mapped["InstagramAccount"] = relationship(back_populates="publish_logs")


class CommentAutoReply(Base):
    """Dedup: um reply por comentário IG (evita responder 2× no poll)."""

    __tablename__ = "comment_auto_replies"
    __table_args__ = (UniqueConstraint("ig_comment_id", name="uq_comment_auto_replies_ig_id"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    ig_comment_id: Mapped[str] = mapped_column(String(64), index=True)
    publish_log_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("publish_logs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    automation_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("automations.id", ondelete="SET NULL"), nullable=True, index=True
    )
    account_id: Mapped[int] = mapped_column(
        ForeignKey("instagram_accounts.id", ondelete="CASCADE"), index=True
    )
    reply_text: Mapped[str] = mapped_column(String(500))
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PushSubscription(Base):
    """Subscription Web Push do navegador/celular do usuário do painel."""

    __tablename__ = "push_subscriptions"
    __table_args__ = (UniqueConstraint("endpoint", name="uq_push_endpoint"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    endpoint: Mapped[str] = mapped_column(Text)
    p256dh: Mapped[str] = mapped_column(String(255))
    auth: Mapped[str] = mapped_column(String(255))
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped["User"] = relationship()


class AppNotification(Base):
    """Notificações in-app (card do sino na dashboard)."""

    __tablename__ = "app_notifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    body: Mapped[str] = mapped_column(Text, default="")
    kind: Mapped[str] = mapped_column(String(32), default="info")
    # info | success | warning | metadata | publish
    link: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    publish_log_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("publish_logs.id", ondelete="SET NULL"), nullable=True, index=True
    )
    is_read: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )

    user: Mapped["User"] = relationship()


class UserLoginSession(Base):
    """Sessão de login do painel (aparelho / navegador) — lista e encerrar no /perfil."""

    __tablename__ = "user_login_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    browser_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    expires_at: Mapped[Optional[dt.datetime]] = mapped_column(DateTime(timezone=True), nullable=True)
    user_agent: Mapped[Optional[str]] = mapped_column(String(512), nullable=True)
    ip_address: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    label: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    last_seen_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped["User"] = relationship()


class TrialClaim(Base):
    """Marca IP/fingerprint que já usaram o trial free (anti-abuso)."""

    __tablename__ = "trial_claims"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    ip_hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    fp_hash: Mapped[Optional[str]] = mapped_column(String(64), unique=True, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )


class PasswordResetToken(Base):
    """Token de redefinição/ativação de senha (hash SHA-256 do token enviado por e-mail)."""

    __tablename__ = "password_reset_tokens"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    # reset | activation
    purpose: Mapped[str] = mapped_column(String(32), default="reset", server_default="reset")
    expires_at: Mapped[dt.datetime] = mapped_column(DateTime(timezone=True), index=True)
    used_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped["User"] = relationship()


class PlanPayment(Base):
    """Cobrança PIX de plano via TichuPay."""

    __tablename__ = "plan_payments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    external_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    provider_tx_id: Mapped[Optional[str]] = mapped_column(String(64), nullable=True, index=True)
    plan_id: Mapped[str] = mapped_column(String(32))
    cycle: Mapped[str] = mapped_column(String(8), default="m")  # m | a
    amount: Mapped[str] = mapped_column(String(32))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    pix_copia_cola: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    qr_code_base64: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    expires_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    paid_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    response_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    # Snapshot do checkout guest (auditoria; usuário canônico em user_id).
    guest_email: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    guest_name: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    activation_email_sent_at: Mapped[Optional[dt.datetime]] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    # Segredo da webhook_url deste PIX. Nulo só em cobranças criadas antes da coluna.
    webhook_secret: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="plan_payments")


class EmailDeliveryLog(Base):
    """Histórico de e-mails transacionais (Resend/SMTP)."""

    __tablename__ = "email_delivery_logs"
    __table_args__ = (
        UniqueConstraint(
            "idempotency_key",
            name="uq_email_delivery_logs_idempotency",
        ),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[Optional[int]] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True
    )
    to_email: Mapped[str] = mapped_column(String(255), index=True)
    template: Mapped[str] = mapped_column(String(64), index=True)
    subject: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    provider: Mapped[Optional[str]] = mapped_column(String(32), nullable=True)
    provider_id: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    error: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(128), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), index=True
    )


class ProxyOrder(Base):
    """Pedido PIX criado na GBProxies para um usuário do painel."""

    __tablename__ = "proxy_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    provider_order_id: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    proxy_type: Mapped[str] = mapped_column(String(32), default="ipv4")
    country_id: Mapped[int] = mapped_column(Integer)
    quantity: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    paid: Mapped[bool] = mapped_column(Boolean, default=False)
    amount: Mapped[Optional[str]] = mapped_column(String(64), nullable=True)
    pix_code: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    qr_code: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    proxies_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    response_json: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="proxy_orders")

class AccountNote(Base):
    """Bloco de notas: user/senha/2FA guardados (não conecta a conta no painel)."""

    __tablename__ = "account_notes"
    __table_args__ = (
        UniqueConstraint("user_id", "username", name="uq_account_notes_user_username"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    username: Mapped[str] = mapped_column(String(255))
    encrypted_password: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    encrypted_totp_secret: Mapped[Optional[str]] = mapped_column(Text, nullable=True)
    note: Mapped[Optional[str]] = mapped_column(String(255), nullable=True)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
    updated_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="account_notes")


class AuthenticatorEntry(Base):
    """Entrada do Autenticador 2FA independente (nome livre + chave TOTP)."""

    __tablename__ = "authenticator_entries"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(255))
    encrypted_secret: Mapped[str] = mapped_column(Text)
    created_at: Mapped[dt.datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )

    user: Mapped["User"] = relationship(back_populates="authenticator_entries")

