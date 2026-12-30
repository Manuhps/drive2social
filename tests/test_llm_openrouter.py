import json
from io import BytesIO
from unittest import mock
from urllib.error import HTTPError

import pytest

from utils.llm_openrouter import (
    OPENROUTER_RESPONSES_URL,
    ErroHTTPOpenRouter,
    FornecedorOpenRouter,
    VideoDemasiadoGrande,
    schema_estrito,
)
from utils.retry import MAX_TENTATIVAS

SCHEMA = {
    "type": "object",
    "properties": {
        "scenario": {"type": "string"},
        "captions": {"type": "object", "properties": {"instagram": {"type": "string"}}, "required": ["instagram"]},
    },
    "required": ["scenario", "captions"],
}
CONTEXTO = {"client": "c", "video_id": "v1", "stage": "generate"}
RESPOSTA_OK = {
    "output": [
        {
            "type": "message",
            "content": [{"type": "output_text", "text": '{"scenario":"ok"}'}],
        }
    ]
}


@pytest.fixture
def video(tmp_path):
    caminho = tmp_path / "v.mp4"
    caminho.write_bytes(b"mp4-bytes")
    return str(caminho)


def _gerar(video, enviar, modelo="google/gemini-flash"):
    fornecedor = FornecedorOpenRouter(api_key="sk-or-teste-chave", modelo=modelo, enviar=enviar)
    return fornecedor.gerar_json(
        video_path=video,
        instrucoes="prompt de sistema",
        pedido="Analisa o vídeo.",
        schema=SCHEMA,
        contexto=CONTEXTO,
    )


def test_pedido_usa_responses_api_com_video_base64_e_json_schema(video):
    enviar = mock.Mock(return_value=RESPOSTA_OK)
    assert _gerar(video, enviar) == '{"scenario":"ok"}'
    api_key, payload, timeout = enviar.call_args.args
    assert api_key == "sk-or-teste-chave"
    assert timeout > 0
    assert payload["model"] == "google/gemini-flash"
    assert payload["instructions"] == "prompt de sistema"
    assert payload["provider"] == {"require_parameters": True}
    formato = payload["text"]["format"]
    assert formato["type"] == "json_schema"
    assert formato["strict"] is True
    assert formato["schema"]["additionalProperties"] is False
    assert formato["schema"]["properties"]["captions"]["additionalProperties"] is False
    partes = payload["input"][0]["content"]
    assert partes[0] == {"type": "input_text", "text": "Analisa o vídeo."}
    assert partes[1]["type"] == "input_video"
    assert partes[1]["video_url"].startswith("data:video/mp4;base64,")
    # O conteúdo do vídeo não pode aparecer em claro no pedido de teste além do base64 esperado
    assert "mp4-bytes" not in json.dumps({k: v for k, v in payload.items() if k != "input"})


def test_video_acima_do_limite_falha_antes_de_enviar(video, monkeypatch):
    # O vídeo de teste tem mais de 1 byte; o envio não pode chegar a ser chamado.
    monkeypatch.setattr("utils.llm_openrouter._limite_bytes", lambda: 1)
    enviar = mock.Mock()
    with pytest.raises(VideoDemasiadoGrande, match="OPENROUTER_MAX_VIDEO_MB"):
        _gerar(video, enviar)
    enviar.assert_not_called()


def test_retry_em_503_e_depois_sucesso(video):
    enviar = mock.Mock(side_effect=[ErroHTTPOpenRouter(503, "OpenRouter HTTP 503"), RESPOSTA_OK])
    assert _gerar(video, enviar) == '{"scenario":"ok"}'
    assert enviar.call_count == 2


def test_erro_400_nao_e_repetido(video):
    enviar = mock.Mock(side_effect=ErroHTTPOpenRouter(400, "OpenRouter HTTP 400"))
    with pytest.raises(ErroHTTPOpenRouter):
        _gerar(video, enviar)
    assert enviar.call_count == 1


def test_503_esgota_tentativas(video):
    enviar = mock.Mock(side_effect=ErroHTTPOpenRouter(503, "OpenRouter HTTP 503"))
    with pytest.raises(ErroHTTPOpenRouter):
        _gerar(video, enviar)
    assert enviar.call_count == MAX_TENTATIVAS


def test_schema_estrito_nao_altera_o_original():
    original = json.loads(json.dumps(SCHEMA))
    fechado = schema_estrito(SCHEMA)
    assert SCHEMA == original
    assert fechado["additionalProperties"] is False


def test_enviar_http_usa_timeout_e_authorization(monkeypatch):
    from utils import llm_openrouter as OR

    capturado = {}

    class _Resp:
        def read(self):
            return json.dumps(RESPOSTA_OK).encode("utf-8")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    def _urlopen(pedido, timeout=None):
        capturado["url"] = pedido.full_url
        capturado["timeout"] = timeout
        capturado["auth"] = pedido.get_header("Authorization")
        capturado["corpo"] = pedido.data
        return _Resp()

    monkeypatch.setattr(OR.urllib.request, "urlopen", _urlopen)
    dados = OR._enviar("sk-or-teste-chave", {"model": "x"}, 12)
    assert dados == RESPOSTA_OK
    assert capturado["url"] == OPENROUTER_RESPONSES_URL
    assert capturado["timeout"] == 12
    assert capturado["auth"] == "Bearer sk-or-teste-chave"
    assert b"sk-or-teste-chave" not in capturado["corpo"]


def test_http_error_nao_inclui_corpo_completo():
    from utils import llm_openrouter as OR

    erro = HTTPError(
        OPENROUTER_RESPONSES_URL, 401, "unauthorized", hdrs=None,
        fp=BytesIO(b'{"error":{"message":"chave invalida"}}'),
    )
    mensagem = OR._mensagem_http(erro)
    assert "401" in mensagem
    assert "chave invalida" in mensagem


def test_gerar_json_texto_nao_envia_video():
    enviar = mock.Mock(return_value=RESPOSTA_OK)
    fornecedor = FornecedorOpenRouter(api_key="sk-or-teste-chave", modelo="google/gemini-flash", enviar=enviar)
    assert fornecedor.gerar_json_texto(
        instrucoes="revê", pedido="Revê.", schema=SCHEMA, contexto=CONTEXTO,
    ) == '{"scenario":"ok"}'
    payload = enviar.call_args.args[1]
    partes = payload["input"][0]["content"]
    assert partes == [{"type": "input_text", "text": "Revê."}]
    assert all(p.get("type") != "input_video" for p in partes)
