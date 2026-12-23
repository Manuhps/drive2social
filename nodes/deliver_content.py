import io
import os

from agent.graph import AgentState
from config.validation import caminho_dentro_de, nome_cliente_seguro
from storage import db

OUTPUTS_DIR = os.path.join(os.path.dirname(__file__), '..', 'outputs')


def _upload_txt_to_drive(drive_folder_id: str, client_name: str, base_name: str, text_content: str) -> str | None:
    """
    Faz o upload da descrição (.txt) para a pasta do Google Drive do cliente.
    Lança exceção em caso de falha (antes o erro era engolido e o vídeo dado como entregue).
    Devolve o ID do ficheiro criado no Drive.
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
    return file.get('id')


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


def _registar_erro(video_file_id, motivo: str, client_name: str) -> None:
    """
    Regista a falha na base de dados (estado "error", mais uma tentativa e o motivo).
    Uma falha a gravar o erro não pode esconder o erro original, por isso só é avisada.
    """
    if not video_file_id:
        return
    try:
        db.mark_error(video_file_id, motivo, client_name=client_name)
    except Exception as e:
        print(f"⚠️ Não foi possível registar o erro do vídeo {video_file_id} na base de dados: {e}")


def deliver_content_node(state: AgentState) -> dict:
    """
    Nó de Entrega.
    Só grava o .txt, faz upload e marca como "caption_drafted" se não houver erro.
    Em caso de erro, marca o vídeo como "error" e ele volta a ser tentado na próxima execução.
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

        # 2. Houve erro num nó anterior ou a descrição está vazia: não entregar, registar o erro
        erro = state.get("error")
        if erro or not final_description:
            motivo = erro or "Descrição vazia."
            print(f"\n[deliver_content_node] ❌ [{client_name}] '{original_filename}' não entregue: {motivo}")
            print("[deliver_content_node] 🔁 Registado como erro; será tentado de novo na próxima execução.")
            _registar_erro(video_file_id, motivo, client_name)
            return {"error": motivo}

        # 3. Guardar o .txt local dentro de outputs/<cliente_seguro>/ (sem path traversal)
        base_name = os.path.splitext(os.path.basename(original_filename))[0] or "video"
        output_dir = caminho_dentro_de(OUTPUTS_DIR, nome_cliente_seguro(client_name))
        os.makedirs(output_dir, exist_ok=True)
        output_file_path = caminho_dentro_de(output_dir, f"{base_name}.txt")
        with open(output_file_path, 'w', encoding='utf-8') as f:
            f.write(final_description)

        # 4. Enviar o texto para a pasta de origem no Google Drive
        drive_txt_id = None
        if drive_folder_id:
            drive_txt_id = _upload_txt_to_drive(drive_folder_id, client_name, base_name, final_description)

        # 5. Só agora, com tudo entregue, registar o vídeo como "caption_drafted"
        if video_file_id:
            db.mark_caption_drafted(video_file_id, final_description, output_file_path, drive_txt_id,
                                    client_name=client_name)

        # Resumo curto (sem despejar a descrição completa nos logs)
        print(f"[deliver_content_node] ✅ [{client_name}] '{original_filename}' entregue ({len(final_description)} caracteres).")
        return {}
    except Exception as e:
        motivo = f"Falha na entrega: {e}"
        _registar_erro(video_file_id, motivo, client_name)
        return {"error": motivo}
    finally:
        # Limpar sempre o MP4 temporário, mesmo quando houve erro
        _remover_temporario(video_path)
