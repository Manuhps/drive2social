import os
import re
import io
import json
from agent.graph import AgentState

# Ficheiros de autenticação OAuth2 e base de dados de memória
CREDENTIALS_FILE = os.path.join(os.path.dirname(__file__), '..', 'credentials.json')
TOKEN_FILE = os.path.join(os.path.dirname(__file__), '..', 'config', 'token.json')
DATABASE_FILE = os.path.join(os.path.dirname(__file__), '..', 'database', 'processed_videos.json')

# Scopes necessários para ler ficheiros do Google Drive
SCOPES = ['https://www.googleapis.com/auth/drive.readonly']


def _get_drive_service():
    """
    Inicializa o serviço do Google Drive API com autenticação OAuth2.
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    creds = None

    if os.path.exists(TOKEN_FILE):
        creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            print("[auth] 🔄 A renovar token de autenticação...")
            creds.refresh(Request())
        else:
            if not os.path.exists(CREDENTIALS_FILE):
                raise FileNotFoundError(
                    f"❌ Ficheiro 'credentials.json' não encontrado na raiz do projeto.\n"
                    f"   Caminho esperado: {os.path.abspath(CREDENTIALS_FILE)}"
                )
            print("[auth] 🔐 A abrir o browser para autenticação do Google Drive...")
            flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
            creds = flow.run_local_server(port=0)

        with open(TOKEN_FILE, 'w') as token:
            token.write(creds.to_json())
        print("[auth] ✅ Token guardado com sucesso!")

    return build('drive', 'v3', credentials=creds)


def _load_processed_videos() -> list:
    """
    Carrega a lista de IDs de vídeos já processados.
    """
    if not os.path.exists(DATABASE_FILE):
        os.makedirs(os.path.dirname(DATABASE_FILE), exist_ok=True)
        with open(DATABASE_FILE, 'w', encoding='utf-8') as f:
            json.dump([], f)
        return []
    
    try:
        with open(DATABASE_FILE, 'r', encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return []


def get_unprocessed_videos_list(client_name: str, drive_folder_id: str, limit: int = 5) -> list:
    """
    Retorna uma lista dos próximos N vídeos não processados (para Multithreading).
    """
    try:
        service = _get_drive_service()
    except Exception as e:
        raise ConnectionError(f"Erro ao ligar ao Google Drive: {str(e)}")

    processed_ids = _load_processed_videos()
    
    try:
        query = f"'{drive_folder_id}' in parents and mimeType='video/mp4' and trashed=false"
        results = service.files().list(
            q=query,
            orderBy='createdTime asc',
            pageSize=100,
            fields='files(id, name, createdTime, size)'
        ).execute()

        files = results.get('files', [])
    except Exception as e:
        raise ConnectionError(f"Erro ao listar ficheiros do Drive para '{client_name}': {str(e)}")

    unprocessed = []
    for f in files:
        if f.get('id') not in processed_ids:
            unprocessed.append(f)
            if len(unprocessed) >= limit:
                break
                
    return unprocessed


def fetch_video_node(state: AgentState) -> dict:
    """
    Nó 1: Extração de vídeo do Google Drive.
    Se o vídeo já vier definido no state (Multithreading), descarrega-o diretamente.
    """
    client_name = state.get("client_name", "Desconhecido")
    drive_folder_id = state.get("drive_folder_id")
    video_file_id = state.get("video_file_id")
    original_filename = state.get("original_filename")

    # Inicializar o serviço do Google Drive
    try:
        service = _get_drive_service()
    except Exception as e:
        raise ConnectionError(f"Erro ao ligar ao Google Drive: {str(e)}")

    # Em modo paralelizado, o main.py já descobriu qual vídeo é para processar
    if video_file_id and original_filename:
        file_id = video_file_id
        file_name = original_filename
        print(f"\n[fetch_video_node] [{client_name}] 📄 A iniciar download do vídeo: {file_name}")
    else:
        # Fallback de segurança (se executado num ambiente sem multithreading)
        unprocessed_list = get_unprocessed_videos_list(client_name, drive_folder_id, limit=1)
        if not unprocessed_list:
            print(f"[fetch_video_node] 📭 Sem vídeos novos para o cliente '{client_name}'.")
            return {
                "video_path": "SKIP_NO_NEW_VIDEOS",
                "video_file_id": None,
                "original_filename": None
            }
        file_id = unprocessed_list[0].get('id')
        file_name = unprocessed_list[0].get('name', 'video.mp4')
        print(f"\n[fetch_video_node] [{client_name}] 📄 A iniciar download do vídeo: {file_name}")

    # Download do ficheiro
    safe_client_name = re.sub(r'[^\w]', '_', client_name.lower())
    # Nome seguro com o ID local para não sobrepor ficheiros ao descarregar múltiplos ao mesmo tempo
    local_filename = f"temp_{safe_client_name}_{file_id}.mp4"

    try:
        from googleapiclient.http import MediaIoBaseDownload

        request = service.files().get_media(fileId=file_id)
        fh = io.FileIO(local_filename, 'wb')
        downloader = MediaIoBaseDownload(fh, request)

        done = False
        while not done:
            status, done = downloader.next_chunk()
            # Ocultamos os prints progressivos no multithreading para não inundar a consola
            # Se quiseres ver, descomenta a linha abaixo:
            # if status: print(f"[fetch_video_node] [{file_name}] 📥 Download: {int(status.progress() * 100)}%")
        fh.close()

    except Exception as e:
        if os.path.exists(local_filename):
            os.remove(local_filename)
        raise ConnectionError(f"Erro ao descarregar o ficheiro '{file_name}': {str(e)}")

    if not os.path.exists(local_filename):
        raise FileNotFoundError(f"Erro: O ficheiro '{local_filename}' não foi guardado.")

    final_size_mb = os.path.getsize(local_filename) / (1024 * 1024)
    print(f"[fetch_video_node] [{client_name}] ✅ Download concluído: {file_name} ({final_size_mb:.1f} MB)")

    return {
        "video_path": local_filename,
        "video_file_id": file_id,
        "original_filename": file_name
    }
