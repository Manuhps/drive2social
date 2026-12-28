import pytest

from utils.content import (
    LIMITE_INSTAGRAM,
    LIMITE_TIKTOK_UTF16,
    LIMITE_YOUTUBE_DESCRICAO,
    LIMITE_YOUTUBE_TITULO,
    ConteudoInvalido,
    acrescentar_nota_legal,
    contar_frases,
    formatar_txt,
    normalizar_cenario,
    schema_gemini,
    validar_limites_finais,
    validar_saida,
)

LEGENDA = "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma."


def _saida(**alteracoes):
    dados = {
        "scenario": "Escritório",
        "captions": {
            "instagram": LEGENDA,
            "facebook": LEGENDA,
            "tiktok": LEGENDA,
            "youtube_shorts": {"title": "Café com calma", "description": LEGENDA},
        },
    }
    dados.update(alteracoes)
    return dados


def test_normaliza_cenario_para_comparar_variantes():
    assert normalizar_cenario("  Escritório ") == "escritorio"
    assert normalizar_cenario("ESCRITORIO") == "escritorio"
    assert normalizar_cenario("café-rua") == "cafe rua"


def test_conta_frases_sem_partir_decimais_nem_abreviaturas():
    assert contar_frases("O Dr. Silva chegou. Foi rápido.") == 2
    assert contar_frases("Custa 3.50 euros. Vale a pena.") == 2
    assert contar_frases("Uma. Duas. Três.") == 3
    assert contar_frases("Uma. Duas. Três. Quatro.") == 4


def test_saida_valida_normaliza_o_cenario():
    saida = validar_saida(_saida(), plataformas=["instagram", "facebook", "tiktok", "youtube_shorts"])
    assert saida.scenario == "escritorio"
    assert saida.captions.instagram == LEGENDA


def test_json_invalido():
    with pytest.raises(ConteudoInvalido, match="JSON válido"):
        validar_saida("{ nao json", plataformas=["instagram"])


def test_legenda_vazia():
    dados = _saida()
    dados["captions"]["instagram"] = "   "
    with pytest.raises(ConteudoInvalido, match="instagram"):
        validar_saida(dados, plataformas=["instagram"])


def test_hashtags_proibidas_por_defeito():
    dados = _saida()
    dados["captions"]["instagram"] = LEGENDA + " #cafe"
    with pytest.raises(ConteudoInvalido, match="hashtags") as erro:
        validar_saida(dados, plataformas=["instagram"], allow_hashtags=False)
    assert "#cafe" not in str(erro.value)
    assert LEGENDA not in str(erro.value)


def test_hashtags_permitidas_quando_a_opcao_esta_ligada():
    dados = _saida()
    dados["captions"]["instagram"] = LEGENDA + " #cafe"
    saida = validar_saida(dados, plataformas=["instagram"], allow_hashtags=True)
    assert saida.captions.instagram.endswith("#cafe")


def test_emojis_proibidos_por_defeito():
    dados = _saida()
    dados["captions"]["tiktok"] = LEGENDA + " 😀"
    with pytest.raises(ConteudoInvalido, match="emojis") as erro:
        validar_saida(dados, plataformas=["tiktok"], allow_emojis=False)
    assert "😀" not in str(erro.value)


def test_emojis_permitidos_quando_a_opcao_esta_ligada():
    dados = _saida()
    dados["captions"]["tiktok"] = LEGENDA + " 😀"
    saida = validar_saida(dados, plataformas=["tiktok"], allow_emojis=True)
    assert "😀" in saida.captions.tiktok


def test_abertura_meta_rejeitada():
    dados = _saida()
    dados["captions"]["facebook"] = "Aqui está a descrição: " + LEGENDA
    with pytest.raises(ConteudoInvalido, match="abertura meta"):
        validar_saida(dados, plataformas=["facebook"])


def test_excesso_de_frases():
    dados = _saida()
    dados["captions"]["instagram"] = "Uma. Duas. Três. Quatro."
    with pytest.raises(ConteudoInvalido, match="frases"):
        validar_saida(dados, plataformas=["instagram"])


