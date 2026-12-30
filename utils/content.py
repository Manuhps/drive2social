"""
Validação determinística da saída estruturada das legendas.

O Gemini pode devolver JSON sintaticamente válido e, mesmo assim, falhar as regras
de escrita. Este módulo normaliza o cenário, valida as legendas com Pydantic v2
e formata o .txt legível. As mensagens de erro nunca incluem o texto das legendas.
"""
from __future__ import annotations

import json
import re
import unicodedata
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

# Plataformas reconhecidas. A ordem é a usada no .txt e no JSON de saída.
PLATAFORMAS_VALIDAS = ("instagram", "facebook", "tiktok", "youtube_shorts")
PLATAFORMAS_POR_DEFEITO = list(PLATAFORMAS_VALIDAS)

POST_KIND_PRINCIPAL = "principal"
POST_KIND_TESTE = "teste"
POST_KINDS_VALIDOS = (POST_KIND_PRINCIPAL, POST_KIND_TESTE)

# Limites de caracteres verificáveis nas páginas oficiais (lidos em dezembro de 2026).
# Contamos pontos de código Unicode (len em Python), salvo o TikTok, que a API mede em unidades UTF-16.
#
# Instagram: Meta, IG User Media, parâmetro caption — "Maximum 2200 characters".
#   https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
# TikTok: Content Posting API, post_info.title — "Maximum: 2,200 UTF-16 runes".
#   https://developers.tiktok.com/doc/content-posting-api-reference-direct-post
#   A app pode aceitar mais; usamos o limite da API porque é o número oficial verificável
#   e o que as ferramentas de publicação encontram.
# YouTube Shorts título: 100 caracteres (YouTube Help e YouTube Data API snippet.title).
#   https://support.google.com/youtube/answer/10059070
#   https://developers.google.com/youtube/v3/docs/videos
# YouTube descrição: 5000 caracteres (YouTube Help e snippet.description).
#   https://support.google.com/youtube/answer/57407
# Facebook: a documentação atual da Graph API (Page Post e Reels description) não publica
#   um máximo de caracteres. Não aplicamos um número inventado; as outras regras mantêm-se.
LIMITE_INSTAGRAM = 2200
LIMITE_TIKTOK_UTF16 = 2200
LIMITE_YOUTUBE_TITULO = 100
LIMITE_YOUTUBE_DESCRICAO = 5000

MIN_FRASES = 2
MAX_FRASES = 3

# Chamadas para ação comuns. Nenhum cliente leva CTA (decisão de 29-30/12/2026).
# Os padrões cobrem a checklist do guia e os conselhos dirigidos à marca
# («pede uma simulação»). Conselhos ao espectador («pede que te expliquem»)
# não entram, para não haver falsos positivos em PT-PT correto.
_CTA_PADROES = (
    r"envia(?:-nos| nos)?\s+(?:uma\s+)?mensagem",
    r"enviem(?:-nos)?\s+(?:uma\s+)?mensagem",
    r"fala(?:-nos)?\s+connosco",
    r"fale(?:-nos)?\s+connosco",
    r"contacta(?:-nos)?",
    r"contacte(?:-nos)?",
    r"escreve(?:-nos)?",
    r"manda(?:-nos)?\s+(?:uma\s+)?mensagem",
    r"deixa(?:\s+o|\s+um)?\s+coment[aá]rio",
    r"diz(?:-nos)?\s+nos\s+coment[aá]rios",
    r"marca(?:r)?\s+(?:uma\s+)?visita",
    r"link\s+na\s+bio",
    r"epis[oó]dio\s+completo(?:\s+j[aá]\s+dispon[ií]vel)?",
    r"pede(?:\s+uma)?\s+simula[cç][aã]o",
    r"pe[cç]a(?:\s+uma)?\s+simula[cç][aã]o",
    r"pede(?:\s+j[aá])?\s+(?:o\s+teu\s+|um\s+)?or[cç]amento",
    r"segue(?:-nos|\s+a\s+p[aá]gina|\s+o\s+perfil|\s+para\s+mais)",
    r"(?:^|[.!?]\s+)comenta(?:\s+abaixo|\s+aqui)?\b",
    r"(?:^|[.!?]\s+)segue\b",
)
_CTA_RE = re.compile("|".join(f"(?:{p})" for p in _CTA_PADROES), re.IGNORECASE)

