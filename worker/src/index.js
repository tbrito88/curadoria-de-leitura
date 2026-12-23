// Webhook do bot da curadoria (Cloudflare Worker).
//
// Recebe do Telegram os cliques nos botões da lista semanal e os comandos do chat.
// Cada clique vira uma linha em state/cliques.json no repositório, gravada pela API
// de conteúdo do GitHub (sem rodar o Actions). O workflow semanal lê esse arquivo e
// atualiza os status no estado (curadoria/semanal.py: aplica_cliques).
// O botão 📲 também dispara o workflow kindle.yml.
//
// Segredos (wrangler secret put): TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID,
// WEBHOOK_SECRET, GITHUB_TOKEN. Variáveis em wrangler.toml: GITHUB_REPO, GITHUB_BRANCH.

const ACOES = {
  e: { status: "escolhido", resposta: "📖 Marcado como escolhido" },
  k: { status: "escolhido", resposta: "📲 Enviando ao Kindle…" },
  d: { status: "depois", resposta: "🔖 Guardado para depois" },
  p: { status: "descartado", resposta: "⏭ Pulado" },
  lido: { status: "lido", resposta: "✅ Marcado como lido" },
};

export default {
  async fetch(request, env) {
    if (request.method !== "POST") return new Response("ok");
    // Só o Telegram conhece o segredo, definido no setWebhook
    if (request.headers.get("X-Telegram-Bot-Api-Secret-Token") !== env.WEBHOOK_SECRET) {
      return new Response("forbidden", { status: 403 });
    }
    const update = await request.json();
    try {
      if (update.callback_query) await clique(update.callback_query, env);
      else if (update.message?.text) await comando(update.message, env);
    } catch (err) {
      console.log("erro", err.stack || String(err));
    }
    return new Response("ok"); // 200 sempre, senão o Telegram reenvia o update
  },

  // Cron Trigger (wrangler.toml): dispara a lista semanal no horário certo
  async scheduled(controller, env, ctx) {
    const r = await gh(env, "actions/workflows/curadoria.yml/dispatches", {
      method: "POST",
      body: JSON.stringify({ ref: env.GITHUB_BRANCH }),
    });
    if (r.status !== 204) {
      const erro = `⚠️ A lista semanal não foi disparada (GitHub ${r.status}).`;
      console.log(erro, await r.text());
      await envia(env, erro);
    }
  },
};

function doDono(chatId, env) {
  return String(chatId) === String(env.TELEGRAM_CHAT_ID);
}

async function clique(cq, env) {
  if (!doDono(cq.message?.chat?.id, env)) return;
  const [acao, chave, n] = (cq.data || "").split("|");
  const lista = await leJson(env, "state/lista_atual.json");
  const item = lista?.itens?.find((i) => String(i.n) === n);
  if (!ACOES[acao] || !item || lista.data.replaceAll("-", "") !== chave) {
    return responde(env, cq.id, "Essa lista já foi substituída por uma mais nova.");
  }
  await registraClique(env, item.id, acao);
  let texto = `${ACOES[acao].resposta}: ${n}`;
  if (acao === "k") {
    const ok = await disparaKindle(env, item.id);
    if (!ok) texto = "📲 Envio ao Kindle ainda não está configurado. O item ficou marcado como escolhido.";
  }
  return responde(env, cq.id, texto);
}

async function comando(msg, env) {
  if (!doDono(msg.chat.id, env)) return;
  const [cmd, arg] = msg.text.trim().split(/\s+/);
  const lista = await leJson(env, "state/lista_atual.json");
  if (cmd === "/lista") {
    if (!lista) return envia(env, "Ainda não há lista.");
    const linhas = lista.itens.map((i) => `${i.n}. ${i.titulo}`);
    return envia(env, `📚 Lista de ${lista.data.split("-").reverse().join("/")}\n\n${linhas.join("\n")}`);
  }
  if (cmd === "/lido") {
    const item = lista?.itens?.find((i) => String(i.n) === arg);
    if (!item) return envia(env, "Use /lido seguido do número do item na lista atual, por exemplo /lido 3.");
    await registraClique(env, item.id, "lido");
    return envia(env, `✅ Marcado como lido: ${item.titulo}`);
  }
  return envia(env,
    "Comandos:\n/lista – mostra a lista atual\n/lido N – marca o item N como lido\n\n" +
    "Nos botões da lista: 📖 escolher · 📲 Kindle · 🔖 depois · ⏭ pular");
}

// --- GitHub ---

function gh(env, caminho, init = {}) {
  return fetch(`https://api.github.com/repos/${env.GITHUB_REPO}/${caminho}`, {
    ...init,
    headers: {
      Authorization: `Bearer ${env.GITHUB_TOKEN}`,
      Accept: "application/vnd.github+json",
      "User-Agent": "curadoria-economica-worker",
      ...(init.headers || {}),
    },
  });
}

async function leArquivo(env, caminho) {
  const r = await gh(env, `contents/${caminho}?ref=${env.GITHUB_BRANCH}`);
  if (r.status === 404) return { dados: null, sha: undefined };
  if (!r.ok) throw new Error(`GitHub ${r.status} ao ler ${caminho}`);
  const j = await r.json();
  return { dados: JSON.parse(deBase64(j.content)), sha: j.sha };
}

async function leJson(env, caminho) {
  return (await leArquivo(env, caminho)).dados;
}

async function registraClique(env, id, acao) {
  // Duas tentativas: se o arquivo mudou entre a leitura e a escrita, o GitHub devolve 409
  for (let tentativa = 0; tentativa < 2; tentativa++) {
    const { dados, sha } = await leArquivo(env, "state/cliques.json");
    const cliques = dados?.cliques || [];
    cliques.push({ id, acao, em: new Date().toISOString() });
    const r = await gh(env, "contents/state/cliques.json", {
      method: "PUT",
      body: JSON.stringify({
        message: `Clique no Telegram: ${acao} ${id} [skip ci]`,
        content: paraBase64(JSON.stringify({ cliques }, null, 1) + "\n"),
        branch: env.GITHUB_BRANCH,
        sha,
      }),
    });
    if (r.ok) return;
    if (r.status !== 409) throw new Error(`GitHub ${r.status} ao gravar o clique`);
  }
  throw new Error("conflito ao gravar o clique");
}

async function disparaKindle(env, id) {
  const r = await gh(env, "actions/workflows/kindle.yml/dispatches", {
    method: "POST",
    body: JSON.stringify({ ref: env.GITHUB_BRANCH, inputs: { id } }),
  });
  return r.status === 204;
}

// --- Telegram ---

function tg(env, metodo, corpo) {
  return fetch(`https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/${metodo}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(corpo),
  });
}

function responde(env, callbackId, texto) {
  return tg(env, "answerCallbackQuery", { callback_query_id: callbackId, text: texto });
}

function envia(env, texto) {
  return tg(env, "sendMessage", { chat_id: env.TELEGRAM_CHAT_ID, text: texto, disable_web_page_preview: true });
}

// --- base64 com UTF-8 (a API do GitHub usa base64; atob/btoa só lidam com Latin-1) ---

function deBase64(b64) {
  const bin = atob(b64.replace(/\n/g, ""));
  return new TextDecoder().decode(Uint8Array.from(bin, (c) => c.charCodeAt(0)));
}

function paraBase64(texto) {
  const bytes = new TextEncoder().encode(texto);
  let bin = "";
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}
