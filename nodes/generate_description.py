import json
import logging
import os

from agent.graph import AgentState
from config.validation import caminho_dentro_de, nome_cliente_seguro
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
from utils.llm import (
    PEDIDO_ESCRITA,
    PEDIDO_EXTRACAO,
    PEDIDO_REVISAO,
    ConfigLLMInvalida,
    obter_fornecedor,
)
from utils.llm_openrouter import VideoDemasiadoGrande
from utils.revisao import (
    ExtracaoVideo,
    legendas_repetem_video,
    schema_extracao,
    schema_revisao,
    texto_lista_proibida,
    validar_extracao,
    validar_revisao,
)

logger = logging.getLogger(__name__)

# Tentativas rejeitadas ficam em outputs/, fora do git, para revisão humana.
_OUTPUTS = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "outputs"))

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

        instrucoes_escrita = _system_prompt(
            client_name, state.get("prompt_context"),
            plataformas=plataformas, allow_hashtags=allow_hashtags,
            allow_emojis=allow_emojis, post_kind=post_kind,
            cenarios_conhecidos=cenarios_conhecidos, legal_note=legal_note,
            audience=state.get("audience"),
            caption_examples=state.get("caption_examples"),
        )

        # 1) Extrair o que o vídeo diz e mostra. O vídeo só é enviado nesta chamada.
        try:
            bruto_extracao = fornecedor.gerar_json(
                video_path=video_path,
                instrucoes=_instrucoes_extracao(cenarios_conhecidos),
                pedido=PEDIDO_EXTRACAO,
                schema=schema_extracao(),
                contexto={**contexto, "stage": "extract"},
            )
        except TimeoutError as e:
            return {"error": str(e), "final_description": None}
        except VideoDemasiadoGrande as e:
            return {"error": str(e), "final_description": None}
        except Exception as e:
            return {"error": f"Servidor {fornecedor.nome} indisponível ou pedido rejeitado: {e}",
                    "final_description": None}

        try:
            extracao = validar_extracao((bruto_extracao or "").strip())
        except ConteudoInvalido as e:
            # Uma segunda extração, ainda com o vídeo, se a primeira vier em inglês ou com gerúndio.
            logger.info("Extração rejeitada; a repetir uma vez", extra={**contexto, "error": str(e)})
            try:
                bruto_extracao = fornecedor.gerar_json(
                    video_path=video_path,
                    instrucoes=_instrucoes_extracao(cenarios_conhecidos),
                    pedido=PEDIDO_EXTRACAO,
                    schema=schema_extracao(),
                    contexto={**contexto, "stage": "extract"},
                )
                extracao = validar_extracao((bruto_extracao or "").strip())
            except Exception as e2:
                logger.error("Extração do vídeo falhou", extra={**contexto, "error": str(e2)})
                return {"error": f"Extração do vídeo falhou: {e2}", "final_description": None}

        lista_proibida = texto_lista_proibida(extracao)
        instrucoes_escrita = instrucoes_escrita + "\n\n" + lista_proibida

        tentativas = []
        saida, legendas, erro_escrita, bruto_escrita = _escrever_e_validar(
            fornecedor, instrucoes_escrita, plataformas,
            allow_hashtags, allow_emojis, legal_note, extracao, contexto,
        )
        if erro_escrita:
            tentativas.append({"fase": "escrita", "motivo": erro_escrita, "texto": bruto_escrita})
            # Uma reescrita só de texto, sem novo upload, se a primeira falhar.
            logger.info("Primeira escrita rejeitada; a pedir reescrita", extra={**contexto, "error": erro_escrita})
            saida, legendas, erro_escrita, bruto_escrita = _escrever_e_validar(
                fornecedor, instrucoes_escrita + "\nA versão anterior foi rejeitada: " + erro_escrita,
                plataformas, allow_hashtags, allow_emojis, legal_note, extracao, contexto,
            )
            if erro_escrita:
                tentativas.append({"fase": "reescrita", "motivo": erro_escrita, "texto": bruto_escrita})
        if erro_escrita or saida is None or legendas is None:
            _guardar_rejeitadas(state, tentativas)
            return {"error": f"Validação da saída falhou: {erro_escrita}", "final_description": None}

        # 2) Revisão: rejeita paráfrase e factos sem fonte. Sem o texto nos logs.
        aceite, motivo = _rever(fornecedor, lista_proibida, legendas, contexto)
        if not aceite:
            logger.info("Revisão rejeitou as legendas; a pedir reescrita", extra=contexto)
            saida, legendas, erro_escrita, bruto_escrita = _escrever_e_validar(
                fornecedor,
                instrucoes_escrita + "\nA revisão rejeitou a versão anterior: " + (motivo or "paráfrase ou facto sem fonte"),
                plataformas, allow_hashtags, allow_emojis, legal_note, extracao, contexto,
            )
            if erro_escrita or saida is None or legendas is None:
                tentativas.append({"fase": "reescrita", "motivo": erro_escrita, "texto": bruto_escrita})
                _guardar_rejeitadas(state, tentativas)
                return {"error": f"Validação da saída falhou: {erro_escrita}", "final_description": None}
            aceite, motivo = _rever(fornecedor, lista_proibida, legendas, contexto)
            if not aceite:
                tentativas.append({"fase": "revisao", "motivo": motivo or "paráfrase ou facto sem fonte", "texto": ""})
                _guardar_rejeitadas(state, tentativas)
                return {"error": "Revisão das legendas falhou: paráfrase ou facto sem fonte",
                        "final_description": None}

        # O cenário fica com acentos, para a revisão humana. A comparação normaliza à parte.
        cenario = (extracao.scenario or "").strip() or saida.scenario
        pacote = {
            "client": client_name,
            "video": state.get("original_filename") or "video.mp4",
            "video_id": video_id,
            "post_kind": post_kind,
            "scenario": cenario,
            # O valor definitivo é calculado na entrega, quando já há estado persistido.
            "scenario_repeats_last": False,
            "captions": legendas,
        }
        logger.info("Descrição gerada", extra=contexto)
        return {
            "final_description": formatar_txt(pacote),
            "content_package": pacote,
            "scenario": cenario,
            "post_kind": post_kind,
        }
    except Exception as e:
        return {"error": f"Erro inesperado na geração da descrição: {e}", "final_description": None}


