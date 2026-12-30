import json
import logging
import os
from unittest import mock

import pytest

import main
from storage import db


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    """Dois clientes (um inativo), sem cooldown e sem JSON antigo."""
    caminho = tmp_path / "clients.json"
    caminho.write_text(json.dumps([
        {"name": "loja", "drive_folder_id": "pasta_1"},
        {"name": "cafe", "drive_folder_id": "pasta_2"},
        {"name": "parado", "drive_folder_id": "pasta_3", "active": False},
    ]), encoding="utf-8")
    monkeypatch.setattr(main, "CLIENTS_FILE", str(caminho))
    monkeypatch.setattr(main, "LEGACY_JSON_PATH", str(tmp_path / "nao_existe.json"))
    monkeypatch.setattr(main, "COOLDOWN_BETWEEN_CLIENTS", 0)
    yield tmp_path
    logging.getLogger().handlers.clear()


def _app_ok():
    app = mock.MagicMock()
    app.invoke.side_effect = lambda estado: {**estado, "final_description": "ok"}
    return app


def test_por_defeito_corre_so_os_ativos(ambiente):
    lista = mock.Mock(return_value=[])
    with mock.patch.object(main, "build_app", return_value=_app_ok()), mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main([]) == 0
    assert [c.args[0] for c in lista.call_args_list] == ["loja", "cafe"]


def test_client_filtra(ambiente):
    lista = mock.Mock(return_value=[])
    with mock.patch.object(main, "build_app", return_value=_app_ok()), mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--client", "cafe"]) == 0
    assert [c.args[0] for c in lista.call_args_list] == ["cafe"]


def test_client_repetivel(ambiente):
    lista = mock.Mock(return_value=[])
    with mock.patch.object(main, "build_app", return_value=_app_ok()), mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--client", "cafe", "--client", "loja"]) == 0
    assert [c.args[0] for c in lista.call_args_list] == ["cafe", "loja"]


def test_client_desconhecido_sai_com_erro(ambiente, caplog):
    lista = mock.Mock()
    with mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--client", "fantasma"]) == main.SAIDA_CONFIG
    assert "fantasma" in caplog.text
    lista.assert_not_called()


def test_client_inativo_e_saltado(ambiente, caplog):
    lista = mock.Mock()
    with mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--client", "parado"]) == 0
    lista.assert_not_called()
    assert "inativo" in caplog.text


def test_dry_run_nao_escreve_nem_descarrega(ambiente, monkeypatch, caplog):
    # Base de dados num caminho ainda inexistente: o dry-run não a pode criar
    caminho_db = str(ambiente / "nova" / "dry.db")
    monkeypatch.setattr(db, "_db_path", caminho_db)
    servico = mock.MagicMock()
    servico.files.return_value.list.return_value.execute.return_value = {"files": [{"id": "v1", "name": "a.mp4"}]}
    with mock.patch("nodes.fetch_video._get_drive_service", return_value=servico), \
         mock.patch.object(main, "build_app") as build, \
         mock.patch("nodes.fetch_video.fetch_video_node") as fetch, \
         mock.patch("nodes.generate_description.obter_fornecedor") as obter_llm, \
         mock.patch("nodes.deliver_content._upload_txt_to_drive") as upload, caplog.at_level("INFO"):
        assert main.main(["--dry-run", "--client", "loja"]) == 0
    assert "[dry-run] Seria processado: a.mp4" in caplog.text
    build.assert_not_called()
    fetch.assert_not_called()
    upload.assert_not_called()
    obter_llm.assert_not_called()
    servico.files.return_value.get_media.assert_not_called()
    assert not os.path.exists(caminho_db)


def test_dry_run_com_bd_existente_nao_a_altera(ambiente, db_isolada, caplog):
    db_isolada.mark_caption_drafted("v1", "t", None, None, client_name="loja")
    antes = db_isolada.get_stats()
    with mock.patch.object(main, "get_unprocessed_videos_list", return_value=[{"id": "v2", "name": "b.mp4"}]), \
         mock.patch.object(main, "build_app") as build, caplog.at_level("INFO"):
        assert main.main(["--dry-run"]) == 0
    build.assert_not_called()
    assert db_isolada.get_stats() == antes
    assert "b.mp4" in caplog.text


