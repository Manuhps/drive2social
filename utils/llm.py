"""
Interface comum dos fornecedores de LLM.

O nó de geração monta o prompt e valida o JSON. Cada fornecedor só trata
do envio do vídeo, do pedido ao modelo e da extração do texto da resposta.
"""
from __future__ import annotations

import os
from typing import Protocol

# Fornecedores aceites em LLM_PROVIDER. O Gemini continua a ser o valor por defeito.
FORNECEDOR_GEMINI = "gemini"
FORNECEDOR_OPENROUTER = "openrouter"
FORNECEDORES_VALIDOS = (FORNECEDOR_GEMINI, FORNECEDOR_OPENROUTER)

# Modelo Gemini atual. Uma instalação só com GEMINI_API_KEY continua a usá-lo.
MODELO_GEMINI_POR_DEFEITO = "gemini-3.1-flash-lite"

# Pedido de utilizador comum aos dois fornecedores. O formato JSON é definido no nó.
PEDIDO_EXTRACAO = (
    "Analisa o vídeo por completo: o que é dito, o texto no ecrã e as imagens. "
    "Devolve só o JSON da extração. Não escrevas legendas."
)
PEDIDO_ESCRITA = "Escreve as legendas com base na lista proibida e devolve o JSON pedido."
PEDIDO_REVISAO = "Revê as legendas contra a lista proibida e devolve o JSON da revisão."


class ConfigLLMInvalida(ValueError):
    """Configuração do fornecedor de LLM em falta ou desconhecida."""


class FornecedorLLM(Protocol):
    """Contrato mínimo: receber o vídeo e o prompt, devolver o texto JSON."""

    nome: str
    modelo: str

    def gerar_json(
        self,
        *,
        video_path: str,
        instrucoes: str,
        pedido: str,
        schema: dict,
        contexto: dict,
    ) -> str:
        """Envia o vídeo e devolve o texto da resposta (JSON em bruto)."""

    def gerar_json_texto(
        self,
        *,
        instrucoes: str,
        pedido: str,
        schema: dict,
        contexto: dict,
    ) -> str:
        """Pedido só de texto, sem reenviar o vídeo. Usado na escrita e na revisão."""


def _texto_env(nome: str) -> str:
    """Lê uma variável de ambiente e devolve string vazia se estiver ausente."""
    return (os.getenv(nome) or "").strip()


def ler_config_llm() -> dict:
    """
    Lê fornecedor, modelo e chave a partir do ambiente.
    Não regista a chave. Lança ConfigLLMInvalida com uma mensagem clara.
    """
    fornecedor = (_texto_env("LLM_PROVIDER") or FORNECEDOR_GEMINI).lower()
    if fornecedor not in FORNECEDORES_VALIDOS:
        raise ConfigLLMInvalida(
            f"LLM_PROVIDER desconhecido: {fornecedor!r}. Usa 'gemini' ou 'openrouter'."
        )

    modelo = _texto_env("LLM_MODEL")
    if fornecedor == FORNECEDOR_GEMINI:
        chave = _texto_env("GEMINI_API_KEY")
        if not chave:
            raise ConfigLLMInvalida("GEMINI_API_KEY em falta. Define-a no .env.")
        return {
            "fornecedor": fornecedor,
            "modelo": modelo or MODELO_GEMINI_POR_DEFEITO,
            "chave": chave,
        }

    chave = _texto_env("OPENROUTER_API_KEY")
    if not chave:
        raise ConfigLLMInvalida("OPENROUTER_API_KEY em falta. Define-a no .env.")
    if not modelo:
        raise ConfigLLMInvalida(
            "LLM_MODEL em falta. No OpenRouter o modelo é obrigatório e tem de aceitar vídeo."
        )
    return {"fornecedor": fornecedor, "modelo": modelo, "chave": chave}


def validar_config_llm() -> dict:
    """Valida a configuração do LLM no arranque. Devolve o dicionário lido (inclui a chave)."""
    return ler_config_llm()


def obter_fornecedor() -> FornecedorLLM:
    """Cria o fornecedor configurado. A chave nunca sai deste processo para os logs."""
    config = ler_config_llm()
    if config["fornecedor"] == FORNECEDOR_GEMINI:
        from utils.llm_gemini import FornecedorGemini
        return FornecedorGemini(api_key=config["chave"], modelo=config["modelo"])
    from utils.llm_openrouter import FornecedorOpenRouter
    return FornecedorOpenRouter(api_key=config["chave"], modelo=config["modelo"])
