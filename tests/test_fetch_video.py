import threading
import time
from unittest import mock

import pytest

import nodes.fetch_video as F


def _servico_com_paginas(paginas):
    """Cria um serviço do Drive falso que devolve as páginas indicadas, por ordem."""
    servico = mock.MagicMock()
    servico.files.return_value.list.return_value.execute.side_effect = paginas
    return servico


def test_paginacao_junta_todas_as_paginas():
    servico = _servico_com_paginas([
        {"files": [{"id": "1"}], "nextPageToken": "p2"},
        {"files": [{"id": "2"}], "nextPageToken": "p3"},
        {"files": [{"id": "3"}]},
    ])
    ficheiros = F._list_all_mp4(servico, "pasta_1")
    assert [f["id"] for f in ficheiros] == ["1", "2", "3"]
    # O token da página anterior tem de ser enviado no pedido seguinte
    tokens = [c.kwargs["pageToken"] for c in servico.files.return_value.list.call_args_list]
    assert tokens == [None, "p2", "p3"]


def test_listagem_rejeita_id_malicioso():
    with pytest.raises(ValueError):
        F._list_all_mp4(mock.MagicMock(), "' or '1'='1")


def test_filtra_videos_ja_processados():
    servico = _servico_com_paginas([{"files": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}])
    with mock.patch.object(F, "_get_drive_service", return_value=servico), \
         mock.patch.object(F.db, "get_processed_ids", return_value={"b"}):
        pendentes = F.get_unprocessed_videos_list("cliente", "pasta_1", limit=5)
    assert [v["id"] for v in pendentes] == ["a", "c"]


def test_limite_de_videos_pendentes():
    servico = _servico_com_paginas([{"files": [{"id": str(i)} for i in range(10)]}])
    with mock.patch.object(F, "_get_drive_service", return_value=servico), \
         mock.patch.object(F.db, "get_processed_ids", return_value=set()):
        assert len(F.get_unprocessed_videos_list("cliente", "pasta_1", limit=5)) == 5


def test_falha_no_download_define_error_e_limpa(tmp_path, monkeypatch):
    # Correr numa pasta temporária, porque o MP4 é gravado no diretório atual
    monkeypatch.chdir(tmp_path)
    with mock.patch.object(F, "_get_drive_service", return_value=mock.MagicMock()), \
         mock.patch("googleapiclient.http.MediaIoBaseDownload", side_effect=OSError("rede em baixo")):
        estado = F.fetch_video_node({
            "client_name": "Cliente", "drive_folder_id": "pasta_1",
            "video_file_id": "vid_1", "original_filename": "v.mp4",
        })
    assert "rede em baixo" in estado["error"]
    assert "video_path" not in estado
    # Só pode restar a base de dados de teste; nenhum MP4 parcial
    assert not list(tmp_path.glob("*.mp4"))
    # O vídeo ficou registado como descoberto antes do download
    assert F.db.get_video("vid_1")["state"] == "discovered"


def test_ja_processado_no_sqlite_e_filtrado(db_isolada):
    db_isolada.mark_caption_drafted("b", "texto", None, None)
    db_isolada.mark_error("c", "falhou")
    servico = _servico_com_paginas([{"files": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}])
    with mock.patch.object(F, "_get_drive_service", return_value=servico):
        pendentes = F.get_unprocessed_videos_list("cliente", "pasta_1", limit=5)
    # "b" já foi entregue; "c" está em erro e volta a ser tentado
    assert [v["id"] for v in pendentes] == ["a", "c"]


def test_file_id_invalido_define_error():
    estado = F.fetch_video_node({
        "client_name": "Cliente", "drive_folder_id": "pasta_1",
        "video_file_id": "../evil", "original_filename": "v.mp4",
    })
    assert estado.get("error")


def test_lock_do_token_impede_renovacoes_em_simultaneo(tmp_path, monkeypatch):
    # Token expirado: cada thread tem de o renovar; o lock garante uma de cada vez
    token = tmp_path / "token.json"
    token.write_text("{}")
    monkeypatch.setattr(F, "TOKEN_FILE", str(token))

    ativos = {"agora": 0, "maximo": 0}
    trinco = threading.Lock()

    def renovar(_pedido):
        with trinco:
            ativos["agora"] += 1
            ativos["maximo"] = max(ativos["maximo"], ativos["agora"])
        time.sleep(0.02)
        with trinco:
            ativos["agora"] -= 1

    def credenciais(*_args, **_kwargs):
        creds = mock.MagicMock(valid=False, expired=True, refresh_token="r")
        creds.refresh.side_effect = renovar
        creds.to_json.return_value = "{}"
        return creds

    with mock.patch("google.oauth2.credentials.Credentials.from_authorized_user_file", side_effect=credenciais), \
         mock.patch("googleapiclient.discovery.build", return_value=mock.MagicMock()):
        threads = [threading.Thread(target=F._get_drive_service) for _ in range(5)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert ativos["maximo"] == 1
