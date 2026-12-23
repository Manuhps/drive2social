import concurrent.futures
import json
import os
import time

from langgraph.graph import END, START, StateGraph

import config.settings  # noqa: F401  Carrega o .env antes dos restantes módulos do projeto
from agent.graph import AgentState
from config.validation import nome_cliente_seguro, validar_drive_folder_id
from nodes.deliver_content import deliver_content_node
from nodes.fetch_video import fetch_video_node, get_unprocessed_videos_list
from nodes.generate_description import generate_description_node
from storage import db

# Cooldown entre clientes para evitar rate limiting (503) da API do Gemini
COOLDOWN_BETWEEN_CLIENTS = 5
MAX_WORKERS = 5
# Ficheiro de estado antigo (antes do SQLite), importado uma vez no arranque
LEGACY_JSON_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "database", "processed_videos.json")


def build_app():
    """
    Compila o grafo LangGraph: START -> fetch -> generate_description -> deliver -> END
    """
    workflow = StateGraph(AgentState)
    workflow.add_node("fetch_video_node", fetch_video_node)
    workflow.add_node("generate_description_node", generate_description_node)
    workflow.add_node("deliver_content_node", deliver_content_node)
    workflow.add_edge(START, "fetch_video_node")
    workflow.add_edge("fetch_video_node", "generate_description_node")
    workflow.add_edge("generate_description_node", "deliver_content_node")
    workflow.add_edge("deliver_content_node", END)
    return workflow.compile()


def process_single_video(app, client_name: str, drive_folder_id: str, video_data: dict):
    """
    Corre o grafo para um único vídeo e devolve (estado_final, tempo_em_segundos).
    """
    start_time = time.time()
    current_state = {
        "client_name": client_name,
        "drive_folder_id": drive_folder_id,
        "video_path": None,
        "video_file_id": video_data.get('id'),
        "original_filename": video_data.get('name'),
        "final_description": None,
        "error": None,
    }
    result = app.invoke(current_state)
    return result, time.time() - start_time


def load_clients(clients_file_path: str):
    """
    Lê config/clients.json. Devolve None (com mensagem clara) se não existir ou for inválido.
    """
    # O ficheiro real não é versionado (contém IDs de pastas do Drive);
    # se não existir, explicar como criá-lo a partir do ficheiro de exemplo
    if not os.path.exists(clients_file_path):
        print(
            "❌ Ficheiro config/clients.json não encontrado.\n"
            "   Copia config/clients.example.json para config/clients.json\n"
            "   e preenche com os nomes dos teus clientes e os IDs das tuas pastas do Google Drive."
        )
        return None
    try:
        with open(clients_file_path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as e:
        print(f"❌ Erro ao ler {clients_file_path}: {e}")
        return None


def main():
    print("=" * 70)
    print("🤖 Drive2Social Pipeline - Agente Autónomo V2.0 (Multi-Client)")
    print("=" * 70)

    # 1. Carregar configuração de clientes
    clients = load_clients(os.path.join(os.path.dirname(__file__), "config", "clients.json"))
    if clients is None:
        return

    print(f"\n📋 {len(clients)} cliente(s) carregado(s) do ficheiro de configuração.\n")

    # Preparar a base de dados SQLite e importar o estado antigo em JSON (idempotente)
    caminho_db = db.init_db()
    importados = db.migrate_from_legacy_json(LEGACY_JSON_PATH)
    print(f"🗄️ Base de dados: {caminho_db}" + (f" ({importados} vídeo(s) importado(s) do JSON antigo)" if importados else ""))

    # 2. Compilar o grafo uma vez e reutilizar para todos os clientes
    app = build_app()

    successes = 0
    failures = 0

    for i, client in enumerate(clients, 1):
        client_name = client.get("client_name")
        drive_folder_id = client.get("drive_folder_id")

        print(f"\n{'=' * 70}")
        print(f"🚀 [{i}/{len(clients)}] A iniciar pipeline para: {str(client_name).upper()}")
        print(f"{'=' * 70}")

        # 3. Validar a configuração do cliente antes de qualquer chamada externa
        try:
            nome_cliente_seguro(client_name)
            validar_drive_folder_id(drive_folder_id)
        except ValueError as e:
            print(f"\n❌ Configuração inválida para o cliente {client_name!r}: {e}")
            failures += 1
            continue

        # 4. Obter a lista de vídeos novos ANTES de invocar os grafos (para não haver conflitos)
        try:
            unprocessed_videos = get_unprocessed_videos_list(client_name, drive_folder_id, limit=5)
        except Exception as e:
            print(f"\n❌ Erro ao listar vídeos para '{client_name}': {e}")
            failures += 1
            continue

        if not unprocessed_videos:
            print(f"\n[main] ℹ️ Sem novos vídeos para processar para o cliente '{client_name}'.")
            continue

        print(f"\n[main] 🚀 Encontrados {len(unprocessed_videos)} novos vídeos. A processar em paralelo...")

        # 5. Executar em paralelo e contar sucessos e falhas com base no campo "error"
        ok_cliente = 0
        falhas_cliente = 0
        total_start_time = time.time()

        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {
                executor.submit(process_single_video, app, client_name, drive_folder_id, v): v
                for v in unprocessed_videos
            }
            for future in concurrent.futures.as_completed(futures):
                v_data = futures[future]
                try:
                    result, elapsed_time = future.result()
                except Exception as e:
                    print(f"\n❌ Falha ao processar o vídeo '{v_data.get('name')}': {e}")
                    falhas_cliente += 1
                    continue
                if result.get("error"):
                    print(f"\n❌ Vídeo '{v_data.get('name')}' falhou: {result['error']}")
                    falhas_cliente += 1
                elif result.get("final_description") != "SKIP_NO_NEW_VIDEOS":
                    mins, secs = divmod(int(elapsed_time), 60)
                    print(f"\n[main] ⏱️ Vídeo '{v_data.get('name')}' concluído em {mins}m {secs}s.")
                    ok_cliente += 1

        successes += ok_cliente
        failures += falhas_cliente
        t_mins, t_secs = divmod(int(time.time() - total_start_time), 60)
        print(f"\n[main] Cliente '{client_name}': ✅ {ok_cliente} entregue(s) | ❌ {falhas_cliente} falha(s) "
              f"(tempo total do lote: {t_mins}m {t_secs}s)")

        # 6. Cooldown entre clientes para evitar rate limiting
        if i < len(clients):
            print(f"\n⏳ Cooldown de {COOLDOWN_BETWEEN_CLIENTS}s antes do próximo cliente...")
            time.sleep(COOLDOWN_BETWEEN_CLIENTS)

    # 7. Relatório final
    print(f"\n{'=' * 70}")
    print(f"🏁 Pipeline concluída! ✅ {successes} sucesso(s) | ❌ {failures} falha(s)")
    if failures:
        print("   Os vídeos com falha não foram marcados como processados e serão tentados na próxima execução.")
    print(f"{'=' * 70}")


if __name__ == "__main__":
    main()
