import json
from unittest import mock

import pytest

import nodes.generate_description as G

# JSON válido que o fornecedor falso passa a devolver (antes era o mock do Gemini).
LEGENDA = "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma."
SAIDA_OK = {
    "scenario": "escritorio",
    "captions": {
        "instagram": LEGENDA,
        "facebook": LEGENDA,
        "tiktok": LEGENDA,
        "youtube_shorts": {"title": "Café com calma", "description": LEGENDA},
    },
}
EXTRACAO_OK = {
    "scenario": "Escritório",
    "transcript_short": "O empregado explica a origem do café.",
    "spoken_claims": ["o café vem de uma quinta pequena"],
    "concrete_facts": ["quinta pequena"],
    "on_screen_text": ["Café de origem"],
}
REVISAO_OK = {"aceite": True, "motivo": ""}
REVISAO_NAO = {"aceite": False, "motivo": "parafraseia o video"}

# Excertos das legendas más e das reescritas (sem transcrições completas).
LEGENDA_MA_DIOGO = (
    "A forma como estruturamos a relação com o cliente dita o sucesso da negociação. "
    "Quando demonstramos valor real e um acompanhamento personalizado em várias etapas, "
    "o preço deixa de ser o único critério de decisão."
)
LEGENDA_MA_NELSON = (
    "A escolha de materiais naturais como a madeira de sucupira eleva o conforto térmico "
    "e visual dos espaços. Este tipo de detalhe construtivo é fundamental para garantir "
    "uma casa mais acolhedora e com maior durabilidade."
)
REESCRITA_DIOGO = (
    "Para um proprietário, discutir a comissão antes de perceber o que o serviço inclui "
    "é comparar números sem saber o que está por trás deles. Pedir que lhe expliquem o "
    "acompanhamento previsto, da angariação até à escritura, ajuda a perceber o que está a pagar."
)
REESCRITA_NELSON = (
    "Há casas que só se percebem ao vivo, e esta é uma delas. Numa visita, vale a pena "
    "percorrer as divisões com calma e imaginar como seria o dia a dia ali, antes de decidir."
)
EXTRACAO_DIOGO = {
    "scenario": "pessoa sentada a falar",
    "transcript_short": "Responde à objeção da comissão e descreve a abordagem.",
    "spoken_claims": ["a comissão depende da abordagem", "reuniões em dois tempos"],
    "concrete_facts": ["reuniões em dois tempos", "estudo de mercado"],
    "on_screen_text": ["Porque é que os clientes não discutem a comissão"],
}
EXTRACAO_NELSON = {
    "scenario": "visita a uma moradia",
    "transcript_short": "Visita guiada com divisões e materiais.",
    "spoken_claims": ["mostra a sala e o piso superior"],
    "concrete_facts": ["sucupira", "lareira", "master suite"],
    "on_screen_text": ["chão de sucupira"],
}


@pytest.fixture
def video(tmp_path):
    caminho = tmp_path / "v.mp4"
    caminho.write_bytes(b"x")
    return str(caminho)


def _json(dados=None):
    return json.dumps(dados or SAIDA_OK, ensure_ascii=False)


_SEM_TEXTO = object()


def _saida_com(legenda, titulo="Café com calma"):
    return {
        "scenario": "escritorio",
        "captions": {
            "instagram": legenda,
            "facebook": legenda,
            "tiktok": legenda,
            "youtube_shorts": {"title": titulo, "description": legenda},
        },
    }


def _fornecedor(texto=_SEM_TEXTO, extracao=None, revisao=None, texto_reescrita=_SEM_TEXTO, revisao_final=None):
    """Fornecedor falso: extração com vídeo, escrita e revisão só com texto."""
    fornecedor = mock.MagicMock()
    fornecedor.nome = "gemini"
    fornecedor.modelo = "gemini-3.1-flash-lite"
    fornecedor.gerar_json.return_value = _json(extracao or EXTRACAO_OK)
    escrita = _json() if texto is _SEM_TEXTO else texto
    reescrita = escrita if texto_reescrita is _SEM_TEXTO else texto_reescrita
    estado_mock = {"escritas": 0, "revisoes": 0}

    def _texto(**kwargs):
        # A revisão distingue-se pelo schema; a escrita pode falhar e ser repetida.
        if "aceite" in (kwargs.get("schema") or {}).get("properties", {}):
            estado_mock["revisoes"] += 1
            if estado_mock["revisoes"] == 1:
                return _json(revisao or REVISAO_OK)
            return _json(revisao_final or REVISAO_OK)
        estado_mock["escritas"] += 1
        return escrita if estado_mock["escritas"] == 1 else reescrita

    fornecedor.gerar_json_texto.side_effect = _texto
    return fornecedor


