# drive2social

[![CI](https://github.com/Manuhps/drive2social/actions/workflows/ci.yml/badge.svg)](https://github.com/Manuhps/drive2social/actions/workflows/ci.yml)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776AB)
[![Licença MIT](https://img.shields.io/badge/licen%C3%A7a-MIT-green)](LICENSE)

Pipeline em Python para vários clientes: cada cliente tem uma pasta no **Google Drive** com vídeos MP4. O **LangGraph** processa cada vídeo novo, um modelo multimodal configurável (**Gemini** por defeito, ou **OpenRouter**) analisa imagem e áudio e gera legendas por plataforma em português de Portugal, e uma base de dados **SQLite** guarda o estado de cada vídeo para não repetir os já tratados e voltar a tentar os que falharam. Inclui CLI, validação da configuração e das legendas com Pydantic, retries com backoff, logging estruturado, testes com mocks e CI no GitHub Actions.

> Projeto de portfólio de backend e IA aplicada. A descrição gerada é um rascunho: deve ser revista antes de publicar.

## Índice
- [Como funciona](#como-funciona)
- [Estrutura do projeto](#estrutura-do-projeto)
- [Instalação e configuração](#instalação-e-configuração)
- [Comandos](#comandos)
- [Docker](#docker)
- [Variáveis de ambiente](#variáveis-de-ambiente)
- [Segurança, privacidade e limitações atuais](#segurança-privacidade-e-limitações-atuais)
- [Roadmap](#roadmap)
- [Licença](#licença)

## Como funciona

![Mapa de arquitetura do drive2social](docs/arquitetura.png)

O diagrama pode ser editado em [app.diagrams.net](https://app.diagrams.net/) a partir de [`docs/arquitetura.drawio`](docs/arquitetura.drawio).

1. **Entrada:** `python main.py` lê o `config/clients.json` e valida-o com Pydantic (um erro para a execução logo no arranque).
2. **Listagem:** para cada cliente ativo, lista os MP4 da pasta do Drive e ignora os que o SQLite já dá como tratados (até 5 por execução, ou `max_videos_per_run`).
3. **fetch_video:** regista o vídeo como `discovered` e descarrega-o (até 5 vídeos em paralelo).
4. **generate_description:** envia o vídeo ao fornecedor, extrai o que é dito e mostrado, escreve as legendas com essa lista como proibida e revê o resultado. Valida o formato e, se houver `legal_note`, acrescenta-a no fim. No Gemini, o ficheiro remoto é sempre apagado. No OpenRouter, o MP4 local segue codificado só no pedido de extração.
5. **deliver_content:** grava o `.txt` e o `.json` em `outputs/`, envia o `.txt` para a pasta do cliente e marca `caption_drafted`; se algo falhar marca `error`, que volta a ser tentado com `--retry-failed` ou na execução seguinte. Um pacote com `estado: rascunho_rejeitado` nunca é enviado nem marcado como entregue. O MP4 temporário é sempre apagado.
6. **Transversal:** chamadas ao Drive e ao fornecedor de LLM com retries (`tenacity`), logs em texto ou JSON com segredos mascarados.

Detalhes técnicos em [`docs/ARQUITETURA.md`](docs/ARQUITETURA.md).

## Estrutura do projeto

```text
drive2social/
├── main.py                     # Orquestração: clientes, threads e resumo final
├── agent/
│   └── graph.py                # AgentState (estado partilhado pelos nós)
├── config/
│   ├── settings.py             # Leitura do .env (timeouts, limites, logging, SQLite)
│   ├── schemas.py              # Validação do clients.json com Pydantic v2
│   ├── validation.py           # Validação de IDs e proteção contra path traversal
│   ├── prompt_legendas.txt     # Prompt de sistema fixo das legendas
│   └── clients.example.json    # Exemplo de configuração de clientes (público e legendas aprovadas)
├── nodes/
│   ├── fetch_video.py          # Autenticação, listagem paginada e download do Drive
│   ├── generate_description.py # Análise do vídeo e geração das legendas por plataforma
│   └── deliver_content.py      # Gravação do .txt/.json, upload, estado e limpeza
├── utils/
│   ├── content.py              # Validação determinística das legendas e do cenário
│   ├── revisao.py              # Extração do vídeo, confronto com as legendas e revisão
│   ├── llm.py                  # Interface comum e escolha do fornecedor (Gemini ou OpenRouter)
│   ├── llm_gemini.py           # Fornecedor Gemini (upload, polling, JSON estruturado)
│   ├── llm_openrouter.py       # Fornecedor OpenRouter (vídeo local em base64, Responses API)
│   ├── logging_config.py       # Logging estruturado (texto ou JSON) com máscara de segredos
│   └── retry.py                # Retries com backoff exponencial (tenacity)
├── storage/
│   └── db.py                   # SQLite: esquema, máquina de estados e migração do JSON antigo
├── tests/                      # Testes pytest, só com mocks e SQLite temporário
├── docs/
│   ├── ARQUITETURA.md          # Documentação técnica
│   ├── arquitetura.drawio      # Diagrama editável (draw.io)
│   ├── arquitetura.png         # Imagem do diagrama usada neste README
│   └── gerar_diagrama.py       # Gera o .drawio e o .png a partir da mesma definição
├── .github/workflows/ci.yml    # ruff, pytest, pip-audit e verificação da imagem Docker
├── Dockerfile                  # Imagem Python 3.11-slim, executada como utilizador sem privilégios
├── docker-compose.yml          # Monta .env, base de dados, outputs e credenciais
├── .dockerignore               # Exclui segredos, dados locais, testes e caches da imagem
├── pyproject.toml / requirements.txt
└── .env.example
```

Gerados localmente e ignorados pelo git: `.env`, `credentials.json`, `config/token.json`, `config/clients.json`, `database/` (base de dados SQLite e o antigo `processed_videos.json`, se existir) e `outputs/`.

**Já existe (Fase 3a):** saída estruturada por plataforma, validação das legendas e sinalização de cenário repetido. A geração extrai o vídeo, escreve com lista proibida e revê o rascunho. **Ainda não existe:** limite de 24 horas do TikTok, agendamento e Postiz. Ver [Roadmap](#roadmap).

## Instalação e configuração

Requisitos: Python 3.11 ou superior, uma chave da API do Gemini (ou do OpenRouter) e um projeto no Google Cloud com a Google Drive API ativa. Só servem modelos que aceitem vídeo.

```bash
git clone https://github.com/Manuhps/drive2social.git
cd drive2social
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"        # ou: pip install -r requirements.txt (só execução)

cp .env.example .env                                  # preencher GEMINI_API_KEY (ou OpenRouter)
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
| `drive_folder_id` | Sim na pipeline do Drive | ID da pasta no Google Drive (`^[A-Za-z0-9_-]+$`). No `--local-video` pode omitir-se |
| `prompt_context` | Não | Contexto extra para o prompt (tom, produto, regras). O contexto prevalece sobre as regras gerais de estilo, mas a validação determinística continua a aplicar-se |
| `active` | Não (`true`) | `false` exclui o cliente das execuções |
| `max_videos_per_run` | Não (5) | Máximo de vídeos por execução (>= 1) |
| `platforms` | Não (as 4) | `instagram`, `facebook`, `tiktok`, `youtube_shorts` |
| `allow_hashtags` | Não (`false`) | Se `true`, o prompt permite hashtags e a validação deixa de as rejeitar |
| `allow_emojis` | Não (`false`) | Se `true`, o prompt permite emojis e a validação deixa de os rejeitar |
| `post_kind` | Não (`principal`) | `principal` ou `teste`. A CLI `--post-kind` sobrepõe este valor |
| `legal_note` | Não | Nota legal acrescentada pelo código no fim de cada legenda, sem alterações. O modelo não a deve escrever |
| `audience` | Não | Público a quem as legendas se dirigem (por exemplo, `público geral`) |
| `caption_examples` | Não (`[]`) | Lista de legendas aprovadas, sem CTA, usadas como exemplos no prompt |

O prompt de sistema das legendas está em [`config/prompt_legendas.txt`](config/prompt_legendas.txt). O formato JSON (`scenario` e só as plataformas ativas) é definido pelo código, não por esse ficheiro. Os placeholders são substituídos sem `str.format`, para o contexto do cliente poder conter chavetas.

No `prompt_context` convém indicar: área de negócio, tom, regras por plataforma e informação confirmada de produtos. O público vai em `audience` e as legendas aprovadas em `caption_examples`. Preenche estes campos só no `config/clients.json`, que não é versionado. O `clients.example.json` usa clientes inventados. Os `caption_examples` não devem incluir legendas dos vídeos que estás a avaliar: isso enviesa o teste. Nenhum cliente leva CTA. Uma frase solta no contexto **não** liga hashtags nem emojis: isso só acontece com `allow_hashtags` e `allow_emojis`.

O ficheiro é validado com Pydantic no arranque. Um erro de JSON ou de esquema para a execução com uma mensagem clara e código de saída 2.

## Comandos

| Comando | O que faz |
|---|---|
| `python main.py` | Corre a pipeline para todos os clientes ativos |
| `python main.py --client NOME` | Só esse cliente (pode repetir-se); um nome inexistente termina com código 2 |
| `python main.py --dry-run` | Lista os vídeos que seriam processados, sem descarregar, chamar o modelo nem gravar nada |
| `python main.py --retry-failed` | Processa só os vídeos em estado `error` na base de dados |
| `python main.py --stats` | Resumo de vídeos por cliente e estado (sem Drive nem modelo) |
| `python main.py --post-kind teste` | Sobrepõe o tipo de publicação de todos os clientes desta execução |
| `python main.py --local-video clip.mp4 --client loja` | Gera legendas a partir de um MP4 local, grava em `outputs/` e não usa o Drive |
| `python main.py --log-format json --log-level DEBUG` | Sobrepõe `LOG_FORMAT` e `LOG_LEVEL` |
| `pytest -v` | Corre os testes (sem chamadas a APIs reais) |
| `ruff check .` | Lint |
| `pip-audit -r requirements.txt` | Auditoria de vulnerabilidades nas dependências |

O `--local-video` exige um único `--client`. Não combina com `--dry-run` nem com `--retry-failed`. Não precisa de credenciais do Drive, não envia o `.txt` para o Drive, não apaga o MP4 de origem e não marca o vídeo no SQLite. Neste modo o `drive_folder_id` pode faltar. A legenda aparece no terminal. Se já existir um `.txt` ou `.json` com o mesmo nome, a nova execução grava `nome-2.txt` em vez de substituir o anterior.

Códigos de saída: `0` sem falhas, `1` com vídeos falhados, `2` erro de configuração ou de argumentos.

## Docker

A pipeline pode correr num contentor, sem instalar Python nem dependências no PC. Precisas do Docker com o plugin Compose v2.

**Antes da primeira utilização com Docker:** gera o `config/token.json` uma vez fora do contentor, porque o primeiro login OAuth abre o browser:

```bash
python main.py                # execução normal fora do Docker; o browser abre e o token fica em config/token.json
# confirma que config/clients.json, credentials.json e config/token.json existem
mkdir -p database outputs     # evita que o Docker crie estas pastas como root
```

Se algum dos ficheiros montados não existir, o Docker cria uma **pasta** com esse nome no lugar do ficheiro. Cria-os antes de correr o Compose.

Construir a imagem e ver o resumo da base de dados:

```bash
docker build -t drive2social .
docker run --rm -v ./database:/app/database drive2social --stats
```

Com Docker Compose (recomendado: monta o `.env`, a base de dados, os `outputs/` e as credenciais):

```bash
docker compose build
docker compose run --rm drive2social --stats
docker compose run --rm drive2social --dry-run
docker compose run --rm drive2social --client loja
docker compose run --rm drive2social --retry-failed
```

O que o `docker-compose.yml` monta:

| No PC | No contentor | Modo | Motivo |
|---|---|---|---|
| `.env` | variáveis de ambiente | opcional | chaves do LLM e restantes variáveis |
| `./database` | `/app/database` | leitura e escrita | A base SQLite persiste entre execuções |
| `./outputs` | `/app/outputs` | leitura e escrita | Legendas `.txt` e pacotes `.json` gerados |
| `./config/clients.json` | `/app/config/clients.json` | só leitura | Configuração dos clientes |
| `./credentials.json` | `/app/credentials.json` | só leitura | Credenciais OAuth da app Google |
| `./config/token.json` | `/app/config/token.json` | leitura e escrita | O `google-auth` renova o token expirado e grava-o de volta |

Notas:
- O contentor corre como utilizador sem privilégios (`appuser`), nunca como root. O CI confirma isto em cada pull request.
- O `.dockerignore` impede que `.env`, `credentials.json`, `config/token.json`, `config/clients.json`, a base de dados e os `outputs/` entrem na imagem.
- **Linux:** as pastas montadas pertencem ao teu utilizador e o `appuser` pode não conseguir escrever nelas nem renovar o `config/token.json`. Nesse caso corre com o teu UID/GID:
  ```bash
  DOCKER_UID=$(id -u) DOCKER_GID=$(id -g) docker compose run --rm drive2social --stats
  ```
- Sem `.env`, o Compose não falha (`required: false`), mas a pipeline precisa da chave do fornecedor escolhido para gerar descrições.

## Variáveis de ambiente

```env
LLM_PROVIDER=gemini
GEMINI_API_KEY=a_tua_chave_gemini_aqui
GEMINI_POLL_TIMEOUT_SEC=300
SQLITE_DB_PATH=database/drive2social.db
LOG_LEVEL=INFO
LOG_FORMAT=text
```

| Variável | Obrigatória | Por defeito | Descrição |
|---|---|---|---|
| `LLM_PROVIDER` | Não | `gemini` | `gemini` ou `openrouter` |
| `LLM_MODEL` | No OpenRouter | Gemini: `gemini-3.1-flash-lite` | Modelo a usar. Tem de aceitar vídeo. No OpenRouter é obrigatório |
| `GEMINI_API_KEY` | No Gemini | | Chave da API do Gemini. Uma instalação só com esta variável continua a funcionar |
| `OPENROUTER_API_KEY` | No OpenRouter | | Chave da API do OpenRouter |
| `GEMINI_POLL_TIMEOUT_SEC` | Não | `300` | Segundos máximos à espera que o Gemini processe um vídeo |
| `GEMINI_HTTP_TIMEOUT_SEC` | Não | `300` | Timeout HTTP de cada pedido ao Gemini |
| `OPENROUTER_TIMEOUT_SEC` | Não | `180` | Timeout HTTP do pedido ao OpenRouter |
| `OPENROUTER_MAX_VIDEO_MB` | Não | `20` | Tamanho máximo do MP4 enviado ao OpenRouter. É uma escolha do projeto: a documentação oficial não publica um máximo global |
| `SQLITE_DB_PATH` | Não | `database/drive2social.db` | Caminho da base de dados SQLite |
| `LOG_LEVEL` | Não | `INFO` | `DEBUG`, `INFO`, `WARNING` ou `ERROR` |
| `LOG_FORMAT` | Não | `text` | `text` (terminal) ou `json` (uma linha JSON por evento, com `timestamp` UTC, `level`, `logger`, `message` e contexto `client`, `video_id`, `stage`, `attempt`, `error`) |

As variáveis reais do ambiente têm prioridade sobre o `.env` (útil em Docker e CI).

O prompt em `config/prompt_legendas.txt`, o formato JSON e a validação em `utils/content.py` são os mesmos nos dois fornecedores. No OpenRouter o vídeo local é enviado em base64 pela Responses API e o pedido exige JSON estruturado. Com o OpenRouter, os vídeos passam por um intermediário (o próprio OpenRouter e o fornecedor do modelo). Consulta os modelos com entrada de vídeo em [openrouter.ai/models](https://openrouter.ai/models?input_modalities=video).

## Segurança, privacidade e limitações atuais

**Segurança e privacidade**
- `.env`, `credentials.json`, `config/token.json` e `config/clients.json` estão no `.gitignore`; só os ficheiros de exemplo são versionados.
- `config/validation.py` valida os IDs do Drive (`^[A-Za-z0-9_-]+$`) antes de entrarem na query da API e sanitiza o nome do cliente, garantindo que os ficheiros ficam sempre dentro de `outputs/`.
- Os logs não incluem o conteúdo do vídeo nem o texto das legendas, e um filtro mascara as chaves do Gemini e do OpenRouter e os tokens OAuth antes de qualquer saída.
- O token OAuth e a base de dados são protegidos com `threading.Lock`; todas as queries SQL são parametrizadas.
- A CI corre `pip-audit` em cada push e pull request.

**Scope do Google Drive**
O projeto usa o scope `drive` porque precisa de ler os MP4 carregados à mão e de criar o `.txt` nas mesmas pastas. `drive.readonly` não permite escrever e `drive.file` não vê ficheiros que a app não criou. É um scope amplo, mas o código nunca apaga ficheiros no Drive. Quando a entrega passar a ser feita pelo Postiz (Fase 3), deixa de ser preciso escrever no Drive e o scope pode voltar a `drive.readonly`.

**Limitações atuais**
- Execução em lote e manual; não há agendamento nem deteção de novos ficheiros em tempo real.
- A base de dados SQLite já tem a tabela `posts` (estado por plataforma), mas por agora só os estados `discovered`, `caption_drafted` e `error` são usados pela pipeline.
- As legendas são um rascunho validado em código e revistas pelo modelo; a revisão humana continua a ser necessária. A transcrição extraída não é gravada em `outputs/` nem nos logs.
- Cada vídeo usa 3 chamadas de geração no caminho feliz (extração, escrita, revisão) e até 6 se a extração for repetida e houver reescrita. Se a revisão final rejeitar, a melhor tentativa fica em `outputs/` como `rascunho_rejeitado`, com os motivos. Esse ficheiro não é uma legenda final. As tentativas rejeitadas acumulam-se em `<video>_rejeitadas.json`, com o texto completo.
- A sinalização `scenario_repeats_last` compara com a última publicação principal já gravada. A entrega é serializada por cliente, para dois vídeos em paralelo não lerem o mesmo cenário anterior. A sinalização não bloqueia a entrega.
- O Facebook não tem um limite de caracteres publicado na documentação atual da Graph API; não é aplicado um número inventado.
- A autenticação OAuth *Desktop* abre um browser no primeiro login, por isso o `config/token.json` tem de ser gerado uma vez fora do contentor antes de usar o Docker (ver [Docker](#docker)).
- Só modelos com entrada de vídeo servem. No OpenRouter o MP4 local vai no pedido em base64, sujeito a `OPENROUTER_MAX_VIDEO_MB` (por defeito 20 MB, escolha do projeto). Os vídeos passam pelo OpenRouter e pelo fornecedor do modelo.
- Nem todos os modelos e endpoints do OpenRouter aceitam vídeo e JSON estruturado ao mesmo tempo. O pedido usa `require_parameters: true` para falhar se o encaminhamento não cumprir isto.

## Roadmap

**Fase 2: engenharia backend (concluída)**
- ~~Estado em **SQLite** com máquina de estados por vídeo e plataforma~~ (feito: `storage/db.py`, com migração automática do JSON antigo). Estados: `discovered -> analyzed -> caption_drafted -> caption_approved -> media_uploaded -> postiz_draft -> scheduled -> published` (ou `error` / `excluded`).
- ~~Retries com backoff exponencial (`tenacity`) para erros 429 e 5xx~~ (feito: `utils/retry.py`).
- ~~`logging` estruturado~~ (feito: `utils/logging_config.py`).
- ~~Validação da configuração com **Pydantic**~~ (feito: `config/schemas.py`).
- ~~CLI com `--client`, `--dry-run`, `--retry-failed` e `--stats`~~ (feito: `main.py`).
- ~~**Docker**~~ (feito: `Dockerfile`, `docker-compose.yml` e `.dockerignore`; o token OAuth é gerado uma vez fora do contentor e montado em leitura e escrita).

**Fase 3: IA e integração**
- ~~Saída estruturada por plataforma (Instagram, Facebook, TikTok, YouTube Shorts)~~ (feito na Fase 3a: JSON validado, `.txt` e `.json`).
- ~~Validador determinístico das regras de escrita~~ (feito: `utils/content.py`; se falhar, o vídeo fica em `error`). Verifica também o mínimo de 2 frases, CTA, marcas de PT-BR, o título do YouTube e a mesma legenda no Instagram, Facebook e TikTok.
- Extração do vídeo, escrita com lista proibida e revisão que rejeita paráfrases e factos sem fonte (`utils/revisao.py`). Há no máximo uma reescrita.
- ~~Sinalização de cenário repetido nas publicações principais~~ (feito: `scenario_repeats_last`; não bloqueia). A alternância ativa de cenários ainda não existe.
- Simulação da janela deslizante de 24 horas antes de agendar (limite de 15 publicações por 24 horas no TikTok).
- Integração opcional com o **Postiz**, só em modo rascunho.

## Licença

[MIT](LICENSE)
