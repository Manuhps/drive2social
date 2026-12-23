import os
import sys

# Garantir que a raiz do projeto está no sys.path (para importar agent, config, nodes e main)
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Chave fictícia: o cliente Gemini é criado sem fazer chamadas de rede
# e todos os testes substituem-no por mocks (custo zero, sem APIs reais)
os.environ.setdefault("GEMINI_API_KEY", "chave-ficticia-para-testes")

import pytest  # noqa: E402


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
