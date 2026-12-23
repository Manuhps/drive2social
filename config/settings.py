import logging
import os

from dotenv import load_dotenv
from google import genai

# Carregar variáveis de ambiente do ficheiro .env sem override:
# as variáveis reais do ambiente (Docker, CI) têm prioridade sobre o .env local
load_dotenv()

logger = logging.getLogger(__name__)

api_key = os.getenv("GEMINI_API_KEY")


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

# Caminho da base de dados SQLite (por defeito database/drive2social.db na raiz do projeto)
_RAIZ = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SQLITE_DB_PATH = os.getenv("SQLITE_DB_PATH") or os.path.join(_RAIZ, "database", "drive2social.db")

# Logging: nível (DEBUG, INFO, WARNING, ERROR) e formato (text ou json); a CLI pode sobrepor
LOG_LEVEL = (os.getenv("LOG_LEVEL") or "INFO").upper()
LOG_FORMAT = (os.getenv("LOG_FORMAT") or "text").lower()

try:
    if api_key:
        gemini_client = genai.Client(api_key=api_key)
    else:
        gemini_client = genai.Client()
except Exception as e:
    gemini_client = None
    # Só o tipo de erro e a mensagem; a chave nunca é registada (o filtro de logging também a mascara)
    logger.warning("Não foi possível inicializar o cliente Gemini: %s", e)
