"""Envio de um texto da curadoria para o Kindle (botão 📲 no Telegram).

O Worker dispara o workflow kindle.yml com o id do item; aqui:
1. o item vem do estado (state/curadoria.json);
2. fontes HTML (discursos do BIS, Liberty Street, VoxEU) viram EPUB pelo pandoc,
   com só o corpo do texto (<article> ou <main>);
3. papers: o PDF original (link direto, regra da fonte (NBER, BIS),
   <meta name="citation_pdf_url"> ou o primeiro link .pdf da página) vira EPUB
   refluível (curadoria/epub.py); se nenhum EPUB passar na verificação de
   qualidade, vai o PDF;
4. o arquivo vai por e-mail (Resend) para o endereço @kindle.com;
5. o Telegram confirma, ou manda o link quando não há versão aberta.

Uso:  python -m curadoria.kindle <id>
Ambiente: RESEND_API_KEY, KINDLE_FROM, KINDLE_TO, TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID.
"""
import base64
import html
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import urljoin

import requests

from curadoria import epub
from curadoria.estado import Estado

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
                    "(KHTML, like Gecko) Chrome/130.0 Safari/537.36"}
MAX_BYTES = 25 * 1024 * 1024  # Resend aceita 40 MB no total, já com base64
RESEND_URL = "https://api.resend.com/emails"


class SemVersaoAberta(Exception):
    pass


def _get(url: str, tentativas: int = 3) -> requests.Response:
    """GET com nova tentativa em erro de rede ou 5xx (o NBER falha de vez em quando)."""
    for n in range(tentativas):
        try:
            r = requests.get(url, headers=UA, timeout=60)
            if r.status_code < 500 or n == tentativas - 1:
                r.raise_for_status()
                return r
        except (requests.ConnectionError, requests.Timeout):
            if n == tentativas - 1:
                raise
        time.sleep(5 * (n + 1))


def candidatos_pdf(item: dict) -> list[str]:
    """URLs prováveis do PDF, sem rede, na ordem de confiança."""
    urls = [item.get("pdf_aberto")]
    link = item.get("link") or ""
    if link.lower().split("?")[0].endswith(".pdf"):
        urls.append(link)
    if m := re.match(r"https?://www\.nber\.org/papers/(w\d+)", link):
        urls.append(f"https://www.nber.org/system/files/working_papers/{m[1]}/{m[1]}.pdf")
    if re.match(r"https?://www\.bis\.org/.+\.htm$", link):
        urls.append(link[:-4] + ".pdf")
    return [u for u in dict.fromkeys(urls) if u]


def pdf_na_pagina(pagina: str, base: str) -> list[str]:
    urls = re.findall(r'<meta[^>]+name="citation_pdf_url"[^>]+content="([^"]+)"', pagina)
    urls += re.findall(r'href="([^"]+\.pdf)"', pagina, flags=re.I)
    return [urljoin(base, html.unescape(u)) for u in urls]


def baixa_pdf(item: dict) -> bytes:
    tentativas = candidatos_pdf(item)
    pagina = item.get("pagina_aberta") or item.get("link")
    if pagina:
        try:
            r = _get(pagina)
            if r.content[:4] == b"%PDF":
                return _confere(r.content)
            tentativas += pdf_na_pagina(r.text, r.url)
        except requests.RequestException:
            pass
    for url in dict.fromkeys(tentativas):
        try:
            conteudo = _get(url).content
        except requests.RequestException:
            continue
        if conteudo[:4] == b"%PDF":
            return _confere(conteudo)
    raise SemVersaoAberta(item.get("link") or item.get("doi") or "")


def _confere(pdf: bytes) -> bytes:
    if len(pdf) > MAX_BYTES:
        raise SemVersaoAberta(f"PDF grande demais para e-mail ({len(pdf) // 2**20} MB)")
    return pdf


def corpo_html(pagina: str) -> str:
    """O texto em si: <article>, senão <main>, senão <body>."""
    for tag in ("article", "main", "body"):
        if m := re.search(rf"<{tag}\b[^>]*>(.*)</{tag}>", pagina, flags=re.S | re.I):
            pagina = m[1]
            break
    return re.sub(r"<(script|style|nav|footer|form|aside)\b.*?</\1>", "", pagina, flags=re.S | re.I)


