"""Coleta semanal de candidatos de leitura econômica via RSS (público, sem chave).

As fontes ficam em perfil.toml. As do padrão foram conferidas em 2026-10-28; ficaram
de fora por não responderem ao RSS: IMF Working Papers (403), ECB Working Papers
(feed vazio) e BCB Trabalhos para Discussão (400).

O RSS do NBER não traz o programa do paper (ME, IFM, EFG); só o BIS traz código
JEL, e um único por paper. Por isso o JEL é usado como sinal positivo na triagem,
nunca para descartar: "News shocks and inflation" (BIS, 2026) veio com Q32.

Cada fonte que falhar é registrada e pulada; a coleta segue com as demais.
"""
import html
import re
from datetime import datetime, timedelta, timezone

import feedparser

import config

# Fontes em perfil.toml ([[fontes]]): nome → (url, tipo). As marcadas html = true são
# publicadas como página (discurso, post, coluna) e vão ao Kindle como EPUB do HTML.
FEEDS = {f["nome"]: (f["url"], f.get("tipo", "texto")) for f in config.PERFIL["fontes"]}
FONTES_HTML = {f["nome"] for f in config.PERFIL["fontes"] if f.get("html")}
JANELA_DIAS = 8  # um pouco mais que a semana, para não perder item publicado na véspera da execução
UA = "Mozilla/5.0 (curadoria-economica)"


def _limpa(texto: str) -> str:
    return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", texto or ""))).strip()


def _data(e) -> datetime | None:
    if e.get("cb_occurrencedate"):
        return datetime.fromisoformat(e["cb_occurrencedate"].replace("Z", "+00:00"))
    if e.get("published_parsed"):
        return datetime(*e["published_parsed"][:6], tzinfo=timezone.utc)
    return None  # NBER não informa data: a deduplicação pelo estado evita repetição


def _id(fonte: str, link: str) -> str:
    link = link.split("#")[0].rstrip("/")
    m = re.search(r"nber\.org/papers/(w\d+)", link)
    return f"nber-{m.group(1)}" if m else f"{fonte.lower().replace(' ', '-')}:{link.split('/')[-1]}"


def normaliza(fonte: str, tipo: str, e) -> dict:
    titulo, autores = _limpa(e.get("title")), []
    if fonte == "NBER" and " -- by " in titulo:  # "Título -- by Autor A, Autor B"
        titulo, por = titulo.split(" -- by ", 1)
        autores = [a.strip() for a in por.split(",")]
    elif e.get("authors"):
        # o VoxEU manda todos os autores numa string só, separados por vírgula
        autores = [n.strip() for a in e["authors"] if a.get("name") for n in _limpa(a["name"]).split(",")]
    titulo = re.sub(r"^(FEDS|IFDP) Paper:\s*", "", titulo)
    data = _data(e)
    return {
        "id": _id(fonte, e.get("link", "")),
        "fonte": fonte,
        "tipo": tipo,
        "titulo": titulo,
        "autores": autores,
        "link": e.get("link", "").split("#")[0],
        "resumo": _limpa(e.get("summary"))[:1500],
        "data": data.date().isoformat() if data else None,
        "jel": e.get("cb_jelcode"),
        "html": fonte in FONTES_HTML,
    }


def coleta(log=print) -> list[dict]:
    limite = datetime.now(timezone.utc) - timedelta(days=JANELA_DIAS)
    itens, vistos = [], set()
    for fonte, (url, tipo) in FEEDS.items():
        try:
            feed = feedparser.parse(url, agent=UA)
            if not feed.entries:
                raise RuntimeError(f"feed vazio (status {getattr(feed, 'status', '?')})")
        except Exception as ex:  # uma fonte fora do ar não derruba a coleta
            log(f"[coleta] {fonte}: falhou ({ex})")
            continue
        novos = 0
        for e in feed.entries:
            item = normaliza(fonte, tipo, e)
            if item["id"] in vistos or not item["titulo"]:
                continue
            if item["data"] and datetime.fromisoformat(item["data"]).replace(tzinfo=timezone.utc) < limite:
                continue
            vistos.add(item["id"])
            itens.append(item)
            novos += 1
        log(f"[coleta] {fonte}: {novos} itens")
    return itens
