import os
import json
import threading
from agent.graph import AgentState

DATABASE_FILE = os.path.join(os.path.dirname(__file__), '..', 'database', 'processed_videos.json')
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
            
        try:
            with open(DATABASE_FILE, 'w', encoding='utf-8') as f:
                json.dump(processed_ids, f, indent=2, ensure_ascii=False)
        except Exception as e:
            print(f"⚠️ Erro ao salvar ID {file_id} na base de dados: {e}")


def _upload_txt_to_drive(drive_folder_id: str, client_name: str, base_name: str, text_content: str):
    """
    Faz o upload da descrição (.txt) diretamente para a pasta do Google Drive do cliente.
    """
    if not drive_folder_id:
        return
    
    try:
        from nodes.fetch_video import _get_drive_service
        from googleapiclient.http import MediaIoBaseUpload
        import io
        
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
        
        file = service.files().create(
            body=file_metadata,
            media_body=media,
            fields='id'
        ).execute()
        
        print(f"[deliver_content_node] [{client_name}] 📤 Descrição carregada para o Drive: {base_name}_descricao.txt (ID: {file.get('id')})")
    except Exception as e:
        print(f"⚠️ Erro ao carregar descrição para o Google Drive: {e}")


def deliver_content_node(state: AgentState) -> dict:
    """
    Nó de Entrega (Dashboard Interno).
    Apresenta o pacote gerado, guarda a descrição num ficheiro .txt para fácil cópia,
    regista o ID na base de dados e limpa os ficheiros temporários locais.
    """
    client_name = state.get("client_name", "Desconhecido")
    final_description = state.get("final_description")
    video_path = state.get("video_path")
    video_file_id = state.get("video_file_id")
    original_filename = state.get("original_filename", "video.mp4")
    drive_folder_id = state.get("drive_folder_id")
    
    # 1. Se o fluxo foi pulado por falta de vídeos novos
    if final_description == "SKIP_NO_NEW_VIDEOS" or video_path == "SKIP_NO_NEW_VIDEOS":
        print(f"\n[deliver_content_node] ➡️ Sem novos conteúdos para entregar para {client_name}.")
        return state
        
    print(f"\n[deliver_content_node] 📦 A preparar entrega do pacote para: {client_name}")
    
    # 2. Guardar a descrição num ficheiro de texto local (.txt) na pasta outputs/
    # Remove a extensão do vídeo original para criar o nome do .txt
    base_name = os.path.splitext(original_filename)[0]
    output_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', 'outputs', client_name))
    os.makedirs(output_dir, exist_ok=True)
    output_file_path = os.path.join(output_dir, f"{base_name}.txt")
    
    try:
        with open(output_file_path, 'w', encoding='utf-8') as f:
            f.write(final_description)
        file_saved_msg = f"Guardado em: outputs/{client_name}/{base_name}.txt"
        
        # Enviar também o texto de volta para a pasta de origem no Google Drive
        _upload_txt_to_drive(drive_folder_id, client_name, base_name, final_description)
        
    except Exception as e:
        file_saved_msg = f"Erro ao criar ficheiro: {str(e)}"
    
    # 3. Imprimir o Dashboard Visual
    print("┌" + "─"*60 + "┐")
    print(f"│ 📋 DASHBOARD - Pacote de Conteúdo Entregue")
    print("├" + "─"*60 + "┤")
    print(f"│ 👤 Cliente:      {client_name}")
    print(f"│ 🎬 Vídeo:       {original_filename}")
    print(f"│ 💾 Ficheiro TXT: {file_saved_msg}")
    print(f"│ 📝 Descrição:")
    
    if final_description:
        for line in final_description.split('\n'):
            if line.strip():
                print(f"│    {line.strip()}")
    else:
        print("│    Sem descrição gerada.")
        
    print(f"│ 📊 Status:      ✅ Pronto para publicação manual")
    print("└" + "─"*60 + "┘")
    
    # 4. Guardar na base de dados de memória como processado com sucesso
    if video_file_id:
        _save_to_processed_database(video_file_id)
        print(f"[deliver_content_node] 💾 ID do vídeo {video_file_id} registado na base de dados.")

    # 5. Limpeza automática de ficheiros temporários para economizar espaço
    if video_path and os.path.exists(video_path):
        try:
            os.remove(video_path)
            print(f"[deliver_content_node] 🧹 Ficheiro temporário '{video_path}' eliminado com sucesso.")
        except Exception as e:
            print(f"⚠️ Não foi possível eliminar o ficheiro temporário '{video_path}': {e}")
            
    return state
