import os

import pytest

from config.validation import caminho_dentro_de, nome_cliente_seguro, validar_drive_folder_id


# IDs válidos do Drive: letras, números, "_" e "-"
@pytest.mark.parametrize("valor", ["1AbC_d-9", "abc", "ID_123-xyz"])
def test_drive_id_valido(valor):
    assert validar_drive_folder_id(valor) == valor


# Tentativas de injeção na query, espaços, barras, vazio e tipos errados são rejeitados
@pytest.mark.parametrize("valor", ["' or '1'='1", "abc def", "abc/def", "a\\b", "", None, 123, "id'"])
def test_drive_id_invalido(valor):
    with pytest.raises(ValueError):
        validar_drive_folder_id(valor)


def test_file_id_usa_a_mesma_validacao():
    # O file_id de um vídeo passa pela mesma função antes de entrar no nome do ficheiro local
    assert validar_drive_folder_id("1xYz-FILE_id") == "1xYz-FILE_id"
    with pytest.raises(ValueError):
        validar_drive_folder_id("../../etc/passwd")


def test_nome_cliente_remove_traversal():
    seguro = nome_cliente_seguro("../evil")
    assert "/" not in seguro and ".." not in seguro
    assert seguro == "___evil"


def test_nome_cliente_remove_separadores_e_controlo():
    seguro = nome_cliente_seguro("a/b\\c\x00\x1fd")
    assert seguro == "a_b_cd"


@pytest.mark.parametrize("valor", ["", "   ", "..", "/", None])
def test_nome_cliente_invalido(valor):
    with pytest.raises(ValueError):
        nome_cliente_seguro(valor)


def test_caminho_dentro_da_base(tmp_path):
    caminho = caminho_dentro_de(str(tmp_path), "cliente", "video.txt")
    assert caminho == os.path.realpath(os.path.join(tmp_path, "cliente", "video.txt"))


@pytest.mark.parametrize("parte", ["../fora", "../../etc/passwd", "/etc/passwd"])
def test_caminho_fora_da_base_rejeitado(tmp_path, parte):
    with pytest.raises(ValueError):
        caminho_dentro_de(str(tmp_path), parte)