def _correr(estado, fornecedor):
    with mock.patch.object(G, "obter_fornecedor", return_value=fornecedor):
        return G.generate_description_node(estado)


def _prompt_escrita(fornecedor):
    """A escrita é a primeira chamada só de texto."""
    return fornecedor.gerar_json_texto.call_args_list[0].kwargs["instrucoes"]


def test_nao_chama_api_se_ja_houver_erro(video):
    fornecedor = _fornecedor()
    with mock.patch.object(G, "obter_fornecedor", return_value=fornecedor) as obter:
        assert G.generate_description_node({"video_path": video, "error": "falhou antes"}) == {}
    obter.assert_not_called()
    fornecedor.gerar_json.assert_not_called()
    fornecedor.gerar_json_texto.assert_not_called()


def test_sucesso_devolve_descricao(video):
    # Caminho feliz: 1 extração com vídeo, 1 escrita e 1 revisão só de texto.
    fornecedor = _fornecedor(texto="  " + _json() + "  ")
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert "error" not in estado
    assert set(estado) == {"final_description", "content_package", "scenario", "post_kind"}
    assert estado["scenario"] == "escritorio"
    assert estado["post_kind"] == "principal"
    assert estado["content_package"]["captions"]["instagram"] == LEGENDA
    assert "Instagram" in estado["final_description"]
    assert LEGENDA in estado["final_description"]
    # A transcrição não entra no pacote gravado.
    assert "transcript" not in estado["content_package"]
    fornecedor.gerar_json.assert_called_once()
    assert fornecedor.gerar_json_texto.call_count == 2


def test_falha_do_fornecedor_define_error(video):
    fornecedor = _fornecedor()
    fornecedor.gerar_json.side_effect = RuntimeError("503")
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert "indisponível" in estado["error"]
    assert estado["final_description"] is None


def test_timeout_do_fornecedor_define_error(video):
    fornecedor = _fornecedor()
    fornecedor.gerar_json.side_effect = TimeoutError("Tempo limite de 300s excedido à espera do processamento do vídeo no Gemini.")
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert "Tempo limite" in estado["error"]
    assert estado["final_description"] is None


def test_prompt_context_vai_para_o_prompt(video):
    fornecedor = _fornecedor()
    _correr({"client_name": "c", "video_path": video, "prompt_context": "Loja de café"}, fornecedor)
    prompt = _prompt_escrita(fornecedor)
    # O texto do cliente tem de aparecer no bloco do título, não só algures no prompt.
    assert "Contexto do cliente:\nCliente: c\nLoja de café" in prompt


@pytest.mark.parametrize("texto", ["", "   ", None])
def test_resposta_vazia_define_error(video, texto):
    estado = _correr({"client_name": "c", "video_path": video}, _fornecedor(texto=texto))
    assert estado["error"]
    assert estado["final_description"] is None


def test_ficheiro_local_inexistente():
    estado = G.generate_description_node({"client_name": "c", "video_path": "/nao/existe.mp4"})
    assert estado["error"] and estado["final_description"] is None


def test_template_omite_texto_fixo_por_video():
    # A regra 9 do rascunho original não tem suporte: não há texto fixo por vídeo.
    texto = G._carregar_template()
    assert "{contexto_cliente}" in texto
    assert "texto fixo para este vídeo" not in texto
    assert "Não escrevas a nota legal" in texto


def test_template_e_prompt_de_sistema_em_todas_as_geracoes(video):
    fornecedor = _fornecedor()
    _correr({"client_name": "c", "video_path": video}, fornecedor)
    kwargs_ext = fornecedor.gerar_json.call_args.kwargs
    assert kwargs_ext["schema"]["required"] == [
        "scenario", "transcript_short", "spoken_claims", "concrete_facts", "on_screen_text",
    ]
    prompt = _prompt_escrita(fornecedor)
    assert "És responsável por escrever as legendas" in prompt
    assert "Nunca te baseies no nome do ficheiro" in prompt
    assert "Lista proibida" in prompt
    schema = fornecedor.gerar_json_texto.call_args_list[0].kwargs["schema"]
    assert schema["required"] == ["scenario", "captions"]
    assert set(schema["properties"]["captions"]["required"]) == {"instagram", "facebook", "tiktok", "youtube_shorts"}


