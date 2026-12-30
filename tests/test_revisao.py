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
    "scenario": "visita a uma moradia",
    "transcript_short": "Mostra o chão.",
    "spoken_claims": ["descreve as divisões"],
    "concrete_facts": ["sucupira", "master suite"],
    "on_screen_text": ["Porque é que os clientes não discutem a comissão"],
}
LEGENDA_MA = (
    "A escolha de materiais naturais como a madeira de sucupira eleva o conforto térmico "
    "e visual dos espaços. Este tipo de detalhe construtivo é fundamental para garantir "
    "uma casa mais acolhedora e com maior durabilidade."
)
REESCRITA = (
    "Há casas que só se percebem ao vivo, e esta é uma delas. Numa visita, vale a pena "
    "percorrer as divisões com calma e imaginar como seria o dia a dia ali, antes de decidir."
)


def _saida(legenda, titulo="Casas ao vivo"):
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
    assert extracao.concrete_facts == ["sucupira", "master suite"]


def test_extracao_json_invalido():
    with pytest.raises(ConteudoInvalido, match="JSON válido"):
        validar_extracao("{ nao")


def test_legenda_ma_repete_facto_concreto():
    motivo = legendas_repetem_video(
        _saida(LEGENDA_MA, titulo="Visita a uma moradia"),
        validar_extracao(EXTRACAO),
        ["instagram", "facebook", "tiktok", "youtube_shorts"],
    )
    assert motivo and "repete" in motivo
    assert LEGENDA_MA not in motivo


def test_reescrita_nao_repete_factos():
    motivo = legendas_repetem_video(
        _saida(REESCRITA),
        validar_extracao(EXTRACAO),
        ["instagram", "facebook", "tiktok", "youtube_shorts"],
    )
    assert motivo is None


def test_titulo_que_copia_o_ecra_e_rejeitado():
    motivo = legendas_repetem_video(
        _saida(REESCRITA, titulo="os clientes não discutem a comissão"),
        validar_extracao(EXTRACAO),
        ["youtube_shorts"],
    )
    assert motivo and "ecrã" in motivo


def test_revisao_aceite_e_rejeitada():
    assert validar_revisao({"aceite": True, "motivo": ""}).aceite is True
    assert validar_revisao({"aceite": False, "motivo": "parafraseia"}).aceite is False


def test_schema_extracao_tem_campos_obrigatorios():
    schema = schema_extracao()
    assert "concrete_facts" in schema["required"]
    assert "captions" not in schema["properties"]


def test_lista_proibida_inclui_factos_sem_ser_legenda():
    texto = texto_lista_proibida(validar_extracao(EXTRACAO))
    assert "sucupira" in texto
    assert "Lista proibida" in texto
