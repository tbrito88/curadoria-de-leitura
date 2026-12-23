"""Configuração central da curadoria. Segredos vêm de variáveis de ambiente, nunca hardcoded."""
import os
import tomllib
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "data" / "output"

# Perfil da curadoria (leitor, escopo, fontes, tamanho da lista, modelos): perfil.toml
PERFIL = tomllib.loads((BASE_DIR / "perfil.toml").read_text(encoding="utf-8"))

# Modelos da OpenRouter por etapa; a variável de ambiente, se houver, vence o perfil.
# Chave em OPENROUTER_API_KEY (env var / GitHub secret).
CURADORIA_MODEL_TRIAGEM = os.environ.get("CURADORIA_MODEL_TRIAGEM", PERFIL["modelos"]["triagem"])
CURADORIA_MODEL_FICHA = os.environ.get("CURADORIA_MODEL_FICHA", PERFIL["modelos"]["ficha"])
CURADORIA_MODEL_RANKING = os.environ.get("CURADORIA_MODEL_RANKING", PERFIL["modelos"]["ranking"])

# Códigos JEL que reforçam a nota na triagem (nunca descartam).
CURADORIA_JEL_PREFIXES = tuple(PERFIL["escopo"].get("jel", ()))

OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