def test_retry_failed_usa_so_os_videos_em_erro(ambiente, db_isolada):
    db_isolada.record_discovered("v_err", "loja", "falhou.mp4", "pasta_1")
    db_isolada.mark_error("v_err", "503", client_name="loja")
    db_isolada.mark_caption_drafted("v_ok", "t", None, None, client_name="loja")
    app = _app_ok()
    lista = mock.Mock()
    with mock.patch.object(main, "build_app", return_value=app), mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--retry-failed", "--client", "loja"]) == 0
    lista.assert_not_called()  # não lista novos vídeos no Drive
    estados = [c.args[0] for c in app.invoke.call_args_list]
    assert [(e["video_file_id"], e["original_filename"]) for e in estados] == [("v_err", "falhou.mp4")]


def test_stats_imprime_resumo_sem_drive_nem_gemini(ambiente, db_isolada, capsys):
    db_isolada.mark_error("a", "x", client_name="loja")
    db_isolada.mark_caption_drafted("b", "t", None, None, client_name="loja")
    db_isolada.mark_caption_drafted("c", "t", None, None, client_name="cafe")
    with mock.patch.object(main, "get_unprocessed_videos_list") as lista, mock.patch.object(main, "build_app") as build:
        assert main.main(["--stats"]) == 0
    saida = capsys.readouterr().out
    assert "loja: 2 (caption_drafted=1, error=1)" in saida
    assert "cafe: 1 (caption_drafted=1)" in saida
    lista.assert_not_called()
    build.assert_not_called()


def test_stats_sem_base_de_dados(ambiente, monkeypatch, capsys):
    monkeypatch.setattr(db, "_db_path", str(ambiente / "nao_existe.db"))
    assert main.main(["--stats"]) == 0
    assert "Ainda não existe" in capsys.readouterr().out


def test_log_format_json(ambiente, capsys):
    with mock.patch.object(main, "get_unprocessed_videos_list", return_value=[]):
        assert main.main(["--log-format", "json", "--client", "loja"]) == 0
    linhas = [linha for linha in capsys.readouterr().err.splitlines() if linha.strip()]
    assert linhas
    registos = [json.loads(linha) for linha in linhas]
    assert any(r.get("client") == "loja" for r in registos)


def test_argumento_invalido_sai_com_erro():
    with pytest.raises(SystemExit) as saida:
        main.main(["--log-format", "xml"])
    assert saida.value.code == 2


def test_post_kind_da_cli_chega_ao_grafo(ambiente):
    app = _app_ok()
    with mock.patch.object(main, "build_app", return_value=app), \
         mock.patch.object(main, "get_unprocessed_videos_list", return_value=[{"id": "v1", "name": "a.mp4"}]):
        assert main.main(["--client", "loja", "--post-kind", "teste"]) == 0
    estado = app.invoke.call_args.args[0]
    assert estado["post_kind"] == "teste"


def test_post_kind_invalido_sai_com_erro():
    with pytest.raises(SystemExit) as saida:
        main.main(["--post-kind", "rascunho"])
    assert saida.value.code == 2


def test_fornecedor_desconhecido_sai_com_erro_de_config(ambiente, monkeypatch, caplog):
    monkeypatch.setenv("LLM_PROVIDER", "outro")
    lista = mock.Mock()
    with mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--client", "loja"]) == main.SAIDA_CONFIG
    lista.assert_not_called()
    assert "desconhecido" in caplog.text


def test_local_video_exige_um_unico_client(ambiente, caplog):
    assert main.main(["--local-video", "clip.mp4"]) == main.SAIDA_CONFIG
    assert "único --client" in caplog.text


def test_local_video_ficheiro_em_falta(ambiente, caplog):
    assert main.main(["--local-video", "nao_existe.mp4", "--client", "loja"]) == main.SAIDA_CONFIG
    assert "não encontrado" in caplog.text


def test_local_video_grava_outputs_sem_drive_nem_apagar_origem(ambiente, tmp_path, monkeypatch):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    saida = tmp_path / "outputs"
    monkeypatch.setattr(main, "OUTPUTS_DIR", str(saida))
    pacote = {
        "client": "loja", "video": "clip.mp4", "video_id": None, "post_kind": "principal",
        "scenario": "loja", "scenario_repeats_last": False,
        "captions": {"instagram": "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma."},
    }

    def _gerar(estado):
        assert estado["video_path"] == str(video.resolve())
        assert estado["drive_folder_id"] is None
        return {"final_description": "txt", "content_package": pacote, "scenario": "loja", "post_kind": "principal"}

    with mock.patch.object(main, "generate_description_node", side_effect=_gerar), \
         mock.patch.object(main, "get_unprocessed_videos_list") as lista, \
         mock.patch("nodes.deliver_content._upload_txt_to_drive") as upload, \
         mock.patch.object(main, "validar_config_llm", return_value={"fornecedor": "gemini", "modelo": "m"}):
        assert main.main(["--local-video", str(video), "--client", "loja"]) == 0
    lista.assert_not_called()
    upload.assert_not_called()
    assert video.exists()
    txt = (saida / "loja" / "clip.txt").read_text(encoding="utf-8")
    assert "O aroma chega antes da conversa" in txt
    assert (saida / "loja" / "clip.json").exists()


