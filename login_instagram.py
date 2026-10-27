"""
Login LOCAL (seu IP residencial) → session.json completo pro Instablack.

Igual PostagemIG local + Phantom (TLS/headers), sem CAA-first do Railway
(que queima proxy com 429). Roda na SUA máquina; o session.json gerado
importa no painel em "session.json" e pula o login senha na nuvem.

Uso:
  python login_instagram.py -u SEU_USER
  # pede senha → depois SEMPRE pede código 2FA → gera session.json
  python login_instagram.py -u SEU_USER --proxy "ip:porta:user:pass"  # só se quiser
  # NÃO lê IG_PROXY/.env — sem --proxy = IP da sua casa
  python login_instagram.py -u SEU_USER --out sessions/foo.json

No Instablack:
  1) Adicionar conta → session.json
  2) @ da conta + cole o conteúdo do arquivo gerado
  3) Proxy residencial da conta (só pra manter sessão / publicar)
"""
from __future__ import annotations

import argparse
import getpass
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv

load_dotenv(ROOT / ".env")

# Mesmo hardware do mobile_signup / melhorias (Samsung SM-E045F), não Pixel default.
SAMSUNG_BR_DEVICE = {
    "app_version": "428.0.0.47.67",
    "android_version": 33,
    "android_release": "13",
    "dpi": "300dpi",
    "resolution": "720x1600",
    "manufacturer": "samsung",
    "device": "SM-E045F",
    "model": "m04",
    "cpu": "mt6765",
    "version_code": "961145276",
}
BLOKS_VERSIONING_ID = (
    "7189b949425f9bf80ea8bd880cf5a3080b292d9b1c4b38a18d112f7c4b71e7a8"
)


def _normalize_proxy(raw: str) -> str:
    from core.instagram import normalize_proxy

    return normalize_proxy(raw)


def _apply_samsung_br(cl) -> None:
    """Alinha device/locale ao dump do signup (Samsung + pt_BR), não Pixel/en_US."""
    cl.set_device(SAMSUNG_BR_DEVICE)
    try:
        cl.set_user_agent(None)  # rebuild UA a partir do device
    except Exception:
        pass
    try:
        cl.set_locale("pt_BR")
        cl.set_country("BR")
        cl.set_country_code(55)
        cl.set_timezone_offset(-3 * 60 * 60)
    except Exception:
        pass
    # bloks id igual ao signup / melhorias
    try:
        ds = getattr(cl, "device_settings", None) or {}
        if isinstance(ds, dict):
            ds["bloks_versioning_id"] = BLOKS_VERSIONING_ID
            cl.set_device(ds)
    except Exception:
        pass
    print("Device: samsung SM-E045F / m04 · locale pt_BR (estilo melhorias/signup)")


def _new_client(*, proxy: str | None):
    """Phantom EnhancedClient (mesmo do Instablack) — login oficial, sem LoginFlow Bloks."""
    try:
        from phantom import EnhancedClient

        cl = EnhancedClient(debug=False, auto_track_nav=True)
        print("Client: Phantom EnhancedClient (TLS curl_cffi + headers)")
    except Exception as exc:
        from instagrapi import Client

        cl = Client()
        print(f"Phantom indisponível ({exc}) — Client stock")

    # PostagemIG local: delay um pouco maior que o connect na nuvem
    cl.delay_range = [2, 5]
    _apply_samsung_br(cl)
    # Phantom: reconstrói headers após trocar device/locale
    if hasattr(cl, "_header_builder"):
        try:
            cl._header_builder = None
        except Exception:
            pass
    if proxy:
        cl.set_proxy(proxy)
        print(f"Proxy: {proxy.split('@')[-1]}")
    else:
        print("Proxy: nenhuma (sai do SEU IP — como PostagemIG local)")
    return cl


def _dump_session(cl, username: str, out: Path) -> dict:
    settings = cl.get_settings()
    # Garante sessionid no dump (Instablack importa authorization_data)
    auth = settings.get("authorization_data")
    if not isinstance(auth, dict):
        auth = {}
        settings["authorization_data"] = auth
    if not auth.get("sessionid"):
        try:
            sid = cl.sessionid
        except Exception:
            sid = None
        if not sid:
            try:
                sid = cl.private.cookies.get("sessionid")
            except Exception:
                sid = None
        if sid:
            auth["sessionid"] = sid
    if not auth.get("ds_user_id") and getattr(cl, "user_id", None):
        auth["ds_user_id"] = str(cl.user_id)
    cookies = settings.get("cookies")
    if not isinstance(cookies, dict):
        cookies = {}
        settings["cookies"] = cookies
    if auth.get("sessionid") and not cookies.get("sessionid"):
        cookies["sessionid"] = auth["sessionid"]
    if auth.get("ds_user_id") and not cookies.get("ds_user_id"):
        cookies["ds_user_id"] = str(auth["ds_user_id"])

    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(settings, indent=2, ensure_ascii=False), encoding="utf-8")
    return settings


