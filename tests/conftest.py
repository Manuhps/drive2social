import os
import sys

# Garantir que a raiz do projeto está no sys.path (para importar agent, config, nodes e main)
sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

# Chave fictícia: o cliente Gemini é criado sem fazer chamadas de rede
# e todos os testes substituem-no por mocks (custo zero, sem APIs reais)
os.environ.setdefault("GEMINI_API_KEY", "chave-ficticia-para-testes")
