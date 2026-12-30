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
REVISAO_OK = {
    "aceite": True, "motivo": "", "tese_video": "origem do café",
    "tese_legenda": "escolher com calma", "mesma_tese": False, "tom_brochura": False,
}
REVISAO_NAO = {
    "aceite": False, "motivo": "parafraseia o video", "tese_video": "método da loja",
    "tese_legenda": "método da loja", "mesma_tese": True, "tom_brochura": False,
}

# Legendas inventadas. Não usam clientes nem vídeos reais.
LEGENDA_PARAFRASE = (
    "A forma como a loja prepara a prova de café resume o ritual da manhã. "
    "Quando o cliente vê o método em várias etapas, o preço deixa de ser o único critério."
)
LEGENDA_COM_MATERIAL = (
    "A escolha de madeira de carvalho muda o aspeto da sala de provas. "
    "Esse material aparece no balcão e nas prateleiras junto à montra."
)
LEGENDA_BROCHURA = (
    "A perceção de valor de um café de especialidade altera-se com o entendimento profundo da origem. "
    "Focar na análise detalhada cria uma base de confiança que ultrapassa o preço."
)
REESCRITA_BOA = (
    "Para quem compra café em grão, comparar só o preço deixa de fora a data de torra. "
    "Pedir essa data ajuda a perceber o que se leva para casa."
)
EXTRACAO_LOJA = {
    "scenario": "pessoa sentada a falar",
    "transcript_short": "Explica o método de prova da loja.",
    "spoken_claims": ["o método tem várias etapas", "o preço não é o único critério"],
    "concrete_facts": ["prova em várias etapas"],
    "on_screen_text": ["Como provamos o café"],
}
EXTRACAO_SALA = {
    "scenario": "visita a uma sala de provas",
    "transcript_short": "Mostra o balcão e as prateleiras.",
    "spoken_claims": ["descreve a sala"],
    "concrete_facts": ["carvalho", "prateleiras"],
    "on_screen_text": ["balcão de carvalho"],
}


@pytest.fixture
def video(tmp_path):
    caminho = tmp_path / "v.mp4"
    caminho.write_bytes(b"x")
    return str(caminho)


@pytest.fixture(autouse=True)
def outputs_temporarios(tmp_path, monkeypatch):
    """Os rascunhos rejeitados não podem ir para o outputs/ do repositório."""
    monkeypatch.setattr(G, "_OUTPUTS", str(tmp_path / "outputs"))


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
    assert estado["scenario"] == "Escritório"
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
    assert "vazia" in estado["error"]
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
    assert "Não peças o vídeo nem te bases no nome do ficheiro" in prompt
    assert "Analisa o vídeo anexado" not in prompt
    assert "português de Portugal" in fornecedor.gerar_json.call_args.kwargs["instrucoes"]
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


def test_legenda_com_material_e_rejeitada_e_diz_o_fragmento(video, tmp_path, monkeypatch):
    # O material concreto continua a ser rejeitado, e o fragmento aparece no erro.
    monkeypatch.setattr(G, "_OUTPUTS", str(tmp_path / "outputs"))
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_COM_MATERIAL, titulo="Sala de provas")),
        extracao=EXTRACAO_SALA,
        texto_reescrita=_json(_saida_com(LEGENDA_COM_MATERIAL, titulo="Sala de provas")),
    )
    estado = _correr({
        "client_name": "loja", "video_path": video, "original_filename": "clip.mp4",
    }, fornecedor)
    assert estado["error"]
    assert "carvalho" in estado["error"]
    assert LEGENDA_COM_MATERIAL not in estado["error"]
    rejeitadas = tmp_path / "outputs" / "loja" / "clip_rejeitadas.json"
    assert rejeitadas.exists()
    texto_ficheiro = rejeitadas.read_text(encoding="utf-8")
    assert "carvalho" in texto_ficheiro
    assert LEGENDA_COM_MATERIAL in texto_ficheiro
    assert "Sala de provas" in texto_ficheiro


def test_palavra_comum_solta_nao_rejeita_a_legenda(video):
    # «licenciamento.» sozinho não pode fazer falhar uma legenda que usa a palavra comum.
    extracao = dict(EXTRACAO_OK)
    extracao["on_screen_text"] = ["licenciamento."]
    legenda = "Antes de avançar, convém ler o licenciamento com calma. Vale a pena pedir o documento em papel."
    estado = _correr(
        {"client_name": "c", "video_path": video},
        _fornecedor(texto=_json(_saida_com(legenda, titulo="Documentos da obra")), extracao=extracao),
    )
    assert estado.get("error") is None


def test_parafrase_inventada_e_rejeitada_pela_revisao(video):
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_PARAFRASE, titulo="Como provar o café")),
        extracao=EXTRACAO_LOJA,
        revisao=REVISAO_NAO,
        revisao_final=REVISAO_NAO,
        texto_reescrita=_json(_saida_com(LEGENDA_PARAFRASE, titulo="Como provar o café")),
    )
    estado = _correr({"client_name": "loja", "video_path": video}, fornecedor)
    assert estado["error"]
    assert "Revisão" in estado["error"]
    assert LEGENDA_PARAFRASE not in estado["error"]


