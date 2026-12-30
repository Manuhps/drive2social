import json
import threading
import time
from unittest import mock

import pytest

import nodes.deliver_content as D


@pytest.fixture
def ambiente(tmp_path, monkeypatch, db_isolada):
    """Redireciona os outputs para uma pasta temporária e cria um MP4 falso (a BD já é isolada)."""
    monkeypatch.setattr(D, "OUTPUTS_DIR", str(tmp_path / "outputs"))
    video = tmp_path / "temp.mp4"
    video.write_bytes(b"x")
    estado = {
        "client_name": "Cliente Um", "drive_folder_id": "pasta_1", "video_path": str(video),
        "video_file_id": "vid_1", "original_filename": "clip.mp4",
        "final_description": "Texto final.", "error": None,
    }
    return tmp_path, video, estado, db_isolada


@pytest.mark.parametrize("alteracao", [{"error": "falhou"}, {"final_description": ""}, {"final_description": None}])
def test_erro_ou_vazio_nao_entrega_e_regista_erro(ambiente, alteracao):
    tmp_path, video, estado, db = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive") as upload:
        resultado = D.deliver_content_node({**estado, **alteracao})
    assert resultado.get("error")
    upload.assert_not_called()
    assert not (tmp_path / "outputs").exists()
    # Fica em "error" (não processado), com 1 tentativa e o motivo guardado
    registo = db.get_video("vid_1")
    assert registo["state"] == "error" and registo["attempts"] == 1 and registo["last_error"]
    assert not db.is_processed("vid_1")
    # O MP4 temporário é removido mesmo com erro
    assert not video.exists()


def test_rascunho_rejeitado_nao_e_entregue(ambiente):
    tmp_path, video, estado, db = ambiente
    pacote = {
        "client": "Cliente Um", "video": "clip.mp4", "video_id": "vid_1",
        "post_kind": "principal", "scenario": "loja", "scenario_repeats_last": False,
        "captions": {"instagram": "Texto rejeitado. Segunda frase."},
        "estado": "rascunho_rejeitado",
        "revisao": {"motivo": "mesma tese"},
    }
    # Mesmo com texto e sem erro, o estado impede a entrega.
    with mock.patch.object(D, "_upload_txt_to_drive") as upload:
        resultado = D.deliver_content_node({
            **estado, "error": None, "final_description": "Texto rejeitado.", "content_package": pacote,
        })
    assert resultado.get("error")
    upload.assert_not_called()
    assert not (tmp_path / "outputs" / "Cliente_Um" / "clip.txt").exists()
    registo = db.get_video("vid_1")
    assert registo["state"] == "error"
    assert not db.is_processed("vid_1")


def test_sucesso_grava_envia_marca_e_limpa(ambiente):
    tmp_path, video, estado, db = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive", return_value="txt_123") as upload:
        assert D.deliver_content_node(estado) == {}
    txt = tmp_path / "outputs" / "Cliente_Um" / "clip.txt"
    assert txt.read_text(encoding="utf-8") == "Texto final."
    upload.assert_called_once_with("pasta_1", "Cliente Um", "clip", "Texto final.")
    registo = db.get_video("vid_1")
    assert registo["state"] == "caption_drafted"
    assert registo["caption_text"] == "Texto final."
    assert registo["drive_txt_id"] == "txt_123"
    assert registo["local_output_path"] == str(txt.resolve())
    assert db.is_processed("vid_1")
    assert not video.exists()


def test_falha_no_upload_regista_erro(ambiente):
    _tmp, video, estado, db = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive", side_effect=RuntimeError("403")):
        resultado = D.deliver_content_node(estado)
    assert "403" in resultado["error"]
    assert db.get_video("vid_1")["state"] == "error"
    assert "403" in db.get_video("vid_1")["last_error"]
    assert not video.exists()


def test_erro_depois_sucesso_limpa_last_error(ambiente):
    _tmp, _video, estado, db = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive", side_effect=RuntimeError("403")):
        D.deliver_content_node(estado)
    with mock.patch.object(D, "_upload_txt_to_drive", return_value="txt_1"):
        D.deliver_content_node(estado)
    registo = db.get_video("vid_1")
    assert registo["state"] == "caption_drafted" and registo["last_error"] is None and registo["attempts"] == 1


def test_nome_cliente_malicioso_fica_dentro_de_outputs(ambiente):
    tmp_path, _video, estado, _db = ambiente
    with mock.patch.object(D, "_upload_txt_to_drive"):
        D.deliver_content_node({**estado, "client_name": "../../evil"})
    assert not (tmp_path.parent / "evil").exists()
    assert (tmp_path / "outputs" / "______evil" / "clip.txt").exists()


def test_skip_sem_videos_novos(ambiente):
    _tmp, _video, estado, db = ambiente
    assert D.deliver_content_node({**estado, "video_path": "SKIP_NO_NEW_VIDEOS"}) == {}
    assert db.get_video("vid_1") is None


def _pacote(**alteracoes):
    pacote = {
        "client": "Cliente Um",
        "video": "clip.mp4",
        "video_id": "vid_1",
        "post_kind": "principal",
        "scenario": "escritorio",
        "scenario_repeats_last": False,
        "captions": {
            "instagram": "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma.",
            "youtube_shorts": {
                "title": "Café com calma",
                "description": "O aroma chega antes da conversa. Vale a pena sentar e escolher com calma.",
            },
        },
    }
    pacote.update(alteracoes)
    return pacote


