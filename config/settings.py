import logging
import os

from dotenv import load_dotenv

# Carregar variáveis de ambiente do ficheiro .env sem override:
# as variáveis reais do ambiente (Docker, CI) têm prioridade sobre o .env local.
# Nos testes, tests/conftest.py define DRIVE2SOCIAL_TESTING e o .env local não é lido.
if os.getenv("DRIVE2SOCIAL_TESTING") != "1":
    load_dotenv()

logger = logging.getLogger(__name__)


def _ler_inteiro_positivo(nome: str, valor_por_defeito: int) -> int:
    """
    Lê uma variável de ambiente inteira e positiva.
    Se estiver vazia ou inválida, usa o valor por defeito em vez de rebentar no arranque.
    """
    bruto = os.getenv(nome)
    if not bruto:
        return valor_por_defeito
    try:
        valor = int(bruto)
        return valor if valor > 0 else valor_por_defeito
    except ValueError:
        logger.warning("%s=%r não é um número válido. A usar %s.", nome, bruto, valor_por_defeito)
        return valor_por_defeito


# Tempo máximo (segundos) à espera que o Gemini termine de processar um vídeo carregado
GEMINI_POLL_TIMEOUT_SEC = _ler_inteiro_positivo("GEMINI_POLL_TIMEOUT_SEC", 300)

# Timeout HTTP de cada pedido ao Gemini (upload, polling, geração). O SDK usa milissegundos.
GEMINI_HTTP_TIMEOUT_SEC = _ler_inteiro_positivo("GEMINI_HTTP_TIMEOUT_SEC", 300)

# Timeout HTTP do pedido único ao OpenRouter (o vídeo vai no próprio pedido)
OPENROUTER_TIMEOUT_SEC = _ler_inteiro_positivo("OPENROUTER_TIMEOUT_SEC", 180)

# Limite de tamanho do MP4 enviado ao OpenRouter. Escolha do projeto: a documentação
# oficial não publica um máximo global, e o vídeo segue codificado no pedido.
OPENROUTER_MAX_VIDEO_MB = _ler_inteiro_positivo("OPENROUTER_MAX_VIDEO_MB", 20)

# Caminho da base de dados SQLite (por defeito database/drive2social.db na raiz do projeto)
_RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SQLITE_DB_PATH = os.getenv("SQLITE_DB_PATH") or os.path.join(_RAIZ, "database", "drive2social.db")

# Logging: nível (DEBUG, INFO, WARNING, ERROR) e formato (text ou json); a CLI pode sobrepor
LOG_LEVEL = (os.getenv("LOG_LEVEL") or "INFO").upper()
LOG_FORMAT = (os.getenv("LOG_FORMAT") or "text").lower()
