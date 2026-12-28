# Imagem da pipeline drive2social (CLI em lote).
# Construir:  docker build -t drive2social .
# Correr:     docker run --rm drive2social --stats   (ver README, secção Docker)

# Imagem base leve com Python 3.11 (versão mínima suportada pelo projeto)
FROM python:3.11-slim

# Não escrever .pyc, enviar logs logo para o stdout e não guardar cache do pip
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# Copiar primeiro só as dependências: esta camada fica em cache enquanto o requirements.txt não mudar
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copiar o código da aplicação (os segredos ficam de fora pelo .dockerignore)
COPY main.py .
COPY agent/ agent/
COPY config/ config/
# config/prompt_legendas.txt entra com a pasta config/ (prompt de sistema das legendas)
COPY nodes/ nodes/
COPY storage/ storage/
COPY utils/ utils/

# Utilizador sem privilégios e sem shell de login
RUN useradd --system --no-create-home --shell /usr/sbin/nologin appuser \
    # Pastas de trabalho graváveis pelo appuser: base SQLite, descrições geradas e vídeos temporários
    && mkdir -p /app/database /app/outputs /app/temp_videos \
    # O /app também fica gravável porque os MP4 temporários (temp_<cliente>_<id>.mp4)
    # são escritos na pasta de trabalho atual, que é /app
    && chown appuser:appuser /app /app/database /app/outputs /app/temp_videos \
    # 1777 (gravável por qualquer UID, com sticky bit): permite correr com outro UID/GID
    # (DOCKER_UID/DOCKER_GID no Compose) e continuar a criar os MP4 temporários em /app.
    # O sticky bit impede apagar ou substituir o código, que pertence ao root
    && chmod 1777 /app

# A partir daqui tudo corre como appuser, nunca como root
USER appuser

# Os argumentos passados ao contentor vão diretamente para a CLI (ex.: --dry-run, --client loja)
ENTRYPOINT ["python", "main.py"]
# Por defeito mostra só o resumo da base de dados (não precisa de Drive nem do modelo)
CMD ["--stats"]
