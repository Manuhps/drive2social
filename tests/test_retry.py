from unittest import mock

import pytest
from google.genai import errors as genai_errors

from utils import retry as R


class ErroHttp(Exception):
    """Imita o HttpError do googleapiclient (resp.status)."""

    def __init__(self, status):
        super().__init__(f"HTTP {status}")
        self.resp = mock.Mock(status=status)


def _falha_depois_ok(erro, vezes=2):
    """Função falsa que falha "vezes" vezes e depois devolve "ok"."""
    f = mock.Mock(side_effect=[erro] * vezes + ["ok"])
    return f


@pytest.mark.parametrize("erro", [ErroHttp(429), ErroHttp(503), ErroHttp(500), TimeoutError("lento"),
                                  ConnectionError("rede"), genai_errors.ServerError(503, {})])
def test_repete_erros_transitorios(erro):
    f = _falha_depois_ok(erro)
    assert R.executar_com_retry(f, operacao="teste") == "ok"
    assert f.call_count == 3


@pytest.mark.parametrize("erro", [ErroHttp(400), ErroHttp(401), ErroHttp(403), ErroHttp(404),
                                  ValueError("mau"), FileNotFoundError("x"), genai_errors.ClientError(400, {})])
def test_nao_repete_erros_permanentes(erro):
    f = mock.Mock(side_effect=erro)
    with pytest.raises(type(erro)):
        R.executar_com_retry(f, operacao="teste")
    assert f.call_count == 1


def test_desiste_depois_do_maximo_e_relanca():
    f = mock.Mock(side_effect=ErroHttp(503))
    with pytest.raises(ErroHttp):
        R.executar_com_retry(f, operacao="teste")
    assert f.call_count == R.MAX_TENTATIVAS


def test_backoff_exponencial_e_log(monkeypatch, caplog):
    esperas = []
    monkeypatch.setattr(R, "dormir", esperas.append)
    f = _falha_depois_ok(ErroHttp(429), vezes=3)
    with caplog.at_level("WARNING", logger="utils.retry"):
        assert R.executar_com_retry(f, operacao="drive_list", contexto={"client": "c1"}) == "ok"
    # As esperas crescem (1, 2, 4 segundos) sem dormir de verdade nos testes
    assert esperas == [1, 2, 4]
    registos = [r for r in caplog.records if r.name == "utils.retry"]
    assert [r.attempt for r in registos] == [1, 2, 3]
    assert all(r.stage == "drive_list" and r.client == "c1" for r in registos)


def test_passa_argumentos():
    f = mock.Mock(return_value=42)
    assert R.executar_com_retry(f, 1, chave="v", operacao="x") == 42
    f.assert_called_once_with(1, chave="v")
