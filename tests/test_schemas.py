import json

import pytest

from config.schemas import ClientConfig, ConfigError, load_clients_config


def _gravar(tmp_path, dados):
    caminho = tmp_path / "clients.json"
    caminho.write_text(dados if isinstance(dados, str) else json.dumps(dados), encoding="utf-8")
    return str(caminho)


def test_config_valida_com_campos_opcionais(tmp_path):
    clientes = load_clients_config(_gravar(tmp_path, [
        {"name": "  loja  ", "drive_folder_id": "pasta_1", "prompt_context": "Café", "max_videos_per_run": 3},
        {"name": "outra", "drive_folder_id": "pasta_2", "active": False},
    ]))
    assert clientes[0].name == "loja" and clientes[0].max_videos_per_run == 3 and clientes[0].active
    assert clientes[1].active is False and clientes[1].prompt_context is None
    # Campos novos são retrocompatíveis: um clients.json antigo continua válido.
    assert clientes[0].platforms == ["instagram", "facebook", "tiktok", "youtube_shorts"]
    assert clientes[0].allow_hashtags is False and clientes[0].allow_emojis is False
    assert clientes[0].post_kind == "principal" and clientes[0].legal_note is None


def test_compatibilidade_client_name(tmp_path):
    # Ficheiros antigos usam "client_name" em vez de "name"
    clientes = load_clients_config(_gravar(tmp_path, [{"client_name": "antigo", "drive_folder_id": "p1"}]))
    assert clientes[0].name == "antigo"


def test_exemplo_versionado_e_valido():
    clientes = load_clients_config("config/clients.example.json")
    assert len(clientes) == 2
    assert clientes[0].audience == "público geral"
    assert clientes[0].caption_examples
    # O exemplo versionado é neutro: sem nomes reais e sem CTA.
    bruto = open("config/clients.example.json", encoding="utf-8").read().lower()
    for proibido in ("galhofo", "calixto", "nelson", "diogo"):
        assert proibido not in bruto
    from utils.content import tem_cta
    for cliente in clientes:
        for exemplo in cliente.caption_examples:
            assert not tem_cta(exemplo)


@pytest.mark.parametrize("cliente,trecho", [
    ({"name": "a", "drive_folder_id": "' or '1'='1"}, "drive_folder_id"),
    ({"drive_folder_id": "p1"}, "name"),
    ({"name": "a"}, "drive_folder_id"),
    ({"name": "   ", "drive_folder_id": "p1"}, "name"),
    ({"name": "..", "drive_folder_id": "p1"}, "name"),
    ({"name": "a", "drive_folder_id": "p1", "max_videos_per_run": 0}, "max_videos_per_run"),
    ({"name": "a", "drive_folder_id": "p1", "prompt_context": "  "}, "prompt_context"),
    ({"name": "a", "drive_folder_id": "p1", "campo_errado": 1}, "campo_errado"),
    ({"name": "a", "drive_folder_id": "p1", "platforms": []}, "platforms"),
    ({"name": "a", "drive_folder_id": "p1", "platforms": ["myspace"]}, "platforms"),
    ({"name": "a", "drive_folder_id": "p1", "post_kind": "rascunho"}, "post_kind"),
    ({"name": "a", "drive_folder_id": "p1", "legal_note": "  "}, "legal_note"),
    ({"name": "a", "drive_folder_id": "p1", "audience": "  "}, "audience"),
    ({"name": "a", "drive_folder_id": "p1", "caption_examples": [""]}, "caption_examples"),
    ({"name": "a", "drive_folder_id": "p1", "caption_examples": ["O valor depende do contrato. Envia-nos mensagem."]}, "caption_examples"),
])
def test_config_invalida_com_mensagem_clara(tmp_path, cliente, trecho):
    with pytest.raises(ConfigError) as erro:
        load_clients_config(_gravar(tmp_path, [cliente]))
    assert "inválida" in str(erro.value) and trecho in str(erro.value)


def test_nomes_repetidos(tmp_path):
    with pytest.raises(ConfigError, match="repetido"):
        load_clients_config(_gravar(tmp_path, [{"name": "a", "drive_folder_id": "p1"}, {"name": "a", "drive_folder_id": "p2"}]))


def test_json_malformado(tmp_path):
    with pytest.raises(ConfigError, match="JSON inválido"):
        load_clients_config(_gravar(tmp_path, "[{ mal formado"))


def test_nao_e_lista(tmp_path):
    with pytest.raises(ConfigError):
        load_clients_config(_gravar(tmp_path, {"name": "a"}))


def test_ficheiro_em_falta(tmp_path):
    with pytest.raises(ConfigError, match="clients.example.json"):
        load_clients_config(str(tmp_path / "nao_existe.json"))


def test_modelo_direto():
    assert ClientConfig(name="x", drive_folder_id="p_1").max_videos_per_run is None
    cliente = ClientConfig(name="x", drive_folder_id="p_1")
    assert cliente.platforms == ["instagram", "facebook", "tiktok", "youtube_shorts"]
    assert cliente.allow_hashtags is False and cliente.post_kind == "principal"


def test_drive_folder_id_pode_faltar_so_quando_nao_e_exigido(tmp_path):
    caminho = _gravar(tmp_path, [{"name": "loja"}])
    clientes = load_clients_config(caminho, exigir_drive=False)
    assert clientes[0].drive_folder_id is None
    with pytest.raises(ConfigError, match="drive_folder_id"):
        load_clients_config(caminho)


def test_campos_novos_do_cliente(tmp_path):
    clientes = load_clients_config(_gravar(tmp_path, [{
        "name": "loja", "drive_folder_id": "p1",
        "platforms": ["instagram", "tiktok"],
        "allow_hashtags": True, "allow_emojis": True,
        "post_kind": "teste", "legal_note": "IVA incluído.",
    }]))
    assert clientes[0].platforms == ["instagram", "tiktok"]
    assert clientes[0].allow_hashtags is True and clientes[0].legal_note == "IVA incluído."
    assert clientes[0].post_kind == "teste"
