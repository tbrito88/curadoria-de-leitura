"""Lista semanal da curadoria de leitura econômica.

coleta → deduplicação pelo estado → triagem (Haiku) → finalistas → fichas (Haiku,
só para quem ainda não tem) → textos do cânone Nobel → ranking (Sonnet) → lista.

A lista sai em data/output/curadoria-AAAA-MM-DD.md e no Telegram. Antes de tudo,
os cliques que o Worker gravou em state/cliques.json viram status no estado; depois,
state/lista_atual.json guarda o número → id da lista nova, para o Worker.

Uso:  python -m curadoria.semanal            # gera, envia e grava o estado
      python -m curadoria.semanal --no-send  # gera e grava, sem Telegram
      python -m curadoria.semanal --dry-run  # só gera: sem Telegram e sem gravar
"""
import argparse
import json
from collections import Counter
import sys
from datetime import date

import config
from curadoria import fichas as F
from curadoria import fontes, telegram
from curadoria.estado import Estado

CANONE_PATH = config.BASE_DIR / "data" / "canone_nobel.json"
CLIQUES_PATH = config.BASE_DIR / "state" / "cliques.json"
LISTA_ATUAL_PATH = config.BASE_DIR / "state" / "lista_atual.json"
STATUS_DA_ACAO = {"e": "escolhido", "k": "escolhido", "d": "depois", "p": "descartado", "lido": "lido"}
CANONE_POR_SEMANA = config.PERFIL["lista"]["nobel_por_semana"]
MAX_DEPOIS = config.PERFIL["lista"]["depois_por_semana"]
ROTULO_TEMA = {"monetaria": "Monetária", "fiscal": "Fiscal", "internacional": "Internacional",
               "financeiro": "Financeiro", "fundamentos": "Fundamentos", "metodos": "Métodos"}


def escolhe_canone(estado: Estado, n: int = CANONE_POR_SEMANA) -> list[dict]:
    """Textos do cânone ainda não sugeridos. Artigos antes de livros (livro inteiro não
    cabe numa semana nem costuma ter versão aberta), com versão aberta antes (vão ao
    Kindle), laureados menos sugeridos antes (alterna os autores), depois prioridade 1
    e prêmios mais recentes."""
    canone = json.loads(CANONE_PATH.read_text(encoding="utf-8"))["papers"]
    ja = estado.ja_sugeridos()
    vezes = Counter(l for p in canone if p["id"] in ja for l in p.get("laureados") or [])
    livres = [p for p in canone if p["id"] not in ja]
    # com versão aberta antes (vai ao Kindle); entre eles, alterna os laureados
    livres.sort(key=lambda p: (p.get("tipo") == "livro", not (p.get("pdf_aberto") or p.get("pagina_aberta")),
                               max((vezes[l] for l in p.get("laureados") or []), default=0),
                               p["prioridade"], -p["premio"]))
    escolhidos = []
    for p in livres[:n]:
        escolhidos.append({**p, "fonte": f"Nobel {p['premio']}", "tipo": p.get("tipo", "artigo"),
                           "link": p.get("pdf_aberto") or p.get("pagina_aberta") or p.get("doi"),
                           "tema": p["tema"]})
    return escolhidos


def aplica_cliques(estado: Estado, path=CLIQUES_PATH) -> int:
    """Leva para o estado o último clique de cada item (o Worker só acrescenta)."""
    try:
        cliques = json.loads(path.read_text(encoding="utf-8")).get("cliques", [])
    except FileNotFoundError:
        return 0
    ultimo = {}
    for c in cliques:
        if c.get("id") in estado.itens and c.get("acao") in STATUS_DA_ACAO:
            ultimo[c["id"]] = STATUS_DA_ACAO[c["acao"]]
    for item_id, status in ultimo.items():
        estado.muda_status(item_id, status)
    return len(ultimo)


def grava_lista_atual(lista: list[dict], data_lista: str, path=LISTA_ATUAL_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"data": data_lista, "itens": [
        {"n": n, "id": c["id"], "titulo": c["titulo"], "link": c.get("link"), "html": bool(c.get("html"))}
        for n, c in enumerate(lista, 1)]}, ensure_ascii=False, indent=1), encoding="utf-8")


