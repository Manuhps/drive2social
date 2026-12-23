import json
from unittest import mock

import main


def test_load_clients_ficheiro_em_falta(tmp_path, capsys):
    assert main.load_clients(str(tmp_path / "nao_existe.json")) is None
    assert "clients.example.json" in capsys.readouterr().out


def test_load_clients_json_invalido(tmp_path, capsys):
    ficheiro = tmp_path / "clients.json"
    ficheiro.write_text("{ invalido")
    assert main.load_clients(str(ficheiro)) is None
    assert "Erro ao ler" in capsys.readouterr().out


def test_load_clients_valido(tmp_path):
    ficheiro = tmp_path / "clients.json"
    ficheiro.write_text(json.dumps([{"client_name": "a", "drive_folder_id": "b"}]))
    assert main.load_clients(str(ficheiro)) == [{"client_name": "a", "drive_folder_id": "b"}]


def test_contagem_de_sucessos_e_falhas(capsys):
    # Um vídeo corre bem e outro devolve "error": tem de contar 1 sucesso e 1 falha
    app = mock.MagicMock()
    app.invoke.side_effect = lambda estado: (
        {**estado, "error": "falhou"} if estado["video_file_id"] == "v2" else {**estado, "final_description": "ok"}
    )
    clientes = [
        {"client_name": "c1", "drive_folder_id": "pasta_1"},
        {"client_name": "c2", "drive_folder_id": "' or '1'='1"},  # configuração inválida
    ]
    with mock.patch.object(main, "load_clients", return_value=clientes), \
         mock.patch.object(main, "build_app", return_value=app), \
         mock.patch.object(main, "COOLDOWN_BETWEEN_CLIENTS", 0), \
         mock.patch.object(main, "LEGACY_JSON_PATH", "/nao/existe.json"), \
         mock.patch.object(main, "get_unprocessed_videos_list", return_value=[{"id": "v1", "name": "a"}, {"id": "v2", "name": "b"}]):
        main.main()
    saida = capsys.readouterr().out
    assert "✅ 1 sucesso(s) | ❌ 2 falha(s)" in saida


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
        resultado, _tempo = main.process_single_video(app, "c", "pasta_1", {"id": "v1", "name": "a.mp4"})
    assert ordem == ["fetch", "gen", "deliver"]
    assert resultado["final_description"] == "ok" and resultado["error"] is None
