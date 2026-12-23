"""Conversão de papers em PDF para EPUB refluível, com verificação de qualidade.

Dois caminhos até o Markdown:
- local (grátis): pymupdf4llm lê o PDF no próprio runner, separa parágrafos e
  seções e extrai as figuras. Bom para papers descritivos e empíricos;
- mistral-ocr (US$ 2 por 1.000 páginas, pelo OpenRouter): reconstrói as equações em
  LaTeX. Para papers com modelo, PDFs escaneados e o cânone Nobel.

Depois, o mesmo acabamento: limpeza do Markdown, pandoc com folha de estilo própria
(fundo branco, parágrafos espaçados, sumário só com as seções) e equações como
imagens PNG (o Kindle mostra mal o MathML).

verifica() confere o resultado antes do envio: parágrafos de tamanho razoável,
sumário enxuto, palavras sem grudar, hifenização desfeita e texto completo frente
ao PDF. Um EPUB reprovado não vai para o Kindle.
"""
import base64
import io
import os
import re
import statistics
import subprocess
import tempfile
import xml.dom.minidom
import zipfile
from pathlib import Path

import requests

import config

SIMBOLOS_MAT = re.compile(r"[α-ωΑ-Ω∑∫∂≡≤≥±×∈→√∞≈∝∀∃′]")
MAT_POR_PAGINA = 2.5    # acima disso o paper tem modelo: OCR pago, que acerta as equações
TEXTO_POR_PAGINA = 500  # abaixo disso o PDF é escaneado: só o OCR pago lê
WEBTEX = "https://latex.codecogs.com/png.image?%5Cdpi%7B300%7D%20"
PX_POR_EM = 50  # no dpi 300 do CodeCogs, 1 em do texto da equação tem cerca de 50 px
CSS = Path(__file__).with_name("kindle.css")
BOILERPLATE = re.compile(r"NBER WORKING PAPER SERIES|NATIONAL BUREAU OF ECONOMIC RESEARCH|"
                         r"NBER working papers are circulated|^©|All rights reserved", re.I)


def texto_pdf(pdf: bytes) -> list[str]:
    from pypdf import PdfReader
    try:
        return [p.extract_text() or "" for p in PdfReader(io.BytesIO(pdf)).pages]
    except Exception:
        return []


def escolhe_motor(pdf: bytes, item: dict | None = None) -> str:
    """local (grátis) ou mistral-ocr, pelo texto do próprio PDF.

    Medido em papers do NBER: empíricos ficam em 0,3 a 2,1 símbolos matemáticos por
    página; teóricos, de 3 a 9. O cânone Nobel vai sempre no pago: são digitalizações
    antigas, cuja camada de texto não traz os símbolos."""
    if os.environ.get("KINDLE_OCR"):
        return os.environ["KINDLE_OCR"]
    if (item or {}).get("laureados"):
        return "mistral-ocr"
    textos = texto_pdf(pdf)
    paginas = max(len(textos), 1)
    if not textos or sum(map(len, textos)) / paginas < TEXTO_POR_PAGINA:
        return "mistral-ocr"
    mat = sum(len(SIMBOLOS_MAT.findall(t)) for t in textos) / paginas
    return "mistral-ocr" if mat > MAT_POR_PAGINA else "local"


def md_local(pdf: bytes, pasta: Path) -> str:
    import pymupdf
    import pymupdf4llm
    doc = pymupdf.open(stream=pdf, filetype="pdf")
    md = pymupdf4llm.to_markdown(doc, write_images=True, image_path=str(pasta / "img"),
                                 image_format="png", dpi=150, force_text=False, show_progress=False)
    return md.replace(str(pasta / "img").replace("\\", "/"), "img").replace(str(pasta / "img"), "img")


