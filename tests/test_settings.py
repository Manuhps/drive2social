from config import settings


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
