"""
Gera o diagrama de arquitetura a partir de uma única definição:
- docs/arquitetura.drawio (editável em app.diagrams.net)
- docs/arquitetura.svg temporário, convertido em docs/arquitetura.png com o Chrome headless

Uso: python docs/gerar_diagrama.py  (depois corre o Chrome; ver README)
"""
import html
import os
from xml.sax.saxutils import escape

AQUI = os.path.dirname(os.path.abspath(__file__))
W, H = 820, 540

# Paleta discreta (legível em fundo claro e dentro de um cartão no modo escuro do GitHub)
TINTA = "#1F2328"
TEXTO = "#57606A"
BORDA = "#D0D7DE"
FUNDO = "#FFFFFF"
EXTERNO = "#EEF4FF"
EXTERNO_BORDA = "#9DB7F5"
ESTADO = "#F6F8FA"
SETA = "#57606A"
TRACEJADO = "#8C959F"

# Caixas: id, x, y, largura, altura, título, linhas, preenchimento, borda, tracejado
CAIXAS = [
    ("cli", 37, 80, 230, 92, "CLI: main.py", ["--client   --dry-run", "--retry-failed   --stats", "--local-video  --post-kind"], FUNDO, BORDA, False),
    ("cfg", 297, 80, 230, 92, "config/clients.json", ["validado com Pydantic v2", "audience, caption_examples", "+ prompt_context"], FUNDO, BORDA, False),
    ("postiz", 588, 80, 195, 92, "Fase 3: Postiz API", ["upload do vídeo", "rascunho ou agendamento", "tabela posts"], FUNDO, TRACEJADO, True),
    ("drive", 37, 232, 170, 104, "Google Drive", ["pasta por cliente", "OAuth2", "vídeos MP4"], EXTERNO, EXTERNO_BORDA, False),
    ("fetch", 229, 232, 170, 104, "fetch_video", ["lista vídeos novos", "regista discovered", "descarrega o MP4"], FUNDO, BORDA, False),
    ("gen", 421, 232, 170, 104, "generate_description", ["extrai, escreve, revê", "JSON por plataforma", "valida as legendas"], FUNDO, BORDA, False),
    ("deliver", 613, 232, 170, 104, "deliver_content", [".txt + .json locais", "recusa rascunho rejeitado", "caption_drafted / error"], FUNDO, BORDA, False),
    ("sqlite", 37, 412, 236, 92, "SQLite (WAL)", ["máquina de 10 estados", "tabelas videos + posts"], ESTADO, BORDA, False),
    ("retry", 292, 412, 236, 92, "Retries (tenacity)", ["backoff em 408 / 429 / 5xx", "fail-fast em 4xx"], ESTADO, BORDA, False),
    ("log", 547, 412, 236, 92, "Logging estruturado", ["text ou json", "máscara de segredos"], ESTADO, BORDA, False),
]

# Textos soltos: x, y, texto, tamanho, cor, negrito
TEXTOS = [
    (37, 34, "drive2social: mapa de arquitetura", 17, TINTA, True),
    (37, 68, "1. ENTRADA E CONFIGURAÇÃO", 10.5, TEXTO, True),
    (588, 68, "4. PRÓXIMA EVOLUÇÃO", 10.5, TEXTO, True),
    (37, 220, "2. PIPELINE POR CLIENTE (LANGGRAPH)", 10.5, TEXTO, True),
    (37, 400, "3. RESILIÊNCIA E ESTADO", 10.5, TEXTO, True),
    (420, 198, "para cada cliente ativo", 10.5, TEXTO, False),
    (37, 528, "Fluxo: CLI valida a configuração, o LangGraph processa cada vídeo e o SQLite guarda o estado.", 10.5, TEXTO, False),
]

# Setas: lista de pontos, tracejada
SETAS = [
    ([(267, 126), (297, 126)], False),
    ([(412, 172), (412, 202), (314, 202), (314, 232)], False),
    ([(207, 284), (229, 284)], False),
    ([(399, 284), (421, 284)], False),
    ([(591, 284), (613, 284)], False),
    ([(698, 232), (698, 172)], True),
    # Barramento: as três etapas usam a camada de resiliência e estado
    ([(314, 336), (314, 372)], False),
    ([(506, 336), (506, 372)], False),
    ([(698, 336), (698, 372)], False),
]
BARRAMENTO = ((243, 372), (753, 372))
DESCIDAS = [(243, 412), (498, 412), (753, 412)]