def md_mistral(pdf: bytes, pasta: Path, nome: str) -> str:
    """O texto convertido volta nas annotations da resposta; o modelo só responde "ok",
    então o custo é o do OCR mais alguns tokens. O OCR cita as figuras como
    img-0.jpeg, img-1.jpeg... na ordem das imagens devolvidas."""
    r = requests.post("https://openrouter.ai/api/v1/chat/completions", timeout=600, headers={
        "Authorization": f"Bearer {os.environ['OPENROUTER_API_KEY']}", "X-Title": "Curadoria Econômica"}, json={
        "model": config.CURADORIA_MODEL_FICHA, "max_tokens": 5,
        "plugins": [{"id": "file-parser", "pdf": {"engine": "mistral-ocr"}}],
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": "Responda apenas: ok"},
            {"type": "file", "file": {"filename": nome, "file_data": "data:application/pdf;base64," + base64.b64encode(pdf).decode()}},
        ]}],
    })
    if not r.ok:
        raise RuntimeError(f"OCR respondeu {r.status_code}: {r.text[:300]}")
    textos, n = [], 0
    for a in r.json()["choices"][0]["message"].get("annotations") or []:
        for parte in (a.get("file") or {}).get("content") or []:
            if parte.get("type") == "text":
                textos.append(parte["text"])
            elif parte.get("type") == "image_url":
                url = parte["image_url"]["url"]
                ext = (re.match(r"data:image/(\w+)", url) or [None, "jpeg"])[1]
                Path(pasta, f"img-{n}.{ext}").write_bytes(base64.b64decode(url.split(",", 1)[1]))
                n += 1
    if not textos:
        raise RuntimeError("OCR não devolveu texto")
    return "\n\n".join(textos)


def _titulo_limpo(linha: str) -> str:
    return re.sub(r"\*\*|__|(?<!\w)_|_(?!\w)|<[^>]+>", "", linha).strip()


SECAO_TOPO = re.compile(r"(abstract|introduction|references|bibliography|appendix|appendices|"
                        r"conclusions?|concluding remarks)\b", re.I)
LEGENDA = re.compile(r"(appendix\s+)?(figure|table|chart|graph|panel)\b", re.I)
ENUNCIADO = re.compile(r"(proposition|corollary|lemma|theorem|assumption|definition|remark|example|proof)\b", re.I)
SECAO_SOLTA = re.compile(r"(\d{1,2}(\.\d+)*\.?|[IVX]+\.)\s+[A-Z][a-z][^.]*")  # "1 Introduction" sem #
CABECALHO_PAGINA = re.compile(r"\d+\s+[A-Z][A-Z .,&:-]+|[A-Z][A-Z .,&:-]+\s+\d+")  # "402 JOURNAL OF POLITICAL ECONOMY"


def nivel(texto: str, romanos: bool) -> int | None:
    """Nível do título pela numeração (1, 2.1, 2.1.1, I., A.); None se não numerado."""
    if re.match(r"\d+\.\d+\.\d+", texto):
        return 3
    if re.match(r"(\d+|[A-H])\.\d+", texto):
        return 2
    if re.match(r"\d+\.?\s", texto) or re.match(r"[IVX]+\.\s", texto):
        return 1
    if re.match(r"[A-H]\.\s", texto):
        return 2 if romanos else 1
    if re.match(r"[A-H]\s+[A-Z]", texto):  # "A Details of ..." (apêndice)
        return 1
    return None


