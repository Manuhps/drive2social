# Arquitetura

Este documento descreve a arquitetura atual do drive2social e a arquitetura alvo das Fases 2 e 3.

![Mapa de arquitetura do drive2social](arquitetura.png)

Fonte editável: [arquitetura.drawio](arquitetura.drawio).

## 1. Visão geral

```mermaid
sequenceDiagram
    participant M as main.py
    participant D as Google Drive
    participant L as Fornecedor LLM
    M->>D: listar MP4 da pasta (paginado)
    M->>M: filtrar IDs já processados (máx. 5)
    par até 5 threads
        M->>D: fetch_video (download)
        M->>L: generate_description (vídeo + JSON estruturado)
        M->>D: deliver_content (upload do .txt)
    end
    M->>M: resumo de sucessos e falhas
```

O grafo LangGraph é compilado uma vez (`build_app()` em `main.py`) e invocado uma vez por vídeo. É um fluxo linear de três nós; a decisão de entregar ou não é tomada dentro de `deliver_content` com base no campo `error`.

## 2. Estado do agente (`agent/graph.py`)

| Campo | Preenchido por | Significado |
|---|---|---|
| `client_name` | `main.py` | Nome do cliente (da configuração) |
| `drive_folder_id` | `main.py` | Pasta do Drive do cliente |
| `video_file_id` / `original_filename` | `main.py` | Vídeo a processar |
| `video_path` | `fetch_video` | Caminho do MP4 temporário local |
| `final_description` | `generate_description` | Texto formatado das legendas (nunca contém mensagens de erro) |
| `platforms`, `allow_hashtags`, `allow_emojis`, `post_kind`, `legal_note`, `audience`, `caption_examples` | `main.py` | Opções do cliente (e `--post-kind` na CLI) |
| `content_package` / `scenario` | `generate_description` | Pacote estruturado validado e cenário normalizado |
| `error` | qualquer nó | Motivo da falha; se existir, o vídeo não é marcado como processado |

## 3. Contratos dos nós

**`fetch_video_node`** (`nodes/fetch_video.py`)
- Entrada: `video_file_id`, `original_filename`, `client_name`.
- Valida o ID, descarrega para `temp_<cliente>_<id>.mp4`.
- Saída: `video_path`, ou `error` (e apaga o ficheiro parcial).

**`generate_description_node`** (`nodes/generate_description.py`)
- Se já existir `error`, não faz nada (não gasta chamadas à API).
- Monta o prompt e o schema JSON; o envio do vídeo fica no fornecedor (`utils/llm.py`). O Gemini continua a fazer upload, polling até `GEMINI_POLL_TIMEOUT_SEC` e `response_json_schema` (existe desde `google-genai` 1.22.0). O OpenRouter envia o MP4 local em base64 pela Responses API, com `text.format` `json_schema` e `require_parameters: true`.
- O prompt de sistema vem de `config/prompt_legendas.txt`. O código substitui `{contexto_cliente}`, `{regra_hashtags}` e `{regra_emojis}` com `str.replace`, nunca com `str.format`. O formato JSON é acrescentado pelo código e só inclui as plataformas ativas. Continua independente do fornecedor, tal como a validação em `utils/content.py`.
- A geração tem três passos: extração com o vídeo (`utils/revisao.py`), escrita só de texto com a lista proibida, e revisão. Factos concretos repetidos e títulos que copiam o ecrã são rejeitados em código. Palavras comuns soltas, como um fragmento de uma linha do ecrã, não chegam para rejeitar. O erro indica o fragmento. A extração tem de sair em PT-PT; se vier em inglês ou com progressivo brasileiro («está mostrando»), repete-se uma vez. O gerúndio solto, como «incluindo» ou «referindo-se», não rejeita. A revisão compara a tese da legenda com a do vídeo e rejeita tom de brochura. Há no máximo uma reescrita. Se a revisão final rejeitar, a melhor tentativa é gravada com `estado: rascunho_rejeitado` e os motivos da revisão. A entrega recusa esse estado: não grava a legenda final, não envia ao Drive e marca o vídeo como `error`. As tentativas rejeitadas acumulam-se em `outputs/`, com o texto completo. A transcrição não entra no pacote nem nos logs. Caminho feliz: 3 chamadas de geração; pior caso: 6 se a extração for repetida.
- O contexto do cliente prevalece sobre as regras gerais de estilo do template. A validação determinística em `utils/content.py` continua a aplicar-se: um contexto que peça hashtags não as autoriza se `allow_hashtags` for falso.
- A nota legal (`legal_note`) é acrescentada pelo código no fim de cada legenda. Não conta para o limite de frases; o total final tem de respeitar o limite de caracteres da plataforma.
- No Gemini, apaga sempre o ficheiro remoto num `finally`. No OpenRouter não há ficheiro remoto no Gemini; o vídeo segue no pedido e é recusado antes do envio se exceder `OPENROUTER_MAX_VIDEO_MB`.
- Saída: `final_description`, `content_package` e `scenario`, ou `error` (timeout, falha de processamento, resposta vazia, JSON inválido, validação falhada, servidor indisponível, vídeo demasiado grande). As mensagens de erro não incluem o texto das legendas.

