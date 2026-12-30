"""
Fornecedor OpenRouter: envia o vídeo local em base64 pela Responses API.

Documentação usada:
- vídeo local: https://openrouter.ai/docs/features/multimodal/videos
- visão multimodal: https://openrouter.ai/docs/guides/overview/multimodal/overview
- JSON estruturado: text.format com type=json_schema na Responses API

O limite de tamanho do vídeo é uma escolha do projeto: a documentação oficial
não publica um máximo global. O vídeo segue no pedido, por isso falhamos antes
de enviar um ficheiro acima do limite.
"""
from __future__ import annotations

import base64
import json
import logging
import os
import urllib.error
import urllib.request
from copy import deepcopy

from config.settings import OPENROUTER_MAX_VIDEO_MB, OPENROUTER_TIMEOUT_SEC
from utils.retry import executar_com_retry

logger = logging.getLogger(__name__)

OPENROUTER_RESPONSES_URL = "https://openrouter.ai/api/v1/responses"
# Nome do schema pedido à API. Não altera o formato validado em utils/content.py.
NOME_SCHEMA = "legendas_drive2social"


class ErroHTTPOpenRouter(Exception):
    """Erro HTTP do OpenRouter. O código fica em status_code para os retries."""

    def __init__(self, status_code: int, mensagem: str):
        super().__init__(mensagem)
        self.status_code = status_code


class VideoDemasiadoGrande(ValueError):
    """O MP4 excede o limite configurado e não é enviado."""


def schema_estrito(schema: dict) -> dict:
    """
    Copia o schema do projeto e acrescenta additionalProperties=false nos objetos.
    O modo strict do OpenRouter pede isto; a validação rigorosa continua em Python.
    """
    copia = deepcopy(schema)

    def _fechar(no):
        if not isinstance(no, dict):
            return
        if no.get("type") == "object":
            no.setdefault("additionalProperties", False)
            for filho in (no.get("properties") or {}).values():
                _fechar(filho)
        if no.get("type") == "array" and isinstance(no.get("items"), dict):
            _fechar(no["items"])

    _fechar(copia)
    return copia


def _limite_bytes() -> int:
    """Converte o limite em MB para bytes. O valor por defeito é uma escolha do projeto."""
    return OPENROUTER_MAX_VIDEO_MB * 1024 * 1024


def _mensagem_http(erro: urllib.error.HTTPError) -> str:
    """Extrai uma mensagem curta do corpo de erro, sem incluir o vídeo nem as legendas."""
    detalhe = ""
    try:
        bruto = erro.read().decode("utf-8", errors="replace")
        dados = json.loads(bruto) if bruto else {}
        if isinstance(dados, dict):
            bloco = dados.get("error")
            if isinstance(bloco, dict):
                detalhe = str(bloco.get("message") or "")
            elif isinstance(bloco, str):
                detalhe = bloco
    except Exception:
        detalhe = ""
    detalhe = detalhe.strip().replace("\n", " ")[:200]
    if detalhe:
        return f"OpenRouter HTTP {erro.code}: {detalhe}"
    return f"OpenRouter HTTP {erro.code}"


def _extrair_texto(dados: dict) -> str:
    """Lê o output_text da Responses API. Não regista o conteúdo da resposta."""
    if not isinstance(dados, dict):
        return ""
    if dados.get("error"):
        erro = dados["error"]
        mensagem = erro.get("message") if isinstance(erro, dict) else str(erro)
        raise RuntimeError(f"OpenRouter devolveu um erro: {mensagem}")
    for item in reversed(dados.get("output") or []):
        if not isinstance(item, dict) or item.get("type") != "message":
            continue
        for parte in item.get("content") or []:
            if isinstance(parte, dict) and parte.get("type") == "output_text":
                return (parte.get("text") or "").strip()
    # Algumas respostas trazem o texto no campo de conveniência output_text
    texto = dados.get("output_text")
    return texto.strip() if isinstance(texto, str) else ""


