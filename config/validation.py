import os
import re
import unicodedata

# IDs de pastas do Google Drive só têm letras, números, "_" e "-".
# Validar isto impede injeção na query "'<id>' in parents" da API do Drive.
_DRIVE_ID_RE = re.compile(r"^[A-Za-z0-9_-]+$")


def validar_drive_folder_id(folder_id) -> str:
    """
    Devolve o ID se for válido; caso contrário lança ValueError.
    """
    if not isinstance(folder_id, str) or not _DRIVE_ID_RE.fullmatch(folder_id):
        raise ValueError(f"ID de pasta do Google Drive inválido: {folder_id!r}")
    return folder_id


def nome_cliente_seguro(client_name) -> str:
    """
    Converte o nome do cliente num nome de pasta seguro:
    remove caracteres de controlo, separadores de caminho e "..".
    Lança ValueError se não sobrar nada utilizável.
    """
    if not isinstance(client_name, str):
        raise ValueError("Nome de cliente em falta ou inválido.")
    # Remover caracteres de controlo (categoria Unicode "C")
    limpo = "".join(c for c in client_name if unicodedata.category(c)[0] != "C")
    # Só letras, números, "_" e "-"; tudo o resto passa a "_" (inclui "/", "\\" e ".")
    limpo = re.sub(r"[^\w-]", "_", limpo.strip())
    if not limpo.strip("_"):
        raise ValueError(f"Nome de cliente inválido: {client_name!r}")
    return limpo


def caminho_dentro_de(base_dir: str, *partes: str) -> str:
    """
    Junta as partes ao diretório base e garante que o caminho final fica dentro dele
    (defesa extra contra path traversal). Lança ValueError se sair da base.
    """
    base = os.path.realpath(base_dir)
    alvo = os.path.realpath(os.path.join(base, *partes))
    if os.path.commonpath([base, alvo]) != base:
        raise ValueError(f"Caminho fora da pasta permitida: {alvo}")
    return alvo
