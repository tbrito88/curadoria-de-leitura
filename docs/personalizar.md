# Guia de personalização

Tudo o que define a sua curadoria está em [`perfil.toml`](../perfil.toml). Mude
o arquivo, faça o commit, e a próxima lista já sai do seu jeito.

## 1. Quem lê

```toml
[leitor]
descricao = "uma analista de crédito que acompanha bancos médios no Brasil"
interesse = "quem acompanha risco de crédito e regulação bancária"
```

`descricao` entra no ranking, que escreve o "por que ler agora". `interesse` é o
critério da nota de 0 a 10 na triagem.

## 2. O escopo

```toml
[escopo]
texto = """Regulação bancária, risco de crédito, estabilidade financeira e
política macroprudencial. Fora: macro pura sem ligação com bancos, mercado de ações."""
jel = ["G2", "E5"]
```

Seja específico no que fica **fora**: é isso que mais melhora a triagem. Os
códigos [JEL](https://www.aeaweb.org/econlit/jelCodes.php) só reforçam a nota
dos papers do BIS, que trazem o código; deixe a lista vazia se não fizer sentido
no seu tema.

## 3. As fontes

Qualquer RSS serve. Para tirar uma fonte, apague o bloco; para incluir, copie um:

```toml
[[fontes]]
nome = "Blog do BCE"
url = "https://www.ecb.europa.eu/rss/blog.html"
tipo = "post"
html = true
```

Use `html = true` quando o texto é a própria página (post, coluna, discurso). Sem
isso, o envio ao Kindle procura um PDF na página.

Para conferir se o feed responde:

```bash
python -c "import feedparser; print(len(feedparser.parse('URL_DO_FEED').entries))"
```

## 4. O tamanho da lista

```toml
[lista]
textos_por_semana = 5
nobel_por_semana = 1
depois_por_semana = 3
```

`nobel_por_semana = 0` desliga os clássicos. Para outro tema, você pode montar o
seu próprio cânone: o formato está em `data/canone_nobel.json`, e o
`curadoria/build_canone.py` mostra como ele foi gerado a partir de uma lista
curta (`data/canone_nobel_seed.json`) e do OpenAlex.

## 5. Os modelos

```toml
[modelos]
triagem = "anthropic/claude-haiku-5.5"
ficha = "anthropic/claude-haiku-5.5"
ranking = "anthropic/claude-sonnet-5.5"
```

Qualquer modelo do catálogo da [OpenRouter](https://openrouter.ai/models) serve.
A regra que mantém o custo baixo: modelo barato na triagem e nas fichas, que são
muitas chamadas simples; modelo melhor só no ranking, que é uma chamada com
julgamento.

## 6. O horário

A lista sai segunda às 10:00 UTC (07:00 em Brasília). Para mudar, edite `crons`
em [`worker/wrangler.toml`](../worker/wrangler.toml) e publique o Worker de novo
(`npx wrangler deploy`).

## 7. O idioma

As fichas saem em português do Brasil. Para outro idioma, troque o "em português
do Brasil" e o "em português" nos prompts de `curadoria/fichas.py`.