**`deliver_content_node`** (`nodes/deliver_content.py`)
- Com `error` ou descrição vazia: não grava, não envia, não marca.
- Sem erro: grava `outputs/<cliente_seguro>/<nome>.txt` e `<nome>.json`, envia `<nome>_descricao.txt` para a pasta do cliente e só depois marca o vídeo como `caption_drafted` no SQLite (com o texto, o caminho local, o ID do `.txt` no Drive, o `scenario` e o `post_kind`).
- Se a publicação for `principal` e o cenário coincidir com o da última principal já entregue do mesmo cliente, o JSON fica com `scenario_repeats_last: true`. A entrega não é bloqueada. Publicações `teste` não entram nesta comparação.
- Com erro: marca o vídeo como `error`, soma uma tentativa e guarda o motivo em `last_error`.
- Uma falha no upload devolve `error` e o vídeo não fica marcado.
- Remove sempre o MP4 temporário num `finally`.

## 4. Concorrência

- `ThreadPoolExecutor` com 5 workers por cliente; os clientes são processados em sequência com uma pausa de 5 segundos entre eles.
- `_token_lock` (`nodes/fetch_video.py`) protege a leitura, renovação e gravação de `config/token.json`, para que várias threads não renovem nem escrevam o token ao mesmo tempo.
- O objeto de serviço do Drive é criado por chamada, porque não é seguro partilhá-lo entre threads.
- `storage/db.py` usa um lock global e uma ligação curta por operação, com `PRAGMA journal_mode=WAL` e `PRAGMA foreign_keys=ON`. Há um teste com 10 threads a escrever em simultâneo.
- Os ficheiros temporários incluem o ID do vídeo, por isso não colidem.
- A descarga e o Gemini continuam em paralelo. A entrega é serializada por cliente: a leitura do último cenário principal, a gravação do `.txt`/`.json` e a marcação `caption_drafted` acontecem uma de cada vez para o mesmo cliente. Assim, o segundo vídeo do mesmo cenário vê o primeiro já registado e fica com `scenario_repeats_last: true`. A repetição continua só a ser sinalizada.
- `drafted_order` cresce por cliente em cada `caption_drafted`. Se duas entregas caírem no mesmo segundo, a última principal é a de maior `drafted_order`, não um empate no relógio.

## 5. Idempotência e erros

- `fetch_video` regista o vídeo como `discovered` antes do download (`record_discovered`, que mantém o estado, as tentativas e o último erro se o vídeo já existir).
- Só os estados de `PROCESSED_STATES` (`caption_drafted` em diante e `excluded`) são ignorados na listagem; `discovered`, `analyzed` e `error` voltam a ser tentados.
- No arranque, `main.py` cria as tabelas e importa os IDs do antigo `database/processed_videos.json` como `caption_drafted` (cliente `legacy`), sem apagar o ficheiro e sem duplicar.
- Qualquer falha deixa o vídeo pendente e ele volta a ser tentado na execução seguinte.
- Limitação: se o upload do `.txt` correr bem mas a gravação do estado falhar, a próxima execução gera e envia uma segunda descrição. Para fechar este caso será preciso um estado intermédio antes do upload (por exemplo, gravar o ID do `.txt` e verificar se já existe no Drive).
- `main.py` conta como falha qualquer resultado com `error` e mostra o resumo por cliente e total.

### Retries com backoff (`utils/retry.py`)
- Todas as chamadas ao Drive (listagem, download por blocos, upload) e ao fornecedor de LLM (Gemini: upload, polling, geração; OpenRouter: pedido HTTP) passam por `executar_com_retry`.
- Repete: HTTP 408, 429 e 5xx, `ConnectionError`, `TimeoutError` e `OSError`. Até 4 tentativas, com esperas de 1, 2, 4 segundos (máximo 30).
- Não repete: restantes 4xx (400, 401, 403, 404), `ValueError`, `FileNotFoundError` e `PermissionError`.
- Cada nova tentativa fica registada com `stage`, `attempt` e `error`.