# Marcadores de português do Brasil. Evitam-se formas ambíguas em PT-PT
# («a gente», «legal» no sentido jurídico, «está lindo»).
_PTBR_RE = re.compile(
    r"(?:"
    r"\bvoc[eê]s?\b"
    r"|\bcontato\b"
    r"|\btime\b"
    r"|\b[oô]nibus\b"
    r"|\bbanheiro\b"
    r"|\bcelular\b"
    r"|\b(?:estou|estás|está|estamos|estão|estava|estavas|estávamos|estavam|"
    r"estive|estiveste|esteve|estivemos|estiveram)\s+"
    r"(?!a\s)(?!(?:lindo|linda|lindos|lindas)\b)\w+(?:ando|endo|indo)\b"
    r")",
    re.IGNORECASE,
)
# «Por que» no início da frase é a forma brasileira; em PT-PT usa-se «Porque é que».
_POR_QUE_INICIO_RE = re.compile(r"(?:^|[.!?]\s+)por\s+que\b", re.IGNORECASE)

# Tom de brochura visto nas legendas que a revisão deixou passar.
_BROCHURA_RE = re.compile(
    r"(?:"
    r"perce[cç][aã]o de valor"
    r"|valor percebido"
    r"|entendimento profundo"
    r"|conhecimento profundo"
    r"|rigor na an[aá]lise"
    r")",
    re.IGNORECASE,
)

# Hashtag: cardinal seguido de letra ou número (não conta um "#" solto).
_HASHTAG_RE = re.compile(r"#\w", re.UNICODE)

# Aberturas meta típicas, no início do texto, sem distinguir maiúsculas.
_ABERTURA_META_RE = re.compile(
    r"^\s*(?:"
    r"aqui\s+est[aá](?:\s+a)?\s+(?:descri[cç][aã]o|legenda|o\s+texto)"
    r"|aqui\s+tens(?:\s+a)?\s+(?:descri[cç][aã]o|legenda)"
    r"|segue(?:\s+a)?\s+(?:descri[cç][aã]o|legenda)"
    r"|eis(?:\s+a)?\s+(?:descri[cç][aã]o|legenda)"
    r"|(?:descri[cç][aã]o|legenda|t[ií]tulo)\s*:"
    r")",
    re.IGNORECASE,
)

# Abreviaturas comuns em português; o ponto delas não fecha uma frase.
_ABREVIATURAS = (
    "sr", "sra", "srta", "dr", "dra", "prof", "eng", "exmo", "exma",
    "etc", "p.ex", "ex", "vs", "av", "ed", "vol", "pag", "pág", "art",
    "nº", "n.º", "lda", "unip",
)
_ABREV_RE = re.compile(
    r"\b(?:" + "|".join(re.escape(a) for a in _ABREVIATURAS) + r")\.",
    re.IGNORECASE,
)

# Emojis e pictogramas. Sem dependências novas: intervalos Unicode usados pelos emojis.
_EMOJI_RE = re.compile(
    "["
    "\U0001F1E6-\U0001F1FF"  # bandeiras
    "\U0001F300-\U0001F5FF"
    "\U0001F600-\U0001F64F"
    "\U0001F680-\U0001F6FF"
    "\U0001F700-\U0001F77F"
    "\U0001F780-\U0001F7FF"
    "\U0001F800-\U0001F8FF"
    "\U0001F900-\U0001F9FF"
    "\U0001FA00-\U0001FAFF"
    "\U00002702-\U000027B0"
    "\U000024C2-\U000024C2"
    "\U0001F200-\U0001F251"
    "\U00002600-\U000026FF"
    "\U00002300-\U000023FF"
    "\U0000FE0F"  # seletor de variação emoji
    "\U0000200D"  # ZWJ
    "]+"
)


