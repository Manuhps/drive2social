# drive2social (d2s)

Pipeline em Python com LangGraph e SQLite. Lê vídeos MP4 da pasta do Google Drive de cada cliente, gera legendas com um modelo multimodal configurável e guarda o estado de cada vídeo.
Repositório: https://github.com/Manuhps/drive2social

## Comunicação
- Responde ao Manuel em português de Portugal.
- Explica o raciocínio, sê crítico e aponta trade-offs em vez de aceitar um pedido sem o questionar.
- Não inventes resultados. Se não verificaste, diz que não verificaste.
- Antes de uma alteração relevante, propõe o plano e espera a aprovação do Manuel.

## Git
- Não trabalhes diretamente em `main`.
- Cria uma branch, faz commits claros e abre um pull request.
- Não faças merge. O merge só acontece quando o Manuel o aprovar explicitamente.
- Não apagues branches, não forces push e não reescrevas histórico já publicado.

## Código
- Comenta o código em português, em cada alteração.
- Mantém o estilo e a estrutura que já existem: `main.py`, `agent/`, `nodes/`, `storage/`, `utils/` e `config/`.
- Não alargues o âmbito: faz só o que foi pedido e aprovado.
- Aplica aqui as mesmas práticas de engenharia, testes e segurança usadas no Hunch.

## Segurança e privacidade
- Nunca versiones nem publiques `.env`, `credentials.json`, `config/token.json`, `config/clients.json`, a base SQLite ou os ficheiros gerados em `outputs/`.
- Não escrevas segredos, tokens nem o texto completo das descrições nos logs. Mantém a máscara de segredos.
- Usa sempre queries SQL parametrizadas.
- Valida os IDs das pastas do Drive e impede path traversal no nome do cliente.
- O código não deve apagar ficheiros no Google Drive.
- Corre `pip-audit` e não ignores uma vulnerabilidade conhecida sem a explicar.
- Guarda só os dados necessários.

## Testes e verificação
- Não apagues nem desatives testes que falhem para a verificação passar.
- Os testes usam mocks e uma base SQLite temporária. Não chamem o Drive nem as APIs de LLM reais.
- Corre `pytest`, `ruff check .` e `pip-audit -r requirements.txt`.
- Diz o que passou, o que falhou e o que não foi testado.

## Estado do projeto
- As fases 1 e 2 estão em `main`, incluindo o Docker (`Dockerfile`, `docker-compose.yml` e verificação da imagem no CI).
- A Fase 3a inclui a saída por plataforma, a validação das legendas e a sinalização de cenário.
- A geração extrai o vídeo, escreve com lista proibida e revê. `--local-video` gera a partir de um MP4 local, sem Drive.
- Não versiones nomes, legendas nem contexto reais de clientes. Isso fica só em `config/clients.json`.
- O resto da Fase 3 ainda não começou: limite de 24h do TikTok, agendamento e Postiz só em rascunho.
- Não comeces o resto da Fase 3 sem o Manuel pedir.
- Os IDs antigos de pastas do Drive continuam no histórico do git, no commit inicial. Não os copies para ficheiros novos.

## Comandos
- `python main.py --dry-run`
- `python main.py --stats`
- `python main.py --local-video clip.mp4 --client NOME`
- `pytest -v`
- `ruff check .`
- `pip-audit -r requirements.txt`
- `docker build -t drive2social .`
- `docker compose run --rm drive2social --stats`
