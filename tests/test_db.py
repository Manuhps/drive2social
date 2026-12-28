import json
import sqlite3
import threading

import pytest

from storage import db as DB


def test_tabelas_e_pragmas(db_isolada, tmp_path):
    conn = sqlite3.connect(tmp_path / "teste.db")
    tabelas = {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    assert {"videos", "posts"} <= tabelas
    # O modo WAL fica gravado no ficheiro
    assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
    conn.close()
    # As chaves estrangeiras são ativadas em cada ligação do módulo
    with DB._ligacao() as c:
        assert c.execute("PRAGMA foreign_keys").fetchone()[0] == 1


def test_init_db_idempotente(db_isolada, tmp_path):
    assert DB.init_db() == str(tmp_path / "teste.db")
    assert DB.init_db() == str(tmp_path / "teste.db")


def test_estados_coerentes():
    assert DB.PROCESSED_STATES <= DB.VALID_VIDEO_STATES
    for estado in ("discovered", "analyzed", "error"):
        assert estado not in DB.PROCESSED_STATES


def test_ciclo_de_vida_completo(db_isolada):
    DB.record_discovered("v1", "cliente", "a.mp4", "pasta_1")
    assert DB.get_video("v1")["state"] == "discovered"
    assert not DB.is_processed("v1")

    DB.mark_error("v1", "timeout")
    DB.mark_error("v1", "503")
    registo = DB.get_video("v1")
    assert registo["state"] == "error" and registo["attempts"] == 2 and registo["last_error"] == "503"
    assert not DB.is_processed("v1")

    # Nova descoberta mantém o estado, as tentativas e os metadados
    DB.record_discovered("v1", "cliente", None, None)
    registo = DB.get_video("v1")
    assert registo["state"] == "error" and registo["attempts"] == 2 and registo["file_name"] == "a.mp4"

    DB.mark_caption_drafted("v1", "Olá", "/tmp/a.txt", "txt_1")
    registo = DB.get_video("v1")
    assert registo["state"] == "caption_drafted" and registo["last_error"] is None
    assert registo["caption_text"] == "Olá" and registo["drive_txt_id"] == "txt_1"
    assert DB.is_processed("v1")
    assert DB.get_processed_ids() == {"v1"}


@pytest.mark.parametrize("estado,esperado", [
    ("discovered", False), ("analyzed", False), ("error", False),
    ("caption_drafted", True), ("published", True), ("excluded", True),
])
def test_is_processed_por_estado(db_isolada, estado, esperado):
    DB.record_discovered("v", "c", "a.mp4", "p")
    with DB._ligacao() as conn:
        conn.execute("UPDATE videos SET state = ? WHERE video_id = ?", (estado, "v"))
    assert DB.is_processed("v") is esperado


def test_list_failed_e_stats(db_isolada):
    DB.record_discovered("a", "c1", "a.mp4", "p")
    DB.mark_error("a", "x", client_name="c1")
    DB.mark_error("b", "y", client_name="c2")
    DB.mark_caption_drafted("c", "t", None, None, client_name="c1")
    assert {v["video_id"] for v in DB.list_failed()} == {"a", "b"}
    assert [v["video_id"] for v in DB.list_failed("c1")] == ["a"]
    assert DB.get_stats() == {"error": 2, "caption_drafted": 1}
    assert DB.get_stats("c1") == {"error": 1, "caption_drafted": 1}


def test_queries_parametrizadas_resistem_a_injecao(db_isolada):
    malicioso = "x'); DROP TABLE videos; --"
    DB.record_discovered(malicioso, malicioso, malicioso, malicioso)
    assert DB.get_video(malicioso)["client_name"] == malicioso
    assert DB.list_failed("' OR '1'='1") == []
    assert DB.get_stats("' OR '1'='1") == {}
    # A tabela continua lá
    assert DB.get_stats() == {"discovered": 1}


def test_posts_cascade_e_unicidade(db_isolada):
    DB.record_discovered("v", "c", "a.mp4", "p")
    agora = DB._agora()
    with DB._ligacao() as conn:
        conn.execute("INSERT INTO posts (video_id, platform, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                     ("v", "instagram", "postiz_draft", agora, agora))
    with pytest.raises(sqlite3.IntegrityError):
        with DB._ligacao() as conn:
            conn.execute("INSERT INTO posts (video_id, platform, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                         ("v", "instagram", "postiz_draft", agora, agora))
    with pytest.raises(sqlite3.IntegrityError):
        with DB._ligacao() as conn:
            conn.execute("INSERT INTO posts (video_id, platform, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                         ("nao_existe", "tiktok", "postiz_draft", agora, agora))
    with DB._ligacao() as conn:
        conn.execute("DELETE FROM videos WHERE video_id = ?", ("v",))
        assert conn.execute("SELECT COUNT(*) FROM posts").fetchone()[0] == 0


def test_migracao_json_idempotente(db_isolada, tmp_path):
    antigo = tmp_path / "processed_videos.json"
    antigo.write_text(json.dumps(["a", "b", "", 5]))
    DB.mark_error("b", "falhou antes")  # já existe: não pode ser substituído
    assert DB.migrate_from_legacy_json(str(antigo)) == 1
    assert DB.migrate_from_legacy_json(str(antigo)) == 0
    assert DB.get_video("a")["state"] == "caption_drafted" and DB.get_video("a")["client_name"] == "legacy"
    assert DB.get_video("b")["state"] == "error"
    # O ficheiro antigo não é apagado
    assert antigo.exists()


@pytest.mark.parametrize("conteudo", [None, "{ corrompido", '{"nao": "lista"}'])
def test_migracao_json_em_falta_ou_invalido(db_isolada, tmp_path, conteudo):
    antigo = tmp_path / "processed_videos.json"
    if conteudo is not None:
        antigo.write_text(conteudo)
    assert DB.migrate_from_legacy_json(str(antigo)) == 0
    assert DB.get_stats() == {}


def test_migracao_post_kind_idempotente(tmp_path, monkeypatch):
    # Base antiga sem a coluna post_kind: a migração acrescenta-a e pode repetir-se.
    caminho = tmp_path / "antiga.db"
    conn = sqlite3.connect(caminho)
    conn.execute(
        "CREATE TABLE videos (video_id TEXT PRIMARY KEY, client_name TEXT NOT NULL, file_name TEXT, "
        "drive_folder_id TEXT, state TEXT NOT NULL, scenario TEXT, caption_text TEXT, local_output_path TEXT, "
        "drive_txt_id TEXT, attempts INTEGER NOT NULL DEFAULT 0, last_error TEXT, created_at TEXT NOT NULL, "
        "updated_at TEXT NOT NULL)"
    )
    conn.commit()
    conn.close()
    monkeypatch.setattr(DB, "_db_path", None)
    DB.init_db(str(caminho))
    DB.init_db(str(caminho))
    with DB._ligacao() as c:
        colunas = {linha[1] for linha in c.execute("PRAGMA table_info(videos)")}
    assert "post_kind" in colunas and "scenario" in colunas and "drafted_order" in colunas


def test_grava_scenario_e_post_kind(db_isolada):
    DB.mark_caption_drafted("v1", "txt", None, None, client_name="loja", scenario="carro", post_kind="principal")
    registo = DB.get_video("v1")
    assert registo["scenario"] == "carro" and registo["post_kind"] == "principal"


def test_ultimo_cenario_principal_ignora_teste(db_isolada):
    DB.mark_caption_drafted("v1", "t", None, None, client_name="loja", scenario="carro", post_kind="principal")
    DB.mark_caption_drafted("v2", "t", None, None, client_name="loja", scenario="rua", post_kind="teste")
    assert DB.ultimo_cenario_principal("loja") == "carro"
    assert DB.ultimo_cenario_principal("loja", excluir_video_id="v1") is None
    assert DB.listar_cenarios_cliente("loja") == ["carro", "rua"]


def test_ultimo_cenario_deterministico_no_mesmo_segundo(db_isolada, monkeypatch):
    # Duas entregas no mesmo segundo: a ordem fica definida por drafted_order, não pelo relógio.
    monkeypatch.setattr(DB, "_agora", lambda: "2026-12-28T12:00:00+00:00")
    DB.mark_caption_drafted("v1", "t", None, None, client_name="loja", scenario="carro", post_kind="principal")
    DB.mark_caption_drafted("v2", "t", None, None, client_name="loja", scenario="rua", post_kind="principal")
    assert DB.get_video("v1")["updated_at"] == DB.get_video("v2")["updated_at"]
    assert DB.get_video("v1")["drafted_order"] == 1
    assert DB.get_video("v2")["drafted_order"] == 2
    assert DB.ultimo_cenario_principal("loja") == "rua"


def test_concorrencia_10_threads(db_isolada):
    # 10 threads a escrever ao mesmo tempo no mesmo ficheiro: sem "database is locked"
    erros = []

    def trabalhar(n):
        try:
            for i in range(20):
                vid = f"t{n}_{i}"
                DB.record_discovered(vid, f"c{n}", f"{vid}.mp4", "p")
                if i % 2:
                    DB.mark_error(vid, "falhou")
                else:
                    DB.mark_caption_drafted(vid, "ok", None, None)
        except Exception as e:  # noqa: BLE001
            erros.append(e)

    threads = [threading.Thread(target=trabalhar, args=(n,)) for n in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert erros == []
    assert DB.get_stats() == {"error": 100, "caption_drafted": 100}
