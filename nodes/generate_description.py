import os
import time

from google.genai import errors as genai_errors
from google.genai import types  # Necessário para configurar o system_instruction

from agent.graph import AgentState
from config.settings import GEMINI_POLL_TIMEOUT_SEC, gemini_client

MAX_RETRIES = 3
RETRY_DELAY_SECONDS = 10
POLL_INTERVAL_SECONDS = 2


def generate_description_node(state: AgentState) -> dict:
    client_name = state.get("client_name") or "Desconhecido"

    # Se um nó anterior falhou, não gastar chamadas à API
    if state.get("error"):
        return {}

    video_path = state.get("video_path")

    if video_path == "SKIP_NO_NEW_VIDEOS":
        print("[generate_description_node] ⏩ Sem vídeo novo. A saltar geração de descrição.")
        return {"final_description": "SKIP_NO_NEW_VIDEOS"}

    if not video_path or not os.path.exists(video_path):
        return {"error": f"O ficheiro '{video_path}' não foi encontrado localmente.", "final_description": None}

    if not gemini_client:
        return {"error": "Cliente Gemini não foi inicializado (verifica a GEMINI_API_KEY no .env).",
                "final_description": None}

    print(f"\n[generate_description_node] 🧠 A iniciar análise do vídeo com Gemini para {client_name}...")
    video_file = None
    try:
        video_file = gemini_client.files.upload(file=video_path)

        # Aguardar o processamento no backend da Google, com limite de tempo
        # para a thread nunca ficar pendurada para sempre
        prazo = time.monotonic() + GEMINI_POLL_TIMEOUT_SEC
        while video_file.state.name == "PROCESSING":
            if time.monotonic() >= prazo:
                return {"error": f"Tempo limite de {GEMINI_POLL_TIMEOUT_SEC}s excedido à espera do processamento do vídeo no Gemini.",
                        "final_description": None}
            time.sleep(POLL_INTERVAL_SECONDS)
            video_file = gemini_client.files.get(name=video_file.name)

        if video_file.state.name == "FAILED":
            return {"error": "Falha no processamento do vídeo pela API do Gemini.", "final_description": None}

        # ──────────────────────────────────────────────────────────────
        # SYSTEM INSTRUCTION: Define a personalidade, comportamento e restrições
        # ──────────────────────────────────────────────────────────────
        system_prompt = f"""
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

        # PROMPT: O comando específico para esta execução
        user_prompt = "Cria a descrição para publicação baseada no vídeo."

        # Retry automático para lidar com erros 503 (servidor ocupado)
        for attempt in range(1, MAX_RETRIES + 1):
            try:
                response = gemini_client.models.generate_content(
                    model="gemini-3.1-flash-lite",
                    contents=[video_file, user_prompt],
                    config=types.GenerateContentConfig(
                        system_instruction=system_prompt,
                        temperature=0.7
                    )
                )
                break  # Sucesso, sair do ciclo
            except genai_errors.ServerError as e:
                if attempt < MAX_RETRIES:
                    print(f"\n[generate_description_node] ⚠️ Servidor ocupado (tentativa {attempt}/{MAX_RETRIES}). "
                          f"A aguardar {RETRY_DELAY_SECONDS}s...")
                    time.sleep(RETRY_DELAY_SECONDS)
                else:
                    return {"error": f"Servidor Gemini indisponível após {MAX_RETRIES} tentativas: {e}",
                            "final_description": None}

        texto = (response.text or "").strip()
        if not texto:
            return {"error": "O Gemini devolveu uma descrição vazia.", "final_description": None}

        print(f"[generate_description_node] 🎉 Descrição gerada com sucesso para {client_name}!")
        return {"final_description": texto}
    except Exception as e:
        return {"error": f"Erro inesperado na geração da descrição: {e}", "final_description": None}
    finally:
        # Apagar sempre o ficheiro remoto no Gemini, mesmo em caso de erro ou timeout
        if video_file is not None:
            try:
                gemini_client.files.delete(name=video_file.name)
            except Exception:
                pass
