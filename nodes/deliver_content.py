import io
import json
import os
import threading

from agent.graph import AgentState
from config.validation import caminho_dentro_de, nome_cliente_seguro

DATABASE_FILE = os.path.join(os.path.dirname(__file__), '..', 'database', 'processed_videos.json')
OUTPUTS_DIR = os.path.join(os.path.dirname(__file__), '..', 'outputs')
db_lock = threading.Lock()


def _save_to_processed_database(file_id: str):
    """
    Guarda o ID do vídeo na base de dados de memória para evitar reprocessamento.
    (Protegido com Lock para ser seguro em Multithreading)
    """
    if not file_id:
        return

    with db_lock:
        os.makedirs(os.path.dirname(DATABASE_FILE), exist_ok=True)

        processed_ids = []
        if os.path.exists(DATABASE_FILE):
            try:
                with open(DATABASE_FILE, 'r', encoding='utf-8') as f:
                    processed_ids = json.load(f)
            except Exception:
                processed_ids = []

        if file_id not in processed_ids:
            processed_ids.append(file_id)

        with open(DATABASE_FILE, 'w', encoding='utf-8') as f:
            json.dump(processed_ids, f, indent=2, ensure_ascii=False)


def _upload_txt_to_drive(drive_folder_id: str, client_name: str, base_name: str, text_content: str):
    """
    Faz o upload da descrição (.txt) para a pasta do Google Drive do cliente.
    Lança exceção em caso de falha (antes o erro era engolido e o vídeo dado como entregue).
    """
    from googleapiclient.http import MediaIoBaseUpload

    from nodes.fetch_video import _get_drive_service

    service = _get_drive_service()
    file_metadata = {
        'name': f"{base_name}_descricao.txt",
        'parents': [drive_folder_id]
    }
    media = MediaIoBaseUpload(
        io.BytesIO(text_content.encode('utf-8')),
        mimetype='text/plain',
        resumable=True
    )
    file = service.files().create(body=file_metadata, media_body=media, fields='id').execute()
    print(f"[deliver_content_node] [{client_name}] 📤 Descrição carregada para o Drive: {base_name}_descricao.txt (ID: {file.get('id')})")


def _remover_temporario(video_path):
    """
    Remove o MP4 temporário (com ou sem erro), para não acumular ficheiros no disco.
    """
    if video_path and video_path != "SKIP_NO_NEW_VIDEOS" and os.path.exists(video_path):
        try:
            os.remove(video_path)
            print(f"[deliver_content_node] 🧹 Ficheiro temporário '{video_path}' eliminado.")
        except Exception as e:
            print(f"⚠️ Não foi possível eliminar o ficheiro temporário '{video_path}': {e}")


def deliver_content_node(state: AgentState) -> dict:
    """
    Nó de Entrega.
    Só grava o .txt, faz upload e marca como processado se não houver erro.
    Em caso de erro, o vídeo fica por processar e volta a ser tentado na próxima execução.
    """
    client_name = state.get("client_name") or "Desconhecido"
    final_description = state.get("final_description")
    video_path = state.get("video_path")
    video_file_id = state.get("video_file_id")
    original_filename = state.get("original_filename") or "video.mp4"
    drive_folder_id = state.get("drive_folder_id")

    try:
        # 1. Fluxo saltado por falta de vídeos novos
        if final_description == "SKIP_NO_NEW_VIDEOS" or video_path == "SKIP_NO_NEW_VIDEOS":
            print(f"\n[deliver_content_node] ➡️ Sem novos conteúdos para entregar para {client_name}.")
            return {}

        # 2. Houve erro num nó anterior ou a descrição está vazia: não entregar nem marcar
        erro = state.get("error")
        if erro or not final_description:
            motivo = erro or "Descrição vazia."
            print(f"\n[deliver_content_node] ❌ [{client_name}] '{original_filename}' não entregue: {motivo}")
            print("[deliver_content_node] 🔁 O vídeo não foi marcado como processado e será tentado de novo.")
            return {"error": motivo}

        # 3. Guardar o .txt local dentro de outputs/<cliente_seguro>/ (sem path traversal)
        base_name = os.path.splitext(os.path.basename(original_filename))[0] or "video"
        output_dir = caminho_dentro_de(OUTPUTS_DIR, nome_cliente_seguro(client_name))
        os.makedirs(output_dir, exist_ok=True)
        output_file_path = caminho_dentro_de(output_dir, f"{base_name}.txt")
        with open(output_file_path, 'w', encoding='utf-8') as f:
            f.write(final_description)

        # 4. Enviar o texto para a pasta de origem no Google Drive
        if drive_folder_id:
            _upload_txt_to_drive(drive_folder_id, client_name, base_name, final_description)

        # 5. Só agora, com tudo entregue, registar o vídeo como processado
        if video_file_id:
            _save_to_processed_database(video_file_id)

        # Resumo curto (sem despejar a descrição completa nos logs)
        print(f"[deliver_content_node] ✅ [{client_name}] '{original_filename}' entregue ({len(final_description)} caracteres).")
        return {}
    except Exception as e:
        return {"error": f"Falha na entrega: {e}"}
    finally:
        # Limpar sempre o MP4 temporário, mesmo quando houve erro
        _remover_temporario(video_path)
