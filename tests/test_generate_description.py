from unittest import mock

import pytest
from google.genai import errors as genai_errors

import nodes.generate_description as G
from utils.retry import MAX_TENTATIVAS


@pytest.fixture
def video(tmp_path):
    caminho = tmp_path / "v.mp4"
    caminho.write_bytes(b"x")
    return str(caminho)


def _cliente(estado_upload="ACTIVE", texto="Descrição gerada."):
    """Cliente Gemini falso: nada sai para a rede."""
    cliente = mock.MagicMock()
    cliente.files.upload.return_value.state.name = estado_upload
    cliente.files.upload.return_value.name = "files/remoto"
    cliente.models.generate_content.return_value.text = texto
    return cliente


def test_nao_chama_api_se_ja_houver_erro(video):
    cliente = _cliente()
    with mock.patch.object(G, "gemini_client", cliente):
        assert G.generate_description_node({"video_path": video, "error": "falhou antes"}) == {}
    cliente.files.upload.assert_not_called()


def test_sucesso_devolve_descricao_e_apaga_remoto(video):
    cliente = _cliente(texto="  Olá mundo  ")
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert estado == {"final_description": "Olá mundo"}
    cliente.files.delete.assert_called_once_with(name="files/remoto")


def test_retry_em_server_error_e_depois_sucesso(video):
    cliente = _cliente()
    resposta = mock.MagicMock(text="ok")
    cliente.models.generate_content.side_effect = [genai_errors.ServerError(503, {}), resposta]
    with mock.patch.object(G, "gemini_client", cliente):
        estado = G.generate_description_node({"client_name": "c", "video_path": video})
    assert estado == {"final_description": "ok"}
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
    assert "Contexto do cliente: Loja de café" in cfg.call_args.kwargs["system_instruction"]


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
