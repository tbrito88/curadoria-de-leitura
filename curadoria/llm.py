"""Cliente OpenRouter isolado atrás de uma única função (call_llm), para trocar de
provedor ou modelo sem reescrever o resto da curadoria.

A OpenRouter é um serviço PAGO (cobra por token). Defina um limite de gasto na chave.
"""
import json
import os

import requests

import config

OPENROUTER_URL = "https://openrouter.ai/api/v1/chat/completions"


def call_llm(system_prompt: str, user_prompt: str, *, json_mode: bool = False,
             temperature: float = 0.7, max_tokens: int = 3000, model: str | None = None,
             usage: dict | None = None, reasoning: dict | None = None) -> str:
    """usage: se passado, recebe os tokens e o custo da chamada (campo "usage" da OpenRouter).
    reasoning: repassado à OpenRouter; {"enabled": False} desliga o raciocínio interno, que
    conta dentro de max_tokens e cortou as respostas da triagem na primeira lista real."""
    api_key = (os.environ.get("OPENROUTER_API_KEY") or "").strip().strip('"').strip("'")
    if api_key.lower().startswith("bearer "):  # erro comum ao colar a chave com o prefixo do header
        api_key = api_key[7:].strip()
    if not api_key:
        raise RuntimeError("OPENROUTER_API_KEY não configurada.")

    payload = {
        "model": model or config.CURADORIA_MODEL_FICHA,
        "messages": [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ],
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    if usage is not None:
        payload["usage"] = {"include": True}
    if reasoning is not None:
        payload["reasoning"] = reasoning

    resp = requests.post(
        OPENROUTER_URL,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/",
            "X-Title": "Curadoria Econômica",
        },
        json=payload,
        timeout=90,
    )
    if not resp.ok:
        # não loga a chave, só um fingerprint (tamanho + prefixo) pra diagnosticar sem vazar o segredo
        fingerprint = f"{len(api_key)} chars, começa com {api_key[:6]!r}" if api_key else "vazia"
        raise RuntimeError(f"OpenRouter respondeu {resp.status_code}: {resp.text[:300]} (chave: {fingerprint})")
    data = resp.json()
    if usage is not None:
        usage.update(data.get("usage") or {})
    content = data["choices"][0]["message"]["content"]
    if data["choices"][0].get("finish_reason") == "length":
        uso = data.get("usage") or {}
        pensou = (uso.get("completion_tokens_details") or {}).get("reasoning_tokens")
        raise ValueError(f"resposta cortada no limite de {max_tokens} tokens "
                         f"(saída {uso.get('completion_tokens')}, raciocínio {pensou})")
    if not content or not content.strip():
        raise RuntimeError(f"OpenRouter devolveu conteúdo vazio (finish_reason={data['choices'][0].get('finish_reason')}).")
    return content


def _extrai_json(raw: str) -> dict:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        # alguns modelos envolvem o JSON em ```json ... ``` ou põem texto antes e depois
        ini, fim = raw.find("{"), raw.rfind("}")
        if ini < 0 or fim <= ini:
            raise
        return json.loads(raw[ini:fim + 1])


def call_llm_json(system_prompt: str, user_prompt: str, **kwargs) -> dict:
    """Pede JSON e tenta uma segunda vez se a resposta vier inválida.

    Na primeira lista real (2026-10-29) o Haiku devolveu JSON quebrado na triagem e
    derrubou a execução inteira. O erro final traz um trecho da resposta para diagnóstico.
    """
    raw = ""
    total = kwargs.pop("usage", None)
    for tentativa in range(2):
        prompt = user_prompt if tentativa == 0 else (
            user_prompt + "\n\nIMPORTANTE: responda apenas com um objeto JSON válido, sem texto "
            "antes ou depois, com aspas internas escapadas.")
        usage = {} if total is not None else None
        raw = call_llm(system_prompt, prompt, json_mode=True, usage=usage, **kwargs)
        if total is not None:  # soma as duas tentativas, para o custo registrado ser o real
            for k in ("prompt_tokens", "completion_tokens", "cost"):
                total[k] = (total.get(k) or 0) + (usage.get(k) or 0)
        try:
            return _extrai_json(raw)
        except json.JSONDecodeError:
            continue
    raise ValueError(f"resposta não é JSON válido após 2 tentativas: {raw[:400]!r}")
