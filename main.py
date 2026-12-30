"""
Ponto de entrada e CLI do drive2social.

Exemplos:
    python main.py                          # todos os clientes ativos
    python main.py --client loja --dry-run  # só mostra o que seria processado
    python main.py --retry-failed           # volta a tentar os vídeos em erro
    python main.py --stats                  # resumo por cliente e estado
"""
import argparse
import concurrent.futures
import logging
import os
import sys
import time

from langgraph.graph import END, START, StateGraph

import config.settings as settings
from agent.graph import AgentState
from config.schemas import ClientConfig, ConfigError, load_clients_config
from nodes.deliver_content import deliver_content_node
from nodes.fetch_video import fetch_video_node, get_unprocessed_videos_list
from nodes.generate_description import generate_description_node
from storage import db
from utils.llm import ConfigLLMInvalida, validar_config_llm
from utils.logging_config import configurar_logging

logger = logging.getLogger("drive2social")

# Cooldown entre clientes para evitar rate limiting (503) da API do Gemini
COOLDOWN_BETWEEN_CLIENTS = 5
MAX_WORKERS = 5
# Número de vídeos por cliente e execução quando o cliente não define max_videos_per_run
VIDEOS_POR_EXECUCAO = 5
_RAIZ = os.path.dirname(os.path.abspath(__file__))
CLIENTS_FILE = os.path.join(_RAIZ, "config", "clients.json")
# Ficheiro de estado antigo (antes do SQLite), importado uma vez no arranque
LEGACY_JSON_PATH = os.path.join(_RAIZ, "database", "processed_videos.json")

# Códigos de saída
SAIDA_OK = 0
SAIDA_FALHAS = 1
SAIDA_CONFIG = 2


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


def process_single_video(app, client_name: str, drive_folder_id: str, video_data: dict, prompt_context: str | None = None,
                         platforms: list | None = None, allow_hashtags: bool = False, allow_emojis: bool = False,
                         post_kind: str = "principal", legal_note: str | None = None,
                         audience: str | None = None, caption_examples: list | None = None):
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
        "prompt_context": prompt_context,
        "platforms": platforms,
        "allow_hashtags": allow_hashtags,
        "allow_emojis": allow_emojis,
        "post_kind": post_kind,
        "content_package": None,
        "scenario": None,
        "legal_note": legal_note,
        "audience": audience,
        "caption_examples": caption_examples or [],
    }
    result = app.invoke(current_state)
    return result, time.time() - start_time


def build_parser() -> argparse.ArgumentParser:
    """Define os argumentos da linha de comandos."""
    parser = argparse.ArgumentParser(
        prog="python main.py",
        description="Gera descrições para redes sociais a partir de vídeos em pastas do Google Drive.",
    )
    parser.add_argument("--client", action="append", metavar="NOME",
                        help="Processa só este cliente (pode repetir-se). Por defeito: todos os ativos.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Mostra os vídeos que seriam processados, sem descarregar, chamar o modelo nem gravar nada.")
    parser.add_argument("--retry-failed", action="store_true",
                        help="Processa só os vídeos em estado 'error' na base de dados.")
    parser.add_argument("--stats", action="store_true",
                        help="Mostra o número de vídeos por cliente e estado e termina (sem Drive nem modelo).")
    parser.add_argument("--log-format", choices=["text", "json"], default=None,
                        help="Formato dos logs (por defeito LOG_FORMAT ou 'text').")
    parser.add_argument("--log-level", choices=["DEBUG", "INFO", "WARNING", "ERROR"], default=None,
                        help="Nível dos logs (por defeito LOG_LEVEL ou 'INFO').")
    parser.add_argument("--post-kind", choices=["principal", "teste"], default=None,
                        help="Sobrepõe o tipo de publicação do cliente (principal ou teste). Por defeito usa a configuração.")
    return parser


def print_stats() -> int:
    """Imprime no stdout o resumo da base de dados por cliente e estado."""
    if not db.db_exists():
        print("Ainda não existe base de dados. Corre a pipeline pelo menos uma vez.")
        return SAIDA_OK
    db.init_db()
    por_cliente = db.get_stats_by_client()
    if not por_cliente:
        print("A base de dados está vazia.")
        return SAIDA_OK
    print("Vídeos por cliente e estado:")
    for cliente, estados in por_cliente.items():
        total = sum(estados.values())
        detalhe = ", ".join(f"{estado}={n}" for estado, n in sorted(estados.items()))
        print(f"  {cliente}: {total} ({detalhe})")
    return SAIDA_OK


def select_clients(clientes: list[ClientConfig], pedidos: list[str] | None) -> list[ClientConfig]:
    """
    Escolhe os clientes a processar. Sem --client: todos os ativos.
    Com --client: os indicados (um nome inexistente levanta ConfigError; inativos são saltados com aviso).
    """
    if not pedidos:
        return [c for c in clientes if c.active]
    por_nome = {c.name: c for c in clientes}
    desconhecidos = [n for n in pedidos if n not in por_nome]
    if desconhecidos:
        raise ConfigError(f"Cliente(s) não encontrado(s) em config/clients.json: {', '.join(desconhecidos)}")
    escolhidos = []
    for nome in dict.fromkeys(pedidos):
        if por_nome[nome].active:
            escolhidos.append(por_nome[nome])
        else:
            logger.warning("Cliente inativo (active=false); saltado", extra={"client": nome})
    return escolhidos


