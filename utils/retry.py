"""
Retries com backoff exponencial (tenacity) para falhas transitórias do Drive e do fornecedor de LLM.

Repete: HTTP 408, 429 e 5xx, ConnectionError, TimeoutError e OSError de rede.
Falha logo (sem repetir): restantes 4xx (400, 401, 403, 404...), ValueError e FileNotFoundError.
"""
import logging
import time

from tenacity import RetryCallState, Retrying, retry_if_exception, stop_after_attempt, wait_exponential

logger = logging.getLogger(__name__)

# Configuração (os testes reduzem as esperas para zero através de "dormir")
MAX_TENTATIVAS = 4
ESPERA_MIN_SEG = 1
ESPERA_MAX_SEG = 30
dormir = time.sleep


def _codigo_http(exc: BaseException):
    """Extrai o código HTTP de erros do googleapiclient (resp.status), do google-genai (code) ou de status_code."""
    resp = getattr(exc, "resp", None)
    status = getattr(resp, "status", None)
    if status is None:
        status = getattr(exc, "status_code", None)
    if status is None:
        status = getattr(exc, "code", None)
    try:
        return int(status) if status is not None else None
    except (TypeError, ValueError):
        return None


def e_transitorio(exc: BaseException) -> bool:
    """True se vale a pena repetir a operação."""
    if isinstance(exc, (ValueError, FileNotFoundError, PermissionError)):
        return False
    codigo = _codigo_http(exc)
    if codigo is not None:
        return codigo in (408, 429) or codigo >= 500
    return isinstance(exc, (ConnectionError, TimeoutError, OSError))


def _antes_de_esperar(operacao: str, contexto: dict):
    """Cria o callback que regista cada nova tentativa."""
    def _log(estado: RetryCallState) -> None:
        exc = estado.outcome.exception() if estado.outcome else None
        espera = estado.next_action.sleep if estado.next_action else 0
        logger.warning(
            "Falha transitória em %s; nova tentativa dentro de %.1fs",
            operacao, espera,
            extra={**contexto, "stage": operacao, "attempt": estado.attempt_number, "error": repr(exc)},
        )
    return _log


def executar_com_retry(funcao, *args, operacao: str = "operação", contexto: dict | None = None, **kwargs):
    """
    Executa funcao(*args, **kwargs) com retries e backoff exponencial.
    Em erro permanente, ou depois da última tentativa, relança a exceção original.
    """
    contexto = contexto or {}
    for tentativa in Retrying(
        stop=stop_after_attempt(MAX_TENTATIVAS),
        wait=wait_exponential(multiplier=ESPERA_MIN_SEG, min=ESPERA_MIN_SEG, max=ESPERA_MAX_SEG),
        retry=retry_if_exception(e_transitorio),
        before_sleep=_antes_de_esperar(operacao, contexto),
        sleep=lambda segundos: dormir(segundos),
        reraise=True,
    ):
        with tentativa:
            return funcao(*args, **kwargs)
