"""Testes da curadoria semanal (LLM simulado, nenhuma chamada de rede)."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from curadoria import fichas as F
from curadoria import fontes, semanal
from curadoria.estado import Estado


def item(n, **kw):
    return {"id": f"nber-w{n}", "fonte": "NBER", "tipo": "working paper", "titulo": f"Paper {n}",
            "autores": ["A"], "link": f"https://www.nber.org/papers/w{n}", "resumo": "Resumo.",
            "data": None, "jel": None, "html": False, **kw}


class FakeLLM:
    """Responde cada etapa pelo prompt de sistema e registra as chamadas."""

    def __init__(self, relevancia=8, ranking_omite=()):
        self.chamadas, self.relevancia, self.ranking_omite = [], relevancia, set(ranking_omite)

    def __call__(self, system, user, model=None, usage=None, **kw):
        dados = json.loads(user)
        if usage is not None:
            usage.update({"prompt_tokens": 100, "completion_tokens": 10, "cost": 0.001})
        if "triagem" in system:
            self.chamadas.append(("triagem", model, len(dados)))
            return {"itens": [{"id": d["id"], "no_escopo": True, "tema": "monetaria",
                               "relevancia": self.relevancia} for d in dados]}
        if "escreve fichas" in system:
            self.chamadas.append(("fichas", model, len(dados)))
            return {"fichas": [{"id": d["id"], "tese": "Tese.", "subtema": "regras",
                                "dificuldade": "inventada"} for d in dados]}
        self.chamadas.append(("ranking", model, len(dados["candidatos"])))
        return {"lista": [{"id": c["id"], "por_que_ler_agora": "Porque sim."}
                          for c in dados["candidatos"] if c["id"] not in self.ranking_omite]
                         + [{"id": "inventado", "por_que_ler_agora": "x"}]}


class CuradoriaTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.estado = Estado(Path(self.tmp.name) / "curadoria.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_nber_titulo_e_autores(self):
        e = {"title": "Strategic Monetary Policy -- by Louphou Coulibaly, Charles Engel",
             "link": "https://www.nber.org/papers/w35928#fromrss", "summary": "<p>Texto</p>"}
        i = fontes.normaliza("NBER", "working paper", e)
        self.assertEqual(i["id"], "nber-w35928")
        self.assertEqual(i["titulo"], "Strategic Monetary Policy")
        self.assertEqual(i["autores"], ["Louphou Coulibaly", "Charles Engel"])
        self.assertEqual(i["resumo"], "Texto")

    def test_voxeu_autores_numa_string(self):
        e = {"title": "Col", "link": "https://cepr.org/voxeu/columns/x", "authors": [{"name": "A B, C D"}]}
        self.assertEqual(fontes.normaliza("VoxEU", "coluna", e)["autores"], ["A B", "C D"])

    def test_jel_so_reforca(self):
        tri = {"a": {"no_escopo": True, "tema": "monetaria", "relevancia": 7},
               "b": {"no_escopo": True, "tema": "monetaria", "relevancia": 7},
               "c": {"no_escopo": False, "tema": "fora", "relevancia": 9},
               "d": {"no_escopo": True, "tema": "fiscal", "relevancia": 5}}
        itens = [{"id": "a", "jel": "Q32"}, {"id": "b", "jel": "E58"}, {"id": "c"}, {"id": "d"}]
        self.assertEqual([i["id"] for i in F.finalistas(itens, tri)], ["b", "a"])

    def test_ranking_garante_obrigatorios_e_descarta_ids_inventados(self):
        cands = [{"id": f"x{n}"} for n in range(14)] + [{"id": "nobel"}]
        lista = F.ranking(cands, ["nobel"], llm=FakeLLM(ranking_omite={"nobel"}))
        ids = [r["id"] for r in lista]
        self.assertEqual(len(ids), 5)
        self.assertIn("nobel", ids)
        self.assertNotIn("inventado", ids)

    def test_lista_completa_usa_modelos_certos_e_nao_refaz_fichas(self):
        llm = FakeLLM()
        itens = [item(n) for n in range(30)]
        lista, custos = semanal.gera_lista(self.estado, itens, llm=llm, log=lambda *_: None)
        self.assertEqual(len(lista), 5)
        self.assertTrue(any(c.get("laureados") for c in lista))
        modelos = {etapa: m for etapa, m, _ in llm.chamadas}
        self.assertIn("haiku", modelos["triagem"])
        self.assertIn("haiku", modelos["fichas"])
        self.assertIn("sonnet", modelos["ranking"])
        self.assertEqual(lista[0]["ficha"]["dificuldade"], "tecnico")  # valor inválido vira padrão
        self.assertAlmostEqual(custos.total_usd(), 0.001 * len(llm.chamadas))

        # Segunda semana com os mesmos itens: nada novo para triar, cânone não se repete
        llm2 = FakeLLM()
        lista2, _ = semanal.gera_lista(self.estado, itens, llm=llm2, log=lambda *_: None)
        self.assertNotIn("triagem", [c[0] for c in llm2.chamadas])
        nobel1 = {c["id"] for c in lista if c.get("laureados")}
        nobel2 = {c["id"] for c in lista2 if c.get("laureados")}
        self.assertTrue(nobel2 and not nobel1 & nobel2)

    def test_telegram_divide_mensagens_e_monta_botoes(self):
        from curadoria import telegram
        longo = "x" * 900
        lista = [{"id": f"i{n}", "titulo": f"T<{n}>", "autores": ["A"], "fonte": "NBER", "tema": "monetaria",
                  "link": "https://ex.org/a?b=1&c=2", "por_que_ler_agora": longo,
                  "ficha": {"tese": "Tese & mais", "subtema": "s", "dificuldade": "tecnico"}} for n in range(1, 11)]
        msgs = telegram.mensagens(lista, "2026-11-02")
        self.assertGreater(len(msgs), 1)
        self.assertTrue(all(len(m["texto"]) <= telegram.LIMITE for m in msgs))
        botoes = [b for m in msgs for linha in m["botoes"] for b in linha]
        self.assertEqual(len(botoes), 40)
        self.assertEqual(botoes[4]["callback_data"], "e|20261102|2")
        self.assertTrue(all(len(b["callback_data"].encode()) <= 64 for b in botoes))
        self.assertIn("T&lt;1&gt;", msgs[0]["texto"])  # HTML escapado
        # cada mensagem só tem os botões dos itens que contém
        for m in msgs:
            for linha in m["botoes"]:
                self.assertIn(f"<b>{linha[0]['callback_data'].split('|')[2]}.</b>", m["texto"])

    def test_cliques_viram_status_e_lista_atual(self):
        for n in (1, 2, 3):
            self.estado.registra(item(n), "candidato")
        cliques = Path(self.tmp.name) / "cliques.json"
        cliques.write_text(json.dumps({"cliques": [
            {"id": "nber-w1", "acao": "e"}, {"id": "nber-w1", "acao": "lido"},
            {"id": "nber-w2", "acao": "p"}, {"id": "desconhecido", "acao": "e"}, {"id": "nber-w3", "acao": "zz"}]}))
        self.assertEqual(semanal.aplica_cliques(self.estado, cliques), 2)
        self.assertEqual(self.estado.itens["nber-w1"]["status"], "lido")
        self.assertEqual(self.estado.itens["nber-w2"]["status"], "descartado")
        self.assertEqual(self.estado.itens["nber-w3"]["status"], "candidato")

        atual = Path(self.tmp.name) / "lista_atual.json"
        semanal.grava_lista_atual([item(1), item(2, html=True)], "2026-11-02", atual)
        dados = json.loads(atual.read_text(encoding="utf-8"))
        self.assertEqual([(i["n"], i["id"], i["html"]) for i in dados["itens"]],
                         [(1, "nber-w1", False), (2, "nber-w2", True)])

    def test_json_com_texto_em_volta_e_segunda_tentativa(self):
        from unittest.mock import patch
        from curadoria import llm
        respostas = iter(['{"itens": [ {"id": "a" "x"} ]}', 'Claro! {"itens": []} Pronto.'])
        uso = {}
        with patch.object(llm, "call_llm", lambda *a, usage=None, **k: (usage.update(cost=0.002), next(respostas))[1]):
            self.assertEqual(llm.call_llm_json("s", "u", usage=uso), {"itens": []})
        self.assertAlmostEqual(uso["cost"], 0.004)  # as duas tentativas entram no custo

    def test_lote_invalido_e_pulado_na_triagem(self):
        def llm_quebrado(system, user, **kw):
            dados = json.loads(user)
            if dados[0]["id"] == "nber-w0":
                raise ValueError("resposta não é JSON válido")
            return {"itens": [{"id": d["id"], "no_escopo": True, "tema": "fiscal", "relevancia": 7} for d in dados]}
        tri = F.triagem([item(n) for n in range(30)], llm=llm_quebrado)
        self.assertEqual(len(tri), 5)  # o primeiro lote (25) caiu, o segundo (5) passou

        # no estado, só entram os triados: os 25 do lote perdido voltam na próxima execução
        fake = FakeLLM()
        def llm_misto(system, user, **kw):
            return llm_quebrado(system, user, **kw) if "triagem" in system else fake(system, user, **kw)
        semanal.gera_lista(self.estado, [item(n) for n in range(30)], llm=llm_misto, log=lambda *_: None)
        self.assertEqual(len(self.estado.novos([item(n) for n in range(30)])), 25)

    def test_kindle_acha_pdf_e_limpa_html(self):
        from curadoria import kindle
        self.assertEqual(kindle.candidatos_pdf({"link": "https://www.nber.org/papers/w35956"}),
                         ["https://www.nber.org/system/files/working_papers/w35956/w35956.pdf"])
        self.assertEqual(kindle.candidatos_pdf({"link": "https://www.bis.org/publ/work1300.htm"}),
                         ["https://www.bis.org/publ/work1300.pdf"])
        pagina = '<meta name="citation_pdf_url" content="/a/b.pdf"><a href="c.PDF">x</a>'
        self.assertEqual(kindle.pdf_na_pagina(pagina, "https://ex.org/p/"),
                         ["https://ex.org/a/b.pdf", "https://ex.org/p/c.PDF"])
        corpo = kindle.corpo_html("<body><nav>menu</nav><article><p>Texto</p><script>x</script></article></body>")
        self.assertEqual(corpo, "<p>Texto</p>")
        self.assertEqual(kindle.nome_arquivo({"id": "i", "titulo": "R*: a  test?"}, "pdf"), "R a test.pdf")

    def test_epub_escolhe_motor(self):
        from unittest.mock import patch
        from curadoria import epub
        paginas = lambda texto: [SimpleNamespace(extract_text=lambda: texto)] * 10
        prosa, modelo = "palavras " * 100, "palavras " * 100 + "α β ≤ ∑ "
        with patch("pypdf.PdfReader", lambda f: SimpleNamespace(pages=paginas(prosa))):
            self.assertEqual(epub.escolhe_motor(b""), "local")
            self.assertEqual(epub.escolhe_motor(b"", {"laureados": ["Diamond"]}), "mistral-ocr")
        with patch("pypdf.PdfReader", lambda f: SimpleNamespace(pages=paginas(modelo))):
            self.assertEqual(epub.escolhe_motor(b""), "mistral-ocr")
        with patch("pypdf.PdfReader", lambda f: SimpleNamespace(pages=paginas("12"))):
            self.assertEqual(epub.escolhe_motor(b""), "mistral-ocr")  # escaneado

    def test_epub_limpa_markdown(self):
        from curadoria import epub
        md = "\n\n".join([
            "### NBER WORKING PAPER SERIES", "# **<mark>Meu Paper</mark>**", "#### Fulano de Tal",
            "#### **I. Introduction**", "Texto com nota.<sup>1</sup> E segue na fre-",
            "> 1 Nota de rodapé.", "quency da página seguinte.", "12",
            "<!-- Start of picture text -->\n10<br>20<br><!-- End of picture text -->",
            "#### **II. Model**", "#### **A. Data**", "#### **Figure 3: Algo**", "#### Page 4", "#### **References**"])
        limpo = epub.limpa_md(md, "Meu Paper", ["Fulano de Tal"])
        self.assertEqual(limpo.split("\n\n"), [
            "# I. Introduction", "Texto com nota.[^1] E segue na frequency da página seguinte.",
            "[^1]: Nota de rodapé.", "# II. Model", "## A. Data", "**Figure 3: Algo**", "# References\n"])

    def test_epub_notas_de_rodape(self):
        from curadoria import epub
        blocos = [
            "Primeira.^1^ Segunda.^2^ Terceira.^3^ Quarta.^4^ Sem nota.^9^ Um R^2^ não é nota.",
            "> 1Colada no número.", "2 Sem marca de citação, mas o número tem chamada no texto.",
            "> 3 Duas notas na mesma linha (2012). 4 A quarta, grudada.",
            "|R^2^|0.61|", "5 Parágrafo que começa com número e não tem chamada nenhuma.",
            "Unicode.¹⁰ E OCR ${ }^{11}$ aqui.", "¹⁰ Nota em sobrescrito.", "${ }^{11}$ Nota do OCR."]
        self.assertEqual(epub.notas_de_rodape(blocos), [
            "Primeira.[^1] Segunda.[^2] Terceira.[^3] Quarta.[^4] Sem nota.^9^ Um R^2^ não é nota.",
            "[^1]: Colada no número.", "[^2]: Sem marca de citação, mas o número tem chamada no texto.",
            "[^3]: Duas notas na mesma linha (2012).", "[^4]: A quarta, grudada.",
            "|R^2^|0.61|", "5 Parágrafo que começa com número e não tem chamada nenhuma.",
            "Unicode.[^10] E OCR [^11] aqui.", "[^10]: Nota em sobrescrito.", "[^11]: Nota do OCR."])

    def test_epub_notas_que_continuam_e_restos_de_equacao(self):
        from curadoria import epub
        md = epub.limpa_md("\n\n".join([
            "Transfers are not available.<sup>1</sup> Next point.<sup>2</sup> Then a third.<sup>3</sup>",
            "> 1Lump-sum compensations are a benchmark. We leave distortionary compensatory",
            "Under this mandate, policy minimizes deadweight losses in the economy.",
            "transfers in a HANK model for future work.",  # resto da nota 1 na página seguinte
            "2This can be contrasted to optimal policy under an SWF.",  # número colado, sem ">"
            "> 3 For example, in Norway, a larger share of assets is in USD, such that the",
            "> depreciation causes a smaller appreciation.",  # resto da nota 3, logo abaixo
            "Wages are sticky, so _s_^t−^ =<sup>1</sup> 0^[(Ps+1)/(1+is)] holds."]))
        self.assertIn("[^1]: Lump-sum compensations are a benchmark. We leave distortionary "
                      "compensatory transfers in a HANK model for future work.", md)
        self.assertIn("[^2]: This can be contrasted", md)
        self.assertIn("such that the depreciation causes a smaller appreciation.", md)
        self.assertIn("Under this mandate, policy minimizes deadweight losses in the economy.\n", md)
        self.assertEqual(md.count("[^1]"), 2)  # a chamada e a nota; "= ^1^" é resto de equação
        self.assertIn("0^\\[(Ps+1)", md)  # sem virar nota inline do pandoc

    def test_epub_recupera_notas_perdidas_pelo_ocr(self):
        from curadoria import epub
        extraido = "\n\n".join(["Compensatory transfers are **not** available.<sup>1</sup> Then the model.",
                           "Second claim about the mandate.<sup>2</sup> End.",
                           "> 1Lump-sum transfers.", "> 2 Another note."])
        ocr = "Compensatory transfers are not\navailable. Then the model." + "\n\n" + "Second claim about the mandate. End."
        md = epub.limpa_md(epub.recupera_notas(ocr, extraido))
        self.assertIn("available.[^1] Then", md)
        self.assertIn("mandate.[^2] End.", md)
        self.assertIn("[^1]: Lump-sum transfers.", md)
        self.assertIn("[^2]: Another note.", md)
        com_notas = "Texto.¹" + "\n\n" + "¹ Nota do OCR."
        self.assertEqual(epub.recupera_notas(com_notas, extraido), com_notas)

    def test_epub_verificacao_reprova_texto_por_pagina(self):
        import io, zipfile
        from curadoria import epub
        def epub_com(corpo, nav):
            buf = io.BytesIO()
            with zipfile.ZipFile(buf, "w") as z:
                z.writestr("EPUB/text/ch001.xhtml", f"<html><body>{corpo}</body></html>")
                z.writestr("EPUB/nav.xhtml", f"<html><body>{nav}</body></html>")
            return buf.getvalue()
        bom = epub_com("".join(f"<p>{'Uma frase normal de leitura. ' * 8}</p>" for _ in range(30)),
                       "".join(f'<a href="#">{n} Seção</a>' for n in range(8)))
        self.assertEqual(epub.verifica(bom)[0], [])
        ruim = epub_com(f"<p>{'palavrasgrudadassemespaconenhum ' * 400}</p>",
                        "".join(f'<a href="#">Page {n}</a>' for n in range(80)))
        problemas = " ".join(epub.verifica(ruim)[0])
        for trecho in ("bloco de texto", "sumário por página", "palavras grudadas", "80 entradas"):
            self.assertIn(trecho, problemas)

    def test_estado_so_grava_quando_muda(self):
        self.assertFalse(self.estado.save())
        self.estado.registra(item(1))
        self.assertTrue(self.estado.save())
        self.assertFalse(Estado(self.estado.path).save())


if __name__ == "__main__":
    unittest.main()


class SemanalTest(unittest.TestCase):
    def _estado(self, tmp):
        from curadoria.estado import Estado
        return Estado(Path(tmp) / "e.json")

    def test_canone_prefere_abertos_e_alterna_laureados(self):
        import tempfile
        from curadoria import semanal
        with tempfile.TemporaryDirectory() as tmp:
            estado = self._estado(tmp)
            escolhidos = []
            for _ in range(5):
                (c,) = semanal.escolhe_canone(estado)
                escolhidos.append(c)
                estado.registra(c, "candidato")
            self.assertTrue(all(c.get("pdf_aberto") or c.get("pagina_aberta") for c in escolhidos))
            self.assertTrue(all(c.get("tipo") != "livro" for c in escolhidos))
            laureados = [tuple(c["laureados"]) for c in escolhidos]
            self.assertEqual(len(set(laureados)), len(laureados))  # uma volta sem repetir autor

    def test_item_depois_volta_a_concorrer(self):
        import tempfile
        from curadoria import semanal
        with tempfile.TemporaryDirectory() as tmp:
            estado = self._estado(tmp)
            guardado = {"id": "guardado", "titulo": "T", "fonte": "BIS WP", "link": "x"}
            estado.registra(guardado, "depois", ficha={"tese": "t", "subtema": "s", "dificuldade": "d"})
            fake = FakeLLM()
            lista, _ = semanal.gera_lista(estado, [], llm=fake, log=lambda *_: None)
            self.assertIn("guardado", [c["id"] for c in lista])
            self.assertEqual(estado.itens["guardado"]["status"], "candidato")  # entrou numa lista


    def test_nobel_sem_versao_aberta_nao_tem_botao_kindle(self):
        from curadoria import telegram
        f = {"tese": "t", "subtema": "s", "dificuldade": "d"}
        m = telegram.mensagens([{"titulo": "Fechado", "fonte": "Nobel 2006", "laureados": ["X"], "ficha": f},
                                {"titulo": "Aberto", "fonte": "Nobel 2011", "laureados": ["Y"], "ficha": f,
                                 "pdf_aberto": "https://x/a.pdf"},
                                {"titulo": "Paper", "fonte": "NBER", "ficha": f}], "2026-12-14")[0]
        acoes = [[b["callback_data"][0] for b in linha] for linha in m["botoes"]]
        self.assertEqual(acoes, [["e", "d", "p"], ["e", "k", "d", "p"], ["e", "k", "d", "p"]])
        self.assertEqual(m["texto"].count("Sem versão aberta"), 1)
