"""Traduz erros técnicos (Meta, proxy, sessão, mídia) para textos que o usuário entende.

O erro original continua gravado em PublishLog.error: a tradução acontece só na exibição.
"""
from __future__ import annotations

import re
from typing import NamedTuple


class FriendlyError(NamedTuple):
    title: str
    action: str

    @property
    def text(self) -> str:
        return f"{self.title} {self.action}".strip()


_RECONNECT = "Reconecte a conta em Contas conectadas."
_LIMIT = FriendlyError(
    "Limite de uso da Meta atingido.",
    "O app fez muitas solicitações em pouco tempo. Aguarde a liberação da Meta; se repetir, aumente o intervalo entre os posts.",
)
_DAILY_LIMIT = FriendlyError(
    "Esta conta atingiu o limite de posts em 24 horas.",
    "Aguarde o limite do Instagram liberar ou reduza os posts por dia.",
)
_SESSION = FriendlyError("A conta foi desconectada do Instagram.", _RECONNECT)
_UNAVAILABLE = FriendlyError(
    "A Meta não encontrou esta conta ou não temos mais acesso a ela.",
    "Abra o Instagram e veja se a conta ainda está ativa. Se estiver, reconecte em Contas conectadas.",
)
_PERMISSION = FriendlyError(
    "A conta não deu permissão para publicar.",
    "Reconecte em Contas conectadas e aceite todas as permissões.",
)
_RESTRICTED = FriendlyError(
    "O Instagram restringiu esta conta.",
    "Entre no Instagram, resolva o aviso que aparecer e depois reative a conta no painel.",
)
_BLOCKED = FriendlyError(
    "O Instagram bloqueou esta ação por segurança.",
    "Pause os posts desta conta por algumas horas e confira se há avisos no Instagram.",
)
_CHALLENGE = FriendlyError(
    "O Instagram pediu uma verificação de segurança.",
    "Entre no Instagram, conclua a verificação e reconecte a conta.",
)
_UNSTABLE = FriendlyError(
    "A Meta teve uma instabilidade.",
    "Não é problema da sua conta. Se continuar, tente mais tarde.",
)
_DOWNLOAD = FriendlyError(
    "A Meta não conseguiu baixar o arquivo do post.",
    "Tente de novo. Se repetir, envie o arquivo outra vez.",
)
_FORMAT = FriendlyError(
    "O Instagram não aceitou o formato do arquivo.",
    "Use vídeo MP4 (H.264) ou foto JPG e tente de novo.",
)
_RATIO = FriendlyError(
    "O tamanho ou a proporção da mídia não é aceita pelo Instagram.",
    "Use 9:16 para Reels e Stories, ou entre 4:5 e 1,91:1 para fotos.",
)
_PROCESSING = FriendlyError(
    "O Instagram não conseguiu processar a mídia.",
    "Tente de novo. Se repetir, use outro arquivo.",
)
_SLOW = FriendlyError(
    "O Instagram demorou demais para processar a mídia.",
    "Tente de novo mais tarde. Vídeos menores processam mais rápido.",
)
_PROXY = FriendlyError(
    "O proxy da conta não está funcionando.",
    "Teste ou troque o proxy em Contas conectadas.",
)
_CONNECTION = FriendlyError(
    "A conexão com o Instagram falhou.",
    "Costuma ser passageiro. Se repetir, confira o proxy da conta.",
)
_FALLBACK = FriendlyError(
    "Não foi possível publicar.",
    "Se repetir, copie os detalhes e envie para o suporte.",
)

# Códigos específicos de publicação do Instagram.
_SUBCODES = {
    2207001: _UNSTABLE,
    2207003: _DOWNLOAD,
    2207004: _RATIO,
    2207005: _FORMAT,
    2207009: _RATIO,
    2207010: FriendlyError("A legenda é longa demais.", "Use até 2.200 caracteres, 30 hashtags e 20 marcações."),
    2207020: _PROCESSING,
    2207026: _FORMAT,
    2207027: _SLOW,
    2207032: _PROCESSING,
    2207042: _DAILY_LIMIT,
    2207050: _RESTRICTED,
    2207051: _BLOCKED,
    2207052: _DOWNLOAD,
    2207053: _PROCESSING,
}
_CODES = {
    1: _UNSTABLE,
    2: _UNSTABLE,
    4: _LIMIT,
    9: _DAILY_LIMIT,
    10: _PERMISSION,
    17: _LIMIT,
    25: _RESTRICTED,
    32: _LIMIT,
    102: _SESSION,
    190: _SESSION,
    368: _BLOCKED,
    613: _LIMIT,
    9004: _DOWNLOAD,
    9007: _SLOW,
    36003: _RATIO,
}