def svg() -> str:
    """Desenha o diagrama em SVG (mesmas coordenadas do ficheiro draw.io)."""
    p = [f'<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}">',
         '<defs><marker id="m" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
         f'<path d="M0,0 L10,5 L0,10 z" fill="{SETA}"/></marker>'
         '<marker id="mt" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">'
         f'<path d="M0,0 L10,5 L0,10 z" fill="{TRACEJADO}"/></marker></defs>',
         f'<rect x="0.5" y="0.5" width="{W-1}" height="{H-1}" rx="16" fill="{FUNDO}" stroke="{BORDA}"/>']
    fonte = "font-family=\"Inter, Segoe UI, Helvetica, Arial, sans-serif\""
    mono = "font-family=\"JetBrains Mono, DejaVu Sans Mono, Consolas, monospace\""
    for _id, x, y, w, h, titulo, linhas, fill, stroke, trac in CAIXAS:
        dash = ' stroke-dasharray="6 4"' if trac else ""
        p.append(f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="10" fill="{fill}" stroke="{stroke}" stroke-width="1.2"{dash}/>')
        p.append(f'<text x="{x+w/2}" y="{y+26}" text-anchor="middle" {fonte} font-size="13.5" font-weight="700" fill="{TINTA}">{escape(titulo)}</text>')
        for i, linha in enumerate(linhas):
            p.append(f'<text x="{x+w/2}" y="{y+48+i*16}" text-anchor="middle" {mono} font-size="10.5" fill="{TEXTO}">{escape(linha)}</text>')
    for x, y, t, tam, cor, neg in TEXTOS:
        peso = "700" if neg else "400"
        esp = ' letter-spacing="0.6"' if neg and tam < 12 else ""
        p.append(f'<text x="{x}" y="{y}" {fonte} font-size="{tam}" font-weight="{peso}" fill="{cor}"{esp}>{escape(t)}</text>')
    for pontos, trac in SETAS:
        cor = TRACEJADO if trac else SETA
        dash = ' stroke-dasharray="5 4"' if trac else ""
        marcador = "mt" if trac else "m"
        # As ligações ao barramento não têm ponta de seta
        fim = "" if pontos[-1][1] == 372 else f' marker-end="url(#{marcador})"'
        pts = " ".join(f"{a},{b}" for a, b in pontos)
        p.append(f'<polyline points="{pts}" fill="none" stroke="{cor}" stroke-width="1.4"{dash}{fim}/>')
    (a, b), (c, d) = BARRAMENTO
    p.append(f'<line x1="{a}" y1="{b}" x2="{c}" y2="{d}" stroke="{SETA}" stroke-width="1.4"/>')
    for x, y in DESCIDAS:
        p.append(f'<line x1="{x}" y1="372" x2="{x}" y2="{y}" stroke="{SETA}" stroke-width="1.4" marker-end="url(#m)"/>')
    p.append("</svg>")
    return "\n".join(p)


def drawio() -> str:
    """Gera o ficheiro draw.io editável com as mesmas caixas, textos e setas."""
    celulas = ['<mxCell id="0"/>', '<mxCell id="1" parent="0"/>']
    for _id, x, y, w, h, titulo, linhas, fill, stroke, trac in CAIXAS:
        valor = f"<b>{html.escape(titulo)}</b><br><font face=\"Courier New\" style=\"font-size:10px\" color=\"{TEXTO}\">" + "<br>".join(html.escape(linha) for linha in linhas) + "</font>"
        estilo = (f"rounded=1;arcSize=10;whiteSpace=wrap;html=1;fillColor={fill};strokeColor={stroke};fontColor={TINTA};"
                  f"fontSize=13;verticalAlign=top;spacingTop=8;{'dashed=1;dashPattern=6 4;' if trac else ''}")
        celulas.append(f'<mxCell id="{_id}" value="{escape(valor, {chr(34): "&quot;"})}" style="{estilo}" vertex="1" parent="1">'
                       f'<mxGeometry x="{x}" y="{y}" width="{w}" height="{h}" as="geometry"/></mxCell>')
    for i, (x, y, t, tam, cor, neg) in enumerate(TEXTOS):
        estilo = f"text;html=1;align=left;verticalAlign=bottom;fontSize={tam};fontColor={cor};{'fontStyle=1;' if neg else ''}"
        celulas.append(f'<mxCell id="t{i}" value="{escape(t)}" style="{estilo}" vertex="1" parent="1">'
                       f'<mxGeometry x="{x}" y="{y-20}" width="{W-x-20}" height="22" as="geometry"/></mxCell>')
    linhas_extra = [([BARRAMENTO[0], BARRAMENTO[1]], False, False)] + [([(x, 372), (x, y)], False, True) for x, y in DESCIDAS]
    todas = [(pts, trac, pts[-1][1] != 372) for pts, trac in SETAS] + linhas_extra
    for i, (pontos, trac, ponta) in enumerate(todas):
        cor = TRACEJADO if trac else SETA
        estilo = (f"endArrow={'block' if ponta else 'none'};endFill=1;html=1;rounded=0;strokeColor={cor};strokeWidth=1.4;"
                  f"{'dashed=1;' if trac else ''}")
        (sx, sy), (tx, ty) = pontos[0], pontos[-1]
        meio = "".join(f'<mxPoint x="{a}" y="{b}"/>' for a, b in pontos[1:-1])
        celulas.append(f'<mxCell id="e{i}" style="{estilo}" edge="1" parent="1"><mxGeometry relative="1" as="geometry">'
                       f'<mxPoint x="{sx}" y="{sy}" as="sourcePoint"/><mxPoint x="{tx}" y="{ty}" as="targetPoint"/>'
                       f'{"<Array as=" + chr(34) + "points" + chr(34) + ">" + meio + "</Array>" if meio else ""}</mxGeometry></mxCell>')
    return ('<mxfile host="app.diagrams.net"><diagram id="arquitetura" name="Arquitetura">'
            f'<mxGraphModel dx="{W}" dy="{H}" grid="1" gridSize="10" guides="1" page="1" pageWidth="{W}" pageHeight="{H}" background="#FFFFFF" math="0" shadow="0">'
            '<root>' + "".join(celulas) + '</root></mxGraphModel></diagram></mxfile>\n')


if __name__ == "__main__":
    with open(os.path.join(AQUI, "arquitetura.drawio"), "w", encoding="utf-8") as f:
        f.write(drawio())
    with open(os.path.join(AQUI, "arquitetura.html"), "w", encoding="utf-8") as f:
        f.write('<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0;background:transparent}</style>'
                '</head><body>' + svg() + '</body></html>')
    print("Gerado: docs/arquitetura.drawio e docs/arquitetura.html")
