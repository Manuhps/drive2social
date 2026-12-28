import logging
import os
import time

from google.genai import types  # Necessário para configurar o system_instruction

from agent.graph import AgentState
from config.settings import GEMINI_POLL_TIMEOUT_SEC, gemini_client
from storage import db
from utils.content import (
    PLATAFORMAS_POR_DEFEITO,
    POST_KIND_PRINCIPAL,
    ConteudoInvalido,
    acrescentar_nota_legal,
    formatar_txt,
    legendas_para_dict,
    schema_gemini,
    validar_limites_finais,
    validar_saida,
)
from utils.retry import executar_com_retry

logger = logging.getLogger(__name__)

POLL_INTERVAL_SECONDS = 2
MODELO = "gemini-3.1-flash-lite"

# Prompt de sistema fixo das legendas. O formato JSON não vive neste ficheiro.
_CAMINHO_PROMPT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "config", "prompt_legendas.txt"))

# Placeholder único do contexto. A substituição é feita com str.replace, nunca com str.format,
# porque o texto do cliente pode conter chavetas.
_PLACEHOLDER_CONTEXTO = "{contexto_cliente}"
_PLACEHOLDER_HASHTAGS = "{regra_hashtags}"
_PLACEHOLDER_EMOJIS = "{regra_emojis}"


def _carregar_template() -> str:
    """Lê o template do prompt. Falha de forma clara se o ficheiro não existir."""
    try:
        with open(_CAMINHO_PROMPT, encoding="utf-8") as f:
            texto = f.read().strip()
    except OSError as e:
        raise FileNotFoundError(f"Não foi possível ler o template {_CAMINHO_PROMPT}: {e}") from e
    if not texto:
        raise ValueError("O template config/prompt_legendas.txt está vazio.")
    if _PLACEHOLDER_CONTEXTO not in texto:
        raise ValueError("O template config/prompt_legendas.txt não contém {contexto_cliente}.")
    return texto


def _regras_hashtags_emojis(allow_hashtags: bool, allow_emojis: bool) -> tuple[str, str]:
    """Frases explícitas para o prompt e a validação nunca se contradizerem."""
    regra_hashtags = (
        "As hashtags estão permitidas."
        if allow_hashtags else
        "As hashtags estão proibidas."
    )
    regra_emojis = (
        "Os emojis estão permitidos."
        if allow_emojis else
        "Os emojis estão proibidos."
    )
    return regra_hashtags, regra_emojis


def preencher_template(template: str, contexto_cliente: str, allow_hashtags: bool, allow_emojis: bool) -> str:
    """
    Substitui os placeholders do template sem usar str.format.
    O contexto do cliente é inserido tal como está, incluindo chavetas.
    """
    regra_hashtags, regra_emojis = _regras_hashtags_emojis(allow_hashtags, allow_emojis)
    texto = template.replace(_PLACEHOLDER_HASHTAGS, regra_hashtags)
    texto = texto.replace(_PLACEHOLDER_EMOJIS, regra_emojis)
    texto = texto.replace(_PLACEHOLDER_CONTEXTO, contexto_cliente)
    return texto


def _instrucoes_formato(plataformas: list[str]) -> str:
    """Instruções técnicas do JSON. Definidas pelo código, não pelo template de estilo."""
    lista = ", ".join(plataformas)
    return (
        "Devolve APENAS um objeto JSON com \"scenario\" (etiqueta curta do cenário visual "
        "visto no vídeo, não o nome do ficheiro) e \"captions\" só com as plataformas ativas: "
        f"{lista}. Instagram, Facebook e TikTok recebem uma string. "
        "youtube_shorts recebe um objeto com \"title\" e \"description\". "
        "Não acrescentes outras chaves. Não envolvas o JSON em markdown. "
        "Não escrevas a nota legal nas legendas."
    )


def _system_prompt(
    client_name: str,
    prompt_context: str | None,
    *,
    plataformas: list[str],
    allow_hashtags: bool,
    allow_emojis: bool,
    post_kind: str,
    cenarios_conhecidos: list[str],
    legal_note: str | None,
) -> str:
    """Monta o prompt de sistema: template fixo, opções do cliente e formato JSON."""
    contexto = prompt_context or "(não foi indicado contexto adicional)"
    # O nome do cliente entra no contexto, sem passar pelo formatador.
    contexto_completo = f"Cliente: {client_name}\n{contexto}"
    prompt = preencher_template(_carregar_template(), contexto_completo, allow_hashtags, allow_emojis)

    if post_kind == "teste":
        prompt += (
            "\n\nTipo de publicação: teste. É uma variação do conteúdo principal. "
            "Mantém o tema, mas não copies a legenda principal."
        )
    else:
        prompt += "\n\nTipo de publicação: principal."

    if cenarios_conhecidos:
        # Pedir reutilização reduz sinónimos ("carro" vs "automóvel") no mesmo cliente.
        prompt += (
            "\nCenários já usados por este cliente (reutiliza a mesma etiqueta se o vídeo "
            f"mostrar o mesmo cenário): {', '.join(cenarios_conhecidos)}"
        )
    if legal_note:
        prompt += "\nHá uma nota legal configurada. Não a escrevas; o código acrescenta-a no fim."

    # O JSON é sempre definido pelo código, à parte do template de estilo.
    prompt += "\n\n" + _instrucoes_formato(plataformas)
    return prompt