class ConteudoInvalido(ValueError):
    """A saída do Gemini falhou a validação. A mensagem não contém o texto das legendas."""


def normalizar_cenario(valor: str) -> str:
    """
    Normaliza a etiqueta do cenário para comparação:
    minúsculas, sem acentos, só letras e números, espaços simples.
    "Escritório" e "escritorio" passam a ser o mesmo cenário.
    """
    if not isinstance(valor, str):
        return ""
    nfkd = unicodedata.normalize("NFKD", valor)
    sem_acentos = "".join(c for c in nfkd if not unicodedata.combining(c))
    limpo = re.sub(r"[^a-z0-9]+", " ", sem_acentos.lower())
    return re.sub(r"\s+", " ", limpo).strip()


def comprimento_utf16(texto: str) -> int:
    """Número de unidades UTF-16, a unidade que a API do TikTok documenta."""
    return len(texto.encode("utf-16-le")) // 2


def contar_frases(texto: str) -> int:
    """
    Conta frases de forma razoável: não parte em decimais (3.50) nem em
    abreviaturas comuns (Dr., etc.). Um texto sem pontuação final conta como 1 frase.
    """
    t = (texto or "").strip()
    if not t:
        return 0
    t = re.sub(r"(\d)\.(\d)", r"\1<DEC>\2", t)
    t = _ABREV_RE.sub(lambda m: m.group(0)[:-1] + "<ABR>", t)
    partes = [p.strip() for p in re.split(r"[.!?]+(?:\s+|$)", t) if p.strip()]
    return len(partes) or 1


def _tem_hashtag(texto: str) -> bool:
    return bool(_HASHTAG_RE.search(texto or ""))


def _tem_emoji(texto: str) -> bool:
    return bool(_EMOJI_RE.search(texto or ""))


def _tem_abertura_meta(texto: str) -> bool:
    return bool(_ABERTURA_META_RE.search(texto or ""))


def tem_tom_brochura(texto: str) -> bool:
    """Deteta fórmulas abstratas de brochura, sem marcar conselhos concretos."""
    return bool(_BROCHURA_RE.search(texto or ""))


def tem_cta(texto: str) -> bool:
    """Deteta chamadas para ação comuns, incluindo conselhos dirigidos à marca."""
    return bool(_CTA_RE.search(texto or ""))


def _tem_cta(texto: str) -> bool:
    """Alias interno; a validação e a configuração usam a mesma regra."""
    return tem_cta(texto)


def _tem_ptbr(texto: str) -> bool:
    """Deteta marcadores claros de PT-BR, sem marcar PT-PT correto."""
    t = texto or ""
    return bool(_PTBR_RE.search(t) or _POR_QUE_INICIO_RE.search(t))


def _um_paragrafo(texto: str) -> bool:
    # Um único parágrafo: sem linhas em branco e sem mudanças de linha.
    return "\n" not in (texto or "").strip()


class YoutubeShortsCaption(BaseModel):
    """Título e descrição de um YouTube Short."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    title: str = Field(min_length=1)
    description: str = Field(min_length=1)


class LegendasPorPlataforma(BaseModel):
    """Legendas; cada plataforma é opcional no modelo e exigida depois conforme a configuração."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    instagram: str | None = None
    facebook: str | None = None
    tiktok: str | None = None
    youtube_shorts: YoutubeShortsCaption | None = None


class SaidaGemini(BaseModel):
    """JSON pedido ao Gemini: cenário visual e legendas por plataforma."""
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    scenario: str = Field(min_length=1)
    captions: LegendasPorPlataforma

    @field_validator("scenario")
    @classmethod
    def _cenario_normalizado(cls, valor: str) -> str:
        normalizado = normalizar_cenario(valor)
        if not normalizado:
            raise ValueError("scenario vazio depois de normalizar")
        return normalizado


def _erros_pydantic(erro: ValidationError) -> str:
    """Resume os erros do Pydantic sem incluir o texto das legendas (o input fica de fora)."""
    partes = []
    for e in erro.errors():
        local = ".".join(str(x) for x in e["loc"]) or "raiz"
        motivo = e["msg"].removeprefix("Value error, ")
        partes.append(f"{local}: {motivo}")
    return "; ".join(partes)


