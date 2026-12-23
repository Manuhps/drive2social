# Drive2Social Pipeline 🚀

[![CI](https://github.com/Manuhps/drive2social-pipeline/actions/workflows/ci.yml/badge.svg)](https://github.com/Manuhps/drive2social-pipeline/actions/workflows/ci.yml)

Uma infraestrutura de automação desenvolvida em Python para agências de redes sociais e gestores de conteúdo. O **Drive2Social Pipeline** atua como um agente autónomo que sincroniza pastas do Google Drive com inteligência artificial multimodal, transformando vídeos "crus" em legendas de alta conversão prontas a publicar.

---

## 🎯 O Problema que Resolve

A gestão de múltiplas contas de clientes (ex: 20 a 60 vídeos por cliente/mês) envolve horas de trabalho repetitivo: descarregar ficheiros pesados, analisar o conteúdo visual e sonoro, escrever copy, e organizar ficheiros de texto para publicação. 

Esta ferramenta **elimina 99% do trabalho ativo**, passando toda a carga computacional para processos em segundo plano através de paralelismo (multithreading) e APIs oficiais.

---

## ✨ Funcionalidades Principais

* **Sincronização Direta na Cloud (Google Drive API):** Ouve e extrai automaticamente novos vídeos de pastas partilhadas de clientes.
* **Processamento Paralelo (Multithreading):** Processa múltiplos vídeos simultaneamente (lotes de 5), reduzindo horas de espera para apenas alguns minutos.
* **Análise Multimodal (Gemini Flash):** Utiliza o modelo `gemini-3.1-flash-lite` para "assistir" ao vídeo (analisando frames visuais e áudio nativo) e redigir descrições contextuais precisas.
* **Sistema "Zero-Hallucination":** Aplicação rígida de System Prompts para garantir tom de voz, limite de frases, restrição de hashtags e remoção da primeira fala.
* **Exportação Dupla (Local + Cloud):** Grava os textos finais organizados no teu disco local (`outputs/`) e faz o **upload automático do `.txt` de volta para a pasta do Drive do cliente** (facilitando o agendamento mobile via telemóvel).
* **Memória Anti-Duplicação:** Base de dados JSON local impede que o mesmo vídeo seja faturado ou processado duas vezes.
* **Limpeza Automática:** Remove os ficheiros `.mp4` do computador imediatamente após o processamento para poupar espaço em disco.

---

## 🏗️ Arquitetura do Sistema

A pipeline assenta em **LangGraph** (orquestração de agentes) e flui em quatro etapas isoladas por cliente:

1. **`fetch_video_node`**: Lista ficheiros MP4 pendentes e descarrega os vídeos necessários de forma simultânea.
2. **`generate_description_node`**: Envia os ficheiros para o backend da Google e aplica a camada de IA Generativa.
3. **`deliver_content_node`**: Grava os `.txt` localmente, faz o upload para o Drive, atualiza a base de dados de "processados", e limpa ficheiros temporários.
4. **Main (Orquestrador)**: Gere a lista de clientes, reinicia estados e assegura o *ThreadPoolExecutor* para paralelismo.

---

## ⚙️ Pré-requisitos e Instalação

1. Clona o repositório e instala as dependências do ecossistema Google e LangGraph:
   ```bash
   pip install -r requirements.txt
   # ou, para desenvolvimento (testes, ruff e pip-audit):
   pip install -e ".[dev]"
   pytest -v
   ```

2. Copia o ficheiro de exemplo `.env.example` para `.env` na raiz do projeto e preenche a chave:
   ```bash
   cp .env.example .env
   ```
   ```env
   GEMINI_API_KEY=tua_chave_aqui
   ```
   *(Podes gerar a chave no [Google AI Studio](https://aistudio.google.com/))*

3. Configuração do Google Drive:
   * Acede à [Google Cloud Console](https://console.cloud.google.com/).
   * Cria credenciais **OAuth 2.0 Client ID** (Desktop App).
   * Descarrega o ficheiro JSON fornecido, renomeia-o para `credentials.json` e coloca-o na raiz.

---

## 🚀 Como Utilizar

1. Copia `config/clients.example.json` para `config/clients.json` (este ficheiro não é versionado) e edita-o com os nomes dos teus clientes e o ID das respetivas pastas do Google Drive (onde estão os clips editados):
   ```json
   [
     {
       "client_name": "empresa1",
       "drive_folder_id": "SEU_ID_DE_PASTA_GOOGLE_DRIVE_1"
     }
   ]
   ```
2. Executa a pipeline no terminal:
   ```bash
   python main.py
   ```
3. **Na primeira execução**, uma janela do browser abrirá a pedir autorização. O token gerado será guardado em `config/token.json` e não precisarás de fazer login novamente.

### 📝 Estrutura de Pastas Esperada
```text
drive2social-pipeline/
├── main.py
├── credentials.json
├── .env
├── config/
│   ├── settings.py
│   ├── clients.example.json  # (Exemplo versionado)
│   ├── clients.json          # (Criado por ti, ignorado pelo git)
│   └── token.json          # (Gerado automaticamente)
├── database/
│   └── processed_videos.json # (Gerado e mantido automaticamente)
├── outputs/                # Ficheiros TXT armazenados aqui por cliente
├── nodes/
│   ├── fetch_video.py
│   ├── generate_description.py
│   └── deliver_content.py
└── agent/
    └── graph.py
```
