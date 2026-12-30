import logging
import os

from agent.graph import AgentState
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
from utils.llm import PEDIDO_UTILIZADOR, ConfigLLMInvalida, obter_fornecedor
from utils.llm_openrouter import VideoDemasiadoGrande

logger = logging.getLogger(__name__)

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
    audience: str | None = None,
    caption_examples: list[str] | None = None,
) -> str:
    """Monta o prompt de sistema: template fixo, opções do cliente e formato JSON."""
    contexto = prompt_context or "(não foi indicado contexto adicional)"
    # O nome do cliente entra no contexto, sem passar pelo formatador.
    contexto_completo = f"Cliente: {client_name}\n{contexto}"
    if audience:
        contexto_completo += f"\nPúblico: {audience}"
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
    else:
        prompt += "\nEste cliente não tem nota legal."

    exemplos = [e for e in (caption_examples or []) if e]
    if exemplos:
        # Few-shot: o modelo vê legendas aprovadas, sem CTA, antes de escrever.
        prompt += "\n\nLegendas aprovadas deste cliente (segue o estilo, não copies o texto):"
        for i, exemplo in enumerate(exemplos, 1):
            prompt += f"\n{i}. {exemplo}"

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

    plataformas = list(state.get("platforms") or PLATAFORMAS_POR_DEFEITO)
    allow_hashtags = bool(state.get("allow_hashtags"))
    allow_emojis = bool(state.get("allow_emojis"))
    post_kind = state.get("post_kind") or POST_KIND_PRINCIPAL
    legal_note = state.get("legal_note")

    try:
        fornecedor = obter_fornecedor()
    except ConfigLLMInvalida as e:
        return {"error": str(e), "final_description": None}

    logger.info("A analisar o vídeo com o fornecedor %s", fornecedor.nome, extra=contexto)
    try:
        try:
            cenarios_conhecidos = db.listar_cenarios_cliente(client_name)
        except Exception:
            # Sem histórico de cenários a geração continua; só deixa de sugerir etiquetas.
            cenarios_conhecidos = []

        instrucoes = _system_prompt(
            client_name, state.get("prompt_context"),
            plataformas=plataformas, allow_hashtags=allow_hashtags,
            allow_emojis=allow_emojis, post_kind=post_kind,
            cenarios_conhecidos=cenarios_conhecidos, legal_note=legal_note,
            audience=state.get("audience"),
            caption_examples=state.get("caption_examples"),
        )
        # O fornecedor só envia o vídeo e devolve o JSON; a validação fica neste nó.
        try:
            texto = fornecedor.gerar_json(
                video_path=video_path,
                instrucoes=instrucoes,
                pedido=PEDIDO_UTILIZADOR,
                schema=schema_gemini(plataformas),
                contexto=contexto,
            )
        except TimeoutError as e:
            return {"error": str(e), "final_description": None}
        except VideoDemasiadoGrande as e:
            # Mensagem já explica o limite; não a apresentar como falha do servidor.
            return {"error": str(e), "final_description": None}
        except Exception as e:
            return {"error": f"Servidor {fornecedor.nome} indisponível ou pedido rejeitado: {e}",
                    "final_description": None}

        texto = (texto or "").strip()
        if not texto:
            return {"error": "O modelo devolveu uma descrição vazia.", "final_description": None}

        try:
            # Primeiro valida o texto do modelo: frases, estilo, hashtags e emojis.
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