def gera_epub(item: dict) -> bytes:
    try:
        r = _get(item["link"])
    except requests.RequestException as e:  # o VoxEU (cepr.org) bloqueia robôs com 403
        raise SemVersaoAberta(f"{item['link']} ({e.response.status_code if e.response is not None else 'erro de rede'})")
    with tempfile.TemporaryDirectory() as tmp:
        entrada, saida = Path(tmp) / "texto.html", Path(tmp) / "texto.epub"
        entrada.write_text(corpo_html(r.text), encoding="utf-8")
        cmd = ["pandoc", str(entrada), "-f", "html", "-t", "epub", "-o", str(saida),
               "--metadata", f"title={item['titulo']}", "--resource-path", tmp]
        for autor in item.get("autores") or []:
            cmd += ["--metadata", f"author={autor}"]
        subprocess.run(cmd, check=True, timeout=120)
        return saida.read_bytes()


def nome_arquivo(item: dict, ext: str) -> str:
    base = re.sub(r"\s+", " ", re.sub(r"[^\w\s-]", "", item["titulo"], flags=re.A)).strip()[:80]
    return f"{base or item['id']}.{ext}"


def envia_email(arquivo: bytes, nome: str, titulo: str) -> None:
    r = requests.post(RESEND_URL, timeout=60, headers={"Authorization": f"Bearer {os.environ['RESEND_API_KEY']}"}, json={
        "from": os.environ["KINDLE_FROM"], "to": [os.environ["KINDLE_TO"]],
        "subject": titulo[:200], "text": "Enviado pela curadoria econômica.",
        "attachments": [{"filename": nome, "content": base64.b64encode(arquivo).decode()}],
    })
    if not r.ok:  # a resposta do Resend não contém a chave
        raise RuntimeError(f"Resend respondeu {r.status_code}: {r.text[:300]}")


def avisa(texto: str) -> None:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN"), os.environ.get("TELEGRAM_CHAT_ID")
    if token and chat:
        requests.post(f"https://api.telegram.org/bot{token}/sendMessage", timeout=30, json={
            "chat_id": chat, "text": texto, "parse_mode": "HTML", "disable_web_page_preview": True})


def envia(item_id: str, estado: Estado | None = None) -> str:
    item = (estado or Estado()).itens.get(item_id)
    if not item:
        raise KeyError(f"item {item_id} não está no estado")
    titulo = html.escape(item["titulo"], quote=False)
    nota = ""
    try:
        if item.get("html"):
            arquivo, ext = gera_epub(item), "epub"
        else:
            arquivo, ext = baixa_pdf(item), "pdf"
            if os.environ.get("KINDLE_FORMATO", "epub") == "epub":
                try:
                    arquivo, motor = epub.converte(arquivo, item, nome_arquivo(item, "pdf"))
                    ext, nota = "epub", f", conversão {'grátis' if motor == 'local' else 'com OCR'}"
                except epub.Reprovado as e:  # nenhum EPUB passou na verificação: vai o PDF
                    print(f"[kindle] EPUB reprovado, enviando PDF: {e}")
                    nota = ", PDF original: a conversão não passou na verificação de qualidade"
    except SemVersaoAberta as e:
        link = item.get("link") or item.get("doi") or ""
        avisa(f"📲 Sem versão aberta para o Kindle: <b>{titulo}</b>\n{html.escape(str(e) or link)}")
        return "sem versão aberta"
    if os.environ.get("KINDLE_GUARDA"):  # cópia para conferir o arquivo no artifact do Actions
        Path(os.environ["KINDLE_GUARDA"]).mkdir(parents=True, exist_ok=True)
        Path(os.environ["KINDLE_GUARDA"], nome_arquivo(item, ext)).write_bytes(arquivo)
    if os.environ.get("KINDLE_SEM_ENVIO"):  # teste: só gera e guarda
        return f"{ext} (não enviado)"
    envia_email(arquivo, nome_arquivo(item, ext), item["titulo"])
    avisa(f"📲 Enviado ao Kindle ({ext.upper()}, {len(arquivo) // 1024} KB{nota}): <b>{titulo}</b>")
    return ext


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    try:
        print(f"[kindle] {envia(sys.argv[1])}")
    except Exception as e:
        avisa(f"⚠️ Falha ao enviar ao Kindle: {html.escape(str(e)[:300])}")
        raise
    return 0


if __name__ == "__main__":
    sys.exit(main())
