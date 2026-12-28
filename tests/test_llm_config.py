import pytest

from utils.llm import (
    MODELO_GEMINI_POR_DEFEITO,
    ConfigLLMInvalida,
    ler_config_llm,
    obter_fornecedor,
)
from utils.llm_gemini import FornecedorGemini
from utils.llm_openrouter import FornecedorOpenRouter


def test_so_gemini_api_key_mantem_o_comportamento_atual(monkeypatch):
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("GEMINI_API_KEY", "chave-gemini")
    config = ler_config_llm()
    assert config["fornecedor"] == "gemini"
    assert config["modelo"] == MODELO_GEMINI_POR_DEFEITO
    assert config["chave"] == "chave-gemini"
    fornecedor = obter_fornecedor()
    assert isinstance(fornecedor, FornecedorGemini)
    assert fornecedor.modelo == MODELO_GEMINI_POR_DEFEITO


def test_modelo_gemini_pode_ser_alterado(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.setenv("LLM_MODEL", "gemini-outro")
    monkeypatch.setenv("GEMINI_API_KEY", "chave-gemini")
    assert ler_config_llm()["modelo"] == "gemini-outro"


def test_fornecedor_desconhecido(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "outro")
    with pytest.raises(ConfigLLMInvalida, match="desconhecido"):
        ler_config_llm()


def test_chave_gemini_em_falta(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "gemini")
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    with pytest.raises(ConfigLLMInvalida, match="GEMINI_API_KEY"):
        ler_config_llm()


def test_openrouter_exige_chave_e_modelo(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.delenv("LLM_MODEL", raising=False)
    with pytest.raises(ConfigLLMInvalida, match="OPENROUTER_API_KEY"):
        ler_config_llm()

    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-teste")
    with pytest.raises(ConfigLLMInvalida, match="LLM_MODEL"):
        ler_config_llm()

    monkeypatch.setenv("LLM_MODEL", "google/gemini-flash")
    config = ler_config_llm()
    assert config["fornecedor"] == "openrouter"
    assert config["modelo"] == "google/gemini-flash"
    assert isinstance(obter_fornecedor(), FornecedorOpenRouter)
