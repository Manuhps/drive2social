import os
from dotenv import load_dotenv
from google import genai

# Carregar variáveis de ambiente do ficheiro .env (forçando override se já existirem na consola)
load_dotenv(override=True)

COMPOSIO_API_KEY = os.getenv("COMPOSIO_API_KEY")
api_key = os.getenv("GEMINI_API_KEY")

try:
    if api_key:
        gemini_client = genai.Client(api_key=api_key)
    else:
        gemini_client = genai.Client()
except Exception as e:
    gemini_client = None
    print(f"⚠️ Aviso: Não foi possível inicializar o cliente Gemini: {e}")