### Logging estruturado (`utils/logging_config.py`)
- `LOG_FORMAT=text` ou `json`; `LOG_LEVEL` de `DEBUG` a `ERROR`. As flags `--log-format` e `--log-level` sobrepõem.
- Campos de contexto: `client`, `video_id`, `stage`, `attempt`, `error`.
- `FiltroSegredos` mascara o valor de `GEMINI_API_KEY` e `OPENROUTER_API_KEY`, chaves `AIza...` e `sk-or-...`, tokens `ya29.`, refresh tokens `1//` e campos `token`, `refresh_token` e `client_secret`.

### CLI (`main.py`)
- `--dry-run` não cria nem altera a base de dados, não descarrega, não chama o modelo e não envia nada. Precisa de credenciais do Drive para listar.
- `--retry-failed` usa os vídeos em `error` no SQLite (não lista o Drive) e corre o grafo normal para cada um.
- `--stats` só lê o SQLite.
- Fora do `--stats` e do `--dry-run`, o arranque valida `LLM_PROVIDER`, a chave do fornecedor e, no OpenRouter, `LLM_MODEL`. Um erro termina com código 2.
- `--local-video FICHEIRO --client NOME` corre só a geração sobre um MP4 local, grava `outputs/` e não chama o Drive. Não apaga o ficheiro de origem nem atualiza o SQLite. Mostra a legenda no terminal e, se o ficheiro já existir, grava um nome novo. Se a revisão rejeitar, mostra `REJEITADA` e o motivo. Neste modo o `drive_folder_id` pode faltar.

## 5b. Fornecedores de LLM

- `LLM_PROVIDER=gemini` (por defeito) mantém o comportamento anterior. Só com `GEMINI_API_KEY` a instalação existente continua a funcionar; `LLM_MODEL` permite mudar o modelo Gemini.
- `LLM_PROVIDER=openrouter` exige `OPENROUTER_API_KEY` e `LLM_MODEL`. Só servem modelos que aceitem vídeo.
- Timeouts: `GEMINI_POLL_TIMEOUT_SEC`, `GEMINI_HTTP_TIMEOUT_SEC` e `OPENROUTER_TIMEOUT_SEC`.
- `OPENROUTER_MAX_VIDEO_MB` (por defeito 20) é uma escolha do projeto. A documentação oficial do OpenRouter não publica um máximo global de tamanho; o vídeo local vai em base64 no pedido, por isso o código falha antes de enviar um ficheiro maior.
- Com o OpenRouter, os vídeos passam por um intermediário: o OpenRouter e o fornecedor que serve o modelo.
- As chaves ficam só em variáveis de ambiente. Não entram em `config/clients.json` nem nos logs.

## 6. Fronteiras de segurança (`config/validation.py` e `config/schemas.py`)

| Função | Proteção |
|---|---|
| `validar_drive_folder_id` | Só aceita `^[A-Za-z0-9_-]+$`; impede injeção na query `'<id>' in parents` e caminhos no nome do ficheiro temporário |
| `nome_cliente_seguro` | Remove caracteres de controlo, separadores e pontos; rejeita nomes vazios |
| `caminho_dentro_de` | Resolve o caminho real e rejeita qualquer destino fora da pasta base |

O `config/clients.json` é validado com Pydantic v2 (`ClientConfig`) no arranque, antes de qualquer chamada externa: campos desconhecidos são rejeitados, os nomes têm de ser únicos e os IDs passam pelas mesmas regras de `config/validation.py`.

## 7. Scope OAuth do Google Drive

| Scope | Lê MP4 carregados à mão | Cria `.txt` em pastas existentes |
|---|---|---|
| `drive.readonly` | Sim | Não |
| `drive.file` | Não | Só em ficheiros ou pastas que a app criou ou abriu |
| `drive` (atual) | Sim | Sim |

O scope atual é o mais amplo, mas o código só lista, descarrega e cria ficheiros. Quando a entrega deixar de escrever no Drive (Fase 3, via Postiz), o scope volta a `drive.readonly`. Mudar o scope obriga a apagar `config/token.json` e autorizar de novo.

## 8. Persistência e arquitetura alvo (Fases 2 e 3)

### Porquê SQLite local
A API pública do Postiz (`GET /public/v1/posts`) devolve datas e estados das publicações (`DRAFT`, `QUEUE`, `PUBLISHED`, `ERROR`), mas não devolve os anexos de vídeo. Para saber que vídeo do Drive corresponde a que publicação, e evitar duplicados, a pipeline precisa do seu próprio registo.

### Modelo de dados (implementado em `storage/db.py`)