def limpa_md(md: str, titulo: str = "", autores: list[str] = ()) -> str:
    """Tira o que atrapalha a leitura: marcações de cor, capa do NBER, números de
    página, hifenização de fim de linha. Títulos: o do paper sai (o pandoc já faz a
    página de rosto), legendas de figura e tabela viram parágrafo em negrito, e o
    nível vem da numeração da seção, para o sumário ter só seções e subseções."""
    # texto lido de dentro dos gráficos (eixos, legendas): só polui a leitura
    md = re.sub(r"<!-- Start of picture text -->.*?<!-- End of picture text -->", "", md, flags=re.S)
    md = re.sub(r"\*\*----- Start of picture text -----\*\*.*?----- End of picture text -----\*\*", "", md, flags=re.S)
    def indice(marca):  # <sup>2</sup> → ^2^ (sintaxe do pandoc; o HTML cru fica desligado)
        return lambda m: marca + re.sub(r"[*_\s]", "", m[1]) + marca if m[1].strip("*_ ") else ""
    md = re.sub(r"<sup>(.*?)</sup>", indice("^"), md, flags=re.S)
    md = re.sub(r"<sub>(.*?)</sub>", indice("~"), md, flags=re.S)
    md = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", md)  # caracteres de controle quebram o XHTML
    md = re.sub(r"</?[a-zA-Z][^>]*>", "", md)  # demais tags (mark, u, span, br...)
    md = re.sub(r"(?<=[a-z])- \n?(?=[a-z])", "", md)  # "deter- mined" → "determined"
    # o OCR escreve \Bigg{[} e \Big{\{}: o CodeCogs para de desenhar a equação ali
    md = re.sub(r"\\([Bb]igg?[lr]?)\{(\\[{}|]|\\?[^{}\\]{1,2})\}", r"\\\1\2", md)
    chave = lambda s: re.sub(r"[^a-z]", "", s.lower())
    titulos = [re.sub(r"\s+", " ", _titulo_limpo(m[1])) for m in re.finditer(r"^#{1,6}\s+(.*)$", md, flags=re.M)]
    autores = {chave(a) for a in autores}
    romanos = sum(bool(re.match(r"[IVX]+\.\s", t)) for t in titulos) >= 2
    saida = []
    for b in re.split(r"\n\s*\n", md):
        b = b.strip()
        if not b or re.fullmatch(r"[\d\s|-]+|#{1,6}", b) or CABECALHO_PAGINA.fullmatch(b) or BOILERPLATE.search(b):
            continue
        # cabeçalho de página colado no começo do texto: "BANK RUNS 403 of output ..."
        b = re.sub(r"^(\d{1,4}\s+[A-Z][A-Z ,.&:-]{3,}|[A-Z][A-Z ,.&:-]{3,}\s+\d{1,4}|[A-Z]{2,}( [A-Z]{2,}){2,})\s+(?=[a-z])", "", b)
        if SECAO_SOLTA.fullmatch(b) and len(b.split()) <= 12:  # o OCR às vezes perde a marca de título
            b = "# " + b
        if m := re.match(r"#{1,6}\s+(.*)", b, flags=re.S):
            texto = re.sub(r"\s+", " ", _titulo_limpo(m[1]))
            if not texto or re.fullmatch(r"(page\s*)?\d+", texto, flags=re.I):
                continue
            if titulo and chave(texto) and (chave(texto) in chave(titulo) or chave(titulo) in chave(texto)):
                continue
            if chave(texto) in autores:
                continue
            n = nivel(texto, romanos)
            if n is None and SECAO_TOPO.match(texto):
                n = 1
            # título de gráfico, ou cabeça de parágrafo ("Budget constraint.", "Proposition 2")
            solto = n is None and (len(texto.split()) > 5 or not texto[0].isupper() or texto.endswith("."))
            if LEGENDA.match(texto) or ENUNCIADO.match(texto) or not texto[0].isalnum() or texto[0].islower() or len(texto) > 150 or solto:
                b = f"**{texto}**"
            else:
                b = f"{'#' * (n or 2)} {texto}"
        # parágrafo partido na virada de página: "fre-" + "quency ..." ou frase sem ponto
        #  (no meio podem ter caído notas de rodapé, figuras e legendas da página)
        elif (re.match(r">\s*[a-z]", b) and saida and DEFINICAO.fullmatch(saida[-1])
              and not re.search(r"[.:;!?)\]\"”]$", saida[-1].rstrip())):  # "> 46 ... USD" + "> depreciation ..."
            saida[-1] = saida[-1].rstrip() + " " + b.lstrip("> ")
            continue
        elif b[:1].islower():
            # resto de nota de rodapé que continua na página seguinte: o parágrafo
            # anterior terminou a frase, e a última nota ficou sem ponto final
            k = next((i for i in range(len(saida) - 1, max(-1, len(saida) - 16), -1)
                      if DEFINICAO.fullmatch(saida[i]) or re.fullmatch(r"\d{1,3} ?[A-Z][a-z]\S*\s.{20,}", saida[i], flags=re.S)), None)
            # (bloco com chamada de nota é corpo do texto, não resto de nota)
            if (k is not None and not re.search(MARCA, b)
                    and (k == len(saida) - 1 or re.search(r"[.:;!?)\]\"”^]$", saida[-1]))
                    and not re.search(r"[.:;!?)\]\"”]$", saida[k].rstrip())):
                saida[k] = saida[k].rstrip()
                saida[k] = saida[k][:-1] + b if re.search(r"[a-z]-$", saida[k]) else saida[k] + " " + b
                continue
            j = len(saida) - 1
            while j >= 0 and (saida[j].startswith((">", "!", "**", "|")) or DEFINICAO.fullmatch(saida[j])):
                j -= 1
            if j >= 0 and not saida[j].startswith("#"):
                if re.search(r"[a-z]-$", saida[j]):
                    saida[j] = saida[j][:-1] + b
                    continue
                if not re.search(r"[.:;!?)\]\"”]$", saida[j]) or j < len(saida) - 1:
                    saida[j] += " " + b
                    continue
        saida.append(b)
    md = "\n\n".join(notas_de_rodape(saida)) + "\n"
    # "^[" fora de fórmula é resto de equação, mas o pandoc o leria como nota inline
    return "".join(p if p.startswith("$") else p.replace("^[", "^\\[")
                   for p in re.split(r"(\$\$.*?\$\$|\$[^$\n]*\$)", md, flags=re.S))


