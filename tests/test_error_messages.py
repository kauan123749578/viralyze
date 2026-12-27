import pytest

from app.utils.error_messages import friendly_error, safe_error_detail


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("poll status: Falha ao consultar processamento da mídia: (#4) Application request limit reached"
         " | type=OAuthException | code=4 | trace=ALN", "Limite de uso da Meta"),
        ("API oficial: Falha ao criar container da Meta: Sem permissão para publicar (instagram_content_publish)."
         " Detalhe: Unsupported post request. | type=GraphMethodException | code=100 | subcode=33 | trace=AK7",
         "não encontrou esta conta"),
        ("API oficial: x: Sem permissão para publicar | code=10 | trace=a", "não deu permissão"),
        ("finalize: x | code=190 | subcode=460", "desconectada"),
        ("finalize: x | code=-1 | subcode=2207051", "bloqueou esta ação"),
        ("Container Meta status=ERROR: Error: upload failed with error code 2207026", "formato"),
        ("Container Meta status=ERROR", "processar a mídia"),
        ("Meta poll timeout após 900s (limite 900s)", "demorou"),
        ("API oficial: Limite de publicação da Meta atingido (50/50 nas últimas 24h).", "24 horas"),
        ("upload: challenge_required", "verificação"),
        ("Sessão expirada no upload: login_required", "desconectada"),
        ("proxy vazando IP do servidor", "proxy"),
        ("Token da API oficial ausente. Reconecte a conta.", "desconectada"),
        ("storage: arquivo sumiu", "arquivo do post"),
        ("upload: HTTPSConnectionPool: Read timed out", "conexão"),
        ("automation_paused", "pausada"),
        ("KeyError: 'x'", "Não foi possível publicar"),
        (None, "Não foi possível publicar"),
    ],
)
def test_technical_errors_become_plain_text(raw, expected):
    message = friendly_error(raw)
    assert expected in message.title
    assert message.action
    assert "code=" not in message.text and "trace" not in message.text


def test_unknown_account_error_keeps_original_reason():
    assert friendly_error("motivo novo", fallback="motivo novo").text == "motivo novo"


def test_detail_hides_secrets():
    detail = safe_error_detail("GET http://user:senha@1.2.3.4:80/me?access_token=IGQabc&x=1 code=2")
    assert "senha" not in detail and "IGQabc" not in detail
    assert "code=2" in detail
