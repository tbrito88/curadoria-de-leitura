"""Triagem, fichas e ranking da lista semanal (OpenRouter).

Modelos por função em config.py (CURADORIA_MODEL_*): Haiku na triagem e nas fichas,
Sonnet só no ranking dos finalistas. O modelo só redige a partir do que recebe
(título, autores, fonte, resumo, metadados do cânone); os prompts proíbem completar
com conhecimento próprio, e itens sem resumo saem com a ficha marcada como
"base": "metadados".

Toda função recebe `llm` (padrão: curadoria.llm.call_llm_json) para os testes
rodarem sem rede, e `custos` acumula tokens e US$ por etapa.
"""
import json

import config
from curadoria.llm import call_llm_json

TEMAS = ("monetaria", "fiscal", "internacional", "financeiro", "fundamentos", "metodos", "fora")
DIFICULDADES = ("intuitivo", "tecnico", "muito formal")
ESCOPO = " ".join(config.PERFIL["escopo"]["texto"].split())
LEITOR = config.PERFIL["leitor"]
LOTE_TRIAGEM = 25
LOTE_FICHAS = 8
NOTA_MINIMA = 6
MAX_FINALISTAS = 15
# Triagem e fichas são tarefas simples: o raciocínio interno só gastava tokens e cortava a resposta
SEM_RACIOCINIO = {"enabled": False}


class Custos:
    def __init__(self):
        self.etapas = {}

    def soma(self, etapa: str, usage: dict) -> None:
        e = self.etapas.setdefault(etapa, {"chamadas": 0, "tokens_entrada": 0, "tokens_saida": 0, "usd": 0.0})
        e["chamadas"] += 1
        e["tokens_entrada"] += usage.get("prompt_tokens") or 0
        e["tokens_saida"] += usage.get("completion_tokens") or 0
        e["usd"] += usage.get("cost") or 0.0

    def total_usd(self) -> float:
        return sum(e["usd"] for e in self.etapas.values())


def _chama(llm, etapa, custos, model, system, user, tolerante=False, **kw) -> dict:
    """tolerante=True: resposta inválida vira {} e o lote é pulado, sem derrubar a lista."""
    usage = {}
    try:
        out = llm(system, user, model=model, temperature=0.2, usage=usage, **kw)
    except ValueError as ex:
        if not tolerante:
            raise
        print(f"[{etapa}] lote pulado: {ex}")
        out = {}
    if custos is not None:
        custos.soma(etapa, usage)
    return out


def _resumo_para_prompt(i: dict) -> dict:
    return {k: i.get(k) for k in ("id", "fonte", "tipo", "titulo", "autores", "jel", "resumo") if i.get(k)}


def triagem(itens: list[dict], llm=call_llm_json, custos=None) -> dict[str, dict]:
    """Devolve {id: {"no_escopo", "tema", "relevancia"}} para cada item avaliado."""
    system = (
        "Você faz a triagem de uma curadoria pessoal de leitura econômica. Escopo: " + ESCOPO +
        " Para cada item, decida só a partir do título, autores, fonte, JEL e resumo fornecidos. "
        f"relevancia (0-10) mede o interesse para {LEITOR['interesse']}: "
        "contribuição analítica, ligação com o debate de política atual, peso da fonte. "
        f"tema é um de {list(TEMAS)}. Responda só JSON: "
        '{"itens": [{"id": "...", "no_escopo": true, "tema": "...", "relevancia": 7}]}'
    )
    resultado = {}
    for k in range(0, len(itens), LOTE_TRIAGEM):
        lote = itens[k:k + LOTE_TRIAGEM]
        out = _chama(llm, "triagem", custos, config.CURADORIA_MODEL_TRIAGEM, system,
                     json.dumps([_resumo_para_prompt(i) for i in lote], ensure_ascii=False),
                     tolerante=True, max_tokens=4000, reasoning=SEM_RACIOCINIO)
        ids = {i["id"] for i in lote}
        for r in out.get("itens", []):
            if r.get("id") in ids:
                tema = r.get("tema") if r.get("tema") in TEMAS else "fora"
                resultado[r["id"]] = {"no_escopo": bool(r.get("no_escopo")) and tema != "fora",
                                      "tema": tema, "relevancia": int(r.get("relevancia") or 0)}
    return resultado


def _jel_no_escopo(jel: str | None) -> bool:
    return bool(jel) and jel.startswith(config.CURADORIA_JEL_PREFIXES)


def finalistas(itens: list[dict], tri: dict[str, dict]) -> list[dict]:
    """Itens no escopo com nota mínima, ordenados por relevância (+1 se o JEL do BIS bate)."""
    ok = [i for i in itens if tri.get(i["id"], {}).get("no_escopo")
          and tri[i["id"]]["relevancia"] >= NOTA_MINIMA]
    ok.sort(key=lambda i: tri[i["id"]]["relevancia"] + _jel_no_escopo(i.get("jel")), reverse=True)
    return ok[:MAX_FINALISTAS]


