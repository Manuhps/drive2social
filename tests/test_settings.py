import os

from config import settings


def test_suite_nao_herda_configuracao_local():
    # A suite corre com valores fixos, independentemente do .env de quem testa.
    assert os.environ.get("DRIVE2SOCIAL_TESTING") == "1"
    assert os.environ.get("LLM_PROVIDER") == "gemini"
    assert os.environ.get("GEMINI_API_KEY") == "chave-ficticia-para-testes"
    assert os.environ.get("LOG_LEVEL") == "INFO"
    assert os.environ.get("LOG_FORMAT") == "text"
    assert "LLM_MODEL" not in os.environ
    assert "OPENROUTER_API_KEY" not in os.environ
    assert settings.LOG_LEVEL == "INFO"
    assert settings.LOG_FORMAT == "text"
    assert settings.OPENROUTER_MAX_VIDEO_MB == 20
    assert settings.OPENROUTER_TIMEOUT_SEC == 180
    assert settings.GEMINI_HTTP_TIMEOUT_SEC == 300
    assert settings.GEMINI_POLL_TIMEOUT_SEC == 300


def test_timeout_por_defeito(monkeypatch):
    monkeypatch.delenv("GEMINI_POLL_TIMEOUT_SEC", raising=False)
    assert settings._ler_inteiro_positivo("GEMINI_POLL_TIMEOUT_SEC", 300) == 300


def test_timeout_valor_positivo(monkeypatch):
    monkeypatch.setenv("GEMINI_POLL_TIMEOUT_SEC", "45")
    assert settings._ler_inteiro_positivo("GEMINI_POLL_TIMEOUT_SEC", 300) == 45


def test_timeout_invalido_usa_defeito(monkeypatch):
    # Texto não numérico não pode rebentar o arranque
    monkeypatch.setenv("GEMINI_POLL_TIMEOUT_SEC", "abc")
    assert settings._ler_inteiro_positivo("GEMINI_POLL_TIMEOUT_SEC", 300) == 300


def test_timeout_zero_ou_negativo_usa_defeito(monkeypatch):
    for valor in ("0", "-10"):
        monkeypatch.setenv("GEMINI_POLL_TIMEOUT_SEC", valor)
        assert settings._ler_inteiro_positivo("GEMINI_POLL_TIMEOUT_SEC", 300) == 300


def test_limite_openrouter_por_defeito(monkeypatch):
    monkeypatch.delenv("OPENROUTER_MAX_VIDEO_MB", raising=False)
    assert settings._ler_inteiro_positivo("OPENROUTER_MAX_VIDEO_MB", 20) == 20


def test_timeout_openrouter_valor_positivo(monkeypatch):
    monkeypatch.setenv("OPENROUTER_TIMEOUT_SEC", "90")
    assert settings._ler_inteiro_positivo("OPENROUTER_TIMEOUT_SEC", 180) == 90
