import io
import logging
import os
import threading

from agent.graph import AgentState
from config.validation import nome_cliente_seguro, validar_drive_folder_id
from storage import db
from utils.retry import executar_com_retry

logger = logging.getLogger(__name__)

# Ficheiros de autenticação OAuth2
CREDENTIALS_FILE = os.path.join(os.path.dirname(__file__), '..', 'credentials.json')
TOKEN_FILE = os.path.join(os.path.dirname(__file__), '..', 'config', 'token.json')

# Scope do Google Drive.
# - "drive.readonly" só permite ler: o upload do .txt para a pasta do cliente falhava (403).
# - "drive.file" só dá acesso a ficheiros criados ou abertos pela própria app: não consegue
#   listar nem descarregar os MP4 carregados à mão pelo utilizador.
# - Juntar "drive.readonly" + "drive.file" também não chega: criar um ficheiro dentro de uma
#   pasta existente exige permissão de escrita nessa pasta, que nenhum dos dois concede.
# Por isso usamos "drive" (acesso total). Trade-off: é o scope mais amplo; o código só lista,
# descarrega e cria ficheiros (nunca apaga). Depois de mudar o scope é preciso apagar
# config/token.json e voltar a autorizar no browser.
SCOPES = ['https://www.googleapis.com/auth/drive']

# Lock partilhado: várias threads não podem renovar e gravar o token.json ao mesmo tempo
_token_lock = threading.Lock()


def _get_drive_service():
    """
    Inicializa o serviço do Google Drive API com autenticação OAuth2.
    O carregamento, a renovação e a gravação do token são protegidos por um lock.
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build

    with _token_lock:
        creds = None

        if os.path.exists(TOKEN_FILE):
            creds = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)

        if not creds or not creds.valid:
            if creds and creds.expired and creds.refresh_token:
                logger.info("A renovar token de autenticação do Google Drive", extra={"stage": "auth"})
                creds.refresh(Request())
            else:
                if not os.path.exists(CREDENTIALS_FILE):
                    raise FileNotFoundError(
                        f"❌ Ficheiro 'credentials.json' não encontrado na raiz do projeto.\n"
                        f"   Caminho esperado: {os.path.abspath(CREDENTIALS_FILE)}"
                    )
                logger.info("A abrir o browser para autenticação do Google Drive", extra={"stage": "auth"})
                flow = InstalledAppFlow.from_client_secrets_file(CREDENTIALS_FILE, SCOPES)
                creds = flow.run_local_server(port=0)

            with open(TOKEN_FILE, 'w') as token:
                token.write(creds.to_json())
            logger.info("Token guardado", extra={"stage": "auth"})

    # O objeto do serviço é criado por chamada (não é seguro partilhá-lo entre threads)
    return build('drive', 'v3', credentials=creds)


def _list_all_mp4(service, drive_folder_id: str) -> list:
    """
    Lista todos os MP4 da pasta, percorrendo todas as páginas com nextPageToken
    (antes só era lida a primeira página de 100 ficheiros).
    """
    folder_id = validar_drive_folder_id(drive_folder_id)
    query = f"'{folder_id}' in parents and mimeType='video/mp4' and trashed=false"
    files = []
    page_token = None
    while True:
        pedido = service.files().list(
            q=query,
            orderBy='createdTime asc',
            pageSize=100,
            pageToken=page_token,
            fields='nextPageToken, files(id, name, createdTime, size)'
        )
        # Cada página é pedida com retries em falhas transitórias (429, 5xx, rede)
        results = executar_com_retry(pedido.execute, operacao="drive_list")
        files.extend(results.get('files', []))
        page_token = results.get('nextPageToken')
        if not page_token:
            return files


def get_unprocessed_videos_list(client_name: str, drive_folder_id: str, limit: int = 5) -> list:
    """
    Retorna uma lista dos próximos N vídeos não processados (para Multithreading).
    """
    # Validar antes de qualquer chamada à API (rejeita IDs com aspas ou operadores)
    validar_drive_folder_id(drive_folder_id)

    try:
        service = _get_drive_service()
    except Exception as e:
        raise ConnectionError(f"Erro ao ligar ao Google Drive: {str(e)}") from e

    # IDs já tratados vêm da base de dados SQLite (vídeos em erro voltam a ser tentados)
    processed_ids = db.get_processed_ids()

    try:
        files = _list_all_mp4(service, drive_folder_id)
    except Exception as e:
        raise ConnectionError(f"Erro ao listar ficheiros do Drive para '{client_name}': {str(e)}") from e

    return [f for f in files if f.get('id') not in processed_ids][:limit]


def fetch_video_node(state: AgentState) -> dict:
    """
    Nó 1: Extração de vídeo do Google Drive.
    Em caso de falha devolve o campo "error" em vez de lançar exceção,
    para o nó de entrega não marcar o vídeo como processado.
    """
    client_name = state.get("client_name") or "Desconhecido"
    drive_folder_id = state.get("drive_folder_id")
    video_file_id = state.get("video_file_id")
    original_filename = state.get("original_filename")

    try:
        # Em modo paralelizado, o main.py já descobriu qual vídeo é para processar
        if video_file_id and original_filename:
            file_id = video_file_id
            file_name = original_filename
        else:
            # Fallback (execução sem multithreading)
            unprocessed_list = get_unprocessed_videos_list(client_name, drive_folder_id, limit=1)
            if not unprocessed_list:
                logger.info("Sem vídeos novos", extra={"client": client_name, "stage": "fetch"})
                return {"video_path": "SKIP_NO_NEW_VIDEOS", "video_file_id": None, "original_filename": None}
            file_id = unprocessed_list[0].get('id')
            file_name = unprocessed_list[0].get('name', 'video.mp4')

        # O ID também é usado no nome do ficheiro local, por isso tem de ser seguro
        validar_drive_folder_id(file_id)
        # Registar o vídeo na base de dados antes do download (mantém tentativas e erros anteriores)
        db.record_discovered(file_id, client_name, file_name, drive_folder_id)
        logger.info("A iniciar download de %s", file_name, extra={"client": client_name, "video_id": file_id, "stage": "fetch"})
        service = _get_drive_service()
    except Exception as e:
        return {"error": f"Falha a preparar o download: {e}"}

    # Nome seguro com o ID para não sobrepor ficheiros ao descarregar vários ao mesmo tempo
    local_filename = f"temp_{nome_cliente_seguro(client_name).lower()}_{file_id}.mp4"

    try:
        from googleapiclient.http import MediaIoBaseDownload

        request = service.files().get_media(fileId=file_id)
        with io.FileIO(local_filename, 'wb') as fh:
            downloader = MediaIoBaseDownload(fh, request)
            done = False
            while not done:
                # Cada bloco é pedido com retries em falhas transitórias
                _status, done = executar_com_retry(
                    downloader.next_chunk, operacao="drive_download",
                    contexto={"client": client_name, "video_id": file_id},
                )
    except Exception as e:
        if os.path.exists(local_filename):
            os.remove(local_filename)
        return {"error": f"Erro ao descarregar o ficheiro '{file_name}': {e}",
                "video_file_id": file_id, "original_filename": file_name}

    final_size_mb = os.path.getsize(local_filename) / (1024 * 1024)
    logger.info("Download concluído: %s (%.1f MB)", file_name, final_size_mb,
                extra={"client": client_name, "video_id": file_id, "stage": "fetch"})

    return {
        "video_path": local_filename,
        "video_file_id": file_id,
        "original_filename": file_name
    }
