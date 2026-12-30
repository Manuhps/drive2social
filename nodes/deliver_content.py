import io
import json
import logging
import os
import threading

from agent.graph import AgentState
from config.validation import caminho_dentro_de, nome_cliente_seguro
from storage import db
from utils.content import POST_KIND_PRINCIPAL, formatar_txt, normalizar_cenario
from utils.retry import executar_com_retry

logger = logging.getLogger(__name__)

OUTPUTS_DIR = os.path.join(os.path.dirname(__file__), '..', 'outputs')

# Um lock por cliente: no pipeline real, até 5 vídeos do mesmo cliente correm em paralelo.
# A leitura do último cenário principal e a marcação caption_drafted têm de ficar ordenadas,
# senão dois vídeos do mesmo cenário podem ambos sair sem scenario_repeats_last.
_locks_entrega: dict[str, threading.Lock] = {}
_locks_entrega_meta = threading.Lock()


def _lock_entrega_cliente(client_name: str) -> threading.Lock:
    """Devolve o lock de entrega deste cliente, criando-o na primeira utilização."""
    chave = nome_cliente_seguro(client_name)
    with _locks_entrega_meta:
        lock = _locks_entrega.get(chave)
        if lock is None:
            lock = threading.Lock()
            _locks_entrega[chave] = lock
        return lock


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
    pedido = service.files().create(body=file_metadata, media_body=media, fields='id')
    # Upload com retries em falhas transitórias; erros 4xx falham logo
    file = executar_com_retry(pedido.execute, operacao="drive_upload", contexto={"client": client_name})
    logger.info("Descrição carregada para o Drive: %s_descricao.txt", base_name,
                extra={"client": client_name, "stage": "deliver"})
    return file.get('id')


def _remover_temporario(video_path):
    """
    Remove o MP4 temporário (com ou sem erro), para não acumular ficheiros no disco.
    """
    if video_path and video_path != "SKIP_NO_NEW_VIDEOS" and os.path.exists(video_path):
        try:
            os.remove(video_path)
            logger.debug("Ficheiro temporário eliminado: %s", video_path, extra={"stage": "cleanup"})
        except Exception as e:
            logger.warning("Não foi possível eliminar o ficheiro temporário %s", video_path,
                           extra={"stage": "cleanup", "error": str(e)})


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
        logger.error("Não foi possível registar o erro na base de dados",
                     extra={"video_id": video_file_id, "stage": "deliver", "error": str(e)})


def _cenario_repete_ultimo(client_name: str, post_kind: str, scenario: str | None, video_id: str | None) -> bool:
    """
    True se esta publicação principal repetir o cenário da última principal já entregue.
    Publicações teste nunca disparam o aviso. Não bloqueia a entrega.
    """
    if post_kind != POST_KIND_PRINCIPAL or not scenario:
        return False
    ultimo = db.ultimo_cenario_principal(client_name, excluir_video_id=video_id)
    # Compara sem acentos, para «Escritório» e «escritorio» contarem como o mesmo cenário.
    return bool(ultimo) and normalizar_cenario(ultimo) == normalizar_cenario(scenario)


