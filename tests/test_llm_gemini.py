from unittest import mock

import pytest
from google.genai import errors as genai_errors

from utils.llm_gemini import FornecedorGemini
from utils.retry import MAX_TENTATIVAS

SCHEMA = {"type": "object", "properties": {"scenario": {"type": "string"}}, "required": ["scenario"]}
CONTEXTO = {"client": "c", "video_id": "v1", "stage": "generate"}


@pytest.fixture
def video(tmp_path):
    caminho = tmp_path / "v.mp4"
    caminho.write_bytes(b"x")
    return str(caminho)


def _cliente(estado_upload="ACTIVE", texto='{"scenario":"ok"}'):
    """Cliente Gemini falso: nada sai para a rede."""
    cliente = mock.MagicMock()
    cliente.files.upload.return_value.state.name = estado_upload
    cliente.files.upload.return_value.name = "files/remoto"
    cliente.models.generate_content.return_value.text = texto
    return cliente


def _gerar(cliente, video, modelo="gemini-3.1-flash-lite"):
    fornecedor = FornecedorGemini(api_key="chave-teste", modelo=modelo, cliente=cliente)
    return fornecedor.gerar_json(
        video_path=video,
        instrucoes="prompt de sistema",
        pedido="Analisa o vídeo.",
        schema=SCHEMA,
        contexto=CONTEXTO,
    )


def test_sucesso_devolve_texto_e_apaga_remoto(video):
    cliente = _cliente(texto="  {\"scenario\":\"ok\"}  ")
    assert _gerar(cliente, video) == '{"scenario":"ok"}'
    cliente.files.delete.assert_called_once_with(name="files/remoto")
    kwargs = cliente.models.generate_content.call_args.kwargs
    assert kwargs["model"] == "gemini-3.1-flash-lite"
    assert kwargs["config"].system_instruction == "prompt de sistema"
    assert kwargs["config"].response_mime_type == "application/json"
    assert kwargs["config"].response_json_schema == SCHEMA


def test_modelo_configurado_e_usado(video):
    cliente = _cliente()
    _gerar(cliente, video, modelo="gemini-outro")
    assert cliente.models.generate_content.call_args.kwargs["model"] == "gemini-outro"


def test_retry_em_server_error_e_depois_sucesso(video):
    cliente = _cliente()
    resposta = mock.MagicMock(text='{"scenario":"ok"}')
    cliente.models.generate_content.side_effect = [genai_errors.ServerError(503, {}), resposta]
    assert _gerar(cliente, video) == '{"scenario":"ok"}'
    assert cliente.models.generate_content.call_count == 2
    cliente.files.delete.assert_called_once()


def test_server_error_esgota_tentativas(video):
    cliente = _cliente()
    cliente.models.generate_content.side_effect = genai_errors.ServerError(503, {})
    with pytest.raises(genai_errors.ServerError):
        _gerar(cliente, video)
    assert cliente.models.generate_content.call_count == MAX_TENTATIVAS
    cliente.files.delete.assert_called_once()


def test_erro_400_nao_e_repetido(video):
    cliente = _cliente()
    cliente.models.generate_content.side_effect = genai_errors.ClientError(400, {})
    with pytest.raises(genai_errors.ClientError):
        _gerar(cliente, video)
    assert cliente.models.generate_content.call_count == 1
    cliente.files.delete.assert_called_once()


def test_timeout_no_polling(video):
    cliente = _cliente(estado_upload="PROCESSING")
    cliente.files.get.return_value.state.name = "PROCESSING"
    cliente.files.get.return_value.name = "files/remoto"
    with mock.patch("utils.llm_gemini.GEMINI_POLL_TIMEOUT_SEC", 0.05), \
         mock.patch("utils.llm_gemini.POLL_INTERVAL_SECONDS", 0.01):
        with pytest.raises(TimeoutError, match="Tempo limite"):
            _gerar(cliente, video)
    cliente.models.generate_content.assert_not_called()
    cliente.files.delete.assert_called_once()


def test_processamento_falhado(video):
    cliente = _cliente(estado_upload="FAILED")
    with pytest.raises(RuntimeError, match="Falha no processamento"):
        _gerar(cliente, video)
    cliente.models.generate_content.assert_not_called()
    cliente.files.delete.assert_called_once()


def test_gerar_json_texto_nao_faz_upload_do_video():
    cliente = _cliente(texto='{"aceite":true}')
    fornecedor = FornecedorGemini(api_key="chave-teste", modelo="gemini-3.1-flash-lite", cliente=cliente)
    texto = fornecedor.gerar_json_texto(
        instrucoes="revê", pedido="Revê.", schema=SCHEMA, contexto=CONTEXTO,
    )
    assert texto == '{"aceite":true}'
    cliente.files.upload.assert_not_called()
    cliente.files.delete.assert_not_called()
    kwargs = cliente.models.generate_content.call_args.kwargs
    assert kwargs["contents"] == ["Revê."]
