"""
Persistência em SQLite com máquina de estados por vídeo.

Regras deste módulo:
- Só queries parametrizadas (?), nunca strings formatadas com dados externos.
- Uma ligação curta por operação, protegida por um lock global, para as threads
  de processamento nunca colidirem ("database is locked").
- Modo WAL e chaves estrangeiras ativas em todas as ligações.
"""
import json
import logging
import os
import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class VideoState:
    """Estados possíveis de um vídeo (ver docs/ARQUITETURA.md)."""
    DISCOVERED = "discovered"
    ANALYZED = "analyzed"
    CAPTION_DRAFTED = "caption_drafted"
    CAPTION_APPROVED = "caption_approved"
    MEDIA_UPLOADED = "media_uploaded"
    POSTIZ_DRAFT = "postiz_draft"
    SCHEDULED = "scheduled"
    PUBLISHED = "published"
    ERROR = "error"
    EXCLUDED = "excluded"


VALID_VIDEO_STATES = frozenset({
    VideoState.DISCOVERED, VideoState.ANALYZED, VideoState.CAPTION_DRAFTED,
    VideoState.CAPTION_APPROVED, VideoState.MEDIA_UPLOADED, VideoState.POSTIZ_DRAFT,
    VideoState.SCHEDULED, VideoState.PUBLISHED, VideoState.ERROR, VideoState.EXCLUDED,
})

# Estados em que o vídeo já foi tratado (ou excluído) e não deve voltar a ser processado.
# "discovered", "analyzed" e "error" ficam de fora: esses vídeos voltam a ser tentados.
PROCESSED_STATES = frozenset({
    VideoState.CAPTION_DRAFTED, VideoState.CAPTION_APPROVED, VideoState.MEDIA_UPLOADED,
    VideoState.POSTIZ_DRAFT, VideoState.SCHEDULED, VideoState.PUBLISHED, VideoState.EXCLUDED,
})

_SCHEMA = """
CREATE TABLE IF NOT EXISTS videos (
    video_id TEXT PRIMARY KEY,
    client_name TEXT NOT NULL,
    file_name TEXT,
    drive_folder_id TEXT,
    state TEXT NOT NULL,
    scenario TEXT,
    caption_text TEXT,
    local_output_path TEXT,
    drive_txt_id TEXT,
    attempts INTEGER NOT NULL DEFAULT 0,
    last_error TEXT,
    post_kind TEXT,
    drafted_order INTEGER,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_videos_client_state ON videos(client_name, state);
CREATE TABLE IF NOT EXISTS posts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    video_id TEXT NOT NULL REFERENCES videos(video_id) ON DELETE CASCADE,
    platform TEXT NOT NULL,
    postiz_media_url TEXT,
    postiz_post_id TEXT,
    publish_date TEXT,
    state TEXT NOT NULL,
    last_error TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(video_id, platform)
);
"""

# Lock global: serializa as escritas e leituras feitas pelas várias threads
_lock = threading.RLock()
_db_path = None


