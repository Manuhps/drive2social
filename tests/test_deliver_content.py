import json
from unittest import mock

import pytest

import nodes.deliver_content as D


@pytest.fixture
def ambiente(tmp_path, monkeypatch):
    """Redireciona a base de dados e os outputs para uma pasta temporária e cria um MP4 falso."""
    monkeypatch.setattr(D, "DATABASE_FILE", str(tmp_path / "db" / "processed_videos.json"))
    monkeypatch.setattr(D, "OUTPUTS_DIR", str(tmp_path / "outputs"))
    video = tmp_path / "temp.mp4"
    video.write_bytes(b"x")
    estado = {
        "client_name": "Cliente Um", "drive_folder_id": "pasta_1", "video_path": str(video),
        "video_file_id": "vid_1", "original_filename": "clip.mp4",
        "final_description": "Texto final.", "error": None,
    }
    return tmp_path, video, estado


@pytest.mark.parametrize("alteracao", [{"error": "falhou"}, {"final_description": ""}, {"final_description": None}])
def test_erro_ou_vazio_nao_entrega_nem_marca(ambiente, alteracao):
    tmp_path, video, estado = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive") as upload:
        resultado = D.deliver_content_node({**estado, **alteracao})
    assert resultado.get("error")
    upload.assert_not_called()
    assert not (tmp_path / "outputs").exists()
    assert not (tmp_path / "db").exists()
    # O MP4 temporário é removido mesmo com erro
    assert not video.exists()


def test_sucesso_grava_envia_marca_e_limpa(ambiente):
    tmp_path, video, estado = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive") as upload:
        assert D.deliver_content_node(estado) == {}
    txt = tmp_path / "outputs" / "Cliente_Um" / "clip.txt"
    assert txt.read_text(encoding="utf-8") == "Texto final."
    upload.assert_called_once_with("pasta_1", "Cliente Um", "clip", "Texto final.")
    assert json.loads((tmp_path / "db" / "processed_videos.json").read_text()) == ["vid_1"]
    assert not video.exists()


def test_falha_no_upload_nao_marca(ambiente):
    tmp_path, video, estado = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive", side_effect=RuntimeError("403")):
        resultado = D.deliver_content_node(estado)
    assert "403" in resultado["error"]
    assert not (tmp_path / "db").exists()
    assert not video.exists()


def test_nome_cliente_malicioso_fica_dentro_de_outputs(ambiente):
    tmp_path, _video, estado = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive"):
        D.deliver_content_node({**estado, "client_name": "../../evil"})
    assert not (tmp_path.parent / "evil").exists()
    assert (tmp_path / "outputs" / "______evil" / "clip.txt").exists()


def test_skip_sem_videos_novos(ambiente):
    _tmp, _video, estado = ambiente
    assert D.deliver_content_node({**estado, "video_path": "SKIP_NO_NEW_VIDEOS"}) == {}


def test_base_de_dados_sem_duplicados(ambiente):
    tmp_path, _video, _estado = ambiente
    D._save_to_processed_database("x")
    D._save_to_processed_database("x")
    assert json.loads((tmp_path / "db" / "processed_videos.json").read_text()) == ["x"]
