"""
Configuração do logging estruturado (biblioteca padrão "logging").

- Formato "text" (legível no terminal) ou "json" (uma linha JSON por evento).
- Campos de contexto opcionais: client, video_id, stage, attempt, error
  (passados com extra={...} nas chamadas ao logger).
- Um filtro mascara segredos (chaves do Gemini e do OpenRouter, tokens OAuth) antes de qualquer saída.
"""
import json
import logging
import os
import re
import sys
from datetime import datetime, timezone

# Campos de contexto aceites no "extra" das chamadas ao logger
CAMPOS_CONTEXTO = ("client", "video_id", "stage", "attempt", "error")
NIVEIS_VALIDOS = ("DEBUG", "INFO", "WARNING", "ERROR")
FORMATOS_VALIDOS = ("text", "json")
MASCARA = "***"

# Padrões de segredos conhecidos: chaves Google (AIza...), OpenRouter (sk-or-...),
# access tokens (ya29.) e refresh tokens (1//)
_PADROES_SEGREDOS = [
    re.compile(r"AIza[0-9A-Za-z_\-]{20,}"),
    re.compile(r"sk-or-[0-9A-Za-z_\-]{10,}"),
    re.compile(r"ya29\.[0-9A-Za-z_\-\.]+"),
    re.compile(r"1//[0-9A-Za-z_\-]{10,}"),
    re.compile(r'("?(?:refresh_token|access_token|client_secret|token)"?\s*[:=]\s*"?)[^",\s}]+', re.IGNORECASE),
]

# Variáveis de ambiente cujo valor atual também é mascarado, mesmo fora dos padrões acima
_CHAVES_AMBIENTE = ("GEMINI_API_KEY", "OPENROUTER_API_KEY")


def mascarar_segredos(texto: str) -> str:
    """Substitui segredos conhecidos (e os valores atuais das API keys) por "***"."""
    if not isinstance(texto, str) or not texto:
        return texto
    for nome in _CHAVES_AMBIENTE:
        chave = os.getenv(nome)
        if chave and len(chave) >= 8:
            texto = texto.replace(chave, MASCARA)
    for padrao in _PADROES_SEGREDOS:
        if padrao.groups:
            texto = padrao.sub(lambda m: m.group(1) + MASCARA, texto)
        else:
            texto = padrao.sub(MASCARA, texto)
    return texto


class FiltroSegredos(logging.Filter):
    """Mascara segredos na mensagem final e nos campos de contexto de cada registo."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.msg = mascarar_segredos(record.getMessage())
        record.args = None
        for campo in CAMPOS_CONTEXTO:
            valor = getattr(record, campo, None)
            if isinstance(valor, str):
                setattr(record, campo, mascarar_segredos(valor))
        return True


def _contexto(record: logging.LogRecord) -> dict:
    """Recolhe os campos de contexto que existirem no registo."""
    return {c: getattr(record, c) for c in CAMPOS_CONTEXTO if getattr(record, c, None) is not None}


class FormatadorJSON(logging.Formatter):
    """Uma linha JSON por evento, com timestamp UTC em ISO 8601."""

    def format(self, record: logging.LogRecord) -> str:
        dados = {
            "timestamp": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        dados.update(_contexto(record))
        if record.exc_info:
            dados["exception"] = mascarar_segredos(self.formatException(record.exc_info))
        return json.dumps(dados, ensure_ascii=False, default=str)


class FormatadorTexto(logging.Formatter):
    """Formato legível: data, nível, logger, mensagem e contexto em chave=valor."""

    def __init__(self):
        super().__init__("%(asctime)s %(levelname)-7s %(name)s: %(message)s", datefmt="%Y-%m-%d %H:%M:%S")

    def format(self, record: logging.LogRecord) -> str:
        base = super().format(record)
        contexto = _contexto(record)
        if contexto:
            base += " | " + " ".join(f"{k}={v}" for k, v in contexto.items())
        return mascarar_segredos(base)


def configurar_logging(nivel: str = "INFO", formato: str = "text", stream=None) -> None:
    """
    Configura o logger raiz (substitui o handler criado antes por esta função, por isso pode ser chamada várias vezes).
    Valores inválidos levantam ValueError com mensagem clara.
    """
    nivel = (nivel or "INFO").upper()
    formato = (formato or "text").lower()
    if nivel not in NIVEIS_VALIDOS:
        raise ValueError(f"LOG_LEVEL inválido: {nivel!r}. Usa um de {', '.join(NIVEIS_VALIDOS)}.")
    if formato not in FORMATOS_VALIDOS:
        raise ValueError(f"LOG_FORMAT inválido: {formato!r}. Usa 'text' ou 'json'.")

    handler = logging.StreamHandler(stream or sys.stderr)
    handler.setFormatter(FormatadorJSON() if formato == "json" else FormatadorTexto())
    handler.addFilter(FiltroSegredos())

    # Marca o handler como nosso: só os nossos são substituídos (os de outras ferramentas ficam)
    handler._drive2social = True
    raiz = logging.getLogger()
    for antigo in list(raiz.handlers):
        if getattr(antigo, "_drive2social", False):
            raiz.removeHandler(antigo)
    raiz.addHandler(handler)
    raiz.setLevel(nivel)
    # Bibliotecas externas muito verbosas ficam em WARNING
    for ruidoso in ("googleapiclient", "google_auth_oauthlib", "httpx", "urllib3"):
        logging.getLogger(ruidoso).setLevel(logging.WARNING)
