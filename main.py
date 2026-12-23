import config.settings  # Tem de ser o primeiro import para carregar o .env antes de tudo
import json
import os
import time
from langgraph.graph import StateGraph, START, END
from agent.graph import AgentState
from nodes.fetch_video import fetch_video_node
from nodes.generate_description import generate_description_node
from nodes.deliver_content import deliver_content_node

# Cooldown entre clientes para evitar rate limiting (503) da API do Gemini
COOLDOWN_BETWEEN_CLIENTS = 5

def main():
    print("="*70)
    print("🤖 Drive2Social Pipeline - Agente Autónomo V2.0 (Multi-Client)")
    print("="*70)
    
    # 1. Carregar configuração de clientes
    clients_file_path = os.path.join(os.path.dirname(__file__), "config", "clients.json")
    # O ficheiro real não é versionado (contém IDs de pastas do Drive);
    # se não existir, explicar como criá-lo a partir do ficheiro de exemplo
    if not os.path.exists(clients_file_path):
        print(
            "❌ Ficheiro config/clients.json não encontrado.\n"
            "   Copia config/clients.example.json para config/clients.json\n"
            "   e preenche com os nomes dos teus clientes e os IDs das tuas pastas do Google Drive."
        )
        return
    try:
        with open(clients_file_path, "r", encoding="utf-8") as f:
            clients = json.load(f)
    except Exception as e:
        print(f"❌ Erro ao ler {clients_file_path}: {e}")
        return
    
    print(f"\n📋 {len(clients)} cliente(s) carregado(s) do ficheiro de configuração.\n")
    
    # 2. Configurar o StateGraph (compilar uma vez, reutilizar para cada cliente)
    workflow = StateGraph(AgentState)
    
    workflow.add_node("fetch_video_node", fetch_video_node)
    workflow.add_node("generate_description_node", generate_description_node)
    workflow.add_node("deliver_content_node", deliver_content_node)
    
    # Fluxo: START -> fetch -> generate_description -> deliver -> END
    workflow.add_edge(START, "fetch_video_node")
    workflow.add_edge("fetch_video_node", "generate_description_node")
    workflow.add_edge("generate_description_node", "deliver_content_node")
    workflow.add_edge("deliver_content_node", END)
    
    app = workflow.compile()
    
    # 3. Iterar sobre todos os clientes (processamento em silos isolados)
    successes = 0
    failures = 0
    
    for i, client in enumerate(clients, 1):
        client_name = client.get("client_name")
        drive_folder_id = client.get("drive_folder_id")
        
        print(f"\n{'='*70}")
        print(f"🚀 [{i}/{len(clients)}] A iniciar pipeline para: {str(client_name).upper()}")
        print(f"{'='*70}")
        
        # 4. Obter a lista de vídeos novos ANTES de invocar os grafos (para não haver conflitos)
        from nodes.fetch_video import get_unprocessed_videos_list
        try:
            unprocessed_videos = get_unprocessed_videos_list(client_name, drive_folder_id, limit=5)
        except Exception as e:
            print(f"\n❌ Erro ao listar vídeos para '{client_name}': {e}")
            failures += 1
            continue
            
        if not unprocessed_videos:
            print(f"\n[main] ℹ️ Sem novos vídeos para processar para o cliente '{client_name}'.")
            continue
            
        print(f"\n[main] 🚀 Encontrados {len(unprocessed_videos)} novos vídeos. A iniciar processamento em PARALELO...")
        
        # 5. Definir a função que corre uma única thread do grafo (e conta o tempo)
        def process_single_video(video_data):
            import time
            start_time = time.time()
            current_state = {
                "client_name": client_name,
                "drive_folder_id": drive_folder_id,
                "video_path": None,
                "video_file_id": video_data.get('id'),
                "original_filename": video_data.get('name'),
                "final_description": None
            }
            result = app.invoke(current_state)
            elapsed_time = time.time() - start_time
            return result, elapsed_time

        # 6. Executar em paralelo (Multithreading) com cronómetro
        import concurrent.futures
        
        videos_processed_for_client = 0
        total_start_time = time.time()
        
        with concurrent.futures.ThreadPoolExecutor(max_workers=5) as executor:
            # Submete todos os vídeos para a pool de threads
            futures = {executor.submit(process_single_video, v): v for v in unprocessed_videos}
            
            for future in concurrent.futures.as_completed(futures):
                v_data = futures[future]
                try:
                    result, elapsed_time = future.result()
                    if result.get("final_description") != "SKIP_NO_NEW_VIDEOS":
                        videos_processed_for_client += 1
                        successes += 1
                        mins, secs = divmod(int(elapsed_time), 60)
                        print(f"\n[main] ⏱️ Vídeo '{v_data.get('name')}' concluído em {mins}m {secs}s.")
                except Exception as e:
                    print(f"\n❌ Falha ao processar o vídeo '{v_data.get('name')}': {e}")
                    failures += 1

        total_elapsed = time.time() - total_start_time
        t_mins, t_secs = divmod(int(total_elapsed), 60)
        print(f"\n[main] ✅ Todos os {videos_processed_for_client} vídeos do cliente '{client_name}' foram processados em paralelo. (Tempo Total Lote: {t_mins}m {t_secs}s)")
        
        # 6. Cooldown entre clientes para evitar rate limiting
        if i < len(clients):
            print(f"\n⏳ Cooldown de {COOLDOWN_BETWEEN_CLIENTS}s antes do próximo cliente...")
            time.sleep(COOLDOWN_BETWEEN_CLIENTS)
    
    # 7. Relatório final
    print(f"\n{'='*70}")
    print(f"🏁 Pipeline concluído! ✅ {successes} sucesso(s) | ❌ {failures} falha(s)")
    print(f"{'='*70}")

if __name__ == "__main__":
    main()
