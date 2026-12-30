import json
import logging
from unittest import mock

import pytest

import main


@pytest.fixture
def clientes(tmp_path, monkeypatch):
    """Cria um clients.json temporário e aponta o main.py para ele."""
    def _criar(lista):
        caminho = tmp_path / "clients.json"
        caminho.write_text(json.dumps(lista), encoding="utf-8")
        monkeypatch.setattr(main, "CLIENTS_FILE", str(caminho))
    monkeypatch.setattr(main, "LEGACY_JSON_PATH", str(tmp_path / "nao_existe.json"))
    monkeypatch.setattr(main, "COOLDOWN_BETWEEN_CLIENTS", 0)
    yield _criar
    logging.getLogger().handlers.clear()


def _app_falsa():
    """App LangGraph falsa: o vídeo "v2" falha, os outros correm bem."""
    app = mock.MagicMock()
    app.invoke.side_effect = lambda estado: (
        {**estado, "error": "falhou"} if estado["video_file_id"] == "v2" else {**estado, "final_description": "ok"}
    )
    return app


def test_contagem_de_sucessos_e_falhas(clientes, caplog):
    clientes([{"name": "c1", "drive_folder_id": "pasta_1"}, {"name": "c2", "drive_folder_id": "pasta_2"}])
    lista = mock.Mock(side_effect=[[{"id": "v1", "name": "a"}, {"id": "v2", "name": "b"}], RuntimeError("Drive em baixo")])
    with mock.patch.object(main, "build_app", return_value=_app_falsa()), \
         mock.patch.object(main, "get_unprocessed_videos_list", lista), caplog.at_level("INFO"):
        codigo = main.main([])
    assert codigo == main.SAIDA_FALHAS
    assert "Pipeline concluída: 1 sucesso(s), 2 falha(s)" in caplog.text


def test_todos_com_sucesso_devolve_zero(clientes):
    clientes([{"name": "c1", "drive_folder_id": "pasta_1"}])
    with mock.patch.object(main, "build_app", return_value=_app_falsa()), \
         mock.patch.object(main, "get_unprocessed_videos_list", return_value=[{"id": "v1", "name": "a"}]):
        assert main.main([]) == main.SAIDA_OK


def test_prompt_context_e_limite_chegam_ao_grafo(clientes):
    clientes([{"name": "c1", "drive_folder_id": "pasta_1", "prompt_context": "Café", "max_videos_per_run": 2}])
    app = _app_falsa()
    lista = mock.Mock(return_value=[{"id": "v1", "name": "a"}])
    with mock.patch.object(main, "build_app", return_value=app), mock.patch.object(main, "get_unprocessed_videos_list", lista):
        main.main([])
    assert lista.call_args.kwargs["limit"] == 2
    assert app.invoke.call_args.args[0]["prompt_context"] == "Café"
    assert app.invoke.call_args.args[0]["post_kind"] == "principal"
    assert app.invoke.call_args.args[0]["platforms"] == ["instagram", "facebook", "tiktok", "youtube_shorts"]
    assert app.invoke.call_args.args[0]["caption_examples"] == []
    assert app.invoke.call_args.args[0]["audience"] is None


def test_config_invalida_devolve_codigo_2(clientes, caplog):
    clientes([{"name": "c1", "drive_folder_id": "' or '1'='1"}])
    assert main.main([]) == main.SAIDA_CONFIG
    assert "drive_folder_id" in caplog.text


def test_grafo_real_com_nos_simulados():
    # Compila o grafo LangGraph verdadeiro, com nós falsos, e confirma a ordem e o estado final
    ordem = []

    def no(nome, atualizacao):
        def _f(_estado):
            ordem.append(nome)
            return atualizacao
        return _f

    with mock.patch.object(main, "fetch_video_node", no("fetch", {"video_path": "x.mp4"})), \
         mock.patch.object(main, "generate_description_node", no("gen", {"final_description": "ok"})), \
         mock.patch.object(main, "deliver_content_node", no("deliver", {})):
        app = main.build_app()
        resultado, _tempo = main.process_single_video(app, "c", "pasta_1", {"id": "v1", "name": "a.mp4"}, "ctx")
    assert ordem == ["fetch", "gen", "deliver"]
    assert resultado["final_description"] == "ok" and resultado["error"] is None and resultado["prompt_context"] == "ctx"
    assert resultado["post_kind"] == "principal"