def test_tom_de_brochura_e_rejeitado_na_validacao(video):
    estado = _correr(
        {"client_name": "c", "video_path": video},
        _fornecedor(texto=_json(_saida_com(LEGENDA_BROCHURA, titulo="Café com calma"))),
    )
    assert estado["error"]
    assert "brochura" in estado["error"]
    assert LEGENDA_BROCHURA not in estado["error"]


def test_reescrita_neutra_passa_com_ia_simulada(video):
    estado = _correr(
        {"client_name": "c", "video_path": video},
        _fornecedor(texto=_json(_saida_com(REESCRITA_BOA, titulo="A data de torra importa")), extracao=EXTRACAO_LOJA),
    )
    assert estado.get("error") is None
    assert estado["content_package"]["captions"]["instagram"] == REESCRITA_BOA


def test_revisao_rejeita_e_reescrita_boa_passa(video):
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_PARAFRASE, titulo="Como provar o café")),
        extracao=EXTRACAO_LOJA,
        revisao=REVISAO_NAO,
        texto_reescrita=_json(_saida_com(REESCRITA_BOA, titulo="A data de torra importa")),
    )
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert estado.get("error") is None
    assert estado["content_package"]["captions"]["instagram"] == REESCRITA_BOA
    # Extração + escrita + revisão + reescrita + segunda revisão
    assert fornecedor.gerar_json.call_count == 1
    assert fornecedor.gerar_json_texto.call_count == 4


def test_revisao_final_guarda_rascunho_rejeitado(video, tmp_path):
    fornecedor = _fornecedor(
        texto=_json(_saida_com(LEGENDA_PARAFRASE, titulo="Como provar o café")),
        extracao=EXTRACAO_LOJA,
        revisao=REVISAO_NAO,
        revisao_final=REVISAO_NAO,
        texto_reescrita=_json(_saida_com(LEGENDA_PARAFRASE, titulo="Como provar o café")),
    )
    estado = _correr({
        "client_name": "loja", "video_path": video, "original_filename": "clip.mp4",
    }, fornecedor)
    assert estado["error"]
    assert estado["final_description"] is None
    assert estado["rascunho_rejeitado"] is True
    pacote = estado["content_package"]
    assert pacote["estado"] == "rascunho_rejeitado"
    assert pacote["captions"]["instagram"] == LEGENDA_PARAFRASE
    assert pacote["revisao"]["mesma_tese"] is True
    rascunho = tmp_path / "outputs" / "loja" / "clip_rascunho_rejeitado.json"
    assert rascunho.exists()
    rejeitadas = json.loads((tmp_path / "outputs" / "loja" / "clip_rejeitadas.json").read_text(encoding="utf-8"))
    assert rejeitadas[-1]["tentativas"][-1]["fase"] == "revisao final"
    assert rejeitadas[-1]["tentativas"][-1]["legenda"] == LEGENDA_PARAFRASE
    assert rejeitadas[-1]["tentativas"][-1]["titulo"] == "Como provar o café"


def test_ficheiro_de_rejeitadas_nao_apaga_execucao_anterior(video, tmp_path):
    estado_base = {"client_name": "loja", "video_path": video, "original_filename": "clip.mp4"}
    for _ in range(2):
        _correr(estado_base, _fornecedor(
            texto=_json(_saida_com(LEGENDA_COM_MATERIAL, titulo="Sala de provas")),
            extracao=EXTRACAO_SALA,
            texto_reescrita=_json(_saida_com(LEGENDA_COM_MATERIAL, titulo="Sala de provas")),
        ))
    historico = json.loads((tmp_path / "outputs" / "loja" / "clip_rejeitadas.json").read_text(encoding="utf-8"))
    assert len(historico) == 2
    assert historico[0]["quando"]
    assert historico[1]["tentativas"][0]["legenda"] == LEGENDA_COM_MATERIAL


def test_extracao_em_ingles_ou_com_gerundio_e_rejeitada(video):
    ma = dict(EXTRACAO_OK)
    ma["scenario"] = "a man showing a luxury house with a pool"
    fornecedor = _fornecedor(extracao=ma)
    # A segunda extração também vem má: gerar_json devolve sempre a mesma.
    estado = _correr({"client_name": "c", "video_path": video}, fornecedor)
    assert estado["error"]
    assert "Extração" in estado["error"]
    assert "luxury" not in estado["error"]

    # Gerúndio solto já não rejeita; só «está falando».
    solto = dict(EXTRACAO_OK)
    solto["scenario"] = "um homem falando para a camara"
    estado = _correr({"client_name": "c", "video_path": video}, _fornecedor(extracao=solto))
    assert estado.get("error") is None

    gerundio = dict(EXTRACAO_OK)
    gerundio["scenario"] = "um homem está falando para a camara"
    estado = _correr({"client_name": "c", "video_path": video}, _fornecedor(extracao=gerundio))
    assert estado["error"]
    assert "gerúndio" in estado["error"]
