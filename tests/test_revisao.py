import pytest

from utils.content import ConteudoInvalido, validar_saida
from utils.revisao import (
    legendas_repetem_video,
    schema_extracao,
    texto_lista_proibida,
    validar_extracao,
    validar_revisao,
)

EXTRACAO = {
    "scenario": "visita a uma sala de provas",
    "transcript_short": "Mostra o balcão.",
    "spoken_claims": ["descreve a sala"],
    "concrete_facts": ["carvalho", "prateleiras"],
    "on_screen_text": ["Porque é que a data de torra importa"],
}
LEGENDA_MA = (
    "A escolha de madeira de carvalho muda o aspeto da sala de provas. "
    "Esse material aparece no balcão e nas prateleiras junto à montra."
)
REESCRITA = (
    "Há cafés que só se percebem depois da primeira chávena. Vale a pena provar com calma "
    "e notar se o amargor combina com o pequeno-almoço, antes de escolher o lote."
)


def _saida(legenda, titulo="Café ao vivo"):
    return validar_saida({
        "scenario": "visita",
        "captions": {
            "instagram": legenda,
            "facebook": legenda,
            "tiktok": legenda,
            "youtube_shorts": {"title": titulo, "description": legenda},
        },
    }, plataformas=["instagram", "facebook", "tiktok", "youtube_shorts"])


def test_extracao_valida():
    extracao = validar_extracao(EXTRACAO)
    assert extracao.concrete_facts == ["carvalho", "prateleiras"]


def test_extracao_json_invalido():
    with pytest.raises(ConteudoInvalido, match="JSON válido"):
        validar_extracao("{ nao")


def test_extracao_rejeita_ingles_e_gerundio():
    ingles = dict(EXTRACAO)
    ingles["scenario"] = "a man showing a luxury house with a pool"
    with pytest.raises(ConteudoInvalido, match="inglês"):
        validar_extracao(ingles)
    # O teste antigo usava o gerúndio solto «falando». Esse uso é PT-PT válido.
    # A rejeição passa a exigir a construção progressiva brasileira.
    gerundio = dict(EXTRACAO)
    gerundio["scenario"] = "um homem está falando para a câmara"
    with pytest.raises(ConteudoInvalido, match="gerúndio"):
        validar_extracao(gerundio)


@pytest.mark.parametrize("palavra", [
    "enfatizando", "mencionando", "referindo", "referindo-se", "incluindo", "destacando",
])
def test_gerundio_solto_nao_rejeita_extracao(palavra):
    dados = dict(EXTRACAO)
    dados["scenario"] = f"uma pessoa {palavra} o espaço"
    extracao = validar_extracao(dados)
    assert palavra in extracao.scenario


@pytest.mark.parametrize("frase", [
    "está mostrando a sala",
    "estou falando para a câmara",
    "vai explicando o espaço",
])
def test_progressivo_brasileiro_rejeita_extracao(frase):
    dados = dict(EXTRACAO)
    dados["scenario"] = frase
    with pytest.raises(ConteudoInvalido, match="gerúndio"):
        validar_extracao(dados)


def test_legenda_ma_repete_facto_concreto():
    motivo = legendas_repetem_video(
        _saida(LEGENDA_MA, titulo="Sala de provas"),
        validar_extracao(EXTRACAO),
        ["instagram", "facebook", "tiktok", "youtube_shorts"],
    )
    assert motivo and "carvalho" in motivo
    assert LEGENDA_MA not in motivo


def test_fragmento_comum_nao_conta_como_facto():
    extracao = dict(EXTRACAO)
    extracao["on_screen_text"] = ["licenciamento."]
    motivo = legendas_repetem_video(
        _saida("Antes de avançar, convém ler o licenciamento com calma. Vale a pena pedir o documento."),
        validar_extracao(extracao),
        ["instagram"],
    )
    assert motivo is None


def test_reescrita_nao_repete_factos():
    motivo = legendas_repetem_video(
        _saida(REESCRITA),
        validar_extracao(EXTRACAO),
        ["instagram", "facebook", "tiktok", "youtube_shorts"],
    )
    assert motivo is None


def test_titulo_nao_copia_fragmento_comum_do_ecra():
    extracao = dict(EXTRACAO)
    extracao["on_screen_text"] = ["licenciamento."]
    motivo = legendas_repetem_video(
        _saida(REESCRITA, titulo="licenciamento"),
        validar_extracao(extracao),
        ["youtube_shorts"],
    )
    assert motivo is None


def test_titulo_que_copia_o_ecra_e_rejeitado():
    motivo = legendas_repetem_video(
        _saida(REESCRITA, titulo="a data de torra importa"),
        validar_extracao(EXTRACAO),
        ["youtube_shorts"],
    )
    assert motivo and "ecrã" in motivo


def test_revisao_aceite_e_rejeitada():
    assert validar_revisao({"aceite": True, "motivo": ""}).aceite is True
    assert validar_revisao({"aceite": False, "motivo": "parafraseia"}).aceite is False
    # mesma_tese rejeita mesmo que o modelo tenha dito aceite.
    forcada = validar_revisao({"aceite": True, "motivo": "", "mesma_tese": True})
    assert forcada.aceite is False


def test_schema_extracao_tem_campos_obrigatorios():
    schema = schema_extracao()
    assert "concrete_facts" in schema["required"]
    assert "captions" not in schema["properties"]


def test_lista_proibida_inclui_factos_sem_ser_legenda():
    texto = texto_lista_proibida(validar_extracao(EXTRACAO))
    assert "carvalho" in texto
    assert "Lista proibida" in texto
