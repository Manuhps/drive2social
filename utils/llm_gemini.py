"""
Fornecedor Gemini: upload do vídeo, polling com timeout e geração de JSON estruturado.

Mantém o comportamento anterior do nó generate_description, incluindo o apagar
do ficheiro remoto mesmo quando a geração falha.
"""
from __future__ import annotations

import logging
import threading
import time

from google import genai
from google.genai import types

from config.settings import GEMINI_HTTP_TIMEOUT_SEC, GEMINI_POLL_TIMEOUT_SEC
from utils.retry import executar_com_retry

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 2

# Cliente partilhado entre threads. Criado só quando o Gemini é o fornecedor ativo.
_cliente_lock = threading.Lock()
gemini_client = None
_chave_cliente = None


def obter_cliente_gemini(api_key: str):
    """Devolve o cliente Gemini, criando-o uma vez com timeout HTTP definido."""
    global gemini_client, _chave_cliente
    with _cliente_lock:
        if gemini_client is not None and _chave_cliente == api_key:
            return gemini_client
        try:
            gemini_client = genai.Client(
                api_key=api_key,
                # O SDK mede o timeout em milissegundos.
                http_options=types.HttpOptions(timeout=GEMINI_HTTP_TIMEOUT_SEC * 1000),
            )
            _chave_cliente = api_key
        except Exception as e:
            gemini_client = None
            _chave_cliente = None
            # Só o tipo e a mensagem; a chave nunca é registada.
            logger.warning("Não foi possível inicializar o cliente Gemini: %s", e)
            raise
        return gemini_client


class FornecedorGemini:
    """Envia o MP4 pela Files API do Gemini e pede JSON com o schema do projeto."""

    nome = "gemini"

    def __init__(self, api_key: str, modelo: str, cliente=None):
        self.modelo = modelo
        self._api_key = api_key
        # Os testes injetam um cliente falso; em execução usa-se o cliente real.
        self._cliente = cliente

    def _obter_cliente(self):
        if self._cliente is not None:
            return self._cliente
        cliente = obter_cliente_gemini(self._api_key)
        if not cliente:
            raise RuntimeError("Cliente Gemini não foi inicializado (verifica a GEMINI_API_KEY no .env).")
        return cliente

    def gerar_json(
        self,
        *,
        video_path: str,
        instrucoes: str,
        pedido: str,
        schema: dict,
        contexto: dict,
    ) -> str:
        cliente = self._obter_cliente()
        video_file = None
        try:
            video_file = executar_com_retry(
                cliente.files.upload, file=video_path,
                operacao="gemini_upload", contexto=contexto,
            )

            # Esperar o processamento no backend da Google, com limite de tempo
            prazo = time.monotonic() + GEMINI_POLL_TIMEOUT_SEC
            while video_file.state.name == "PROCESSING":
                if time.monotonic() >= prazo:
                    raise TimeoutError(
                        f"Tempo limite de {GEMINI_POLL_TIMEOUT_SEC}s excedido à espera do processamento do vídeo no Gemini."
                    )
                time.sleep(POLL_INTERVAL_SECONDS)
                video_file = executar_com_retry(
                    cliente.files.get, name=video_file.name,
                    operacao="gemini_poll", contexto=contexto,
                )

            if video_file.state.name == "FAILED":
                raise RuntimeError("Falha no processamento do vídeo pela API do Gemini.")

            response = executar_com_retry(
                cliente.models.generate_content,
                model=self.modelo,
                contents=[video_file, pedido],
                config=types.GenerateContentConfig(
                    system_instruction=instrucoes,
                    temperature=0.7,
                    # JSON estruturado; response_json_schema existe desde google-genai 1.22.0.
                    # Os limites de caracteres não vão no schema: o Gemini ignora-os.
                    response_mime_type="application/json",
                    response_json_schema=schema,
                ),
                operacao="gemini_generate",
                contexto=contexto,
            )
            return (response.text or "").strip()
        finally:
            # Apagar sempre o ficheiro remoto, mesmo em caso de erro ou timeout
            if video_file is not None:
                try:
                    cliente.files.delete(name=video_file.name)
                except Exception:
                    logger.debug("Não foi possível apagar o ficheiro remoto no Gemini", extra=contexto)

    def gerar_json_texto(
        self,
        *,
        instrucoes: str,
        pedido: str,
        schema: dict,
        contexto: dict,
    ) -> str:
        """Gera JSON sem vídeo: a escrita e a revisão não voltam a fazer upload."""
        cliente = self._obter_cliente()
        response = executar_com_retry(
            cliente.models.generate_content,
            model=self.modelo,
            contents=[pedido],
            config=types.GenerateContentConfig(
                system_instruction=instrucoes,
                temperature=0.7,
                response_mime_type="application/json",
                response_json_schema=schema,
            ),
            operacao="gemini_generate_texto",
            contexto=contexto,
        )
        return (response.text or "").strip()
