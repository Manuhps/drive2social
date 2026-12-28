import os
import sys

# Garantir que a raiz do projeto está no sys.path (para importar agent, config, nodes e main)
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# A suite não pode depender do .env nem do ambiente de quem corre os testes.
# Esta marca tem de existir antes de importar config.settings, que senão chama load_dotenv().
os.environ["DRIVE2SOCIAL_TESTING"] = "1"

# Valores fixos da suite. Os testes que precisam de outro valor usam monkeypatch.
_AMBIENTE_TESTES = {
    "GEMINI_API_KEY": "chave-ficticia-para-testes",
    "LLM_PROVIDER": "gemini",
    "LOG_LEVEL": "INFO",
    "LOG_FORMAT": "text",
}
_VARIAVEIS_A_LIMPAR = (
    "LLM_MODEL",
    "OPENROUTER_API_KEY",
    "OPENROUTER_MAX_VIDEO_MB",
    "OPENROUTER_TIMEOUT_SEC",
    "GEMINI_HTTP_TIMEOUT_SEC",
    "GEMINI_POLL_TIMEOUT_SEC",
    "SQLITE_DB_PATH",
)


def _aplicar_ambiente_de_teste(destino=None) -> None:
    """Repõe o ambiente conhecido da suite. destino é os.environ ou monkeypatch."""
    if destino is None:
        for chave, valor in _AMBIENTE_TESTES.items():
            os.environ[chave] = valor
        for chave in _VARIAVEIS_A_LIMPAR:
            os.environ.pop(chave, None)
        return
    for chave, valor in _AMBIENTE_TESTES.items():
        destino.setenv(chave, valor)
    for chave in _VARIAVEIS_A_LIMPAR:
        destino.delenv(chave, raising=False)


_aplicar_ambiente_de_teste()

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def ambiente_isolado(monkeypatch):
    """Cada teste começa com o mesmo ambiente, mesmo que o .env local exista."""
    _aplicar_ambiente_de_teste(monkeypatch)


@pytest.fixture(autouse=True)
def db_isolada(tmp_path, monkeypatch):
    """Cada teste usa a sua própria base de dados SQLite numa pasta temporária."""
    from storage import db
    monkeypatch.setattr(db, "_db_path", None)
    db.init_db(str(tmp_path / "teste.db"))
    return db


@pytest.fixture(autouse=True)
def sem_esperas(monkeypatch):
    """Os retries não dormem de verdade nos testes."""
    from utils import retry
    monkeypatch.setattr(retry, "dormir", lambda _segundos: None)
