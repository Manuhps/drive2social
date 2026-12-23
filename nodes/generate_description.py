import logging
import os
import time

from google.genai import types  # Necessário para configurar o system_instruction

from agent.graph import AgentState
from config.settings import GEMINI_POLL_TIMEOUT_SEC, gemini_client
from utils.retry import executar_com_retry

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 2
MODELO = "gemini-3.1-flash-lite"


def _system_prompt(client_name: str, prompt_context: str | None) -> str:
    """Instruções de sistema: personalidade, regras e contexto opcional do cliente."""
    prompt = f"""
    És um Especialista em Redes Sociais e Copywriter de Alta Conversão para o cliente "{client_name}".
    A tua única fonte de verdade é o vídeo fornecido.

    Regras OBRIGATÓRIAS:
    1. Descreve de forma natural, profissional e cativante o que está a acontecer no vídeo (visual e áudio).
    2. NUNCA inventes produtos, marcas, promoções ou contextos que não estejam explícitos no ecrã.
    3. NUNCA adiciones Hashtags (#). A descrição não deve conter nenhuma hashtag.
    4. Usa emojis de forma inteligente e orgânica para tornar o texto leve.
    5. O texto deve ter no máximo 3 frases.
    6. Escreve diretamente a descrição final sem introduções (ex: não escrevas "Aqui está a descrição:").
    7. Nunca começar a descriçao com a primeira fala ou frase do video.
    """
    if prompt_context:
        # Contexto definido em config/clients.json (tom, produto, público)
        prompt += f"\n    Contexto do cliente: {prompt_context}\n"
    return prompt


def generate_description_node(state: AgentState) -> dict:
    client_name = state.get("client_name") or "Desconhecido"
    video_id = state.get("video_file_id")
    contexto = {"client": client_name, "video_id": video_id, "stage": "generate"}

    # Se um nó anterior falhou, não gastar chamadas à API
    if state.get("error"):
        return {}

    video_path = state.get("video_path")

    if video_path == "SKIP_NO_NEW_VIDEOS":
        logger.info("Sem vídeo novo; geração de descrição saltada", extra=contexto)
        return {"final_description": "SKIP_NO_NEW_VIDEOS"}

    if not video_path or not os.path.exists(video_path):
        return {"error": f"O ficheiro '{video_path}' não foi encontrado localmente.", "final_description": None}

    if not gemini_client:
        return {"error": "Cliente Gemini não foi inicializado (verifica a GEMINI_API_KEY no .env).",
                "final_description": None}

    logger.info("A analisar o vídeo com o Gemini", extra=contexto)
    video_file = None
    try:
        video_file = executar_com_retry(gemini_client.files.upload, file=video_path,
                                        operacao="gemini_upload", contexto=contexto)

        # Aguardar o processamento no backend da Google, com limite de tempo
        # para a thread nunca ficar pendurada para sempre
        prazo = time.monotonic() + GEMINI_POLL_TIMEOUT_SEC
        while video_file.state.name == "PROCESSING":
            if time.monotonic() >= prazo:
                return {"error": f"Tempo limite de {GEMINI_POLL_TIMEOUT_SEC}s excedido à espera do processamento do vídeo no Gemini.",
                        "final_description": None}
            time.sleep(POLL_INTERVAL_SECONDS)
            video_file = executar_com_retry(gemini_client.files.get, name=video_file.name,
                                            operacao="gemini_poll", contexto=contexto)

        if video_file.state.name == "FAILED":
            return {"error": "Falha no processamento do vídeo pela API do Gemini.", "final_description": None}

        # Geração com retries e backoff exponencial em falhas transitórias (429, 5xx, rede)
        try:
            response = executar_com_retry(
                gemini_client.models.generate_content,
                model=MODELO,
                contents=[video_file, "Cria a descrição para publicação baseada no vídeo."],
                config=types.GenerateContentConfig(
                    system_instruction=_system_prompt(client_name, state.get("prompt_context")),
                    temperature=0.7,
                ),
                operacao="gemini_generate",
                contexto=contexto,
            )
        except Exception as e:
            return {"error": f"Servidor Gemini indisponível ou pedido rejeitado: {e}", "final_description": None}

        texto = (response.text or "").strip()
        if not texto:
            return {"error": "O Gemini devolveu uma descrição vazia.", "final_description": None}

        logger.info("Descrição gerada", extra=contexto)
        return {"final_description": texto}
    except Exception as e:
        return {"error": f"Erro inesperado na geração da descrição: {e}", "final_description": None}
    finally:
        # Apagar sempre o ficheiro remoto no Gemini, mesmo em caso de erro ou timeout
        if video_file is not None:
            try:
                gemini_client.files.delete(name=video_file.name)
            except Exception:
                logger.debug("Não foi possível apagar o ficheiro remoto no Gemini", extra=contexto)
