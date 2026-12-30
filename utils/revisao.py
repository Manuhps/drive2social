"""
Extração do vídeo, confronto com as legendas e revisão.

O prompt sozinho não impediu paráfrases nem factos inventados. Este módulo
guarda o JSON da extração, rejeita legendas que repetem factos concretos
ou copiam o texto no ecrã, e interpreta a revisão do modelo. As mensagens
de erro não incluem transcrições nem o texto das legendas.
"""
from __future__ import annotations

import json
import re
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from utils.content import ConteudoInvalido, SaidaGemini, normalizar_cenario

# Factos concretos com menos de 5 caracteres normalizados são demasiado ambíguos
# («sala», «9») e gerariam falsos positivos.
_MIN_FACTO = 5

# Palavras soltas demasiado comuns para rejeitar uma legenda só por as conterem.
# Um material concreto, como «carvalho», continua a ser rejeitado.
_PALAVRAS_COMUNS = frozenset({
    "licenciamento", "superior", "inferior", "moradia", "moradias", "projeto",
    "projetos", "visita", "quarto", "quartos", "cozinha", "varanda", "entrada",
    "sala", "casas", "imovel", "imoveis", "cliente", "clientes", "servico",
})

# Gerúndio solto («incluindo», «referindo-se») é PT-PT válido e não rejeita.
# Só a construção progressiva brasileira: auxiliar imediatamente seguido de gerúndio.
_AUXILIAR_PROGRESSIVO = (
    r"estar|estou|estás|está|estamos|estão|"
    r"estava|estavas|estávamos|estavam|"
    r"estive|estiveste|esteve|estivemos|estiveram|"
    r"ficar|fico|ficas|fica|ficamos|ficam|ficou|ficaram|"
    r"vou|vais|vai|vamos|vão|"
    r"continuo|continuas|continua|continuamos|continuam|continuar|continuava|continuavam"
)
_GERUNDIO_BR_RE = re.compile(
    rf"\b(?:{_AUXILIAR_PROGRESSIVO})\s+\w+(?:ando|endo|indo)\b",
    re.IGNORECASE,
)
_INGLES_RE = re.compile(
    r"\b(?:luxury|pool|garden|the|with|shows|showing|modern|house|man|woman)\b",
    re.IGNORECASE,
)


class ExtracaoVideo(BaseModel):
    """O que o vídeo diz e mostra. Serve de lista proibida na escrita."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scenario: str = Field(min_length=1)
    transcript_short: str = ""
    spoken_claims: list[str] = Field(default_factory=list)
    concrete_facts: list[str] = Field(default_factory=list)
    on_screen_text: list[str] = Field(default_factory=list)


class RevisaoLegendas(BaseModel):
    """Resultado da revisão: teses, tom e decisão. Sem o texto das legendas."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    aceite: bool
    motivo: str = ""
    tese_video: str = ""
    tese_legenda: str = ""
    mesma_tese: bool = False
    tom_brochura: bool = False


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
    _validar_lingua_extracao(extracao)
    return extracao


def _textos_extracao(extracao: ExtracaoVideo) -> str:
    partes = [extracao.scenario, extracao.transcript_short]
    partes.extend(extracao.spoken_claims)
    partes.extend(extracao.concrete_facts)
    partes.extend(extracao.on_screen_text)
    return " ".join(p for p in partes if p)


def _validar_lingua_extracao(extracao: ExtracaoVideo) -> None:
    """A extração tem de sair em PT-PT. Não inclui o texto na mensagem."""
    texto = _textos_extracao(extracao)
    if _GERUNDIO_BR_RE.search(texto):
        raise ConteudoInvalido("extração: gerúndio brasileiro")
    if _INGLES_RE.search(texto):
        raise ConteudoInvalido("extração: texto em inglês ou avaliação inventada")


def validar_revisao(dados: Any) -> RevisaoLegendas:
    bruto = _carregar_json(dados, "revisão")
    try:
        revisao = RevisaoLegendas.model_validate(bruto)
    except ValidationError as e:
        raise ConteudoInvalido(f"JSON da revisão inválido: {_erros_pydantic(e)}") from e
    # Mesmo que o modelo diga aceite, a mesma tese ou o tom de brochura rejeitam.
    if revisao.mesma_tese or revisao.tom_brochura:
        revisao.aceite = False
        if not revisao.motivo:
            revisao.motivo = "paráfrase da tese ou tom de brochura"
    return revisao


def _facto_util(facto: str) -> bool:
    """Um fragmento só conta se for concreto: várias palavras, número, ou termo raro."""
    agulha = normalizar_cenario(facto)
    if len(agulha) < _MIN_FACTO:
        return False
    tokens = agulha.split()
    if len(tokens) == 1 and tokens[0] in _PALAVRAS_COMUNS:
        return False
    return True


def _contem_facto(texto: str, facto: str) -> bool:
    """Verdadeiro se o facto concreto aparece como expressão inteira no texto."""
    if not _facto_util(facto):
        return False
    agulha = normalizar_cenario(facto)
    palheiro = normalizar_cenario(texto)
    if not palheiro:
        return False
    return re.search(rf"(?:^|\s){re.escape(agulha)}(?:\s|$)", palheiro) is not None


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
                # O fragmento vem da extração, não da legenda. Pode ir para o log.
                return f"{rotulo}: repete o fragmento «{facto.strip()}»"
        # O título do YouTube não pode copiar o título no ecrã.
        if rotulo == "youtube_shorts.title":
            titulo_n = normalizar_cenario(texto)
            for ecra in extracao.on_screen_text:
                # A mesma regra dos factos: um fragmento comum ou curto, como «licenciamento.»,
                # não chega para dizer que o título copia o ecrã. Uma expressão inteira continua a rejeitar.
                if not _facto_util(ecra):
                    continue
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
            "tese_video": {"type": "string"},
            "tese_legenda": {"type": "string"},
            "mesma_tese": {"type": "boolean"},
            "tom_brochura": {"type": "boolean"},
        },
        "required": ["aceite", "motivo", "tese_video", "tese_legenda", "mesma_tese", "tom_brochura"],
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