def fichas(itens: list[dict], llm=call_llm_json, custos=None) -> dict[str, dict]:
    """Devolve {id: {"tese", "subtema", "dificuldade", "base"}} em português."""
    system = (
        "Você escreve fichas curtas, em português do Brasil, para alguém decidir em 30 segundos "
        "se quer ler um texto de economia. Use SÓ as informações fornecidas; não acrescente "
        "resultados, números ou afirmações que não estejam no resumo ou nos metadados. Se não "
        "houver resumo, escreva a tese a partir do título e dos metadados, sem inventar o resultado "
        "e sem comentar que falta o resumo. "
        "tese: 1 frase com a pergunta ou o resultado principal. subtema: 2 a 5 palavras. "
        f"dificuldade: um de {list(DIFICULDADES)} (equações e modelo formal = 'muito formal'; "
        "econometria aplicada = 'tecnico'; discursos e colunas = 'intuitivo'). Responda só JSON: "
        '{"fichas": [{"id": "...", "tese": "...", "subtema": "...", "dificuldade": "..."}]}'
    )
    resultado = {}
    for k in range(0, len(itens), LOTE_FICHAS):
        lote = itens[k:k + LOTE_FICHAS]
        dados = [{**_resumo_para_prompt(i), **{c: i[c] for c in ("ano", "veiculo", "laureados", "premio") if i.get(c)}}
                 for i in lote]
        out = _chama(llm, "fichas", custos, config.CURADORIA_MODEL_FICHA, system,
                     json.dumps(dados, ensure_ascii=False), tolerante=True, max_tokens=4000, reasoning=SEM_RACIOCINIO)
        por_id = {i["id"]: i for i in lote}
        for f in out.get("fichas", []):
            if f.get("id") in por_id and f.get("tese"):
                resultado[f["id"]] = {
                    "tese": f["tese"].strip(),
                    "subtema": (f.get("subtema") or "").strip(),
                    "dificuldade": f.get("dificuldade") if f.get("dificuldade") in DIFICULDADES else "tecnico",
                    "base": "resumo" if por_id[f["id"]].get("resumo") else "metadados",
                }
    return resultado


def ranking(candidatos: list[dict], obrigatorios: list[str], llm=call_llm_json, custos=None,
            minimo: int | None = None, maximo: int | None = None) -> list[dict]:
    """Escolhe e ordena a lista da semana. Devolve [{"id", "por_que_ler_agora"}].

    `obrigatorios` (os textos do cânone Nobel da semana) entram sempre, mesmo que o
    modelo os deixe de fora.
    """
    minimo = minimo or config.PERFIL["lista"]["textos_por_semana"]
    maximo = maximo or config.PERFIL["lista"]["textos_por_semana"]
    quantos = f"exatamente {maximo}" if minimo == maximo else f"de {minimo} a {maximo}"
    system = (
        "Você monta a lista semanal de uma curadoria pessoal de leitura. Escopo: " + ESCOPO +
        f" O leitor é {LEITOR['descricao']}. "
        f"Escolha {quantos} itens, do mais para o menos recomendado, com variedade de "
        "temas e de dificuldade. Inclua obrigatoriamente os ids listados em 'obrigatorios' "
        "(textos de laureados do Nobel). Para cada item escreva 'por_que_ler_agora': 1 ou 2 frases "
        "em português ligando o texto ao debate de política atual ou explicando o peso do clássico. "
        "Não repita a tese da ficha: diga por que o texto importa para o leitor agora. "
        "Use só as fichas fornecidas; não invente resultados. Responda só JSON: "
        '{"lista": [{"id": "...", "por_que_ler_agora": "..."}]}'
    )
    entrada = {"obrigatorios": obrigatorios, "candidatos": [
        {k: c.get(k) for k in ("id", "fonte", "tipo", "titulo", "autores", "ano", "laureados", "ficha", "tema") if c.get(k)}
        for c in candidatos]}
    out = _chama(llm, "ranking", custos, config.CURADORIA_MODEL_RANKING, system,
                 json.dumps(entrada, ensure_ascii=False), max_tokens=6000)

    validos = {c["id"] for c in candidatos}
    lista, vistos = [], set()
    for r in out.get("lista", []):
        if r.get("id") in validos and r["id"] not in vistos:
            lista.append({"id": r["id"], "por_que_ler_agora": (r.get("por_que_ler_agora") or "").strip()})
            vistos.add(r["id"])
    lista += [{"id": o, "por_que_ler_agora": ""} for o in obrigatorios if o in validos and o not in vistos]
    # corta no máximo sem perder os obrigatórios, mantendo a ordem do modelo
    vagas = maximo - len(set(obrigatorios) & validos)
    return [r for r in lista if r["id"] in obrigatorios or (vagas := vagas - 1) >= 0]