def _videos_candidatos(cliente: ClientConfig, retry_failed: bool, dry_run: bool) -> list[dict]:
    """Lista os vídeos a processar: os em erro (--retry-failed) ou os novos no Drive."""
    limite = cliente.max_videos_per_run or VIDEOS_POR_EXECUCAO
    if retry_failed:
        if dry_run and not db.db_exists():
            return []
        falhados = db.list_failed(cliente.name)
        return [{"id": v["video_id"], "name": v["file_name"] or f"{v['video_id']}.mp4"} for v in falhados][:limite]
    if dry_run and not db.db_exists():
        # Sem base de dados não há nada processado; listar sem criar ficheiros
        from nodes.fetch_video import _get_drive_service, _list_all_mp4
        return _list_all_mp4(_get_drive_service(), cliente.drive_folder_id)[:limite]
    return get_unprocessed_videos_list(cliente.name, cliente.drive_folder_id, limit=limite)


def run(args) -> int:
    """Executa a pipeline segundo os argumentos. Devolve o código de saída."""
    try:
        clientes = select_clients(load_clients_config(CLIENTS_FILE), args.client)
    except ConfigError as e:
        logger.error(str(e), extra={"stage": "config"})
        return SAIDA_CONFIG

    logger.info("%d cliente(s) selecionado(s)", len(clientes), extra={"stage": "config"})

    # O --dry-run não chama o modelo; nas outras execuções a configuração do LLM falha logo no arranque
    if not args.dry_run:
        try:
            config_llm = validar_config_llm()
        except ConfigLLMInvalida as e:
            logger.error(str(e), extra={"stage": "config"})
            return SAIDA_CONFIG
        logger.info("Fornecedor de LLM: %s (%s)", config_llm["fornecedor"], config_llm["modelo"], extra={"stage": "config"})

    # No --dry-run a base de dados não é criada nem alterada
    if not args.dry_run:
        caminho_db = db.init_db()
        importados = db.migrate_from_legacy_json(LEGACY_JSON_PATH)
        logger.info("Base de dados: %s (%d importado(s) do JSON antigo)", caminho_db, importados, extra={"stage": "db"})

    app = None if args.dry_run else build_app()
    successes = 0
    failures = 0

    for i, cliente in enumerate(clientes, 1):
        ctx = {"client": cliente.name}
        try:
            videos = _videos_candidatos(cliente, args.retry_failed, args.dry_run)
        except Exception as e:
            logger.error("Erro ao listar vídeos", extra={**ctx, "stage": "list", "error": str(e)})
            failures += 1
            continue

        if not videos:
            logger.info("Sem vídeos para processar", extra={**ctx, "stage": "list"})
            continue

        if args.dry_run:
            for v in videos:
                logger.info("[dry-run] Seria processado: %s", v.get("name"), extra={**ctx, "video_id": v.get("id")})
            continue

        logger.info("%d vídeo(s) a processar em paralelo", len(videos), extra={**ctx, "stage": "run"})
        ok_cliente = 0
        falhas_cliente = 0
        # A CLI sobrepõe o tipo da configuração; o Gemini nunca escolhe o tipo.
        tipo_publicacao = args.post_kind or cliente.post_kind
        with concurrent.futures.ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
            futures = {
                executor.submit(
                    process_single_video, app, cliente.name, cliente.drive_folder_id, v, cliente.prompt_context,
                    cliente.platforms, cliente.allow_hashtags, cliente.allow_emojis, tipo_publicacao,
                    cliente.legal_note, cliente.audience, cliente.caption_examples,
                ): v
                for v in videos
            }
            for future in concurrent.futures.as_completed(futures):
                v_data = futures[future]
                vctx = {**ctx, "video_id": v_data.get("id")}
                try:
                    result, elapsed = future.result()
                except Exception as e:
                    logger.error("Falha ao processar %s", v_data.get("name"), extra={**vctx, "error": str(e)})
                    falhas_cliente += 1
                    continue
                if result.get("error"):
                    logger.error("Vídeo falhou: %s", v_data.get("name"), extra={**vctx, "error": result["error"]})
                    falhas_cliente += 1
                elif result.get("final_description") != "SKIP_NO_NEW_VIDEOS":
                    logger.info("Vídeo concluído em %.0fs: %s", elapsed, v_data.get("name"), extra=vctx)
                    ok_cliente += 1

        successes += ok_cliente
        failures += falhas_cliente
        logger.info("Cliente concluído: %d entregue(s), %d falha(s)", ok_cliente, falhas_cliente, extra={**ctx, "stage": "run"})

        # Cooldown entre clientes para evitar rate limiting
        if i < len(clientes) and COOLDOWN_BETWEEN_CLIENTS:
            time.sleep(COOLDOWN_BETWEEN_CLIENTS)

    if args.dry_run:
        logger.info("Dry-run concluído: nada foi descarregado, gerado ou gravado", extra={"stage": "fim"})
        return SAIDA_FALHAS if failures else SAIDA_OK

    logger.info("Pipeline concluída: %d sucesso(s), %d falha(s)", successes, failures, extra={"stage": "fim"})
    if failures:
        logger.warning("Os vídeos com falha ficaram em 'error' e podem ser repetidos com --retry-failed", extra={"stage": "fim"})
    return SAIDA_FALHAS if failures else SAIDA_OK


def main(argv: list[str] | None = None) -> int:
    """Lê os argumentos, configura o logging e corre o modo pedido. Devolve o código de saída."""
    args = build_parser().parse_args(argv)
    try:
        configurar_logging(args.log_level or settings.LOG_LEVEL, args.log_format or settings.LOG_FORMAT)
    except ValueError as e:
        print(f"Erro: {e}", file=sys.stderr)
        return SAIDA_CONFIG
    if args.stats:
        return print_stats()
    return run(args)


if __name__ == "__main__":
    sys.exit(main())
