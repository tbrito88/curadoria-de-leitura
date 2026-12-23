# Curadoria de leitura

![Curadoria de leitura](docs/capa.png)

Uma curadoria de leitura que roda sozinha. Toda segunda de manhã, um bot no
Telegram manda **5 textos de economia** escolhidos para você, com uma ficha de
cada um: tese, tema, dificuldade e por que ler agora. Um deles é um clássico de
laureado do Nobel. Com um toque, o texto vai para o seu **Kindle**, já convertido
para EPUB, com letra ajustável e notas de rodapé que abrem na parte de baixo da
tela.

Custa cerca de **US$ 0,03 por semana** em modelo de linguagem. O resto roda no
plano gratuito do GitHub Actions, da Cloudflare e do Resend.

O padrão é macro, política monetária e fiscal, mas tudo o que define o leitor,
o escopo e as fontes está em um arquivo só, [`perfil.toml`](perfil.toml).
Dá para transformar em curadoria de finanças, energia, saúde pública ou o tema
que você quiser.

## Como funciona

```mermaid
flowchart LR
    A[RSS: NBER, BIS, Fed,<br/>Liberty Street, VoxEU] --> B[Triagem<br/>modelo barato]
    N[Cânone Nobel<br/>68 textos] --> D
    B --> C[Fichas<br/>tese, tema, dificuldade]
    C --> D[Ranking<br/>modelo melhor]
    D --> E[Telegram<br/>📖 📲 🔖 ⏭]
    E -- 📲 --> F[PDF → EPUB<br/>verificação de qualidade]
    F --> G[Kindle<br/>via Resend]
    E -- cliques --> H[Cloudflare Worker<br/>grava no repositório]
```

1. **Coleta.** Toda segunda, os RSS das fontes trazem o que saiu na semana
   (60 a 90 textos).
2. **Triagem.** Um modelo barato (Claude Haiku, pela OpenRouter) lê título,
   autores e resumo e decide o que está no escopo, com nota de 0 a 10.
3. **Fichas.** Os finalistas ganham uma ficha curta em português. O prompt proíbe
   inventar resultado: a ficha sai só do resumo e dos metadados.
4. **Ranking.** Um modelo melhor (Claude Sonnet) escolhe os 5 da semana, com
   variedade de tema e dificuldade, e escreve o "por que ler agora".
5. **Telegram.** A lista chega com quatro botões por texto:
   📖 escolher, 📲 enviar ao Kindle, 🔖 depois e ⏭ pular.
6. **Kindle.** O 📲 baixa o PDF, converte para EPUB e confere a qualidade
   antes de enviar: parágrafos, sumário, equações, notas de rodapé e cobertura
   do texto. Se a conversão não passar, vai o PDF original.

O repositório guarda a memória: o que já foi visto, as fichas e os seus cliques
ficam em `state/`, então nada se repete e o "🔖 depois" volta nas semanas
seguintes.

## O que tem de interessante por dentro

- **Conversão PDF → EPUB com verificação.** Paper acadêmico é difícil de
  converter: duas colunas, equações, notas de rodapé, cabeçalho em toda página.
  O caminho grátis (`pymupdf4llm`) resolve a maioria. Os papers com muita
  matemática vão por OCR (Mistral, cerca de US$ 0,10 por paper). As equações
  viram imagens que acompanham o tamanho da letra, e as notas viram notas de
  e-book de verdade. Antes de enviar, o arquivo passa por uma bateria de
  checagens ([`curadoria/epub.py`](curadoria/epub.py)).
- **Cânone Nobel conferido à mão.** 68 textos de 19 prêmios, cada título
  conferido no *Scientific Background* do comitê do Nobel
  ([`data/canone_nobel.json`](data/canone_nobel.json)). A rotação alterna os
  autores e prefere os que têm versão aberta.
- **Barato por desenho.** Modelo barato no volume, modelo bom só nos finalistas.
  Uma lista custa cerca de US$ 0,03.
- **Sem servidor.** GitHub Actions roda a lista e o envio; um Cloudflare Worker
  recebe os cliques e dispara a lista no horário (o cron do Actions chega a
  atrasar horas).

## Para usar a sua

Você vai precisar de uma conta no GitHub, na [OpenRouter](https://openrouter.ai)
(com alguns dólares de crédito), um bot do Telegram e, para o Kindle, uma conta
no [Resend](https://resend.com) com um domínio seu. Uns 40 minutos no total.

1. **Use este repositório como modelo** (botão *Use this template*) ou faça um
   fork. Deixe o seu repositório **privado**: ele vai guardar o seu histórico de
   leitura em `state/`.
2. **Personalize o [`perfil.toml`](perfil.toml)**: quem é o leitor, o escopo, as
   fontes, quantos textos por semana. Veja o
   [guia de personalização](docs/personalizar.md).
3. **Configure os segredos** no GitHub (*Settings → Secrets and variables →
   Actions*): `OPENROUTER_API_KEY`, `TELEGRAM_BOT_TOKEN` e `TELEGRAM_CHAT_ID`.
4. **Ligue o bot e o Worker** seguindo
   [docs/configuracao-telegram.md](docs/configuracao-telegram.md). Troque
   `GITHUB_REPO` em [`worker/wrangler.toml`](worker/wrangler.toml) pelo seu
   repositório.
5. **(Opcional) Ligue o Kindle** seguindo
   [docs/configuracao-kindle.md](docs/configuracao-kindle.md).
6. **Rode a primeira lista** em *Actions → Lista semanal da curadoria → Run
   workflow*. Depois disso, ela sai sozinha toda segunda às 07:00 (Brasília).

Para testar no seu computador, sem enviar nada:

```bash
pip install -r requirements.txt
```

```bash
python -m curadoria.semanal --dry-run
```

A lista sai em `data/output/`. Os testes rodam sem rede e sem chave:

```bash
python -m unittest discover tests
```

## Estrutura

| Arquivo | O que faz |
|---|---|
| `perfil.toml` | leitor, escopo, fontes, tamanho da lista e modelos |
| `curadoria/fontes.py` | coleta dos RSS |
| `curadoria/fichas.py` | triagem, fichas e ranking (OpenRouter) |
| `curadoria/semanal.py` | monta a lista da semana e envia |
| `curadoria/estado.py` | memória do que já foi visto, das fichas e dos status |
| `curadoria/telegram.py` | mensagens e botões da lista |
| `curadoria/kindle.py` | acha o PDF, gera o EPUB e envia ao Kindle |
| `curadoria/epub.py` | conversão PDF → EPUB e verificação de qualidade |
| `curadoria/build_canone.py` | monta o cânone Nobel a partir do `seed` |
| `worker/` | Cloudflare Worker: cliques do Telegram e horário da lista |
| `.github/workflows/` | lista semanal e envio ao Kindle |

## Segredos

Nenhum segredo fica no código. No GitHub, eles ficam em *Repository secrets*; no
Worker, em `wrangler secret put`. O bot só responde ao seu chat.

## Licença

[MIT](LICENSE). Use, adapte e compartilhe.