# A ordem importa: do mais específico para o mais genérico.
_TEXT_RULES: tuple[tuple[str, FriendlyError], ...] = (
    (r"^automation_paused$", FriendlyError("A automação estava pausada.", "Reative a automação para voltar a publicar.")),
    (r"^automation_not_active$", FriendlyError("A automação não estava ativa.", "Confira a automação para voltar a publicar.")),
    (r"^account_not_found$", FriendlyError("A conta foi removida do painel.", "Conecte a conta de novo para publicar.")),
    (r"^log_recover", FriendlyError("O post foi publicado.", "Só não foi possível salvar todos os detalhes.")),
    (r"sem legenda", FriendlyError("O Instagram não confirmou a legenda do post.", "Abra o Instagram e confira se o post saiu e se está com a legenda.")),
    (r"carrossel precisa", FriendlyError("O carrossel precisa ter de 2 a 20 fotos ou vídeos.", "Edite a automação e ajuste a quantidade.")),
    (r"limite de publicação", _DAILY_LIMIT),
    (r"sem app meta", FriendlyError("A conta não está ligada a um app da Meta.", "Cadastre o app em Meus Apps e reconecte a conta.")),
    (r"revogado pela meta", FriendlyError("O acesso à conta foi removido no Instagram.", _RECONNECT)),
    (r"account is restricted|user is restricted|access is restricted", _RESTRICTED),
    (r"challenge|checkpoint", _CHALLENGE),
    (r"2fa|two.?factor", FriendlyError("O Instagram pediu o código de duas etapas.", "Reconecte a conta e informe o código do autenticador.")),
    (r"application request limit|rate.?limit|too many requests|please wait a few minutes|\b429\b", _LIMIT),
    (r"action.?blocked|feedback_required", _BLOCKED),
    (r"proxy", _PROXY),
    (
        r"login_required|session expired|sess[aã]o (?:\w+ )?(?:expirada|incompleta)|sem sess[aã]o|account_expired"
        r"|token_missing|token (?:da api )?oficial ausente|invalid oauth|cannot parse access token|^login:",
        _SESSION,
    ),
    (r"instagram_(?:business_)?content_publish|sem permiss[aã]o", _PERMISSION),
    (r"poll timeout|demorou mais de|transcode", _SLOW),
    (r"camuflagem", FriendlyError("Não foi possível aplicar a camuflagem no arquivo.", "Tente outro arquivo ou desative a camuflagem.")),
    (r"^capa:|upload da capa|thumbnail", FriendlyError("Não foi possível usar a capa do vídeo.", "Troque a imagem da capa e tente de novo.")),
    (r"download público|não aceita download|retornou content-type", _DOWNLOAD),
    (r"^storage:|não encontrad[ao]", FriendlyError("O arquivo do post não foi encontrado.", "Envie o arquivo de novo na automação.")),
    (r"^metadados:|^preparo da mídia:|ffmpeg", FriendlyError("Não foi possível preparar o arquivo para publicar.", "Tente enviar outro arquivo.")),
    (r"container.*status|rejeitado", _PROCESSING),
    (r"time(?:d )?.?out|connection|conexão|max retries|remote end closed", _CONNECTION),
)


def friendly_error(raw: str | None, *, fallback: str | None = None) -> FriendlyError:
    """Título + o que fazer. `fallback` substitui o texto genérico de publicação."""
    text = (raw or "").strip()
    low = text.lower()

    specific = re.search(r"\b(2207\d{3})\b", low)
    if specific and int(specific.group(1)) in _SUBCODES:
        return _SUBCODES[int(specific.group(1))]

    code_match = re.search(r"\bcode\s*[:=]\s*(\d+)", low) or re.search(r"\(#(\d+)\)", low)
    if code_match:
        code = int(code_match.group(1))
        if code == 100 and re.search(r"\bsubcode\s*[:=]\s*33\b", low):
            return _UNAVAILABLE
        if code in _CODES:
            return _CODES[code]
        if 200 <= code <= 299:
            return _PERMISSION

    for pattern, message in _TEXT_RULES:
        if re.search(pattern, low):
            return message
    return FriendlyError(fallback, "") if fallback else _FALLBACK


def safe_error_detail(raw: str | None) -> str:
    """Erro original para o suporte, sem token nem senha de proxy."""
    text = re.sub(r"(access_token|client_secret)=[^&\s\"')]+", r"\1=***", raw or "", flags=re.I)
    return re.sub(r"://[^/\s@]+@", "://***@", text)