def deliver_content_node(state: AgentState) -> dict:
    """
    Nó de Entrega.
    Só grava o .txt e o .json, faz upload do .txt e marca como "caption_drafted" se não houver erro.
    Em caso de erro, marca o vídeo como "error" e ele volta a ser tentado na próxima execução.
    """
    client_name = state.get("client_name") or "Desconhecido"
    final_description = state.get("final_description")
    video_path = state.get("video_path")
    video_file_id = state.get("video_file_id")
    original_filename = state.get("original_filename") or "video.mp4"
    drive_folder_id = state.get("drive_folder_id")
    pacote = state.get("content_package")
    post_kind = state.get("post_kind") or (pacote or {}).get("post_kind") or POST_KIND_PRINCIPAL
    scenario = state.get("scenario") or (pacote or {}).get("scenario")

    try:
        # 1. Fluxo saltado por falta de vídeos novos
        if final_description == "SKIP_NO_NEW_VIDEOS" or video_path == "SKIP_NO_NEW_VIDEOS":
            logger.info("Sem novos conteúdos para entregar", extra={"client": client_name, "stage": "deliver"})
            return {}

        # Um rascunho rejeitado nunca segue para o Drive nem para uma publicação.
        if (pacote or {}).get("estado") == "rascunho_rejeitado":
            motivo = state.get("error") or "Rascunho rejeitado: não pode ser entregue."
            logger.error("%s não entregue; o rascunho rejeitado não é uma legenda final", original_filename,
                         extra={"client": client_name, "video_id": video_file_id, "stage": "deliver", "error": motivo})
            _registar_erro(video_file_id, motivo, client_name)
            return {"error": motivo}

        # 2. Houve erro num nó anterior ou a descrição está vazia: não entregar, registar o erro
        erro = state.get("error")
        if erro or not final_description:
            motivo = erro or "Descrição vazia."
            logger.error("%s não entregue; registado como erro para nova tentativa", original_filename,
                         extra={"client": client_name, "video_id": video_file_id, "stage": "deliver", "error": motivo})
            _registar_erro(video_file_id, motivo, client_name)
            return {"error": motivo}

        # 3. Guardar o .txt e o .json locais dentro de outputs/<cliente_seguro>/ (sem path traversal)
        base_name = os.path.splitext(os.path.basename(original_filename))[0] or "video"
        output_dir = caminho_dentro_de(OUTPUTS_DIR, nome_cliente_seguro(client_name))
        os.makedirs(output_dir, exist_ok=True)
        output_file_path = caminho_dentro_de(output_dir, f"{base_name}.txt")
        json_file_path = caminho_dentro_de(output_dir, f"{base_name}.json")

        # Serializa a entrega por cliente: fetch e Gemini continuam em paralelo;
        # só a sinalização do cenário e o registo ficam ordenados.
        with _lock_entrega_cliente(client_name):
            # Sinaliza repetição de cenário só para publicações principais; não bloqueia.
            repeats = False
            if pacote:
                repeats = _cenario_repete_ultimo(client_name, post_kind, scenario, video_file_id)
                pacote = {**pacote, "scenario_repeats_last": repeats, "post_kind": post_kind, "scenario": scenario}
                final_description = formatar_txt(pacote)
                with open(json_file_path, "w", encoding="utf-8") as f:
                    json.dump(pacote, f, ensure_ascii=False, indent=2)
                    f.write("\n")

            with open(output_file_path, 'w', encoding='utf-8') as f:
                f.write(final_description)

            # 4. Enviar o texto para a pasta de origem no Google Drive
            drive_txt_id = None
            if drive_folder_id:
                drive_txt_id = _upload_txt_to_drive(drive_folder_id, client_name, base_name, final_description)

            # 5. Só agora, com tudo entregue, registar o vídeo como "caption_drafted"
            if video_file_id:
                db.mark_caption_drafted(
                    video_file_id, final_description, output_file_path, drive_txt_id,
                    client_name=client_name, scenario=scenario, post_kind=post_kind,
                )

        # Resumo curto (sem despejar a descrição completa nos logs)
        logger.info("%s entregue (%d caracteres)", original_filename, len(final_description),
                    extra={"client": client_name, "video_id": video_file_id, "stage": "deliver"})
        if repeats:
            logger.info("Cenário repetido face à última publicação principal",
                        extra={"client": client_name, "video_id": video_file_id, "stage": "deliver"})
        return {"content_package": pacote} if pacote else {}
    except Exception as e:
        motivo = f"Falha na entrega: {e}"
        _registar_erro(video_file_id, motivo, client_name)
        return {"error": motivo}
    finally:
        # Limpar sempre o MP4 temporário, mesmo quando houve erro
        _remover_temporario(video_path)