| Tabela | Campos |
|---|---|
| `videos` | `video_id` (PK), `client_name`, `file_name`, `drive_folder_id`, `state`, `scenario`, `caption_text`, `local_output_path`, `drive_txt_id`, `attempts`, `last_error`, `post_kind`, `drafted_order`, `created_at`, `updated_at` |
| `posts` | `id` (PK), `video_id` (FK com `ON DELETE CASCADE`), `platform`, `postiz_media_url`, `postiz_post_id`, `publish_date`, `state`, `last_error`, `created_at`, `updated_at`, com `UNIQUE(video_id, platform)` |

A tabela `posts` já existe, mas só vai ser usada quando a integração com o Postiz for feita. As datas são gravadas em UTC (ISO 8601).

### Máquina de estados

```mermaid
stateDiagram-v2
    [*] --> discovered
    discovered --> analyzed
    analyzed --> caption_drafted
    caption_drafted --> caption_approved
    caption_approved --> media_uploaded
    media_uploaded --> postiz_draft
    postiz_draft --> scheduled
    scheduled --> published
    discovered --> error
    analyzed --> error
    caption_drafted --> error
    media_uploaded --> error
    postiz_draft --> error
    error --> discovered: retry
```

### Evolução do grafo
- ~~Saída estruturada por plataforma (Instagram, Facebook, TikTok, YouTube Shorts)~~ (Fase 3a).
- ~~Validação determinística das legendas~~ (Fase 3a). A geração passou a extrair, escrever com lista proibida e rever; há no máximo uma reescrita.
- ~~Sinalização de cenário repetido~~ (Fase 3a). A ordenação para evitar cenários seguidos ainda não existe.
- Simulação da janela deslizante de 24 horas antes de agendar (máximo de 15 publicações no TikTok).
- Criação de publicações no Postiz só em modo rascunho, com verificação do estado real depois de criar e deduplicação contra o registo local.

### Limites de caracteres usados na validação
- Instagram: 2200 caracteres ([Meta, IG User Media, parâmetro `caption`](https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media)).
- TikTok: 2200 unidades UTF-16 ([Content Posting API, `post_info.title`](https://developers.tiktok.com/doc/content-posting-api-reference-direct-post)).
- YouTube Shorts: título 100 caracteres e descrição 5000 caracteres ([YouTube Help](https://support.google.com/youtube/answer/10059070) e [YouTube Data API](https://developers.google.com/youtube/v3/docs/videos)).
- Facebook: a Graph API atual não publica um máximo; não é aplicado um número inventado.

## 9. Execução em contentor (Docker)

A Fase 2 inclui agora a execução em Docker (`Dockerfile`, `docker-compose.yml` e `.dockerignore`).

- **Imagem:** `python:3.11-slim`. As dependências são instaladas a partir do `requirements.txt` antes de copiar o código, para aproveitar a cache de camadas. `ENTRYPOINT ["python", "main.py"]` e `CMD ["--stats"]`: os argumentos do `docker run` ou do `docker compose run` passam diretamente para a CLI.
- **Utilizador sem privilégios:** o processo corre como `appuser` (sem shell de login). O CI verifica que o UID não é 0.
- **Segredos fora da imagem:** o `.dockerignore` exclui `.env`, `credentials.json`, `config/token.json`, `config/clients.json`, `database/`, `outputs/`, testes e caches. Estes ficheiros só entram em execução, montados pelo Compose.
- **Persistência:** `./database` e `./outputs` são montados em `/app/database` e `/app/outputs`. Os MP4 temporários `temp_<cliente>_<id>.mp4` são escritos em `/app` (pasta de trabalho), que é gravável pelo processo e descartada no fim do contentor.
- **OAuth:** o primeiro login abre um browser, por isso `config/token.json` é gerado uma vez fora do contentor. Depois é montado em leitura e escrita, para o `google-auth` o renovar sozinho; `credentials.json` e `config/clients.json` são montados só em leitura.
- **Permissões em Linux:** os bind mounts mantêm o dono do anfitrião. Se esse dono não for o `appuser`, o Compose aceita `DOCKER_UID` e `DOCKER_GID` para correr com o UID/GID do utilizador; `/app` tem permissões 1777 com sticky bit para esse caso, sem permitir alterar o código, que pertence ao root.
- **Variáveis de ambiente:** o `.env` é opcional no Compose (`required: false`); as variáveis reais do ambiente têm prioridade sobre o `.env`.

Estado das fases: a Fase 2 está concluída, incluindo o Docker. A Fase 3a (saída por plataforma, validação das legendas e sinalização de cenário) está feita, com extração, revisão e `--local-video`. O resto da Fase 3 (limite do TikTok, agendamento e Postiz só em rascunho) ainda não começou.
