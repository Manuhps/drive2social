"""
Extração do vídeo, confronto com as legendas e revisão.

O prompt sozinho não impediu paráfrases nem factos inventados. Este módulo
guarda o JSON da extração, rejeita legendas que repetem factos concretos
ou copiam o texto no ecrã, e interpreta a revisão do modelo. As mensagens
de erro não incluem transcrições nem o texto das legendas.
"""
from __future__ import annotations

import json
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from utils.content import ConteudoInvalido, SaidaGemini, normalizar_cenario

# Factos concretos com menos de 5 caracteres normalizados são demasiado ambíguos
# («sala», «9») e gerariam falsos positivos.
_MIN_FACTO = 5


class ExtracaoVideo(BaseModel):
    """O que o vídeo diz e mostra. Serve de lista proibida na escrita."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scenario: str = Field(min_length=1)
    transcript_short: str = ""
    spoken_claims: list[str] = Field(default_factory=list)
    concrete_facts: list[str] = Field(default_factory=list)
    on_screen_text: list[str] = Field(default_factory=list)


class RevisaoLegendas(BaseModel):
    """Resultado da revisão: aceite ou motivo curto, sem o texto das legendas."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    aceite: bool
    motivo: str = ""


def _erros_pydantic(erro: ValidationError) -> str:
    partes = []
    for e in erro.errors():
        local = ".".join(str(x) for x in e["loc"]) or "raiz"
        motivo = e["msg"].removeprefix("Value error, ")
        partes.append(f"{local}: {motivo}")
    return "; ".join(partes)


def _carregar_json(dados: Any, rotulo: str) -> dict:
    if isinstance(dados, str):
        try:
            dados = json.loads(dados)
        except json.JSONDecodeError as e:
            raise ConteudoInvalido(f"O modelo não devolveu JSON válido na {rotulo}.") from e
    if not isinstance(dados, dict):
        raise ConteudoInvalido(f"O modelo não devolveu um objeto JSON na {rotulo}.")
    return dados


def validar_extracao(dados: Any) -> ExtracaoVideo:
    """Valida o JSON da extração. Não regista a transcrição."""
    bruto = _carregar_json(dados, "extração")
    try:
        extracao = ExtracaoVideo.model_validate(bruto)
    except ValidationError as e:
        raise ConteudoInvalido(f"JSON da extração inválido: {_erros_pydantic(e)}") from e
    if not normalizar_cenario(extracao.scenario):
        raise ConteudoInvalido("scenario vazio depois de normalizar")
    return extracao


def validar_revisao(dados: Any) -> RevisaoLegendas:
    bruto = _carregar_json(dados, "revisão")
    try:
        return RevisaoLegendas.model_validate(bruto)
    except ValidationError as e:
        raise ConteudoInvalido(f"JSON da revisão inválido: {_erros_pydantic(e)}") from e


def _contem_facto(texto: str, facto: str) -> bool:
    """Verdadeiro se o facto concreto aparece no texto, já normalizado."""
    agulha = normalizar_cenario(facto)
    palheiro = normalizar_cenario(texto)
    if len(agulha) < _MIN_FACTO or not palheiro:
        return False
    return agulha in palheiro


def legendas_repetem_video(saida: SaidaGemini, extracao: ExtracaoVideo, plataformas: list[str]) -> str | None:
    """
    Devolve um motivo curto se a legenda ou o título repetirem factos concretos
    ou o texto no ecrã. None se não houver repetição detetável.
    """
    textos: list[tuple[str, str]] = []
    legendas = saida.captions
    for plataforma in ("instagram", "facebook", "tiktok"):
        if plataforma in plataformas:
            textos.append((plataforma, getattr(legendas, plataforma) or ""))
    if "youtube_shorts" in plataformas and legendas.youtube_shorts is not None:
        textos.append(("youtube_shorts.title", legendas.youtube_shorts.title or ""))
        textos.append(("youtube_shorts.description", legendas.youtube_shorts.description or ""))

    factos = list(extracao.concrete_facts) + list(extracao.on_screen_text)
    for rotulo, texto in textos:
        for facto in factos:
            if _contem_facto(texto, facto):
                return f"{rotulo}: repete um facto ou texto do vídeo"
        # O título do YouTube não pode copiar o título no ecrã.
        if rotulo == "youtube_shorts.title":
            titulo_n = normalizar_cenario(texto)
            for ecra in extracao.on_screen_text:
                ecra_n = normalizar_cenario(ecra)
                if titulo_n and ecra_n and (titulo_n in ecra_n or ecra_n in titulo_n):
                    return "youtube_shorts.title: copia o texto no ecrã"
    return None


def schema_extracao() -> dict:
    """Schema da primeira chamada: só o que o vídeo diz e mostra."""
    return {
        "type": "object",
        "properties": {
            "scenario": {"type": "string", "description": "Etiqueta curta do cenário visual."},
            "transcript_short": {"type": "string", "description": "Transcrição curta do que é dito."},
            "spoken_claims": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Afirmações e ideias ditas no vídeo.",
            },
            "concrete_facts": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Números, preços, áreas, materiais, divisões, marcas.",
            },
            "on_screen_text": {
                "type": "array",
                "items": {"type": "string"},
                "description": "Texto visível no ecrã, incluindo títulos.",
            },
        },
        "required": ["scenario", "transcript_short", "spoken_claims", "concrete_facts", "on_screen_text"],
    }


def schema_revisao() -> dict:
    return {
        "type": "object",
        "properties": {
            "aceite": {"type": "boolean"},
            "motivo": {"type": "string"},
        },
        "required": ["aceite", "motivo"],
    }


def texto_lista_proibida(extracao: ExtracaoVideo) -> str:
    """Lista proibida para o prompt de escrita. Não vai para os logs."""
    linhas = [
        "Lista proibida (não repetir, não resumir, não parafrasear):",
        f"Transcrição curta: {extracao.transcript_short or '(vazia)'}",
        "Afirmações ditas: " + ("; ".join(extracao.spoken_claims) or "(nenhuma)"),
        "Factos concretos: " + ("; ".join(extracao.concrete_facts) or "(nenhum)"),
        "Texto no ecrã: " + ("; ".join(extracao.on_screen_text) or "(nenhum)"),
        "Não inventes benefícios, números ou características que não estejam nesta lista nem no contexto.",
    ]
    return "\n".join(linhas)