SOBRESCRITOS = str.maketrans("⁰¹²³⁴⁵⁶⁷⁸⁹", "0123456789")
MARCA = r"(?:\^(\d{1,3})\^|([⁰¹²³⁴⁵⁶⁷⁸⁹]{1,3})|\$\{\s*\}\^\{(\d{1,3})\}\$|\$\^\{(\d{1,3})\}\$)"
# "> 3 Texto", "> 3Texto" (pymupdf4llm cola o número), "³ Texto", "${ }^{3}$ Texto"
DEFINICAO = re.compile(r"(?:>\s*(\d{1,3})(?=\s|[A-Z])|" + MARCA + r")\s*(\S.*)", re.S)


def _numero(m, inicio=1) -> str:
    return next(g for g in m.groups()[inicio - 1:inicio + 3] if g).translate(SOBRESCRITOS)


def notas_de_rodape(blocos: list[str]) -> list[str]:
    """Notas de rodapé do PDF → notas do pandoc ([^n] e [^n]: texto).

    No EPUB, a chamada vira link com epub:type="noteref" e a nota um <aside
    epub:type="footnote">: o Kindle mostra a nota numa janela na parte de baixo da
    tela, como nos e-books da Amazon. As notas vêm do pymupdf4llm como "> 3 Texto"
    (às vezes duas na mesma linha: "... 2012). 4 Texto") e do OCR como "³ Texto" ou
    "${ }^{3}$ Texto"; as chamadas, como ^3^, ³ ou ${ }^{3}$. Só vira nota o número
    que tem chamada e definição; o resto fica como está, para nada se perder.
    Nota sem marca nenhuma ("8 Also see ...") só é aceita quando o número tem
    chamada no texto, para não confundir com parágrafo que começa com número."""
    com_chamada = {_numero(m) for b in blocos if not b.startswith("|") for m in re.finditer(MARCA, b)}
    notas, corpo = {}, []
    for b in blocos:
        m = DEFINICAO.fullmatch(b)
        if not m and (s := re.fullmatch(r"(\d{1,3})(?: +|(?=[A-Z][a-z]))([A-Z]\S.{20,})", b, flags=re.S)) \
                and s[1] in com_chamada and s[1] not in notas:  # "8 Also see" ou "2This can"
            n, texto = s[1], s[2]
        elif not m or b.startswith("#"):
            corpo.append(b)
            continue
        else:
            n, texto = m[1] or _numero(m, 2), m[6]
        partes = [(n, texto)]
        while True:  # "... 2012). 4 This structural ..." → duas notas
            prox = str(int(partes[-1][0]) + 1)
            divisao = re.search(rf"(?<=[.)”\"]) {prox}(?: (?=[A-Z])|(?=[A-Z][a-z]))", partes[-1][1])
            if not divisao:
                break
            texto = partes[-1][1]
            partes[-1] = (partes[-1][0], texto[:divisao.start()])
            partes.append((prox, texto[divisao.end():]))
        for numero, texto in partes:
            if numero in notas:  # numeração repetida (apêndice): fica como texto
                corpo.append(f"{numero} {texto}")
            else:
                notas[numero] = texto.strip()
                corpo.append(("NOTA", numero))
    chamadas = set()

    def chamada(m):
        n = _numero(m)
        antes = m.string[max(0, m.start() - 3):m.start()].replace("_", "")
        if re.search(r"(^|[^A-Za-z])[A-Za-z]$", antes):  # R^2^, x^2^: expoente, não nota
            return m[0]
        if m[1] and antes[-1:].isspace():  # "= ^1^": resto de equação, não chamada
            return m[0]
        if n in notas and n not in chamadas:  # a nota fica com a primeira chamada
            chamadas.add(n)
            return f"[^{n}]"
        return m[0]

    corpo = [b if isinstance(b, tuple) or b.startswith("|") else re.sub(MARCA, chamada, b) for b in corpo]  # tabela: R^2^
    saida = []
    for b in corpo:
        if isinstance(b, tuple):
            n = b[1]
            texto = re.sub(r"\s*\n\s*", " ", notas[n])
            saida.append(f"[^{n}]: {texto}" if n in chamadas else f"{n} {texto}")
        else:
            saida.append(b)
    return saida


