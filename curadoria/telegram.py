"""Envio da lista semanal pelo bot do Telegram (Bot API, HTML).

A lista vai numerada, em quantas mensagens forem precisas para caber no limite de
4.096 caracteres por mensagem do Telegram. Cada mensagem leva os botões dos itens
que contém, uma linha por item:  [3 📖] [3 📲] [3 🔖] [3 ⏭].

O callback_data (máx. 64 bytes) é "<ação>|<data da lista>|<número>", por exemplo
"k|20261102|3". O Cloudflare Worker (worker/) traduz o número para o id do item
lendo state/lista_atual.json, que semanal.py grava junto com a lista.

Ações: e = escolher, k = enviar ao Kindle, d = depois, p = pular.
"""
import html
import os

import requests

API = "https://api.telegram.org/bot{token}/{metodo}"
LIMITE = 4000  # margem abaixo dos 4.096 do Telegram
ACOES = (("e", "📖"), ("k", "📲"), ("d", "🔖"), ("p", "⏭"))
ROTULO_TEMA = {"monetaria": "Monetária", "fiscal": "Fiscal", "internacional": "Internacional",
               "financeiro": "Financeiro", "fundamentos": "Fundamentos", "metodos": "Métodos"}


def _e(texto) -> str:
    return html.escape(str(texto or ""), quote=False)


def vai_ao_kindle(c: dict) -> bool:
    """Texto do cânone Nobel sem versão aberta (só na editora, pago) não vai ao Kindle:
    o botão 📲 some. Os papers das fontes semanais (NBER, BIS, Fed...) são abertos."""
    return not c.get("laureados") or bool(c.get("pdf_aberto") or c.get("pagina_aberta"))


def bloco(n: int, c: dict) -> str:
    f = c["ficha"]
    autores = ", ".join(c.get("autores") or [])
    ano = f" ({c['ano']})" if c.get("ano") else ""
    nobel = " · 🏅 Nobel" if c.get("laureados") else ""
    titulo = f'<a href="{_e(c["link"])}">{_e(c["titulo"])}</a>' if c.get("link") else _e(c["titulo"])
    linhas = [
        f"<b>{n}.</b> {titulo}",
        f"<i>{_e(autores)}{ano} · {_e(c['fonte'])}</i>" if autores else f"<i>{_e(c['fonte'])}</i>",
        f"{ROTULO_TEMA.get(c.get('tema'), '—')} / {_e(f['subtema'])} · {_e(f['dificuldade'])}{nobel}",
        f"<b>Tese:</b> {_e(f['tese'])}",
    ]
    if not vai_ao_kindle(c):
        linhas.append("🔒 Sem versão aberta: só pelo link (pago), não vai ao Kindle")
    if c.get("por_que_ler_agora"):
        linhas.append(f"<b>Por que agora:</b> {_e(c['por_que_ler_agora'])}")
    return "\n".join(linhas)


def mensagens(lista: list[dict], data_lista: str) -> list[dict]:
    """Divide a lista em mensagens de até LIMITE caracteres, cada uma com seus botões."""
    cabecalho = f"📚 <b>Curadoria da semana</b> · {data_lista[8:10]}/{data_lista[5:7]}\n📖 escolher · 📲 Kindle · 🔖 depois · ⏭ pular"
    chave = data_lista.replace("-", "")
    msgs, texto, botoes = [], cabecalho, []
    for n, c in enumerate(lista, 1):
        b = bloco(n, c)
        if len(texto) + len(b) + 2 > LIMITE and botoes:
            msgs.append({"texto": texto, "botoes": botoes})
            texto, botoes = "", []
        texto = f"{texto}\n\n{b}" if texto else b
        botoes.append([{"text": f"{n} {emoji}", "callback_data": f"{a}|{chave}|{n}"} for a, emoji in ACOES
                       if a != "k" or vai_ao_kindle(c)])
    msgs.append({"texto": texto, "botoes": botoes})
    return msgs


def envia(lista: list[dict], data_lista: str, token: str | None = None, chat_id: str | None = None) -> int:
    token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = chat_id or os.environ.get("TELEGRAM_CHAT_ID", "")
    if not token or not chat_id:
        raise RuntimeError("TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID precisam estar configurados.")
    enviadas = 0
    for m in mensagens(lista, data_lista):
        resp = requests.post(API.format(token=token, metodo="sendMessage"), json={
            "chat_id": chat_id, "text": m["texto"], "parse_mode": "HTML",
            "disable_web_page_preview": True,
            "reply_markup": {"inline_keyboard": m["botoes"]},
        }, timeout=30)
        if not resp.ok:  # a mensagem de erro do Telegram não contém o token
            raise RuntimeError(f"Telegram respondeu {resp.status_code}: {resp.text[:300]}")
        enviadas += 1
    return enviadas
