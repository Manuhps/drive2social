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


@pytest.fixture
def video(tmp_path):
    caminho = tmp_path / "v.mp4"
    caminho.write_bytes(b"x")
    return str(caminho)


def _json(dados=None):
    return json.dumps(dados or SAIDA_OK, ensure_ascii=False)


_SEM_TEXTO = object()


def _fornecedor(texto=_SEM_TEXTO):
    """Fornecedor falso: o nó já não fala diretamente com o Gemini."""
    fornecedor = mock.MagicMock()
    fornecedor.nome = "gemini"
    fornecedor.modelo = "gemini-3.1-flash-lite"
    # None é um valor de teste (resposta vazia); só o sentinela usa o JSON por defeito.
    fornecedor.gerar_json.return_value = _json() if texto is _SEM_TEXTO else texto
    return fornecedor


def _correr(estado, fornecedor):
    with mock.patch.object(G, "obter_fornecedor", return_value=fornecedor):
        return G.generate_description_node(estado)


def test_nao_chama_api_se_ja_houver_erro(video):
    fornecedor = _fornecedor()
    with mock.patch.object(G, "obter_fornecedor", return_value=fornecedor) as obter:
        assert G.generate_description_node({"video_path": video, "error": "falhou antes"}) == {}
    obter.assert_not_called()
    fornecedor.gerar_json.assert_not_called()


def test_sucesso_devolve_descricao(video):
    # O apagar do ficheiro remoto passou a ser responsabilidade do fornecedor Gemini.
    fornecedor = _fornecedor(texto="  " + _json() + "  ")
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert "error" not in estado
    assert set(estado) == {"final_description", "content_package", "scenario", "post_kind"}
    assert estado["scenario"] == "escritorio"
    assert estado["post_kind"] == "principal"
    assert estado["content_package"]["captions"]["instagram"] == LEGENDA
    assert "Instagram" in estado["final_description"]
    assert LEGENDA in estado["final_description"]
    fornecedor.gerar_json.assert_called_once()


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
    prompt = fornecedor.gerar_json.call_args.kwargs["instrucoes"]
    # O texto do cliente tem de aparecer no bloco do título, não só algures no prompt.
    assert "Contexto do cliente:\nCliente: c\nLoja de café" in prompt


@pytest.mark.parametrize("texto", ["", "   ", None])
def test_resposta_vazia_define_error(video, texto):
    estado = _correr({"client_name": "c", "video_path": video}, _fornecedor(texto=texto))
    assert "vazia" in estado["error"]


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
    kwargs = fornecedor.gerar_json.call_args.kwargs
    prompt = kwargs["instrucoes"]
    assert "És responsável por escrever as legendas" in prompt
    assert "Nunca te baseies no nome do ficheiro" in prompt
    schema = kwargs["schema"]
    assert schema["required"] == ["scenario", "captions"]
    assert set(schema["properties"]["captions"]["required"]) == {"instagram", "facebook", "tiktok", "youtube_shorts"}


def test_contexto_com_chavetas_nao_parte_o_template(video):
    fornecedor = _fornecedor()
    contexto = 'Tom {informal} e preço {baixo}'
    _correr({"client_name": "c", "video_path": video, "prompt_context": contexto}, fornecedor)
    prompt = fornecedor.gerar_json.call_args.kwargs["instrucoes"]
    assert contexto in prompt
    assert "{contexto_cliente}" not in prompt


def test_prompt_diz_hashtags_e_emojis_proibidos_por_defeito(video):
    fornecedor = _fornecedor()
    _correr({
        "client_name": "c", "video_path": video,
        "prompt_context": "Podes usar hashtags e emojis à vontade.",
    }, fornecedor)
    prompt = fornecedor.gerar_json.call_args.kwargs["instrucoes"]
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
    prompt = fornecedor.gerar_json.call_args.kwargs["instrucoes"]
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
    schema = fornecedor.gerar_json.call_args.kwargs["schema"]
    assert schema["properties"]["captions"]["required"] == ["instagram", "tiktok"]
    assert "facebook" not in schema["properties"]["captions"]["properties"]
    assert set(estado["content_package"]["captions"]) == {"instagram", "tiktok"}


def test_tipo_teste_chega_ao_prompt(video):
    fornecedor = _fornecedor()
    estado = _correr({"client_name": "c", "video_path": video, "post_kind": "teste"}, fornecedor)
    assert "Tipo de publicação: teste" in fornecedor.gerar_json.call_args.kwargs["instrucoes"]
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
    prompt = fornecedor.gerar_json.call_args.kwargs["instrucoes"]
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