def gera_epub(md: str, pasta: Path, item: dict) -> bytes:
    entrada, saida = pasta / "texto.md", pasta / "texto.epub"
    entrada.write_text(md, encoding="utf-8")
    cmd = [os.environ.get("PANDOC", "pandoc"), str(entrada),
           "-f", "markdown+tex_math_dollars-raw_html", "-t", "epub3",
           f"--webtex={WEBTEX}", "--css", str(CSS), "--toc", "--toc-depth=2", "--split-level=1",
           "-o", str(saida), "--metadata", f"title={item['titulo']}", "--metadata", "lang=en",
           "--resource-path", str(pasta)]
    for autor in item.get("autores") or []:
        cmd += ["--metadata", f"author={autor}"]
    subprocess.run(cmd, check=True, timeout=300, capture_output=True)
    return ajusta_equacoes(saida.read_bytes())


def ajusta_equacoes(epub: bytes) -> bytes:
    """Dá às imagens das equações largura em em, proporcional ao tamanho em pixels.

    Sem isso o Kindle mostra o PNG no tamanho natural: equações maiores que o texto
    em volta e que não acompanham a fonte escolhida. Em em, crescem e diminuem junto.
    A largura (com altura automática) deixa o max-width da folha de estilo reduzir
    uma equação larga demais sem achatá-la."""
    entrada = zipfile.ZipFile(io.BytesIO(epub))
    larguras = {}
    for n in entrada.namelist():
        dados = entrada.read(n)
        if n.endswith(".png") and dados[:8] == b"\x89PNG\r\n\x1a\n":
            larguras[n.rsplit("/", 1)[-1]] = int.from_bytes(dados[16:20], "big")

    def tamanho(m):
        w = larguras.get(m[2].rsplit("/", 1)[-1])
        return f'{m[1]}<img style="width:{w / PX_POR_EM:.2f}em" src="{m[2]}"' if w else m[0]

    saida = io.BytesIO()
    with zipfile.ZipFile(saida, "w") as z:
        for info in entrada.infolist():  # mimetype primeiro e sem compressão, como o EPUB exige
            dados = entrada.read(info)
            if info.filename.endswith(".xhtml"):
                dados = re.sub(r'(<span class="math[^"]*">)<img src="([^"]+)"', tamanho,
                               dados.decode("utf-8")).encode("utf-8")
            z.writestr(info, dados, compress_type=zipfile.ZIP_STORED if info.filename == "mimetype" else zipfile.ZIP_DEFLATED)
    return saida.getvalue()