def test_entrega_grava_json_e_txt_estruturado(ambiente):
    tmp_path, video, estado, db = ambiente
    estado = {**estado, "content_package": _pacote(), "scenario": "escritorio", "post_kind": "principal"}
    with mock.patch.object(D, "_upload_txt_to_drive", return_value="txt_123"):
        resultado = D.deliver_content_node(estado)
    pasta = tmp_path / "outputs" / "Cliente_Um"
    txt = (pasta / "clip.txt").read_text(encoding="utf-8")
    dados = json.loads((pasta / "clip.json").read_text(encoding="utf-8"))
    assert "Instagram" in txt and "YouTube Shorts" in txt
    assert dados["scenario"] == "escritorio" and dados["post_kind"] == "principal"
    assert dados["scenario_repeats_last"] is False
    assert resultado["content_package"]["captions"]["instagram"]
    registo = db.get_video("vid_1")
    assert registo["scenario"] == "escritorio" and registo["post_kind"] == "principal"
    assert not video.exists()


def test_cenario_repetido_sinaliza_sem_bloquear(ambiente):
    tmp_path, _video, estado, db = ambiente
    db.mark_caption_drafted("vid_0", "t", None, None, client_name="Cliente Um",
                            scenario="escritorio", post_kind="principal")
    estado = {**estado, "content_package": _pacote(), "scenario": "escritorio", "post_kind": "principal"}
    with mock.patch.object(D, "_upload_txt_to_drive", return_value="txt_1"):
        resultado = D.deliver_content_node(estado)
    assert resultado.get("error") is None
    dados = json.loads((tmp_path / "outputs" / "Cliente_Um" / "clip.json").read_text(encoding="utf-8"))
    assert dados["scenario_repeats_last"] is True
    assert db.get_video("vid_1")["state"] == "caption_drafted"


def test_publicacao_teste_nao_conta_para_repeticao_de_cenario(ambiente):
    tmp_path, _video, estado, db = ambiente
    db.mark_caption_drafted("vid_0", "t", None, None, client_name="Cliente Um",
                            scenario="escritorio", post_kind="teste")
    estado = {**estado, "content_package": _pacote(), "scenario": "escritorio", "post_kind": "principal"}
    with mock.patch.object(D, "_upload_txt_to_drive", return_value="txt_1"):
        D.deliver_content_node(estado)
    dados = json.loads((tmp_path / "outputs" / "Cliente_Um" / "clip.json").read_text(encoding="utf-8"))
    assert dados["scenario_repeats_last"] is False


def test_entregas_paralelas_mesmo_cenario_sinalizam_a_segunda(tmp_path, monkeypatch, db_isolada):
    """Dois vídeos principais do mesmo cenário, em paralelo: só o segundo pode ficar sinalizado."""
    monkeypatch.setattr(D, "OUTPUTS_DIR", str(tmp_path / "outputs"))
    inicio = threading.Barrier(2)
    resultados = []

    def upload_lento(*_args, **_kwargs):
        # Alarga a janela em que, sem o lock por cliente, as duas threads leriam o mesmo "último cenário".
        time.sleep(0.15)
        return "txt_ok"

    def entregar(video_id, nome):
        video = tmp_path / f"{video_id}.mp4"
        video.write_bytes(b"x")
        estado = {
            "client_name": "Cliente Um", "drive_folder_id": "pasta_1", "video_path": str(video),
            "video_file_id": video_id, "original_filename": nome,
            "final_description": "Texto final.", "error": None,
            "content_package": _pacote(video_id=video_id, video=nome),
            "scenario": "escritorio", "post_kind": "principal",
        }
        inicio.wait()
        resultados.append(D.deliver_content_node(estado))

    with mock.patch.object(D, "_upload_txt_to_drive", side_effect=upload_lento):
        threads = [
            threading.Thread(target=entregar, args=("vid_a", "a.mp4")),
            threading.Thread(target=entregar, args=("vid_b", "b.mp4")),
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join()

    assert all(r.get("error") is None for r in resultados)
    pasta = tmp_path / "outputs" / "Cliente_Um"
    flags = [
        json.loads((pasta / "a.json").read_text(encoding="utf-8"))["scenario_repeats_last"],
        json.loads((pasta / "b.json").read_text(encoding="utf-8"))["scenario_repeats_last"],
    ]
    # A repetição só é sinalizada; as duas entregas concluem na mesma.
    assert flags.count(True) == 1 and flags.count(False) == 1
    assert db_isolada.get_video("vid_a")["state"] == "caption_drafted"
    assert db_isolada.get_video("vid_b")["state"] == "caption_drafted"


def test_json_respeita_path_traversal(ambiente):
    tmp_path, _video, estado, _db = ambiente
    estado = {**estado, "client_name": "../../evil", "content_package": _pacote(), "scenario": "rua"}
    with mock.patch.object(D, "_upload_txt_to_drive"):
        D.deliver_content_node(estado)
    assert not (tmp_path.parent / "evil").exists()
    assert (tmp_path / "outputs" / "______evil" / "clip.json").exists()
