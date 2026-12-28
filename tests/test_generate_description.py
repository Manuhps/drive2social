import json
from unittest import mock

import pytest
from google.genai import errors as genai_errors

import nodes.generate_description as G
from utils.retry import MAX_TENTATIVAS

# JSON válido que os mocks do Gemini passam a devolver (antes era texto simples).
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


def _cliente(estado_upload="ACTIVE", texto=_SEM_TEXTO):
    """Cliente Gemini falso: nada sai para a rede."""
    cliente = mock.MagicMock()
    cliente.files.upload.return_value.state.name = estado_upload
    cliente.files.upload.return_value.name = "files/remoto"
    # None é um valor de teste (resposta vazia); só o sentinela usa o JSON por defeito.
    cliente.models.generate_content.return_value.text = _json() if texto is _SEM_TEXTO else texto
    return cliente


def test_nao_chama_api_se_ja_houver_erro(video):
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente):
        assert G.generate_description_node({"video_path": video, "error": "falhou antes"}) == {}
    cliente.files.upload.assert_not_called()


def test_sucesso_devolve_descricao_e_apaga_remoto(video):
    cliente = _cliente(texto="  " + _json() + "  ")
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert "error" not in estado
    assert set(estado) == {"final_description", "content_package", "scenario", "post_kind"}
    assert estado["scenario"] == "escritorio"
    assert estado["post_kind"] == "principal"
    assert estado["content_package"]["captions"]["instagram"] == LEGENDA
    assert "Instagram" in estado["final_description"]
    assert LEGENDA in estado["final_description"]
    cliente.files.delete.assert_called_once_with(name="files/remoto")


def test_retry_em_server_error_e_depois_sucesso(video):
    cliente = _cliente()
    resposta = mock.MagicMock(text=_json())
    cliente.models.generate_content.side_effect = [genai_errors.ServerError(503, {}), resposta]
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert "error" not in estado
    assert set(estado) == {"final_description", "content_package", "scenario", "post_kind"}
    assert estado["content_package"]["captions"]["instagram"] == LEGENDA
    assert cliente.models.generate_content.call_count == 2


def test_server_error_esgota_tentativas(video):
    cliente = _cliente()
    cliente.models.generate_content.side_effect = genai_errors.ServerError(503, {})
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert "indisponível" in estado["error"]
    assert estado["final_description"] is None
    assert cliente.models.generate_content.call_count == MAX_TENTATIVAS
    cliente.files.delete.assert_called_once()


def test_erro_400_nao_e_repetido(video):
    cliente = _cliente()
    cliente.models.generate_content.side_effect = genai_errors.ClientError(400, {})
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert estado["error"]
    assert cliente.models.generate_content.call_count == 1


def test_prompt_context_vai_para_o_prompt(video):
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        G.generate_description_node({"client_name": "c", "video_path": video, "prompt_context": "Loja de café"})
    prompt = cfg.call_args.kwargs["system_instruction"]
    # O texto do cliente tem de aparecer no bloco do título, não só algures no prompt.
    assert "Contexto do cliente:\nCliente: c\nLoja de café" in prompt


def test_timeout_no_polling(video):
    cliente = _cliente(estado_upload="PROCESSING")
    cliente.files.get.return_value.state.name = "PROCESSING"
    cliente.files.get.return_value.name = "files/remoto"
    with mock.patch.object(G, "gemini_client", cliente), \
         mock.patch.object(G, "GEMINI_POLL_TIMEOUT_SEC", 0.05), \
         mock.patch.object(G, "POLL_INTERVAL_SECONDS", 0.01):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert "Tempo limite" in estado["error"]
    cliente.models.generate_content.assert_not_called()
    cliente.files.delete.assert_called_once()


def test_processamento_falhado(video):
    cliente = _cliente(estado_upload="FAILED")
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert estado["error"] and estado["final_description"] is None


@pytest.mark.parametrize("texto", ["", "   ", None])
def test_resposta_vazia_define_error(video, texto):
    cliente = _cliente(texto=texto)
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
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
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        G.generate_description_node({"client_name": "c", "video_path": video})
    prompt = cfg.call_args.kwargs["system_instruction"]
    assert "És responsável por escrever as legendas" in prompt
    assert "Nunca te baseies no nome do ficheiro" in prompt
    assert cfg.call_args.kwargs["response_mime_type"] == "application/json"
    schema = cfg.call_args.kwargs["response_json_schema"]
    assert schema["required"] == ["scenario", "captions"]
    assert set(schema["properties"]["captions"]["required"]) == {"instagram", "facebook", "tiktok", "youtube_shorts"}