def verifica(epub: bytes, pdf: bytes | None = None) -> tuple[list[str], dict]:
    """Problemas que tornam o EPUB ruim de ler; lista vazia = aprovado."""
    z = zipfile.ZipFile(io.BytesIO(epub))
    nomes = z.namelist()
    corpo = "".join(z.read(n).decode("utf-8", "replace") for n in nomes
                    if n.endswith(".xhtml") and not n.endswith("nav.xhtml"))
    nav = next((z.read(n).decode("utf-8", "replace") for n in nomes if n.endswith("nav.xhtml")), "")
    paragrafos = [re.sub(r"<[^>]+>", "", p) for p in re.findall(r"<p\b[^>]*>(.*?)</p>", corpo, flags=re.S)]
    paragrafos = [p for p in paragrafos if len(p.strip()) > 20]
    texto = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", corpo))
    palavras = re.findall(r"[A-Za-z]+", texto)
    entradas = re.findall(r"<a [^>]*>(.*?)</a>", nav, flags=re.S)
    m = {
        "paragrafos": len(paragrafos),
        "mediana_paragrafo": int(statistics.median(len(p) for p in paragrafos)) if paragrafos else 0,
        "maior_paragrafo": max((len(p) for p in paragrafos), default=0),
        "sumario": len(entradas),
        "palavras_grudadas": sum(len(w) >= 22 for w in palavras) / max(len(palavras), 1),
        "hifens_soltos": len(re.findall(r"[a-z]- [a-z]", texto)),
        "equacoes": len(re.findall(r'<span class="math[^"]*"><img', corpo)),
        "caracteres": len(texto),
    }
    m["figuras"] = corpo.count("<img") - m["equacoes"]
    m["notas"], orfas = 0, 0
    for n in nomes:  # o pandoc numera as notas por capítulo: confere arquivo a arquivo
        if n.endswith(".xhtml"):
            pagina = z.read(n).decode("utf-8", "replace")
            chamadas = set(re.findall(r'<a [^>]*href="#(fn\d+)"[^>]*noteref', pagina))
            notas = {re.search(r'id="(fn\d+)"', a)[1] for a in re.findall(r"<aside [^>]*footnote[^>]*>", pagina)
                     if re.search(r'id="(fn\d+)"', a)}
            m["notas"] += len(notas)
            orfas += len(chamadas - notas)
    problemas = []
    if orfas:  # chamada que não abre nota nenhuma no Kindle
        problemas.append(f"{orfas} chamadas de nota sem a nota correspondente")
    for n in nomes:  # XHTML malformado: o Kindle mostra a página quebrada ou rejeita o arquivo
        if n.endswith(".xhtml"):
            try:
                xml.dom.minidom.parseString(z.read(n))
            except Exception as e:
                problemas.append(f"XHTML inválido em {n.rsplit('/', 1)[-1]}: {e}")
                break
    if m["mediana_paragrafo"] < 60 or m["mediana_paragrafo"] > 1500:
        problemas.append(f"parágrafos com tamanho anormal (mediana {m['mediana_paragrafo']} caracteres)")
    if m["maior_paragrafo"] > 6000:
        problemas.append(f"bloco de texto sem quebra ({m['maior_paragrafo']} caracteres)")
    if m["sumario"] > 70:
        problemas.append(f"sumário com {m['sumario']} entradas")
    if any(re.fullmatch(r"\s*Page \d+\s*", e) for e in entradas):
        problemas.append("sumário por página, não por seção")
    if m["palavras_grudadas"] > 0.003:
        problemas.append(f"palavras grudadas ({m['palavras_grudadas']:.1%})")
    if re.search(r"picture text|&lt;br|&lt;!--", corpo):
        problemas.append("restos de marcação no texto")
    if m["hifens_soltos"] > 30:
        problemas.append(f"{m['hifens_soltos']} hifenizações de fim de linha")
    if pdf:
        original = sum(len(re.sub(r"\s+", " ", t)) for t in texto_pdf(pdf))
        m["cobertura"] = round(m["caracteres"] / original, 2) if original else None
        if original and m["caracteres"] < 0.6 * original:
            problemas.append(f"texto incompleto ({m['cobertura']:.0%} do PDF)")
    return problemas, m


