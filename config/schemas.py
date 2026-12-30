"""
Validação do config/clients.json com Pydantic v2.

Erros de JSON ou de esquema geram ConfigError com mensagens claras em português,
para a pipeline falhar logo no arranque em vez de a meio da execução.
"""
import json
import os

from pydantic import AliasChoices, BaseModel, ConfigDict, Field, RootModel, ValidationError, field_validator, model_validator

from config.validation import nome_cliente_seguro, validar_drive_folder_id
from utils.content import (
    PLATAFORMAS_POR_DEFEITO,
    PLATAFORMAS_VALIDAS,
    POST_KIND_PRINCIPAL,
    POST_KINDS_VALIDOS,
    tem_cta,
)


class ConfigError(Exception):
    """Erro na configuração dos clientes (ficheiro em falta, JSON inválido ou esquema inválido)."""


class ClientConfig(BaseModel):
    """Configuração de um cliente."""
    # Campos desconhecidos são rejeitados (apanha erros de escrita na configuração)
    model_config = ConfigDict(extra="forbid", populate_by_name=True, str_strip_whitespace=True)

    # Aceita "name" ou o antigo "client_name" (compatibilidade com ficheiros existentes)
    name: str = Field(min_length=1, validation_alias=AliasChoices("name", "client_name"))
    # Obrigatório na pipeline do Drive. No --local-video pode ficar vazio.
    drive_folder_id: str | None = None
    # Contexto extra para o prompt (tom, produto, público). Opcional para manter compatibilidade.
    prompt_context: str | None = None
    active: bool = True
    max_videos_per_run: int | None = Field(default=None, ge=1)
    # Plataformas ativas; por defeito as quatro. Retrocompatível com clients.json antigos.
    platforms: list[str] = Field(default_factory=lambda: list(PLATAFORMAS_POR_DEFEITO))
    allow_hashtags: bool = False
    allow_emojis: bool = False
    # Quem define o tipo é o Manuel (configuração ou CLI), nunca o Gemini.
    post_kind: str = POST_KIND_PRINCIPAL
    # Nota legal opcional: o código acrescenta-a no fim de cada legenda, sem alterações.
    legal_note: str | None = None
    # Público a quem as legendas se dirigem. Sem dados pessoais.
    audience: str | None = None
    # Legendas aprovadas usadas como exemplos (few-shot). Sem CTA.
    caption_examples: list[str] = Field(default_factory=list)

    @field_validator("name")
    @classmethod
    def _nome_seguro(cls, valor: str) -> str:
        # Garante que o nome pode ser usado como pasta em outputs/
        nome_cliente_seguro(valor)
        return valor

    @field_validator("drive_folder_id")
    @classmethod
    def _id_drive(cls, valor: str | None) -> str | None:
        if valor is None or valor == "":
            return None
        return validar_drive_folder_id(valor)

    @field_validator("prompt_context")
    @classmethod
    def _contexto_nao_vazio(cls, valor: str | None) -> str | None:
        if valor is not None and not valor:
            raise ValueError("prompt_context não pode ser vazio (remove o campo se não for usado)")
        return valor

    @field_validator("platforms")
    @classmethod
    def _plataformas(cls, valor: list[str]) -> list[str]:
        if not valor:
            raise ValueError("platforms não pode ser uma lista vazia")
        vistas = []
        for plataforma in valor:
            nome = plataforma.strip().lower() if isinstance(plataforma, str) else plataforma
            if nome not in PLATAFORMAS_VALIDAS:
                raise ValueError(
                    f"plataforma desconhecida: {plataforma!r}. Usa uma de: {', '.join(PLATAFORMAS_VALIDAS)}"
                )
            if nome in vistas:
                raise ValueError(f"plataforma repetida: {nome}")
            vistas.append(nome)
        return vistas

    @field_validator("post_kind")
    @classmethod
    def _tipo_publicacao(cls, valor: str) -> str:
        tipo = valor.strip().lower() if isinstance(valor, str) else valor
        if tipo not in POST_KINDS_VALIDOS:
            raise ValueError(f"post_kind inválido: {valor!r}. Usa 'principal' ou 'teste'.")
        return tipo

    @field_validator("legal_note")
    @classmethod
    def _nota_legal(cls, valor: str | None) -> str | None:
        if valor is not None and not valor:
            raise ValueError("legal_note não pode ser vazio (remove o campo se não for usado)")
        return valor

    @field_validator("audience")
    @classmethod
    def _publico(cls, valor: str | None) -> str | None:
        if valor is not None and not valor:
            raise ValueError("audience não pode ser vazio (remove o campo se não for usado)")
        return valor

    @field_validator("caption_examples")
    @classmethod
    def _exemplos(cls, valor: list[str]) -> list[str]:
        limpos = []
        for i, exemplo in enumerate(valor, 1):
            if not isinstance(exemplo, str) or not exemplo.strip():
                raise ValueError(f"caption_examples[{i}] está vazio")
            texto = exemplo.strip()
            # Os exemplos ensinam o modelo: um CTA aqui contaminaria as gerações.
            if tem_cta(texto):
                raise ValueError(f"caption_examples[{i}] contém uma chamada para ação")
            limpos.append(texto)
        return limpos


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


def load_clients_config(caminho: str, *, exigir_drive: bool = True) -> list[ClientConfig]:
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
        clientes = ClientsFileConfig.model_validate(dados).root
    except ValidationError as e:
        raise ConfigError(f"Configuração de clientes inválida em {caminho}:\n{_formatar_erros(e)}") from e
    if exigir_drive:
        sem_pasta = [c.name for c in clientes if not c.drive_folder_id]
        if sem_pasta:
            raise ConfigError(
                "Configuração de clientes inválida: drive_folder_id em falta para: "
                + ", ".join(sem_pasta)
                + ". Só o --local-video pode omitir a pasta do Drive."
            )
    return clientes