def _agora() -> str:
    """Data e hora atuais em UTC, formato ISO 8601."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _caminho() -> str:
    """Caminho da base de dados: o definido em init_db() ou o de config/settings.py."""
    if _db_path:
        return _db_path
    from config.settings import SQLITE_DB_PATH
    return SQLITE_DB_PATH


@contextmanager
def _ligacao():
    """
    Abre uma ligação curta com WAL e chaves estrangeiras ativas.
    Faz commit no fim (ou rollback em caso de erro) e fecha sempre a ligação.
    """
    with _lock:
        conn = sqlite3.connect(_caminho(), timeout=30)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def init_db(db_path: str | None = None) -> str:
    """
    Cria a pasta e as tabelas (se não existirem) e devolve o caminho usado.
    Se db_path for indicado, passa a ser o caminho usado por todo o módulo.
    """
    global _db_path
    if db_path:
        _db_path = db_path
    caminho = _caminho()
    pasta = os.path.dirname(os.path.abspath(caminho))
    os.makedirs(pasta, exist_ok=True)
    with _ligacao() as conn:
        conn.executescript(_SCHEMA)
        _migrar_colunas(conn)
    return caminho


def _migrar_colunas(conn: sqlite3.Connection) -> None:
    """
    Migração segura e idempotente para bases já existentes.
    A coluna scenario já existia; post_kind e drafted_order podem faltar em ficheiros antigos.
    """
    colunas = {linha[1] for linha in conn.execute("PRAGMA table_info(videos)")}
    if "post_kind" not in colunas:
        conn.execute("ALTER TABLE videos ADD COLUMN post_kind TEXT")
        logger.info("Migração SQLite: coluna post_kind adicionada à tabela videos", extra={"stage": "db"})
    if "drafted_order" not in colunas:
        # Ordem de entrega por cliente: desempata quando duas marcações caem no mesmo segundo.
        conn.execute("ALTER TABLE videos ADD COLUMN drafted_order INTEGER")
        logger.info("Migração SQLite: coluna drafted_order adicionada à tabela videos", extra={"stage": "db"})


def migrate_from_legacy_json(json_path: str) -> int:
    """
    Importa os IDs do antigo processed_videos.json como "caption_drafted".
    É idempotente (INSERT OR IGNORE) e não apaga o ficheiro antigo.
    Devolve o número de vídeos novos importados.
    """
    if not os.path.exists(json_path):
        return 0
    try:
        with open(json_path, "r", encoding="utf-8") as f:
            ids = json.load(f)
    except (OSError, ValueError) as e:
        logger.warning("Não foi possível ler o JSON antigo %s: %s", json_path, e, extra={"stage": "migracao"})
        return 0
    if not isinstance(ids, list):
        return 0

    agora = _agora()
    linhas = [
        (vid, "legacy", VideoState.CAPTION_DRAFTED, agora, agora)
        for vid in ids if isinstance(vid, str) and vid
    ]
    with _ligacao() as conn:
        antes = conn.total_changes
        conn.executemany(
            "INSERT OR IGNORE INTO videos (video_id, client_name, state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?)",
            linhas,
        )
        return conn.total_changes - antes


def is_processed(video_id: str) -> bool:
    """True se o vídeo estiver num estado de já tratado (ver PROCESSED_STATES)."""
    video = get_video(video_id)
    return bool(video) and video["state"] in PROCESSED_STATES


def get_processed_ids() -> set:
    """Conjunto de IDs que não devem voltar a ser processados."""
    estados = sorted(PROCESSED_STATES)
    marcadores = ",".join("?" for _ in estados)  # só "?", nunca valores
    with _ligacao() as conn:
        linhas = conn.execute(f"SELECT video_id FROM videos WHERE state IN ({marcadores})", estados).fetchall()
    return {linha["video_id"] for linha in linhas}


def record_discovered(video_id: str, client_name: str, file_name: str | None, drive_folder_id: str | None) -> None:
    """
    Regista um vídeo encontrado na pasta do cliente.
    Se já existir, só atualiza os metadados (mantém o estado, as tentativas e o último erro).
    """
    agora = _agora()
    with _ligacao() as conn:
        conn.execute(
            "INSERT INTO videos (video_id, client_name, file_name, drive_folder_id, state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(video_id) DO UPDATE SET "
            "client_name = excluded.client_name, "
            "file_name = COALESCE(excluded.file_name, videos.file_name), "
            "drive_folder_id = COALESCE(excluded.drive_folder_id, videos.drive_folder_id), "
            "updated_at = excluded.updated_at",
            (video_id, client_name, file_name, drive_folder_id, VideoState.DISCOVERED, agora, agora),
        )


def mark_caption_drafted(video_id: str, caption_text: str, local_output_path: str | None,
                         drive_txt_id: str | None, client_name: str = "desconhecido",
                         scenario: str | None = None, post_kind: str | None = None) -> None:
    """Marca o vídeo como "caption_drafted" (descrição entregue) e limpa o último erro."""
    agora = _agora()
    with _ligacao() as conn:
        # Número crescente por cliente: a última principal não depende só do relógio ao segundo.
        atual = conn.execute(
            "SELECT COALESCE(MAX(drafted_order), 0) FROM videos WHERE client_name = ?",
            (client_name,),
        ).fetchone()[0]
        ordem = int(atual) + 1
        conn.execute(
            "INSERT INTO videos (video_id, client_name, state, caption_text, local_output_path, drive_txt_id, "
            "scenario, post_kind, drafted_order, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(video_id) DO UPDATE SET state = excluded.state, caption_text = excluded.caption_text, "
            "local_output_path = excluded.local_output_path, drive_txt_id = excluded.drive_txt_id, "
            "scenario = COALESCE(excluded.scenario, videos.scenario), "
            "post_kind = COALESCE(excluded.post_kind, videos.post_kind), "
            "drafted_order = excluded.drafted_order, "
            "last_error = NULL, updated_at = excluded.updated_at",
            (video_id, client_name, VideoState.CAPTION_DRAFTED, caption_text, local_output_path, drive_txt_id,
             scenario, post_kind, ordem, agora, agora),
        )


def mark_error(video_id: str, error_message: str, client_name: str = "desconhecido") -> None:
    """Marca o vídeo como "error", soma uma tentativa falhada e guarda o motivo."""
    agora = _agora()
    with _ligacao() as conn:
        conn.execute(
            "INSERT INTO videos (video_id, client_name, state, attempts, last_error, created_at, updated_at) "
            "VALUES (?, ?, ?, 1, ?, ?, ?) "
            "ON CONFLICT(video_id) DO UPDATE SET state = excluded.state, attempts = videos.attempts + 1, "
            "last_error = excluded.last_error, updated_at = excluded.updated_at",
            (video_id, client_name, VideoState.ERROR, error_message, agora, agora),
        )


def get_video(video_id: str) -> dict | None:
    """Devolve o registo do vídeo como dicionário, ou None se não existir."""
    with _ligacao() as conn:
        linha = conn.execute("SELECT * FROM videos WHERE video_id = ?", (video_id,)).fetchone()
    return dict(linha) if linha else None


def list_failed(client_name: str | None = None) -> list:
    """Lista os vídeos em estado "error" (opcionalmente só de um cliente)."""
    query = "SELECT * FROM videos WHERE state = ?"
    params: list = [VideoState.ERROR]
    if client_name is not None:
        query += " AND client_name = ?"
        params.append(client_name)
    with _ligacao() as conn:
        return [dict(r) for r in conn.execute(query + " ORDER BY updated_at", params).fetchall()]


def get_stats(client_name: str | None = None) -> dict:
    """Número de vídeos por estado (opcionalmente só de um cliente)."""
    query = "SELECT state, COUNT(*) AS total FROM videos"
    params: list = []
    if client_name is not None:
        query += " WHERE client_name = ?"
        params.append(client_name)
    with _ligacao() as conn:
        return {r["state"]: r["total"] for r in conn.execute(query + " GROUP BY state", params).fetchall()}


def get_stats_by_client() -> dict:
    """Número de vídeos por cliente e por estado: {cliente: {estado: total}}."""
    with _ligacao() as conn:
        linhas = conn.execute(
            "SELECT client_name, state, COUNT(*) AS total FROM videos GROUP BY client_name, state ORDER BY client_name, state"
        ).fetchall()
    resultado: dict = {}
    for r in linhas:
        resultado.setdefault(r["client_name"], {})[r["state"]] = r["total"]
    return resultado


def listar_cenarios_cliente(client_name: str) -> list[str]:
    """Cenários já usados por este cliente (etiquetas normalizadas), para o Gemini as reutilizar."""
    with _ligacao() as conn:
        linhas = conn.execute(
            "SELECT DISTINCT scenario FROM videos "
            "WHERE client_name = ? AND scenario IS NOT NULL AND scenario != '' "
            "ORDER BY scenario",
            (client_name,),
        ).fetchall()
    return [linha["scenario"] for linha in linhas]


def ultimo_cenario_principal(client_name: str, excluir_video_id: str | None = None) -> str | None:
    """
    Cenário da última publicação principal já entregue deste cliente.
    Publicações "teste" e linhas antigas sem post_kind não entram na comparação.
    """
    estados = sorted(PROCESSED_STATES)
    marcadores = ",".join("?" for _ in estados)
    query = (
        f"SELECT scenario FROM videos WHERE client_name = ? AND post_kind = ? "
        f"AND state IN ({marcadores}) AND scenario IS NOT NULL AND scenario != ''"
    )
    params: list = [client_name, "principal", *estados]
    if excluir_video_id:
        query += " AND video_id != ?"
        params.append(excluir_video_id)
    # drafted_order desempata entregas no mesmo segundo; video_id só entra se ainda faltar ordem.
    query += " ORDER BY COALESCE(drafted_order, 0) DESC, updated_at DESC, created_at DESC, video_id DESC LIMIT 1"
    with _ligacao() as conn:
        linha = conn.execute(query, params).fetchone()
    return linha["scenario"] if linha else None


def db_exists() -> bool:
    """True se o ficheiro da base de dados já existir (usado no --dry-run para não criar nada)."""
    return os.path.exists(_caminho())