def test_plataforma_em_falta():
    dados = _saida()
    del dados["captions"]["tiktok"]
    with pytest.raises(ConteudoInvalido, match="tiktok"):
        validar_saida(dados, plataformas=["instagram", "tiktok"])


def test_limite_instagram():
    dados = _saida()
    dados["captions"]["instagram"] = "A" * (LIMITE_INSTAGRAM + 1)
    with pytest.raises(ConteudoInvalido, match="instagram"):
        validar_saida(dados, plataformas=["instagram"])


def test_limite_tiktok_conta_utf16():
    dados = _saida()
    # Um emoji fora do BMP ocupa 2 unidades UTF-16; com emojis permitidos o limite continua a aplicar-se.
    dados["captions"]["tiktok"] = "😀" * (LIMITE_TIKTOK_UTF16 // 2 + 1)
    with pytest.raises(ConteudoInvalido, match="tiktok"):
        validar_saida(dados, plataformas=["tiktok"], allow_emojis=True)


def test_limites_youtube():
    dados = _saida()
    dados["captions"]["youtube_shorts"]["title"] = "T" * (LIMITE_YOUTUBE_TITULO + 1)
    with pytest.raises(ConteudoInvalido, match="youtube_shorts.title"):
        validar_saida(dados, plataformas=["youtube_shorts"])
    dados = _saida()
    dados["captions"]["youtube_shorts"]["description"] = "D" * (LIMITE_YOUTUBE_DESCRICAO + 1)
    with pytest.raises(ConteudoInvalido, match="youtube_shorts.description"):
        validar_saida(dados, plataformas=["youtube_shorts"])


def test_facebook_sem_limite_numerico_inventado():
    dados = _saida()
    dados["captions"]["facebook"] = "Frase um. Frase dois."
    saida = validar_saida(dados, plataformas=["facebook"])
    assert saida.captions.facebook.startswith("Frase um")


def test_nota_legal_acrescentada_no_fim_sem_alterar_o_texto():
    nota = "IVA incluído."
    legendas = acrescentar_nota_legal(
        {"instagram": LEGENDA, "youtube_shorts": {"title": "Café", "description": LEGENDA}},
        nota,
    )
    assert legendas["instagram"] == LEGENDA + " " + nota
    assert legendas["youtube_shorts"]["description"] == LEGENDA + " " + nota
    assert legendas["youtube_shorts"]["title"] == "Café"


def test_nota_legal_pode_ter_mais_de_tres_frases_mas_o_total_respeita_o_limite():
    nota = "Aviso um. Aviso dois. Aviso três. Aviso quatro."
    legendas = acrescentar_nota_legal({"instagram": LEGENDA}, nota)
    validar_limites_finais(legendas, ["instagram"])
    legendas = acrescentar_nota_legal({"instagram": "A" * 100}, "N" * LIMITE_INSTAGRAM)
    with pytest.raises(ConteudoInvalido, match="instagram"):
        validar_limites_finais(legendas, ["instagram"])


def test_schema_gemini_so_tem_plataformas_pedidas():
    schema = schema_gemini(["instagram", "youtube_shorts"])
    assert schema["properties"]["captions"]["required"] == ["instagram", "youtube_shorts"]
    assert "tiktok" not in schema["properties"]["captions"]["properties"]
    assert "title" in schema["properties"]["captions"]["properties"]["youtube_shorts"]["properties"]


def test_formatar_txt_legivel():
    texto = formatar_txt({
        "client": "loja",
        "video": "clip.mp4",
        "post_kind": "principal",
        "scenario": "escritorio",
        "scenario_repeats_last": True,
        "captions": {
            "instagram": LEGENDA,
            "youtube_shorts": {"title": "Café", "description": LEGENDA},
        },
    })
    assert "Cliente: loja" in texto
    assert "Cenário: escritorio" in texto
    assert "repete o da última publicação principal" in texto
    assert "Título: Café" in texto