def test_local_video_mostra_rascunho_rejeitado(ambiente, tmp_path, monkeypatch, capsys):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    monkeypatch.setattr(main, "OUTPUTS_DIR", str(tmp_path / "outputs"))
    pacote = {
        "estado": "rascunho_rejeitado",
        "captions": {"instagram": "Texto para editar. Segunda frase."},
        "revisao": {"motivo": "mesma tese do vídeo"},
    }
    with mock.patch.object(main, "generate_description_node", return_value={
        "error": "Revisão das legendas falhou", "final_description": None,
        "content_package": pacote, "rascunho_rejeitado": True,
    }), mock.patch.object(main, "validar_config_llm", return_value={"fornecedor": "gemini", "modelo": "m"}):
        assert main.main(["--local-video", str(video), "--client", "loja"]) == main.SAIDA_FALHAS
    saida = capsys.readouterr().out
    assert "REJEITADA" in saida
    assert "mesma tese do vídeo" in saida
    assert "Texto para editar" in saida


def test_local_video_mostra_legenda_e_nao_substitui_outputs(ambiente, tmp_path, monkeypatch, capsys):
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    saida = tmp_path / "outputs"
    monkeypatch.setattr(main, "OUTPUTS_DIR", str(saida))
    pasta = saida / "loja"
    pasta.mkdir(parents=True)
    (pasta / "clip.txt").write_text("anterior", encoding="utf-8")
    pacote = {
        "client": "loja", "video": "clip.mp4", "video_id": None, "post_kind": "principal",
        "scenario": "loja", "scenario_repeats_last": False,
        "captions": {"instagram": "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma."},
    }

    with mock.patch.object(main, "generate_description_node", return_value={
        "final_description": "txt", "content_package": pacote, "scenario": "loja", "post_kind": "principal",
    }), mock.patch.object(main, "validar_config_llm", return_value={"fornecedor": "gemini", "modelo": "m"}):
        assert main.main(["--local-video", str(video), "--client", "loja"]) == 0
    assert (pasta / "clip.txt").read_text(encoding="utf-8") == "anterior"
    novo = (pasta / "clip-2.txt").read_text(encoding="utf-8")
    assert "O aroma chega antes da conversa" in novo
    assert "O aroma chega antes da conversa" in capsys.readouterr().out


def test_local_video_aceita_cliente_sem_pasta_do_drive(ambiente, tmp_path, monkeypatch):
    caminho = tmp_path / "clients.json"
    caminho.write_text(json.dumps([{"name": "loja"}]), encoding="utf-8")
    monkeypatch.setattr(main, "CLIENTS_FILE", str(caminho))
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    monkeypatch.setattr(main, "OUTPUTS_DIR", str(tmp_path / "outputs"))
    pacote = {
        "client": "loja", "video": "clip.mp4", "video_id": None, "post_kind": "principal",
        "scenario": "loja", "scenario_repeats_last": False,
        "captions": {"instagram": "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma."},
    }
    with mock.patch.object(main, "generate_description_node", return_value={
        "final_description": "txt", "content_package": pacote, "scenario": "loja", "post_kind": "principal",
    }), mock.patch.object(main, "validar_config_llm", return_value={"fornecedor": "gemini", "modelo": "m"}):
        assert main.main(["--local-video", str(video), "--client", "loja"]) == 0


def test_openrouter_sem_modelo_sai_com_erro_de_config(ambiente, monkeypatch, caplog):
    monkeypatch.setenv("LLM_PROVIDER", "openrouter")
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-teste")
    monkeypatch.delenv("LLM_MODEL", raising=False)
    lista = mock.Mock()
    with mock.patch.object(main, "get_unprocessed_videos_list", lista):
        assert main.main(["--client", "loja"]) == main.SAIDA_CONFIG
    lista.assert_not_called()
    assert "LLM_MODEL" in caplog.text
