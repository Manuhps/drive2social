"""
Validação do config/clients.json com Pydantic v2.

Erros de JSON ou de esquema geram ConfigError com mensagens claras em português,
para a pipeline falhar logo no arranque em vez de a meio da execução.
"""
import json
import os

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, RootModel, ValidationError, field_validator, model_validator

from config.validation import nome_cliente_seguro, validar_drive_folder_id


class ConfigError(Exception):
    """Erro na configuração dos clientes (ficheiro em falta, JSON inválido ou esquema inválido)."""


class ClientConfig(BaseModel):
    """Configuração de um cliente."""
    # Campos desconhecidos são rejeitados (apanha erros de escrita na configuração)
    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)

    # Aceita "name" ou o antigo "client_name" (compatibilidade com ficheiros existentes)
    name: str = Field(min_length=1, validation_alias=AliasChoices("name", "client_name"))
    drive_folder_id: str
    # Contexto extra para o prompt (tom, produto, público). Opcional para manter compatibilidade.
    prompt_context: str | None = None
    active: bool = True
    max_videos_per_run: int | None = Field(default=None, ge=1)

    @field_validator("name")
    @classmethod
    def _nome_seguro(cls, valor: str) -> str:
        # Garante que o nome pode ser usado como pasta em outputs/
        nome_cliente_seguro(valor)
        return valor

    @field_validator("drive_folder_id")
    @classmethod
    def _id_drive(cls, valor: str) -> str:
        return validar_drive_folder_id(valor)

    @field_validator("prompt_context")
    @classmethod
    def _contexto_nao_vazio(cls, valor: str | None) -> str | None:
        if valor is not None and not valor:
            raise ValueError("prompt_context não pode ser vazio (remove o campo se não for usado)")
        return valor


class ClientsFileConfig(RootModel[list[ClientConfig]]):
    """Lista de clientes, com nomes únicos."""

    @model_validator(mode="after")
    def _nomes_unicos(self):
        vistos = set()
        for cliente in self.root:
            if cliente.name in vistos:
                raise ValueError(f"cliente repetido: {cliente.name!r}")
            vistos.add(cliente.name)
        return self


def _formatar_erros(erro: ValidationError) -> str:
    """Converte os erros do Pydantic numa lista legível (posição no ficheiro e motivo)."""
    linhas = []
    for e in erro.errors():
        local = " > ".join(str(x) for x in e["loc"]) or "raiz"
        motivo = e["msg"].removeprefix("Value error, ")
        linhas.append(f"  - {local}: {motivo}")
    return "\n".join(linhas)


def load_clients_config(caminho: str) -> list[ClientConfig]:
    """Lê e valida o ficheiro de clientes. Lança ConfigError com mensagem clara se algo estiver errado."""
    if not os.path.exists(caminho):
        raise ConfigError(
            "Ficheiro config/clients.json não encontrado. Copia config/clients.example.json para "
            "config/clients.json e preenche com os nomes dos teus clientes e os IDs das tuas pastas do Google Drive."
        )
    try:
        with open(caminho, "r", encoding="utf-8") as f:
            dados = json.load(f)
    except json.JSONDecodeError as e:
        raise ConfigError(f"JSON inválido em {caminho} (linha {e.lineno}, coluna {e.colno}): {e.msg}") from e
    except OSError as e:
        raise ConfigError(f"Não foi possível ler {caminho}: {e}") from e
    try:
        return ClientsFileConfig.model_validate(dados).root
    except ValidationError as e:
        raise ConfigError(f"Configuração de clientes inválida em {caminho}:\n{_formatar_erros(e)}") from e