def _guardar_rejeitadas(state: AgentState, tentativas: list) -> None:
    """Grava as tentativas rejeitadas para revisão. Não as escreve nos logs."""
    if not tentativas:
        return
    cliente = state.get("client_name") or "Desconhecido"
    base = os.path.splitext(os.path.basename(state.get("original_filename") or "video.mp4"))[0] or "video"
    try:
        pasta = caminho_dentro_de(_OUTPUTS, nome_cliente_seguro(cliente))
        os.makedirs(pasta, exist_ok=True)
        caminho = caminho_dentro_de(pasta, f"{base}_rejeitadas.json")
        with open(caminho, "w", encoding="utf-8") as f:
            json.dump(tentativas, f, ensure_ascii=False, indent=2)
            f.write("\n")
    except (OSError, ValueError) as e:
        logger.warning("Não foi possível gravar as tentativas rejeitadas", extra={"error": str(e)})


def _instrucoes_extracao(cenarios_conhecidos: list[str]) -> str:
    """Prompt curto da extração. Não pede legendas."""
    texto = (
        "Extrai o que o vídeo diz e mostra. Não escrevas legendas. "
        "Escreve tudo em português de Portugal, com acentos. Não uses gerúndio brasileiro "
        "(«falando»); usa «a falar». Não inventes factos, divisões nem avaliações "
        "como «luxo», «piscina» ou «jardim» se o vídeo não os mostrar. "
        "Se um número ou nome não estiver claro, deixa-o de fora. "
        "Devolve JSON com scenario, transcript_short, spoken_claims, concrete_facts e on_screen_text."
    )
    if cenarios_conhecidos:
        texto += " Cenários já usados: " + ", ".join(cenarios_conhecidos)
    return texto


def _escrever_e_validar(fornecedor, instrucoes, plataformas, allow_hashtags, allow_emojis,
                        legal_note, extracao: ExtracaoVideo, contexto):
    """Pede as legendas só com texto, valida o formato e o confronto com a extração."""
    try:
        texto = fornecedor.gerar_json_texto(
            instrucoes=instrucoes,
            pedido=PEDIDO_ESCRITA,
            schema=schema_gemini(plataformas),
            contexto={**contexto, "stage": "write"},
        )
    except TimeoutError as e:
        return None, None, str(e), ""
    except Exception as e:
        return None, None, f"Servidor {fornecedor.nome} indisponível ou pedido rejeitado: {e}", ""

    texto = (texto or "").strip()
    if not texto:
        return None, None, "O modelo devolveu uma descrição vazia.", texto
    try:
        saida = validar_saida(
            texto, plataformas=plataformas,
            allow_hashtags=allow_hashtags, allow_emojis=allow_emojis,
        )
        motivo = legendas_repetem_video(saida, extracao, plataformas)
        if motivo:
            raise ConteudoInvalido(motivo)
        legendas = legendas_para_dict(saida, plataformas)
        legendas = acrescentar_nota_legal(legendas, legal_note)
        validar_limites_finais(legendas, plataformas)
        return saida, legendas, None, texto
    except ConteudoInvalido as e:
        logger.error("Validação da saída falhou", extra={**contexto, "error": str(e)})
        return None, None, str(e), texto


def _rever(fornecedor, lista_proibida: str, legendas: dict, contexto) -> tuple[bool, str]:
    """Revisão textual. Se o JSON for inválido, trata como rejeição."""
    instrucoes = (
        "És o revisor das legendas. Escreve a tese do vídeo e a tese da legenda. "
        "Marca mesma_tese=true se a legenda disser a ideia central do vídeo por outras palavras, "
        "mesmo sem repetir os factos. Marca tom_brochura=true se houver fórmulas abstratas "
        "como «perceção de valor», «valor percebido» ou «entendimento profundo». "
        "Rejeita se mesma_tese ou tom_brochura, se a legenda parafrasear a lista proibida, "
        "ou se trouxer factos sem fonte. Aceita só se acrescentar um ângulo novo. "
        "Devolve JSON com aceite, motivo, tese_video, tese_legenda, mesma_tese e tom_brochura. "
        "O motivo é curto e não copia a legenda.\n\n"
        + lista_proibida
        + "\n\nLegendas a rever:\n"
        + str(legendas)
    )
    try:
        bruto = fornecedor.gerar_json_texto(
            instrucoes=instrucoes,
            pedido=PEDIDO_REVISAO,
            schema=schema_revisao(),
            contexto={**contexto, "stage": "review"},
        )
        revisao = validar_revisao((bruto or "").strip())
        return revisao.aceite, revisao.motivo
    except Exception as e:
        logger.error("Revisão das legendas falhou", extra={**contexto, "error": str(e)})
        return False, "revisão inválida"