def _enviar(api_key: str, payload: dict, timeout: int) -> dict:
    """POST JSON para a Responses API. A chave vai só no cabeçalho Authorization."""
    corpo = json.dumps(payload).encode("utf-8")
    pedido = urllib.request.Request(
        OPENROUTER_RESPONSES_URL,
        data=corpo,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
    )
    try:
        with urllib.request.urlopen(pedido, timeout=timeout) as resposta:
            bruto = resposta.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        raise ErroHTTPOpenRouter(e.code, _mensagem_http(e)) from e
    except TimeoutError:
        raise
    except urllib.error.URLError as e:
        if isinstance(e.reason, TimeoutError):
            raise TimeoutError(f"Tempo limite de {timeout}s excedido no pedido ao OpenRouter.") from e
        raise ConnectionError(f"Falha de rede ao contactar o OpenRouter: {e.reason}") from e
    try:
        dados = json.loads(bruto)
    except json.JSONDecodeError as e:
        raise RuntimeError("O OpenRouter não devolveu JSON válido.") from e
    if not isinstance(dados, dict):
        raise RuntimeError("O OpenRouter não devolveu um objeto JSON.")
    return dados


class FornecedorOpenRouter:
    """Codifica o MP4 local e pede JSON estruturado a um modelo com entrada de vídeo."""

    nome = "openrouter"

    def __init__(self, api_key: str, modelo: str, enviar=None):
        self.modelo = modelo
        self._api_key = api_key
        # Os testes injetam um envio falso; em execução usa-se urllib.
        self._enviar = enviar or _enviar

    def gerar_json(
        self,
        *,
        video_path: str,
        instrucoes: str,
        pedido: str,
        schema: dict,
        contexto: dict,
    ) -> str:
        tamanho = os.path.getsize(video_path)
        limite = _limite_bytes()
        if tamanho > limite:
            raise VideoDemasiadoGrande(
                f"O vídeo tem {tamanho} bytes e excede o limite de {OPENROUTER_MAX_VIDEO_MB} MB "
                f"({limite} bytes) definido em OPENROUTER_MAX_VIDEO_MB. "
                "Este limite é uma escolha do projeto, não um máximo oficial do OpenRouter."
            )

        # Documentação oficial: ficheiros locais vão como data URL base64.
        with open(video_path, "rb") as f:
            data_url = "data:video/mp4;base64," + base64.b64encode(f.read()).decode("ascii")

        payload = {
            "model": self.modelo,
            "instructions": instrucoes,
            "input": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_text", "text": pedido},
                        {"type": "input_video", "video_url": data_url},
                    ],
                }
            ],
            "temperature": 0.7,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": NOME_SCHEMA,
                    "strict": True,
                    "schema": schema_estrito(schema),
                }
            },
            # Só encaminhar para endpoints que suportem os parâmetros pedidos, incluindo json_schema.
            "provider": {"require_parameters": True},
            "stream": False,
        }

        def _chamar():
            return self._enviar(self._api_key, payload, OPENROUTER_TIMEOUT_SEC)

        dados = executar_com_retry(_chamar, operacao="openrouter_generate", contexto=contexto)
        return _extrair_texto(dados)

    def gerar_json_texto(
        self,
        *,
        instrucoes: str,
        pedido: str,
        schema: dict,
        contexto: dict,
    ) -> str:
        """Pedido só de texto: não lê nem envia o MP4 outra vez."""
        payload = {
            "model": self.modelo,
            "instructions": instrucoes,
            "input": [
                {
                    "role": "user",
                    "content": [{"type": "input_text", "text": pedido}],
                }
            ],
            "temperature": 0.7,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": NOME_SCHEMA,
                    "strict": True,
                    "schema": schema_estrito(schema),
                }
            },
            "provider": {"require_parameters": True},
            "stream": False,
        }

        def _chamar():
            return self._enviar(self._api_key, payload, OPENROUTER_TIMEOUT_SEC)

        dados = executar_com_retry(_chamar, operacao="openrouter_generate_texto", contexto=contexto)
        return _extrair_texto(dados)