def gera_lista(estado: Estado, itens: list[dict], llm=F.call_llm_json, log=print) -> tuple[list[dict], F.Custos]:
    custos = F.Custos()
    novos = estado.novos(itens)
    log(f"[curadoria] {len(itens)} coletados, {len(novos)} novos")

    tri = F.triagem(novos, llm=llm, custos=custos) if novos else {}
    for i in novos:  # item de lote que falhou fica de fora e volta à triagem na próxima vez
        if i["id"] in tri:
            estado.registra(i, "visto", triagem=tri[i["id"]])
    if len(tri) < len(novos):
        log(f"[curadoria] {len(novos) - len(tri)} itens sem triagem ficam para a próxima execução")
    finais = F.finalistas(novos, tri)
    log(f"[curadoria] {sum(t['no_escopo'] for t in tri.values())} no escopo, {len(finais)} finalistas")

    canone = escolhe_canone(estado)
    for c in canone:  # ainda não sugeridos, então entram (ou continuam) como "visto"
        estado.registra(c, "visto")
    # "🔖 depois": volta a concorrer até entrar numa lista (os 3 marcados há mais tempo)
    depois = sorted((dict(v) for v in estado.itens.values() if v.get("status") == "depois" and v.get("ficha")),
                    key=lambda v: v.get("visto_em", ""))[:MAX_DEPOIS]
    candidatos = finais + canone + depois
    sem_ficha = [c for c in candidatos if not estado.ficha(c["id"])]
    novas = F.fichas(sem_ficha, llm=llm, custos=custos) if sem_ficha else {}
    for c in candidatos:
        if c["id"] in novas:
            estado.itens[c["id"]]["ficha"] = novas[c["id"]]
        c["ficha"] = estado.ficha(c["id"])
        c.setdefault("tema", (tri.get(c["id"]) or {}).get("tema"))
    candidatos = [c for c in candidatos if c["ficha"]]

    lista = F.ranking(candidatos, [c["id"] for c in canone if c["ficha"]], llm=llm, custos=custos) if candidatos else []
    por_id = {c["id"]: c for c in candidatos}
    final = []
    for r in lista:
        c = por_id[r["id"]]
        estado.muda_status(c["id"], "candidato")
        estado.itens[c["id"]]["por_que_ler_agora"] = r["por_que_ler_agora"]
        final.append({**c, "por_que_ler_agora": r["por_que_ler_agora"]})
    estado.registra_lista([c["id"] for c in final])
    return final, custos


def markdown(lista: list[dict], custos: F.Custos) -> str:
    linhas = [f"# Curadoria da semana — {date.today().strftime('%d/%m/%Y')}", ""]
    for n, c in enumerate(lista, 1):
        f = c["ficha"]
        autores = ", ".join(c.get("autores") or [])
        ano = f" ({c['ano']})" if c.get("ano") else ""
        nobel = " · 🏅 Nobel" if c.get("laureados") else ""
        linhas += [
            f"## {n}. {c['titulo']}",
            f"{autores + ano + ' · ' if autores else ''}{c['fonte']} · {ROTULO_TEMA.get(c.get('tema'), '—')} / {f['subtema']} · {f['dificuldade']}{nobel}",
            "",
            f"**Tese:** {f['tese']}",
            "",
            f"**Por que ler agora:** {c['por_que_ler_agora'] or '—'}",
            "",
            f"{c.get('link') or 'sem link aberto'}",
            "",
        ]
    linhas.append("_Custo desta lista: US$ {:.4f} · {}_".format(
        custos.total_usd(),
        ", ".join(f"{k}: {v['chamadas']}x" for k, v in custos.etapas.items())))
    return "\n".join(linhas)


def main() -> int:
    ap = argparse.ArgumentParser(description="Gera a lista semanal da curadoria de leitura econômica.")
    ap.add_argument("--no-send", action="store_true", help="não envia pelo Telegram")
    ap.add_argument("--dry-run", action="store_true", help="não envia e não grava o estado")
    args = ap.parse_args()

    hoje = date.today().isoformat()
    estado = Estado()
    print(f"[curadoria] {aplica_cliques(estado)} status vindos do Telegram")
    lista, custos = gera_lista(estado, fontes.coleta())
    md = markdown(lista, custos)
    out = config.OUTPUT_DIR / f"curadoria-{hoje}.md"
    out.write_text(md, encoding="utf-8")
    print(md)
    print(f"\n[curadoria] lista em {out}")
    for k, v in custos.etapas.items():
        print(f"[custo] {k}: {v['chamadas']} chamadas, {v['tokens_entrada']}+{v['tokens_saida']} tokens, US$ {v['usd']:.4f}")
    if not lista:
        return 1
    if not (args.dry_run or args.no_send):
        print(f"[curadoria] {telegram.envia(lista, hoje)} mensagens enviadas ao Telegram")
    if not args.dry_run:
        grava_lista_atual(lista, hoje)
        print("[curadoria] estado gravado" if estado.save() else "[curadoria] estado sem mudanças")
    return 0


if __name__ == "__main__":
    sys.exit(main())
