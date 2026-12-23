"""Estado da curadoria: tudo o que já foi visto, com ficha e status de leitura.

Persistência em state/curadoria.json, versionado no repositório. Serve a três coisas:
- deduplicação: item já visto não volta à triagem nem gasta LLM de novo;
- fichas guardadas: cada ficha é gerada uma vez e reaproveitada;
- histórico de leitura: status candidato → escolhido → lido / descartado / depois.

save() só grava quando algo mudou, para não gerar commits vazios no Actions.
"""
import json
from datetime import date

import config

STATE_PATH = config.BASE_DIR / "state" / "curadoria.json"
STATUS = ("visto", "candidato", "escolhido", "lido", "descartado", "depois")


class Estado:
    def __init__(self, path=STATE_PATH):
        self.path = path
        try:
            self.dados = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            self.dados = {"itens": {}, "listas": []}
        self._original = json.dumps(self.dados, sort_keys=True)

    @property
    def itens(self) -> dict:
        return self.dados["itens"]

    def novos(self, itens: list[dict]) -> list[dict]:
        return [i for i in itens if i["id"] not in self.itens]

    def registra(self, item: dict, status: str = "visto", **extra) -> None:
        assert status in STATUS, status
        atual = self.itens.setdefault(item["id"], {**item, "visto_em": date.today().isoformat()})
        atual.update(extra)
        atual["status"] = status

    def muda_status(self, item_id: str, status: str) -> None:
        assert status in STATUS, status
        self.itens[item_id]["status"] = status

    def ficha(self, item_id: str) -> dict | None:
        return (self.itens.get(item_id) or {}).get("ficha")

    def ja_sugeridos(self) -> set[str]:
        return {i for i, v in self.itens.items() if v.get("status") != "visto"}

    def registra_lista(self, ids: list[str]) -> None:
        self.dados["listas"].append({"data": date.today().isoformat(), "ids": ids})

    def mudou(self) -> bool:
        return json.dumps(self.dados, sort_keys=True) != self._original

    def save(self) -> bool:
        if not self.mudou():
            return False
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(self.dados, ensure_ascii=False, indent=1), encoding="utf-8")
        self._original = json.dumps(self.dados, sort_keys=True)
        return True
