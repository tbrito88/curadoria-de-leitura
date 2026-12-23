# Configuração do envio ao Kindle

O botão 📲 dispara o workflow `kindle.yml`, que manda o texto por e-mail (Resend)
para o seu endereço do Kindle. Tudo vai em EPUB: papers são convertidos do PDF por OCR (equações como
imagens), com o PDF como reserva se a conversão falhar.
Feito uma vez. Nenhum segredo vai para o código.

## 1. Resend e domínio

1. Crie a conta em resend.com.
2. Em **Domains → Add domain**, cadastre `seudominio.com`.
3. Copie os registros DNS que o Resend mostrar (SPF e DKIM, às vezes MX de retorno)
   para o painel de DNS do domínio e espere o status virar **Verified**.
4. Em **API Keys → Create API key**, crie uma chave com permissão *Sending access*,
   restrita ao domínio. É o `RESEND_API_KEY`.

## 2. Amazon

1. Em amazon.com.br → **Conteúdo e dispositivos → Preferências → Configurações de
   documentos pessoais**, anote o seu e-mail `...@kindle.com`. É o `KINDLE_TO`.
2. Na mesma página, em **Lista de e-mails de documentos pessoais aprovados**,
   adicione `kindle@seudominio.com`. É o `KINDLE_FROM`.

## 3. Secrets do GitHub

```bash
gh secret set RESEND_API_KEY --repo SEU-USUARIO/curadoria-de-leitura
```

```bash
gh secret set KINDLE_FROM --repo SEU-USUARIO/curadoria-de-leitura --body "kindle@seudominio.com"
```

```bash
gh secret set KINDLE_TO --repo SEU-USUARIO/curadoria-de-leitura
```

O primeiro e o último pedem o valor no terminal, sem deixá-lo no histórico.

## 4. Testar

Toque 📲 num paper da lista (NBER ou BIS). Em um ou dois minutos o bot confirma
e o arquivo aparece no Kindle. Quando não há versão aberta (artigos de periódico,
ou o VoxEU, que bloqueia download automático com 403), o bot manda o link.