def generate_description_node(state: AgentState) -> dict:
    client_name = state.get("client_name") or "Desconhecido"
    video_id = state.get("video_file_id")
    contexto = {"client": client_name, "video_id": video_id, "stage": "generate"}

    # Se um nó anterior falhou, não gastar chamadas à API
    if state.get("error"):
        return {}

    video_path = state.get("video_path")

    if video_path == "SKIP_NO_NEW_VIDEOS":
        logger.info("Sem vídeo novo; geração de descrição saltada", extra=contexto)
        return {"final_description": "SKIP_NO_NEW_VIDEOS"}

    if not video_path or not os.path.exists(video_path):
        return {"error": f"O ficheiro '{video_path}' não foi encontrado localmente.", "final_description": None}

    if not gemini_client:
        return {"error": "Cliente Gemini não foi inicializado (verifica a GEMINI_API_KEY no .env).",
                "final_description": None}

    plataformas = list(state.get("platforms") or PLATAFORMAS_POR_DEFEITO)
    allow_hashtags = bool(state.get("allow_hashtags"))
    allow_emojis = bool(state.get("allow_emojis"))
    post_kind = state.get("post_kind") or POST_KIND_PRINCIPAL
    legal_note = state.get("legal_note")

    logger.info("A analisar o vídeo com o Gemini", extra=contexto)
    video_file = None
    try:
        try:
            cenarios_conhecidos = db.listar_cenarios_cliente(client_name)
        except Exception:
            # Sem histórico de cenários a geração continua; só deixa de sugerir etiquetas.
            cenarios_conhecidos = []

        video_file = executar_com_retry(gemini_client.files.upload, file=video_path,
                                        operacao="gemini_upload", contexto=contexto)

        # Aguardar o processamento no backend da Google, com limite de tempo
        # para a thread nunca ficar pendurada para sempre
        prazo = time.monotonic() + GEMINI_POLL_TIMEOUT_SEC
        while video_file.state.name == "PROCESSING":
            if time.monotonic() >= prazo:
                return {"error": f"Tempo limite de {GEMINI_POLL_TIMEOUT_SEC}s excedido à espera do processamento do vídeo no Gemini.",
                        "final_description": None}
            time.sleep(POLL_INTERVAL_SECONDS)
            video_file = executar_com_retry(gemini_client.files.get, name=video_file.name,
                                            operacao="gemini_poll", contexto=contexto)

        if video_file.state.name == "FAILED":
            return {"error": "Falha no processamento do vídeo pela API do Gemini.", "final_description": None}

        # Geração com retries e backoff exponencial em falhas transitórias (429, 5xx, rede)
        try:
            response = executar_com_retry(
                gemini_client.models.generate_content,
                model=MODELO,
                contents=[video_file, "Analisa o vídeo e devolve o JSON com o cenário e as legendas por plataforma."],
                config=types.GenerateContentConfig(
                    system_instruction=_system_prompt(
                        client_name, state.get("prompt_context"),
                        plataformas=plataformas, allow_hashtags=allow_hashtags,
                        allow_emojis=allow_emojis, post_kind=post_kind,
                        cenarios_conhecidos=cenarios_conhecidos, legal_note=legal_note,
                    ),
                    temperature=0.7,
                    # JSON estruturado; response_json_schema existe em GenerateContentConfig desde google-genai 1.22.0.
                    # Os limites de caracteres não vão no schema: o Gemini ignora-os.
                    response_mime_type="application/json",
                    response_json_schema=schema_gemini(plataformas),
                ),
                operacao="gemini_generate",
                contexto=contexto,
            )
        except Exception as e:
            return {"error": f"Servidor Gemini indisponível ou pedido rejeitado: {e}", "final_description": None}

        texto = (response.text or "").strip()
        if not texto:
            return {"error": "O Gemini devolveu uma descrição vazia.", "final_description": None}

        try:
            # Primeiro valida o texto do Gemini: frases, estilo, hashtags e emojis.
            saida = validar_saida(
                texto, plataformas=plataformas,
                allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
            )
            legendas = legendas_para_dict(saida, plataformas)
            # A nota legal não conta para frases nem estilo, mas o total respeita o limite.
            legendas = acrescentar_nota_legal(legendas, legal_note)
            validar_limites_finais(legendas, plataformas)
        except ConteudoInvalido as e:
            # A mensagem já vem sem o texto das legendas
            logger.error("Validação da saída falhou", extra={**contexto, "error": str(e)})
            return {"error": f"Validação da saída falhou: {e}", "final_description": None}

        pacote = {
            "client": client_name,
            "video": state.get("original_filename") or "video.mp4",
            "video_id": video_id,
            "post_kind": post_kind,
            "scenario": saida.scenario,
            # O valor definitivo é calculado na entrega, quando já há estado persistido.
            "scenario_repeats_last": False,
            "captions": legendas,
        }
        logger.info("Descrição gerada", extra=contexto)
        return {
            "final_description": formatar_txt(pacote),
            "content_package": pacote,
            "scenario": saida.scenario,
            "post_kind": post_kind,
        }
    except Exception as e:
        return {"error": f"Erro inesperado na geração da descrição: {e}", "final_description": None}
    finally:
        # Apagar sempre o ficheiro remoto no Gemini, mesmo em caso de erro ou timeout
        if video_file is not None:
            try:
                gemini_client.files.delete(name=video_file.name)
            except Exception:
                logger.debug("Não foi possível apagar o ficheiro remoto no Gemini", extra=contexto)