def _validar_texto_legenda(
    texto: str,
    *,
    plataforma: str,
    campo: str,
    allow_hashtags: bool,
    allow_emojis: bool,
    limite: int | None,
    unidade: str,
    contar_utf16: bool = False,
    aplicar_frases: bool = True,
    aplicar_paragrafo: bool = True,
) -> None:
    """Aplica as regras determinísticas a um texto. Lança ConteudoInvalido sem citar o texto."""
    rotulo = f"{plataforma}.{campo}" if campo != "caption" else plataforma
    if not texto or not texto.strip():
        raise ConteudoInvalido(f"{rotulo}: texto vazio")
    if not allow_hashtags and _tem_hashtag(texto):
        raise ConteudoInvalido(f"{rotulo}: contém hashtags e allow_hashtags está desligado")
    if not allow_emojis and _tem_emoji(texto):
        raise ConteudoInvalido(f"{rotulo}: contém emojis e os emojis não estão permitidos")
    if _tem_abertura_meta(texto):
        raise ConteudoInvalido(f"{rotulo}: começa com uma abertura meta")
    if aplicar_paragrafo and not _um_paragrafo(texto):
        raise ConteudoInvalido(f"{rotulo}: deve ser um único parágrafo")
    if aplicar_frases:
        n_frases = contar_frases(texto)
        if n_frases < MIN_FRASES:
            raise ConteudoInvalido(f"{rotulo}: tem {n_frases} frases (mínimo {MIN_FRASES})")
        if n_frases > MAX_FRASES:
            raise ConteudoInvalido(f"{rotulo}: tem {n_frases} frases (máximo {MAX_FRASES})")
    # CTA e PT-BR aplicam-se também ao título do YouTube: segue as regras gerais, em PT-PT.
    if _tem_cta(texto):
        raise ConteudoInvalido(f"{rotulo}: contém uma chamada para ação")
    if _tem_ptbr(texto):
        raise ConteudoInvalido(f"{rotulo}: contém marcas de português do Brasil")
    if aplicar_frases and tem_tom_brochura(texto):
        raise ConteudoInvalido(f"{rotulo}: contém tom de brochura")
    if limite is not None:
        tamanho = comprimento_utf16(texto) if contar_utf16 else len(texto)
        if tamanho > limite:
            raise ConteudoInvalido(f"{rotulo}: tem {tamanho} {unidade} (máximo {limite})")


def validar_saida(
    dados: Any,
    *,
    plataformas: list[str],
    allow_hashtags: bool = False,
    allow_emojis: bool = False,
) -> SaidaGemini:
    """
    Valida o JSON do Gemini contra as plataformas ativas e as regras de escrita.
    Devolve o modelo já com o cenário normalizado. Lança ConteudoInvalido se falhar.
    """
    if isinstance(dados, str):
        try:
            dados = json.loads(dados)
        except json.JSONDecodeError as e:
            raise ConteudoInvalido("O Gemini não devolveu JSON válido.") from e
    if not isinstance(dados, dict):
        raise ConteudoInvalido("O Gemini não devolveu um objeto JSON.")

    try:
        saida = SaidaGemini.model_validate(dados)
    except ValidationError as e:
        raise ConteudoInvalido(f"JSON da saída inválido: {_erros_pydantic(e)}") from e

    em_falta = []
    legendas = saida.captions
    for plataforma in plataformas:
        valor = getattr(legendas, plataforma, None)
        if valor is None or (isinstance(valor, str) and not valor.strip()):
            em_falta.append(plataforma)
    if em_falta:
        raise ConteudoInvalido("Faltam legendas para: " + ", ".join(em_falta))

    if "instagram" in plataformas:
        _validar_texto_legenda(
            legendas.instagram or "",
            plataforma="instagram", campo="caption",
            allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
            limite=LIMITE_INSTAGRAM, unidade="caracteres",
        )
    if "facebook" in plataformas:
        # Sem limite numérico: a Meta não publica um máximo atual verificável.
        _validar_texto_legenda(
            legendas.facebook or "",
            plataforma="facebook", campo="caption",
            allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
            limite=None, unidade="caracteres",
        )
    if "tiktok" in plataformas:
        _validar_texto_legenda(
            legendas.tiktok or "",
            plataforma="tiktok", campo="caption",
            allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
            limite=LIMITE_TIKTOK_UTF16, unidade="unidades UTF-16", contar_utf16=True,
        )
    if "youtube_shorts" in plataformas:
        yt = legendas.youtube_shorts
        if yt is None:
            raise ConteudoInvalido("Faltam legendas para: youtube_shorts")
        _validar_texto_legenda(
            yt.title, plataforma="youtube_shorts", campo="title",
            allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
            limite=LIMITE_YOUTUBE_TITULO, unidade="caracteres",
            aplicar_frases=False, aplicar_paragrafo=True,
        )
        _validar_texto_legenda(
            yt.description, plataforma="youtube_shorts", campo="description",
            allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
            limite=LIMITE_YOUTUBE_DESCRICAO, unidade="caracteres",
        )

    # Instagram, Facebook e TikTok usam a mesma legenda, sem título.
    _validar_legendas_iguais(legendas, plataformas)
    return saida