def test_contexto_com_chavetas_nao_parte_o_template(video):
    cliente = _cliente()
    contexto = 'Tom {informal} e preço {baixo}'
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        G.generate_description_node({"client_name": "c", "video_path": video, "prompt_context": contexto})
    prompt = cfg.call_args.kwargs["system_instruction"]
    assert contexto in prompt
    assert "{contexto_cliente}" not in prompt


def test_prompt_diz_hashtags_e_emojis_proibidos_por_defeito(video):
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        G.generate_description_node({
            "client_name": "c", "video_path": video,
            "prompt_context": "Podes usar hashtags e emojis à vontade.",
        })
    prompt = cfg.call_args.kwargs["system_instruction"]
    assert "As hashtags estão proibidas." in prompt
    assert "Os emojis estão proibidos." in prompt
    assert "As hashtags estão permitidas." not in prompt
    assert "Os emojis estão permitidos." not in prompt


def test_prompt_diz_hashtags_e_emojis_permitidos_quando_ligado(video):
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        G.generate_description_node({
            "client_name": "c", "video_path": video,
            "allow_hashtags": True, "allow_emojis": True,
        })
    prompt = cfg.call_args.kwargs["system_instruction"]
    assert "As hashtags estão permitidas." in prompt
    assert "Os emojis estão permitidos." in prompt
    assert "As hashtags estão proibidas." not in prompt
    assert "Os emojis estão proibidos." not in prompt


def test_schema_so_inclui_plataformas_ativas(video):
    cliente = _cliente(texto=_json({
        "scenario": "rua",
        "captions": {"instagram": LEGENDA, "tiktok": LEGENDA},
    }))
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        estado = G.generate_description_node({
            "client_name": "c", "video_path": video, "platforms": ["instagram", "tiktok"],
        })
    schema = cfg.call_args.kwargs["response_json_schema"]
    assert schema["properties"]["captions"]["required"] == ["instagram", "tiktok"]
    assert "facebook" not in schema["properties"]["captions"]["properties"]
    assert set(estado["content_package"]["captions"]) == {"instagram", "tiktok"}


def test_tipo_teste_chega_ao_prompt(video):
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        estado = G.generate_description_node({"client_name": "c", "video_path": video, "post_kind": "teste"})
    assert "Tipo de publicação: teste" in cfg.call_args.kwargs["system_instruction"]
    assert estado["post_kind"] == "teste"


def test_nota_legal_acrescentada_sem_alteracoes(video):
    cliente = _cliente()
    nota = "IVA incluído. Consulte as condições na loja."
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({
            "client_name": "c", "video_path": video, "legal_note": nota,
        })
    legendas = estado["content_package"]["captions"]
    assert legendas["instagram"].endswith(" " + nota)
    assert legendas["instagram"].startswith(LEGENDA)
    assert legendas["youtube_shorts"]["description"].endswith(" " + nota)
    assert legendas["youtube_shorts"]["title"] == "Café com calma"
    assert nota not in legendas["youtube_shorts"]["title"]


def test_nota_legal_nao_conta_para_frases_mas_conta_para_o_limite(video):
    # A legenda do Gemini tem 2 frases; a nota pode ter mais, e isso não deve falhar.
    nota = "Aviso um. Aviso dois. Aviso três. Aviso quatro."
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({
            "client_name": "c", "video_path": video, "legal_note": nota,
        })
    assert estado.get("error") is None
    assert estado["content_package"]["captions"]["instagram"].endswith(nota)

    # Se o total passar o limite do Instagram, a geração falha.
    nota_longa = "N" * 2200
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({
            "client_name": "c", "video_path": video, "legal_note": nota_longa,
        })
    assert estado["error"] and "instagram" in estado["error"]
    assert nota_longa not in estado["error"]
    assert LEGENDA not in estado["error"]


def test_validacao_falhada_nao_devolve_texto_da_legenda(video):
    ruim = dict(SAIDA_OK)
    ruim["captions"] = dict(SAIDA_OK["captions"])
    ruim["captions"]["instagram"] = "Olá #promo"
    cliente = _cliente(texto=_json(ruim))
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert estado["error"]
    assert "Olá #promo" not in estado["error"]
    assert estado["final_description"] is None


def test_cenarios_conhecidos_vao_para_o_prompt(video, db_isolada):
    db_isolada.mark_caption_drafted("v0", "t", None, None, client_name="c", scenario="carro", post_kind="principal")
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente), mock.patch.object(G.types, "GenerateContentConfig") as cfg:
        G.generate_description_node({"client_name": "c", "video_path": video})
    assert "carro" in cfg.call_args.kwargs["system_instruction"]
