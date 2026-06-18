import os
import time
from google.genai import errors as genai_errors
from google.genai import types  # Necessário para configurar o system_instruction
from agent.graph import AgentState
from config.settings import gemini_client

MAX_RETRIES = 3
RETRY_DELAY_SECONDS = 10

def generate_description_node(state: AgentState) -> dict:
    client_name = state.get("client_name", "Desconhecido")
    print(f"\n[generate_description_node] 🧠 A iniciar análise do vídeo com Gemini para {client_name}...")
    
    video_path = state.get("video_path")
    
    if video_path == "SKIP_NO_NEW_VIDEOS":
        print(f"[generate_description_node] ⏩ Sem vídeo novo. A saltar geração de descrição.")
        return {"final_description": "SKIP_NO_NEW_VIDEOS"}
        
    if not video_path or not os.path.exists(video_path):
        error_msg = f"Falha: O ficheiro '{video_path}' não foi encontrado localmente."
        print(f"⚠️ {error_msg}")
        return {"final_description": error_msg}
        
    if not gemini_client:
        return {"final_description": "Erro: Cliente Gemini não foi inicializado (Verifica a GEMINI_API_KEY no .env)."}

    print(f"[generate_description_node] ⬆️ A fazer o upload de '{video_path}' para o Gemini...")
    video_file = gemini_client.files.upload(file=video_path)
    
    # Aguardar processamento do vídeo no backend da Google
    print("[generate_description_node] ⏳ A processar", end="")
    while video_file.state.name == "PROCESSING":
        print('.', end='', flush=True)
        time.sleep(2)
        video_file = gemini_client.files.get(name=video_file.name)
        
    if video_file.state.name == "FAILED":
        print("\n❌ Falha ao processar o vídeo no Gemini.")
        return {"final_description": "Erro: Falha no processamento do vídeo pela API."}
        
    print(f"\n[generate_description_node] ✅ Vídeo processado! A gerar descrição...")
    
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
    
    # Retry automático para lidar com erros 503 (rate limiting)
    for attempt in range(1, MAX_RETRIES + 1):
        try:
            # Usando GenerateContentConfig para passar o system_instruction
            response = gemini_client.models.generate_content(
                model="gemini-3.1-flash-lite",
                contents=[video_file, user_prompt],
                config=types.GenerateContentConfig(
                    system_instruction=system_prompt,
                    temperature=0.7
                )
            )
            break  # Sucesso, sair do loop
        except genai_errors.ServerError as e:
            if attempt < MAX_RETRIES:
                print(f"\n[generate_description_node] ⚠️ Servidor ocupado (tentativa {attempt}/{MAX_RETRIES}). A aguardar {RETRY_DELAY_SECONDS}s...")
                time.sleep(RETRY_DELAY_SECONDS)
            else:
                print(f"\n❌ Erro após {MAX_RETRIES} tentativas: {str(e)}")
                try:
                    gemini_client.files.delete(name=video_file.name)
                except Exception:
                    pass
                return {"final_description": f"Erro: Servidor Gemini indisponível após {MAX_RETRIES} tentativas."}
    
    # Limpar ficheiro do backend do Gemini
    try:
        gemini_client.files.delete(name=video_file.name)
    except Exception:
        pass
        
    print(f"[generate_description_node] 🎉 Descrição gerada com sucesso para {client_name}!")
    return {"final_description": response.text}