def test_contexto_com_chavetas_nao_parte_o_template(video):
    fornecedor = _fornecedor()
    contexto = 'Tom {informal} e preço {baixo}'
    _correr({"client_name": "c", "video_path": video, "prompt_context": contexto}, fornecedor)
    prompt = _prompt_escrita(fornecedor)
    assert contexto in prompt
    assert "{contexto_cliente}" not in prompt


def test_prompt_diz_hashtags_e_emojis_proibidos_por_defeito(video):
    fornecedor = _fornecedor()
    _correr({
        "client_name": "c", "video_path": video,
        "prompt_context": "Podes usar hashtags e emojis à vontade.",
    }, fornecedor)
    prompt = _prompt_escrita(fornecedor)
    assert "As hashtags estão proibidas." in prompt
    assert "Os emojis estão proibidos." in prompt
    assert "As hashtags estão permitidas." not in prompt
    assert "Os emojis estão permitidos." not in prompt


def test_prompt_diz_hashtags_e_emojis_permitidos_quando_ligado(video):
    fornecedor = _fornecedor()
    _correr({
        "client_name": "c", "video_path": video,
        "allow_hashtags": True, "allow_emojis": True,
    }, fornecedor)
    prompt = _prompt_escrita(fornecedor)
    assert "As hashtags estão permitidas." in prompt
    assert "Os emojis estão permitidos." in prompt
    assert "As hashtags estão proibidas." not in prompt
    assert "Os emojis estão proibidos." not in prompt


def test_schema_so_inclui_plataformas_ativas(video):
    fornecedor = _fornecedor(texto=_json({
        "scenario": "rua",
        "captions": {"instagram": LEGENDA, "tiktok": LEGENDA},
    }))
    estado = _correr({
        "client_name": "c", "video_path": video, "platforms": ["instagram", "tiktok"],
    }, fornecedor)
    schema = fornecedor.gerar_json_texto.call_args_list[0].kwargs["schema"]
    assert schema["properties"]["captions"]["required"] == ["instagram", "tiktok"]
    assert "facebook" not in schema["properties"]["captions"]["properties"]
    assert set(estado["content_package"]["captions"]) == {"instagram", "tiktok"}


def test_tipo_teste_chega_ao_prompt(video):
    fornecedor = _fornecedor()
    estado = _correr({"client_name": "c", "video_path": video, "post_kind": "teste"}, fornecedor)
    assert "Tipo de publicação: teste" in _prompt_escrita(fornecedor)
    assert estado["post_kind"] == "teste"


def test_nota_legal_acrescentada_sem_alteracoes(video):
    nota = "IVA incluído. Consulte as condições na loja."
    estado = _correr({
        "client_name": "c", "video_path": video, "legal_note": nota,
    }, _fornecedor())
    legendas = estado["content_package"]["captions"]
    assert legendas["instagram"].endswith(" " + nota)
    assert legendas["instagram"].startswith(LEGENDA)
    assert legendas["youtube_shorts"]["description"].endswith(" " + nota)
    assert legendas["youtube_shorts"]["title"] == "Café com calma"
    assert nota not in legendas["youtube_shorts"]["title"]


def test_nota_legal_nao_conta_para_frases_mas_conta_para_o_limite(video):
    # A legenda do modelo tem 2 frases; a nota pode ter mais, e isso não deve falhar.
    nota = "Aviso um. Aviso dois. Aviso três. Aviso quatro."
    estado = _correr({
        "client_name": "c", "video_path": video, "legal_note": nota,
    }, _fornecedor())
    assert estado.get("error") is None
    assert estado["content_package"]["captions"]["instagram"].endswith(nota)

    # Se o total passar o limite do Instagram, a geração falha.
    nota_longa = "N" * 2200
    estado = _correr({
        "client_name": "c", "video_path": video, "legal_note": nota_longa,
    }, _fornecedor())
    assert estado["error"] and "instagram" in estado["error"]
    assert nota_longa not in estado["error"]
    assert LEGENDA not in estado["error"]


