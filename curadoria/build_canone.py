"""Monta data/canone_nobel.json a partir de data/canone_nobel_seed.json (lista escrita à mão).

Roda uma vez, localmente (não faz parte do workflow semanal). Para cada paper:
1. Confere se o título aparece no "Scientific Background" do comitê do Nobel daquele
   prêmio (só existe de 1999 em diante). Comparação só com letras minúsculas, porque
   o texto extraído dos PDFs mais antigos vem com espaços no meio das palavras.
2. Busca no OpenAlex (API pública, sem chave) o DOI, as citações e o link da versão
   aberta (best_oa_location). Só aceita o resultado se o título bater e o ano estiver
   a no máximo 2 anos do informado; senão, o paper fica sem esses campos e entra em
   "revisar" para conferência manual.

Uso:  pip install pypdf  &&  python -m curadoria.build_canone
"""
import json
import re
import sys
import time
from difflib import SequenceMatcher
from pathlib import Path

import requests

import config

SEED = config.BASE_DIR / "data" / "canone_nobel_seed.json"
OUT = config.BASE_DIR / "data" / "canone_nobel.json"
PDF_CACHE = config.BASE_DIR / "data" / "cache" / "nobel"
ADVANCED_URL = "https://www.nobelprize.org/prizes/economic-sciences/{ano}/advanced-information/"
OPENALEX_URL = "https://api.openalex.org/works"
UA = {"User-Agent": "Mozilla/5.0 (curadoria-economica)"}
CAMPOS_OPENALEX = ("openalex_id", "doi", "citacoes", "pdf_aberto", "pagina_aberta")


class CotaEsgotada(Exception):
    pass


def _letras(texto: str) -> str:
    return re.sub(r"[^a-z]", "", texto.lower())


def texto_do_comite(ano: int) -> str | None:
    if ano < 1999:
        return None
    PDF_CACHE.mkdir(parents=True, exist_ok=True)
    pdf = PDF_CACHE / f"{ano}.pdf"
    if not pdf.exists():
        pagina = requests.get(ADVANCED_URL.format(ano=ano), headers=UA, timeout=30).text
        links = [u for u in re.findall(r'https://www\.nobelprize\.org/uploads/[^"]+\.pdf', pagina)
                 if "popular" not in u.lower()]
        if not links:
            return None
        pdf.write_bytes(requests.get(links[0], headers=UA, timeout=60).content)
    import pypdf
    return _letras(" ".join(p.extract_text() or "" for p in pypdf.PdfReader(pdf).pages))


def busca_openalex(paper: dict) -> dict | None:
    # Sem chave, o OpenAlex dá 1.000 créditos/dia e cada busca custa 10 (~100 buscas/dia).
    # Esgotada a cota, o 429 vem com Retry-After de horas: não adianta insistir.
    time.sleep(1)
    resp = requests.get(OPENALEX_URL, params={"search": paper["titulo"], "per-page": 5}, headers=UA, timeout=30)
    if resp.status_code == 429:
        raise CotaEsgotada(resp.headers.get("Retry-After"))
    resp.raise_for_status()
    alvo = _letras(paper["titulo"])
    melhor, nota = None, 0.0
    for w in resp.json().get("results", []):
        if not w.get("title") or abs((w.get("publication_year") or 0) - paper["ano"]) > 2:
            continue
        s = SequenceMatcher(None, alvo, _letras(w["title"])).ratio()
        if s > nota:
            melhor, nota = w, s
    if not melhor or nota < 0.85:
        return None
    # best_oa_location costuma vir vazio em papers antigos; qualquer outra cópia aberta serve
    locais = [melhor.get("best_oa_location") or {}] + [l for l in melhor.get("locations") or [] if l.get("is_oa")]
    return {
        "openalex_id": melhor["id"],
        "doi": melhor.get("doi"),
        "citacoes": melhor.get("cited_by_count"),
        "pdf_aberto": next((l["pdf_url"] for l in locais if l.get("pdf_url")), None),
        "pagina_aberta": next((l["landing_page_url"] for l in locais if l.get("landing_page_url")), None),
    }


def _sobrenome(nome: str) -> str:
    partes = [p for p in nome.split() if p.rstrip(".") not in ("Jr", "Sr")]
    return _letras(partes[-1])


def main() -> int:
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    # Resultados do OpenAlex de execuções anteriores, por título: só consulta o que falta.
    anterior = {}
    if OUT.exists():
        anterior = {p["titulo"]: {k: p[k] for k in CAMPOS_OPENALEX if k in p}
                    for p in json.loads(OUT.read_text(encoding="utf-8"))["papers"] if "openalex_id" in p}
    cota_ok = True
    canone, revisar, ids = [], [], set()
    for premio in seed:
        texto = texto_do_comite(premio["premio"])
        for p in premio["papers"]:
            base = f"nobel{premio['premio']}-{_sobrenome(p['autores'][0])}{p['ano']}"
            uid = next(base + s for s in ("", "b", "c", "d") if base + s not in ids)
            ids.add(uid)
            item = {
                "id": uid,
                "premio": premio["premio"],
                "laureados": premio["laureados"],
                "tema": premio["tema"],
                "tipo": p.get("tipo", "artigo"),
                **{k: p[k] for k in ("titulo", "autores", "ano", "veiculo")},
                # comite_confirmado_manual: o comitê cita o paper com outra grafia do título
                "citado_pelo_comite": (p.get("comite_confirmado_manual") or _letras(p["titulo"]) in texto) if texto else None,
            }
            achado = anterior.get(p["titulo"])
            if not achado and cota_ok and item["tipo"] == "artigo":
                try:
                    achado = busca_openalex(p)
                except CotaEsgotada as e:
                    cota_ok = False
                    print(f"! cota do OpenAlex esgotada (libera em {e} s); o resto fica para revisar")
            if achado:
                item.update(achado)
            elif item["tipo"] == "artigo":
                revisar.append(item["id"])
            # Antes de 1999 não há Scientific Background (None): vale a seleção manual,
            # feita a partir da motivação do prêmio. False = título não achado no documento.
            item["prioridade"] = 2 if item["citado_pelo_comite"] is False else 1
            canone.append(item)
            print(f"{item['id']:<32} comite={item['citado_pelo_comite']!s:<5} "
                  f"oa={'pdf' if item.get('pdf_aberto') else ('pag' if item.get('pagina_aberta') else '-'):<3} "
                  f"cit={item.get('citacoes')}")

    OUT.write_text(json.dumps({"gerado_por": "curadoria/build_canone.py", "revisar": revisar, "papers": canone},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{len(canone)} itens, {len(revisar)} para revisar: {revisar}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
