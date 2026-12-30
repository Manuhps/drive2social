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
    # Duas frases para o mínimo novo não esconder o limite de caracteres.
    dados["captions"]["instagram"] = "A" * (LIMITE_INSTAGRAM - 10) + ". Segunda frase."
    with pytest.raises(ConteudoInvalido, match="instagram"):
        validar_saida(dados, plataformas=["instagram"])


def test_limite_tiktok_conta_utf16():
    dados = _saida()
    # Um emoji fora do BMP ocupa 2 unidades UTF-16; com emojis permitidos o limite continua a aplicar-se.
    dados["captions"]["tiktok"] = "😀" * (LIMITE_TIKTOK_UTF16 // 2) + ". Segunda frase."
    with pytest.raises(ConteudoInvalido, match="tiktok"):
        validar_saida(dados, plataformas=["tiktok"], allow_emojis=True)


def test_limites_youtube():
    dados = _saida()
    dados["captions"]["youtube_shorts"]["title"] = "T" * (LIMITE_YOUTUBE_TITULO + 1)
    with pytest.raises(ConteudoInvalido, match="youtube_shorts.title"):
        validar_saida(dados, plataformas=["youtube_shorts"])
    dados = _saida()
    dados["captions"]["youtube_shorts"]["description"] = "D" * (LIMITE_YOUTUBE_DESCRICAO - 10) + ". Segunda frase."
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


# --- Verificações novas: frases, CTA, PT-BR, título do YouTube e legendas iguais ---

# Excertos das duas legendas más do teste real (não são transcrições completas).
LEGENDA_MA_DIOGO = (
    "A forma como estruturamos a relação com o cliente dita o sucesso da negociação. "
    "Quando demonstramos valor real e um acompanhamento personalizado em várias etapas, "
    "o preço deixa de ser o único critério de decisão."
)
TITULO_MAU_DIOGO = "Por que os clientes não discutem a comissão"
LEGENDA_MA_NELSON = (
    "A escolha de materiais naturais como a madeira de sucupira eleva o conforto térmico "
    "e visual dos espaços. Este tipo de detalhe construtivo é fundamental para garantir "
    "uma casa mais acolhedora e com maior durabilidade."
)

# Reescritas do Central, sem CTA. Têm de passar a validação determinística.
REESCRITA_DIOGO = (
    "Para um proprietário, discutir a comissão antes de perceber o que o serviço inclui "
    "é comparar números sem saber o que está por trás deles. Pedir que lhe expliquem o "
    "acompanhamento previsto, da angariação até à escritura, ajuda a perceber o que está a pagar."
)
REESCRITA_NELSON = (
    "Há casas que só se percebem ao vivo, e esta é uma delas. Numa visita, vale a pena "
    "percorrer as divisões com calma e imaginar como seria o dia a dia ali, antes de decidir."
)
REESCRITA_D3 = (
    "Antes de assinares com uma imobiliária, pede que te expliquem o que está incluído "
    "no serviço, desde a preparação da casa até à escritura. Comparar propostas com essa "
    "lista à frente dá uma base mais justa do que olhar só para um número."
)


def _saida_com(legenda, titulo="Café com calma"):
    return {
        "scenario": "Escritório",
        "captions": {
            "instagram": legenda,
            "facebook": legenda,
            "tiktok": legenda,
            "youtube_shorts": {"title": titulo, "description": legenda},
        },
    }


def test_minimo_de_duas_frases():
    dados = _saida()
    dados["captions"]["instagram"] = "Só uma frase sem desenvolvimento."
    dados["captions"]["facebook"] = dados["captions"]["instagram"]
    dados["captions"]["tiktok"] = dados["captions"]["instagram"]
    dados["captions"]["youtube_shorts"]["description"] = dados["captions"]["instagram"]
    with pytest.raises(ConteudoInvalido, match="mínimo"):
        validar_saida(dados, plataformas=["instagram", "facebook", "tiktok", "youtube_shorts"])


@pytest.mark.parametrize("cta", [
    "O valor depende do contrato. Envia-nos mensagem para saberes mais.",
    "O valor depende do contrato. Pede uma simulação com esses valores.",
    "O valor depende do contrato. Marca visita para conheceres o espaço.",
    "O valor depende do contrato. O link na bio tem o resto.",
    "O valor depende do contrato. Deixa o comentário com a tua dúvida.",
    "O valor depende do contrato. Fala connosco quando quiseres.",
])
def test_cta_comuns_sao_rejeitados(cta):
    with pytest.raises(ConteudoInvalido, match="chamada para ação") as erro:
        validar_saida(_saida_com(cta), plataformas=["instagram"])
    assert cta not in str(erro.value)


def test_conselho_ao_espectador_nao_e_cta():
    # «pede que te expliquem» é conselho ao espectador, não um pedido à marca.
    saida = validar_saida(_saida_com(REESCRITA_D3), plataformas=["instagram", "facebook", "tiktok", "youtube_shorts"])
    assert saida.captions.instagram == REESCRITA_D3


@pytest.mark.parametrize("texto", [
    "Você precisa de comparar as propostas. O número sozinho não chega.",
    "O contacto muda. Prefiro a forma contato neste texto inventado.",
    "O time preparou a visita. Vale a pena perguntar o critério.",
    "Estou fazendo a revisão do contrato. Convém ler com calma.",
    "Por que o preço muda tanto. Convém perguntar o critério.",
])
def test_marcadores_ptbr_sao_rejeitados(texto):
    with pytest.raises(ConteudoInvalido, match="português do Brasil"):
        validar_saida(_saida_com(texto), plataformas=["instagram"])


@pytest.mark.parametrize("texto", [
    "Porque é que o valor muda. Convém perceber o contrato antes de decidir.",
    "O contacto com o consultor ajuda. Vale a pena pedir o critério do preço.",
    "A equipa preparou a visita. Vale a pena perguntar o critério.",
    "Está a fazer a revisão do contrato. Convém ler com calma.",
    "O espaço está lindo à tarde. Vale a pena ver a luz nessa altura.",
    "A nota legal entra depois. Esta frase só completa o parágrafo.",
])
def test_ptpt_correcto_nao_e_falso_positivo(texto):
    saida = validar_saida(_saida_com(texto), plataformas=["instagram"])
    assert saida.captions.instagram == texto


def test_titulo_youtube_por_que_e_rejeitado():
    dados = _saida_com(REESCRITA_DIOGO, titulo=TITULO_MAU_DIOGO)
    with pytest.raises(ConteudoInvalido, match="youtube_shorts.title"):
        validar_saida(dados, plataformas=["instagram", "youtube_shorts"])


def test_titulo_youtube_segue_regras_gerais():
    dados = _saida_com(REESCRITA_DIOGO, titulo="Porque é que o valor não é um único número")
    saida = validar_saida(dados, plataformas=["instagram", "youtube_shorts"])
    assert saida.captions.youtube_shorts.title.startswith("Porque é que")


def test_legendas_diferentes_entre_plataformas_sao_rejeitadas():
    dados = _saida()
    dados["captions"]["facebook"] = "Outra ideia para o Facebook. Esta frase não coincide."
    with pytest.raises(ConteudoInvalido, match="mesma legenda"):
        validar_saida(dados, plataformas=["instagram", "facebook"])


def test_reescritas_do_central_passam_validacao():
    for texto in (REESCRITA_DIOGO, REESCRITA_NELSON, REESCRITA_D3):
        saida = validar_saida(
            _saida_com(texto, titulo="O valor não é um único número"),
            plataformas=["instagram", "facebook", "tiktok", "youtube_shorts"],
        )
        assert saida.captions.instagram == texto


def test_legendas_mas_do_teste_ainda_passam_so_o_formato():
    # A validação determinística ainda não apanha a paráfrase nem os factos inventados.
    # O título do Diogo falha por «Por que»; a legenda do Nelson, sozinha, ainda passa.
    with pytest.raises(ConteudoInvalido, match="youtube_shorts.title"):
        validar_saida(
            _saida_com(LEGENDA_MA_DIOGO, titulo=TITULO_MAU_DIOGO),
            plataformas=["instagram", "youtube_shorts"],
        )
    saida = validar_saida(
        _saida_com(LEGENDA_MA_NELSON, titulo="Visita a uma moradia"),
        plataformas=["instagram", "facebook", "tiktok", "youtube_shorts"],
    )
    assert "sucupira" in saida.captions.instagram