def test_validacao_falhada_nao_devolve_texto_da_legenda(video):
    ruim = dict(SAIDA_OK)
    ruim["captions"] = dict(SAIDA_OK["captions"])
    ruim["captions"]["instagram"] = "Olá #promo"
    ruim["captions"]["facebook"] = "Olá #promo"
    ruim["captions"]["tiktok"] = "Olá #promo"
    ruim["captions"]["youtube_shorts"] = {"title": "Café", "description": "Olá #promo"}
    estado = _correr({"client_name": "c", "video_path": video}, _fornecedor(texto=_json(ruim)))
    assert estado["error"]
    assert "Olá #promo" not in estado["error"]
    assert estado["final_description"] is None


def test_exemplos_e_publico_vao_para_o_prompt(video):
    fornecedor = _fornecedor()
    exemplo = "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma."
    _correr({
        "client_name": "c", "video_path": video,
        "audience": "público geral",
        "caption_examples": [exemplo],
    }, fornecedor)
    prompt = _prompt_escrita(fornecedor)
    assert "Público: público geral" in prompt
    assert "Legendas aprovadas deste cliente" in prompt
    assert exemplo in prompt
    assert "Nenhum cliente leva CTA" in prompt
    assert "não copia o título no ecrã" in prompt


def test_cenarios_conhecidos_vao_para_o_prompt(video, db_isolada):
    db_isolada.mark_caption_drafted("v0", "t", None, None, client_name="c", scenario="carro", post_kind="principal")
    fornecedor = _fornecedor()
    _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert "carro" in fornecedor.gerar_json.call_args.kwargs["instrucoes"]
    assert "carro" in _prompt_escrita(fornecedor)


def test_legenda_ma_do_nelson_e_rejeitada_por_repetir_facto(video):
    # A legenda má cita a sucupira, que está nos factos concretos da extração.
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_MA_NELSON, titulo="Visita a uma moradia")),
        extracao=EXTRACAO_NELSON,
        texto_reescrita=_json(_saida_com(LEGENDA_MA_NELSON, titulo="Visita a uma moradia")),
    )
    estado = _correr({"client_name": "Nelson Galhofo", "video_path": video}, fornecedor)
    assert estado["error"]
    assert LEGENDA_MA_NELSON not in estado["error"]
    assert "sucupira" not in estado["error"]


def test_legenda_ma_do_diogo_e_rejeitada_pela_revisao(video):
    # A paráfrase do Diogo não cita um facto concreto; a revisão rejeita-a.
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_MA_DIOGO, titulo="O valor não é um único número")),
        extracao=EXTRACAO_DIOGO,
        revisao=REVISAO_NAO,
        revisao_final=REVISAO_NAO,
        texto_reescrita=_json(_saida_com(LEGENDA_MA_DIOGO, titulo="O valor não é um único número")),
    )
    estado = _correr({"client_name": "Diogo Calixto", "video_path": video}, fornecedor)
    assert estado["error"]
    assert "Revisão" in estado["error"]
    assert LEGENDA_MA_DIOGO not in estado["error"]


def test_reescritas_do_central_passam_com_ia_simulada(video):
    for legenda, extracao, titulo in (
        (REESCRITA_DIOGO, EXTRACAO_DIOGO, "O valor não é um único número"),
        (REESCRITA_NELSON, EXTRACAO_NELSON, "Casas que se percebem ao vivo"),
    ):
        estado = _correr(
            {"client_name": "c", "video_path": video},
            _fornecedor(texto=_json(_saida_com(legenda, titulo=titulo)), extracao=extracao),
        )
        assert estado.get("error") is None
        assert estado["content_package"]["captions"]["instagram"] == legenda


def test_revisao_rejeita_e_reescrita_boa_passa(video):
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_MA_DIOGO, titulo="O valor não é um único número")),
        extracao=EXTRACAO_DIOGO,
        revisao=REVISAO_NAO,
        texto_reescrita=_json(_saida_com(REESCRITA_DIOGO, titulo="O valor não é um único número")),
    )
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert estado.get("error") is None
    assert estado["content_package"]["captions"]["instagram"] == REESCRITA_DIOGO
    # Extração + escrita + revisão + reescrita + segunda revisão
    assert fornecedor.gerar_json.call_count == 1
    assert fornecedor.gerar_json_texto.call_count == 4