def _validar_legendas_iguais(legendas: LegendasPorPlataforma, plataformas: list[str]) -> None:
    """Garante a mesma legenda no Instagram, Facebook e TikTok, e a mesma descrição no YouTube."""
    textos = []
    for plataforma in ("instagram", "facebook", "tiktok"):
        if plataforma in plataformas:
            textos.append((plataforma, getattr(legendas, plataforma) or ""))
    if "youtube_shorts" in plataformas and legendas.youtube_shorts is not None:
        textos.append(("youtube_shorts.description", legendas.youtube_shorts.description or ""))
    if len(textos) < 2:
        return
    referencia = textos[0][1]
    diferentes = [nome for nome, texto in textos[1:] if texto != referencia]
    if diferentes:
        raise ConteudoInvalido(
            "Instagram, Facebook, TikTok e a descrição do YouTube têm de usar a mesma legenda"
        )


def legendas_para_dict(saida: SaidaGemini, plataformas: list[str]) -> dict:
    """Exporta só as plataformas pedidas, no formato gravado no JSON de saída."""
    resultado = {}
    for plataforma in plataformas:
        valor = getattr(saida.captions, plataforma)
        if plataforma == "youtube_shorts":
            resultado[plataforma] = {"title": valor.title, "description": valor.description}
        else:
            resultado[plataforma] = valor
    return resultado


def acrescentar_nota_legal(legendas: dict, nota_legal: str | None) -> dict:
    """
    Acrescenta a nota legal no fim de cada legenda, sem alterar o texto da nota.
    O título do YouTube Shorts não leva a nota: não é uma legenda.
    """
    if not nota_legal:
        return legendas
    resultado = {}
    for plataforma, valor in legendas.items():
        if plataforma == "youtube_shorts":
            resultado[plataforma] = {
                "title": valor["title"],
                "description": _juntar_nota(valor["description"], nota_legal),
            }
        else:
            resultado[plataforma] = _juntar_nota(valor, nota_legal)
    return resultado


def _juntar_nota(texto: str, nota_legal: str) -> str:
    """Junta a nota no fim, com um espaço, sem mudar o texto da nota."""
    base = (texto or "").rstrip()
    if not base:
        return nota_legal
    return f"{base} {nota_legal}"


def validar_limites_finais(legendas: dict, plataformas: list[str]) -> None:
    """
    Depois de acrescentar a nota legal, o total tem de caber no limite da plataforma.
    A nota não entra na contagem de frases nem nas regras de estilo.
    """
    if "instagram" in plataformas:
        _validar_limite(legendas.get("instagram") or "", "instagram", LIMITE_INSTAGRAM, "caracteres", False)
    if "tiktok" in plataformas:
        _validar_limite(legendas.get("tiktok") or "", "tiktok", LIMITE_TIKTOK_UTF16, "unidades UTF-16", True)
    if "youtube_shorts" in plataformas:
        yt = legendas.get("youtube_shorts") or {}
        _validar_limite(yt.get("title") or "", "youtube_shorts.title", LIMITE_YOUTUBE_TITULO, "caracteres", False)
        _validar_limite(
            yt.get("description") or "", "youtube_shorts.description",
            LIMITE_YOUTUBE_DESCRICAO, "caracteres", False,
        )