def _plano(texto: str) -> str:
    texto = re.sub(r"\[\^\d+\]|\^[^^\s]*\^|~[^~\s]*~", "", texto)  # chamadas e expoentes
    return re.sub(r"\s+", " ", re.sub(r"[*_`^~]|<[^>]+>|\$[^$]*\$", "", texto)).strip()


def recupera_notas(md_ocr: str, md_extraido: str) -> str:
    """Devolve ao texto do OCR as notas de rodapé que ele descartou.

    O OCR da Mistral às vezes some com as notas (chamadas e textos). A extração grátis
    do mesmo PDF as mantém: cada chamada ^n^ é recolocada no texto do OCR logo depois
    do trecho que a precede no original, e as notas entram no fim como "> n Texto"
    (notas_de_rodape() faz o resto). Chamada cujo trecho não se acha fica de fora, e
    com ela a nota: notas_de_rodape() só liga nota que tem chamada."""
    if re.search(MARCA, md_ocr):  # o OCR manteve as notas
        return md_ocr
    extraido = limpa_md(md_extraido)
    definicoes = re.findall(r"^\[\^(\d+)\]: (.+)$", extraido, flags=re.M)
    if not definicoes:
        return md_ocr
    for n, _ in definicoes:
        m = re.search(rf"(\S[^\n]{{0,80}}?)\[\^{n}\]", extraido)
        if not m:
            continue
        for tamanho in (30, 60):  # âncora repetida no texto: tenta um trecho mais longo
            ancora = _plano(m[1])[-tamanho:]
            if len(ancora) < 12:
                break
            # procura a âncora no OCR ignorando diferenças de espaço e de marcação
            padrao = r"[\s*_]*".join(re.escape(c) for c in ancora.replace(" ", ""))
            achados = list(re.finditer(padrao, md_ocr))
            if len(achados) == 1:
                fim = achados[0].end()
                md_ocr = md_ocr[:fim] + f"^{n}^" + md_ocr[fim:]
                break
            if not achados:
                break
    return md_ocr + "\n\n" + "\n\n".join(f"> {n} {texto}" for n, texto in definicoes) + "\n"


def converte(pdf: bytes, item: dict, nome: str, log=print) -> tuple[bytes, str]:
    """EPUB aprovado na verificação, e o motor usado. O caminho grátis reprovado tenta
    o OCR pago; se nada passar, levanta Reprovado (quem chama manda o PDF)."""
    motores = [escolhe_motor(pdf, item)]
    if motores[0] == "local" and os.environ.get("OPENROUTER_API_KEY"):
        motores.append("mistral-ocr")
    falhas = []
    for motor in motores:
        with tempfile.TemporaryDirectory() as tmp:
            pasta = Path(tmp)
            try:
                if motor == "local":
                    md = md_local(pdf, pasta)
                else:
                    md = md_mistral(pdf, pasta, nome)
                    with tempfile.TemporaryDirectory() as extra:
                        md = recupera_notas(md, md_local(pdf, Path(extra)))
                epub = gera_epub(limpa_md(md, item["titulo"], item.get("autores") or []), pasta, item)
            except Exception as e:
                falhas.append(f"{motor}: {e}")
                continue
        problemas, m = verifica(epub, pdf)
        log(f"[epub] {motor}: {m}")
        if not problemas:
            return epub, motor
        falhas.append(f"{motor}: " + "; ".join(problemas))
    raise Reprovado(" | ".join(falhas))


class Reprovado(Exception):
    pass