def _parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(
        description="Login local (Phantom + PostagemIG) → session.json pro Instablack"
    )
    p.add_argument("--user", "-u", help="Username Instagram")
    p.add_argument("--password", "-p", help="Senha (melhor digitar no prompt)")
    p.add_argument("--code", help="Código 2FA / authenticator (senão pergunta)")
    p.add_argument(
        "--proxy",
        default=None,
        help="Só usa proxy se você passar --proxy. Default = SEU IP (sem .env).",
    )
    p.add_argument(
        "--out",
        type=Path,
        default=None,
        help="Arquivo de saída (default: sessions/@user_session.json)",
    )
    p.add_argument(
        "--no-phantom",
        action="store_true",
        help="Força Client stock (só se Phantom der problema)",
    )
    return p.parse_args()


def main() -> int:
    args = _parse_args()
    username = (args.user or input("Username: ")).strip().lstrip("@")
    if not username:
        print("Username vazio.", file=sys.stderr)
        return 1

    password = args.password or getpass.getpass("Password: ")
    if not password:
        print("Senha vazia.", file=sys.stderr)
        return 1

    # Sempre pede 2FA depois da senha (conta com authenticator = fluxo normal).
    code = (args.code or "").strip()
    if not code:
        code = input("Código 2FA (authenticator): ").strip()
    if not code:
        print("Código 2FA vazio — obrigatório para este login.", file=sys.stderr)
        return 2

    proxy = None
    if args.proxy:
        try:
            proxy = _normalize_proxy(args.proxy)
        except Exception as exc:
            print(f"Proxy inválida: {exc}", file=sys.stderr)
            return 1

    out = args.out or (ROOT / "sessions" / f"{username}_session.json")

    if args.no_phantom:
        from instagrapi import Client

        cl = Client()
        cl.delay_range = [2, 5]
        _apply_samsung_br(cl)
        if proxy:
            cl.set_proxy(proxy)
        print("Client: stock instagrapi (--no-phantom)")
    else:
        cl = _new_client(proxy=proxy)

    from instagrapi.exceptions import (
        BadPassword,
        ChallengeRequired,
        PleaseWaitFewMinutes,
        TwoFactorRequired,
    )

    print(f"Login @{username} (com 2FA)…")

    try:
        cl.login(username, password, verification_code=code)
    except TwoFactorRequired:
        print("Código 2FA rejeitado ou expirado. Digite um código novo.")
        code = input("Código 2FA (authenticator): ").strip()
        if not code:
            print("2FA necessário.", file=sys.stderr)
            return 2
        try:
            cl.login(username, password, verification_code=code)
        except Exception as exc:
            print(f"Falha após 2FA: {exc}", file=sys.stderr)
            return 3
    except PleaseWaitFewMinutes as exc:
        print(
            f"Rate-limit: {exc}\n"
            "Sem proxy (IP de casa) ou espere / troque proxy residencial sticky.",
            file=sys.stderr,
        )
        return 4
    except BadPassword as exc:
        print(f"Usuário/senha rejeitados: {exc}", file=sys.stderr)
        return 4
    except ChallengeRequired as exc:
        print(
            f"Challenge/checkpoint: {exc}\n"
            "Libere no app oficial do Instagram e tente de novo.",
            file=sys.stderr,
        )
        return 4
    except Exception as exc:
        print(f"Falha no login: {exc}", file=sys.stderr)
        return 4

    try:
        info = cl.account_info()
        resolved = getattr(info, "username", None) or username
    except Exception as exc:
        print(f"Login ok mas account_info falhou: {exc}", file=sys.stderr)
        resolved = username

    settings = _dump_session(cl, resolved, out)
    auth = settings.get("authorization_data") or {}
    has_sid = bool(auth.get("sessionid"))

    print(f"OK @{resolved}")
    print(f"session.json: {out.resolve()}")
    print(f"sessionid no dump: {'sim' if has_sid else 'NÃO — confira o arquivo'}")
    print()
    print("No Instablack:")
    print('  1) Conectar → chip "session.json"')
    print(f"  2) Usuário: @{resolved}")
    print("  3) Cole o conteúdo deste arquivo no textarea")
    print("  4) Informe a proxy da conta e conecte")
    print("     (não precisa logar senha de novo na nuvem)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