def _validar_limite(texto: str, rotulo: str, limite: int, unidade: str, contar_utf16: bool) -> None:
    tamanho = comprimento_utf16(texto) if contar_utf16 else len(texto)
    if tamanho > limite:
        raise ConteudoInvalido(f"{rotulo}: tem {tamanho} {unidade} (máximo {limite})")


def formatar_txt(pacote: dict) -> str:
    """Formata o pacote estruturado num .txt legível para revisão humana."""
    linhas = [
        f"Cliente: {pacote.get('client', '')}",
        f"Vídeo: {pacote.get('video', '')}",
        f"Tipo: {pacote.get('post_kind', POST_KIND_PRINCIPAL)}",
        f"Cenário: {pacote.get('scenario', '')}",
    ]
    if pacote.get("scenario_repeats_last"):
        linhas.append("Aviso: o cenário repete o da última publicação principal deste cliente.")
    linhas.append("")
    legendas = pacote.get("captions") or {}
    nomes = {
        "instagram": "Instagram",
        "facebook": "Facebook",
        "tiktok": "TikTok",
        "youtube_shorts": "YouTube Shorts",
    }
    for plataforma in PLATAFORMAS_VALIDAS:
        if plataforma not in legendas:
            continue
        linhas.append(nomes[plataforma])
        valor = legendas[plataforma]
        if plataforma == "youtube_shorts":
            linhas.append(f"Título: {valor.get('title', '')}")
            linhas.append(f"Descrição: {valor.get('description', '')}")
        else:
            linhas.append(str(valor))
        linhas.append("")
    return "\n".join(linhas).rstrip() + "\n"


def schema_gemini(plataformas: list[str]) -> dict:
    """
    Schema JSON simples para o Gemini (tipos e campos obrigatórios).
    Sem minLength/maxLength: o Gemini ignora esses limites; a validação rigorosa é em Python.
    """
    captions_props: dict[str, Any] = {}
    for plataforma in plataformas:
        if plataforma == "youtube_shorts":
            captions_props[plataforma] = {
                "type": "object",
                "properties": {
                    "title": {"type": "string", "description": "Título do Short, curto."},
                    "description": {"type": "string", "description": "Descrição do Short."},
                },
                "required": ["title", "description"],
            }
        else:
            captions_props[plataforma] = {
                "type": "string",
                "description": f"Legenda para {plataforma}.",
            }
    return {
        "type": "object",
        "properties": {
            "scenario": {
                "type": "string",
                "description": "Etiqueta curta do cenário visual visto no vídeo, não o nome do ficheiro.",
            },
            "captions": {
                "type": "object",
                "properties": captions_props,
                "required": list(plataformas),
            },
        },
        "required": ["scenario", "captions"],
    }


class PacoteEntrega(BaseModel):
    """Pacote gravado em outputs/<cliente>/<video>.json."""
    model_config = ConfigDict(extra="forbid")

    client: str
    video: str
    video_id: str | None = None
    post_kind: str
    scenario: str
    scenario_repeats_last: bool
    captions: dict
    # "aprovado" ou "rascunho_rejeitado". Um rascunho rejeitado nunca é legenda final.
    estado: str = "aprovado"
    revisao: dict | None = None

    @model_validator(mode="after")
    def _estado_conhecido(self):
        if self.estado not in ("aprovado", "rascunho_rejeitado"):
            raise ValueError("estado do pacote inválido")
        return self

    @model_validator(mode="after")
    def _tipo_conhecido(self):
        if self.post_kind not in POST_KINDS_VALIDOS:
            raise ValueError("post_kind inválido")
        return self
