# Drive2Social Pipeline

[![CI](https://github.com/Manuhps/drive2social-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/Manuhps/drive2social-pipeline/actions/workflows/ci.yml)

Pipeline em Python, orquestrada com **LangGraph**, que percorre pastas de clientes no **Google Drive**, envia cada vídeo MP4 novo para o **Gemini** (análise multimodal de imagem e áudio) e gera uma descrição curta em português de Portugal pronta a rever e publicar. Corre em lote (execução manual), processa até 5 vídeos em paralelo por cliente, guarda o estado de cada vídeo numa base de dados SQLite (com tentativas e motivo de erro) para não repetir os já tratados e voltar a tentar os que falharam e tem testes automáticos com mocks e CI no GitHub Actions.

> Projeto de portfólio de backend e IA aplicada. A descrição gerada é um rascunho: deve ser revista antes de publicar.

## Índice
- [Arquitetura](#arquitetura)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Instalação e configuração](#instalação-e-configuração)
- [Comandos](#comandos)
- [Variáveis de ambiente](#variáveis-de-ambiente)
- [Segurança, privacidade e limitações atuais](#segurança-privacidade-e-limitações-atuais)
- [Roadmap](#roadmap)
- [Licença](#licença)

## Arquitetura

Para cada cliente, o `main.py` lista os vídeos pendentes e corre o grafo uma vez por vídeo, em paralelo (até 5 threads).

```mermaid
flowchart LR
    A[main.py<br/>lista MP4 pendentes] --> B[fetch_video<br/>download do Drive]
    B --> C[generate_description<br/>Gemini]
    C --> D[deliver_content]
    D -->|sem erro| E[.txt em outputs/ + upload para o Drive<br/>marca como processado]
    D -->|com error| F[não grava nem marca<br/>volta a ser tentado]
    E --> G[apaga MP4 temporário]
    F --> G
```

- **fetch_video**: descarrega o MP4 para um ficheiro temporário.
- **generate_description**: envia o vídeo ao Gemini, espera o processamento (com timeout), gera a descrição e apaga sempre o ficheiro remoto.
- **deliver_content**: só entrega e marca o vídeo como processado se não houver `error`; o MP4 temporário é removido em qualquer caso.

Detalhes técnicos em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md).

## Estrutura do projeto

```text
drive2social-pipeline/
├── main.py                     # Orquestração: clientes, threads e resumo final
├── agent/
│   └── graph.py                # AgentState (estado partilhado pelos nós)
├── config/
│   ├── settings.py             # Leitura do .env e cliente Gemini
│   ├── schemas.py              # Validação do clients.json com Pydantic v2
│   ├── validation.py           # Validação de IDs e proteção contra path traversal
│   └── clients.example.json    # Exemplo de configuração de clientes
├── nodes/
│   ├── fetch_video.py          # Autenticação, listagem paginada e download do Drive
│   ├── generate_description.py # Análise do vídeo e geração da descrição
│   └── deliver_content.py      # Gravação, upload, estado e limpeza
├── utils/
│   ├── logging_config.py       # Logging estruturado (texto ou JSON) com máscara de segredos
│   └── retry.py                # Retries com backoff exponencial (tenacity)
├── storage/
│   └── db.py                   # SQLite: esquema, máquina de estados e migração do JSON antigo
├── tests/                      # 130 testes pytest, só com mocks e SQLite temporário
├── docs/ARQUITETURA.md
├── .github/workflows/ci.yml    # ruff, pytest e pip-audit
├── pyproject.toml / requirements.txt
└── .env.example
```

Gerados localmente e ignorados pelo git: `.env`, `credentials.json`, `config/token.json`, `config/clients.json`, `database/` (base de dados SQLite e o antigo `processed_videos.json`, se existir) e `outputs/`.

**Planeado (ainda não existe):** Docker, saída por plataforma e integração com o Postiz. Ver [Roadmap](#roadmap).

## Instalação e configuração

Requisitos: Python 3.11 ou superior, uma chave da API do Gemini e um projeto no Google Cloud com a Google Drive API ativa.

```bash
git clone https://github.com/Manuhps/drive2social-pipeline.git
cd drive2social-pipeline
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"        # ou: pip install -r requirements.txt (só execução)

cp .env.example .env                                  # preencher GEMINI_API_KEY
cp config/clients.example.json config/clients.json    # preencher clientes e IDs de pastas
```

Credenciais do Google Drive:
1. Na Google Cloud Console, cria um **OAuth 2.0 Client ID** do tipo *Desktop App*.
2. Descarrega o JSON, renomeia para `credentials.json` e coloca-o na raiz do projeto.
3. Na primeira execução abre-se o browser para autorizar; o token fica em `config/token.json`. Se mudares o scope, apaga este ficheiro e autoriza de novo.

Exemplo de `config/clients.json`:

```json
[
  {
    "name": "cliente_exemplo_1",
    "drive_folder_id": "SEU_ID_DE_PASTA_GOOGLE_DRIVE_1",
    "prompt_context": "Loja de café de especialidade; tom próximo e informal.",
    "active": true,
    "max_videos_per_run": 5
  }
]
```

| Campo | Obrigatório | Descrição |
|---|---|---|
| `name` | Sim | Nome do cliente (o antigo `client_name` continua a ser aceite) |
| `drive_folder_id` | Sim | ID da pasta no Google Drive (`^[A-Za-z0-9_-]+$`) |
| `prompt_context` | Não | Contexto extra para o prompt (tom, produto, público) |
| `active` | Não (`true`) | `false` exclui o cliente das execuções |
| `max_videos_per_run` | Não (5) | Máximo de vídeos por execução (>= 1) |

O ficheiro é validado com Pydantic no arranque. Um erro de JSON ou de esquema para a execução com uma mensagem clara e código de saída 2.

## Comandos

| Comando | O que faz |
|---|---|
| `python main.py` | Corre a pipeline para todos os clientes ativos |
| `python main.py --client NOME` | Só esse cliente (pode repetir-se); um nome inexistente termina com código 2 |
| `python main.py --dry-run` | Lista os vídeos que seriam processados, sem descarregar, chamar o Gemini nem gravar nada |
| `python main.py --retry-failed` | Processa só os vídeos em estado `error` na base de dados |
| `python main.py --stats` | Resumo de vídeos por cliente e estado (sem Drive nem Gemini) |
| `python main.py --log-format json --log-level DEBUG` | Sobrepõe `LOG_FORMAT` e `LOG_LEVEL` |
| `pytest -v` | Corre os testes (sem chamadas a APIs reais) |
| `ruff check .` | Lint |
| `pip-audit -r requirements.txt` | Auditoria de vulnerabilidades nas dependências |

Códigos de saída: `0` sem falhas, `1` com vídeos falhados, `2` erro de configuração ou de argumentos.

## Variáveis de ambiente

```env
GEMINI_API_KEY=a_tua_chave_gemini_aqui
GEMINI_POLL_TIMEOUT_SEC=300
SQLITE_DB_PATH=database/drive2social.db
LOG_LEVEL=INFO
LOG_FORMAT=text
```

| Variável | Obrigatória | Por defeito | Descrição |
|---|---|---|---|
| `GEMINI_API_KEY` | Sim | | Chave da API do Gemini |
| `GEMINI_POLL_TIMEOUT_SEC` | Não | `300` | Segundos máximos à espera que o Gemini processe um vídeo |
| `SQLITE_DB_PATH` | Não | `database/drive2social.db` | Caminho da base de dados SQLite |
| `LOG_LEVEL` | Não | `INFO` | `DEBUG`, `INFO`, `WARNING` ou `ERROR` |
| `LOG_FORMAT` | Não | `text` | `text` (terminal) ou `json` (uma linha JSON por evento, com `timestamp` UTC, `level`, `logger`, `message` e contexto `client`, `video_id`, `stage`, `attempt`, `error`) |

As variáveis reais do ambiente têm prioridade sobre o `.env` (útil em Docker e CI).

## Segurança, privacidade e limitações atuais

**Segurança e privacidade**
- `.env`, `credentials.json`, `config/token.json` e `config/clients.json` estão no `.gitignore`; só os ficheiros de exemplo são versionados.
- `config/validation.py` valida os IDs do Drive (`^[A-Za-z0-9_-]+$`) antes de entrarem na query da API e sanitiza o nome do cliente, garantindo que os ficheiros ficam sempre dentro de `outputs/`.
- Os logs mostram só o tamanho da descrição, não o texto completo, e um filtro mascara a chave do Gemini e tokens OAuth antes de qualquer saída.
- O token OAuth e a base de dados são protegidos com `threading.Lock`; todas as queries SQL são parametrizadas.
- A CI corre `pip-audit` em cada push e pull request.

**Scope do Google Drive**
O projeto usa o scope `drive` porque precisa de ler os MP4 carregados à mão e de criar o `.txt` nas mesmas pastas. `drive.readonly` não permite escrever e `drive.file` não vê ficheiros que a app não criou. É um scope amplo, mas o código nunca apaga ficheiros no Drive. Quando a entrega passar a ser feita pelo Postiz (Fase 3), deixa de ser preciso escrever no Drive e o scope pode voltar a `drive.readonly`.

**Limitações atuais**
- Execução em lote e manual; não há agendamento nem deteção de novos ficheiros em tempo real.
- A base de dados SQLite já tem a tabela `posts` (estado por plataforma), mas por agora só os estados `discovered`, `caption_drafted` e `error` são usados pela pipeline.
- Só uma descrição genérica por vídeo; ainda não há versões por plataforma nem validação automática das regras de escrita.
- A autenticação OAuth *Desktop* não funciona dentro de um contentor sem preparar o token fora dele.

## Roadmap

**Fase 2: engenharia backend (concluída, exceto Docker)**
- ~~Estado em **SQLite** com máquina de estados por vídeo e plataforma~~ (feito: `storage/db.py`, com migração automática do JSON antigo). Estados: `discovered -> analyzed -> caption_drafted -> caption_approved -> media_uploaded -> postiz_draft -> scheduled -> published` (ou `error` / `excluded`).
- ~~Retries com backoff exponencial (`tenacity`) para erros 429 e 5xx~~ (feito: `utils/retry.py`).
- ~~`logging` estruturado~~ (feito: `utils/logging_config.py`).
- ~~Validação da configuração com **Pydantic**~~ (feito: `config/schemas.py`).
- ~~CLI com `--client`, `--dry-run`, `--retry-failed` e `--stats`~~ (feito: `main.py`).
- **Docker** (pendente; exige decidir como gerar o token OAuth fora do contentor).

**Fase 3: IA e integração**
- Saída estruturada por plataforma (Instagram, Facebook, TikTok, YouTube Shorts).
- Validador de regras de escrita ou *LLM-as-a-Judge* com aresta condicional no LangGraph para regenerar quando falha.
- Alternância de cenários visuais nas publicações principais.
- Simulação da janela deslizante de 24 horas antes de agendar (limite de 15 publicações por 24 horas no TikTok).
- Integração opcional com o **Postiz**, só em modo rascunho.

## Licença

[MIT](LICENSE)
