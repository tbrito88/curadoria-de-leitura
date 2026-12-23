# Configuração do Telegram e do Worker

Passo a passo para ligar o bot da curadoria. Feito uma vez. Nenhum segredo vai
para o código: tudo fica nos Secrets do GitHub e nos segredos do Cloudflare.

## 1. Criar o bot

Use um bot só para a curadoria. O webhook captura todas as mensagens do bot, então
dividir o bot com outro projeto confundiria os comandos.

1. No Telegram, abra o **@BotFather** e mande `/newbot`.
2. Escolha um nome (ex.: "Curadoria Econômica") e um usuário terminado em `bot`.
3. Guarde o **token** que ele devolve. É o `TELEGRAM_BOT_TOKEN`.

## 2. Descobrir o seu chat id

Faça isto **antes** do passo 6: depois que o webhook é ligado, o `getUpdates` para
de funcionar.

1. Abra a conversa com o bot novo e mande `/start`.
2. No navegador, abra `https://api.telegram.org/bot<TOKEN>/getUpdates`,
   trocando `<TOKEN>` pelo token.
3. Procure `"chat":{"id": ...}`. Esse número é o `TELEGRAM_CHAT_ID`.

O bot só responde a esse chat. Mensagens de qualquer outra pessoa são ignoradas.

## 3. Token do GitHub para o Worker

O Worker grava os cliques em `state/cliques.json` e dispara o envio ao Kindle.

1. GitHub → *Settings* → *Developer settings* → *Personal access tokens* →
   *Fine-grained tokens* → *Generate new token*.
2. *Repository access*: **Only select repositories** → `curadoria-economica`.
3. *Permissions* → *Repository permissions*:
   - **Contents**: Read and write
   - **Actions**: Read and write
4. Defina uma validade (ex.: 1 ano) e guarde o token. É o `GITHUB_TOKEN` do Worker.

## 4. Segredo do webhook

Uma senha aleatória que só o Telegram e o Worker conhecem. Gere com:

```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

Guarde o resultado. É o `WEBHOOK_SECRET`.

## 5. Publicar o Worker no Cloudflare

Precisa de uma conta gratuita no Cloudflare e do Node.js instalado.

```bash
cd worker
```

```bash
npx wrangler login
```

```bash
npx wrangler deploy
```

O `deploy` mostra o endereço do Worker, algo como
`https://curadoria-economica-bot.<sua-conta>.workers.dev`. Agora cadastre os
quatro segredos (cada comando pede o valor):

```bash
npx wrangler secret put TELEGRAM_BOT_TOKEN
```

```bash
npx wrangler secret put TELEGRAM_CHAT_ID
```

```bash
npx wrangler secret put WEBHOOK_SECRET
```

```bash
npx wrangler secret put GITHUB_TOKEN
```

## 6. Ligar o webhook

Troque `<TOKEN>`, `<URL_DO_WORKER>` e `<WEBHOOK_SECRET>`:

```bash
curl -s "https://api.telegram.org/bot<TOKEN>/setWebhook" -d "url=<URL_DO_WORKER>" -d "secret_token=<WEBHOOK_SECRET>" -d "allowed_updates=[\"message\",\"callback_query\"]"
```

A resposta deve ter `"ok":true`. Mande `/start` para o bot: ele responde com a
lista de comandos.

## 7. Secrets do repositório

GitHub → `curadoria-economica` → *Settings* → *Secrets and variables* →
*Actions* → *New repository secret*:

| Secret | Valor |
|---|---|
| `TELEGRAM_BOT_TOKEN` | token do passo 1 |
| `TELEGRAM_CHAT_ID` | número do passo 2 |
| `OPENROUTER_API_KEY` | sua chave da OpenRouter (com limite de gasto) |

## 8. Primeira lista

Com as três variáveis no ambiente, rode no terminal (PowerShell):

```bash
$env:OPENROUTER_API_KEY = "sk-or-..."; $env:TELEGRAM_BOT_TOKEN = "..."; $env:TELEGRAM_CHAT_ID = "..."
```

```bash
python -m curadoria.semanal
```

A lista chega no Telegram. Para os botões funcionarem, `state/lista_atual.json`
precisa estar no GitHub, porque o Worker lê esse arquivo de lá:

```bash
git add state && git commit -m "Primeira lista" && git push
```

Depois, o Worker dispara a lista sozinho toda segunda (Cron Trigger em `worker/wrangler.toml`).

## Como funciona

| Você faz | O que acontece |
|---|---|
| 📖 | status `escolhido` |
| 📲 | status `escolhido` e dispara `kindle.yml` (sem o Kindle configurado, o bot avisa) |
| 🔖 | status `depois` |
| ⏭ | status `descartado` |
| `/lido 3` | item 3 da lista atual vira `lido` |
| `/lista` | mostra a lista atual |

Cada clique é gravado em `state/cliques.json` com um commit `[skip ci]`. O
workflow semanal aplica esses cliques ao estado antes de montar a lista nova.
Botões de uma lista antiga respondem que ela já foi substituída.
