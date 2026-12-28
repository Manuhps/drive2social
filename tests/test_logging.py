import io
import json
import logging

import pytest

from utils.logging_config import configurar_logging, mascarar_segredos


@pytest.fixture
def saida():
    """Configura o logging para um buffer em memória e repõe no fim."""
    buffer = io.StringIO()
    yield buffer
    logging.getLogger().handlers.clear()


def test_formato_texto_com_contexto(saida):
    configurar_logging("INFO", "text", stream=saida)
    logging.getLogger("teste").info("Olá %s", "mundo", extra={"client": "c1", "video_id": "v1"})
    linha = saida.getvalue().strip()
    assert "INFO" in linha and "teste: Olá mundo" in linha
    assert "client=c1" in linha and "video_id=v1" in linha


def test_formato_json_valido_com_contexto(saida):
    configurar_logging("DEBUG", "json", stream=saida)
    logging.getLogger("teste").warning("Aviso", extra={"client": "c1", "stage": "fetch", "attempt": 2, "error": "x"})
    dados = json.loads(saida.getvalue().strip())
    assert dados["level"] == "WARNING" and dados["logger"] == "teste" and dados["message"] == "Aviso"
    assert dados["client"] == "c1" and dados["stage"] == "fetch" and dados["attempt"] == 2 and dados["error"] == "x"
    # Timestamp em UTC no formato ISO 8601
    assert dados["timestamp"].endswith("+00:00")


def test_uma_linha_por_evento(saida):
    configurar_logging("INFO", "json", stream=saida)
    logging.getLogger("teste").info("linha 1\nlinha 2")
    linhas = saida.getvalue().strip().splitlines()
    assert len(linhas) == 1 and json.loads(linhas[0])["message"] == "linha 1\nlinha 2"


def test_nivel_filtra_mensagens(saida):
    configurar_logging("WARNING", "text", stream=saida)
    logging.getLogger("teste").info("escondido")
    assert saida.getvalue() == ""


@pytest.mark.parametrize("nivel,formato", [("TRACE", "text"), ("INFO", "xml")])
def test_configuracao_invalida(nivel, formato):
    with pytest.raises(ValueError):
        configurar_logging(nivel, formato)


def test_segredos_nunca_aparecem(saida, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "chave-super-secreta-123")
    monkeypatch.setenv("OPENROUTER_API_KEY", "chave-openrouter-secreta")
    configurar_logging("INFO", "json", stream=saida)
    log = logging.getLogger("teste")
    log.info("Chave: chave-super-secreta-123", extra={"error": "falhou com chave-super-secreta-123"})
    log.info("OpenRouter: chave-openrouter-secreta")
    log.info("Token ya29.abcDEF_123-xyz e refresh 1//0gABCDEFGHIJKLMNOP")
    log.info('{"refresh_token": "valor-secreto", "client_secret": "outro-segredo"}')
    log.info("Chave Google AIzaSyA1234567890abcdefghijklmnop")
    log.info("Chave OpenRouter sk-or-v1-abcdefghijklmnopqrstuvwxyz")
    texto = saida.getvalue()
    for segredo in ("chave-super-secreta-123", "chave-openrouter-secreta", "ya29.abcDEF",
                    "1//0gABCDEFGHIJKLMNOP", "valor-secreto", "outro-segredo",
                    "AIzaSyA1234567890", "sk-or-v1-abcdefghijklmnopqrstuvwxyz"):
        assert segredo not in texto
    assert "***" in texto


def test_mascarar_texto_sem_segredos():
    assert mascarar_segredos("nada de especial") == "nada de especial"
