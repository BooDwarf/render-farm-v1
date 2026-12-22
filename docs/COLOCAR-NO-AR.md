# Colocar o site no ar

O visitante envia o `.blend`, paga por Pix e a GPU do Modal renderiza. O dinheiro entra na sua conta do Mercado
Pago. O Modal cobra separado, no seu cartão. Faça na ordem abaixo e use primeiro as **credenciais de teste** do
Mercado Pago.

Guarde os valores num gerenciador de senhas. Nunca coloque nenhum deles no repositório, que é público.

## 1. Modal (a GPU)

1. Crie a conta em [modal.com](https://modal.com). Ele pede um cartão.
2. Em **Settings > Usage and billing**, defina o orçamento do workspace em **US$ 30**. É o valor do crédito grátis
   mensal, então nada é cobrado no cartão.
3. Em **Settings > API Tokens**, crie um token. Guarde o ID e o secret.
4. No GitHub do repositório: **Settings > Secrets and variables > Actions**, crie `MODAL_TOKEN_ID` e
   `MODAL_TOKEN_SECRET`.
5. Depois do merge, abra **Actions > Deploy render worker > Run workflow**. A primeira vez demora, porque baixa o
   Blender.

## 2. Neon (o banco)

1. Crie um projeto em [neon.tech](https://neon.tech).
2. Copie a *connection string*. É o valor de `DATABASE_URL`.

## 3. Cloudflare R2 (os arquivos)

1. Em [dash.cloudflare.com](https://dash.cloudflare.com), abra **R2** e crie um bucket privado. Pede um cartão e
   tem uma faixa grátis.
2. Crie um **API token** do R2 com leitura e escrita só nesse bucket. Você recebe `R2_ACCESS_KEY_ID` e
   `R2_SECRET_ACCESS_KEY`. O `R2_ACCOUNT_ID` aparece na mesma página, e `R2_BUCKET_NAME` é o nome do bucket.
3. Depois do passo 4, volte no bucket e cole em **Settings > CORS policy**, trocando o endereço pelo seu:

```json
[
  {
    "AllowedOrigins": ["https://SEU-SITE.onrender.com"],
    "AllowedMethods": ["GET", "PUT", "HEAD"],
    "AllowedHeaders": ["Content-Type"],
    "ExposeHeaders": ["ETag"],
    "MaxAgeSeconds": 3600
  }
]
```

## 4. Render (o site)

1. Crie a conta em [render.com](https://render.com) e conecte o GitHub.
2. **New > Blueprint**, escolha o repositório e preencha o que ele pedir com os valores acima. Para o Mercado Pago,
   veja o passo 5. O `MERCADOPAGO_WEBHOOK_SECRET` só existe depois de criar o webhook, então coloque um valor
   qualquer e troque em seguida.
3. Anote o endereço do site.

## 5. Mercado Pago (o Pix)

1. Em [Suas integrações](https://www.mercadopago.com.br/developers/panel/app), crie uma aplicação.
2. Copie o **Access Token de teste**. É o valor de `MERCADOPAGO_ACCESS_TOKEN`.
3. Em **Webhooks**, cadastre `https://SEU-SITE.onrender.com/api/v1/webhooks/mercadopago` para o evento de
   pagamentos. Copie a assinatura secreta para `MERCADOPAGO_WEBHOOK_SECRET` no Render.

## 6. Testar

1. Envie um `.blend` pequeno pelo site e acompanhe até a prévia.
2. Gere o Pix com as credenciais de teste e confira se o pedido aparece no painel do Mercado Pago.
3. Para o teste completo com dinheiro, troque para o Access Token de produção, faça um pedido pequeno (R$ 4,90) e
   baixe o `.zip`. Só divulgue o site depois que esse pedido terminar.

## O que saber antes de divulgar

- **Você é o vendedor.** Quem paga é seu cliente. Responda reclamações, confira estornos no Mercado Pago e veja as
  regras de imposto que se aplicam a você.
- **Prévias custam antes do pagamento.** Há limites por visitante e por dia, em `render.yaml`.
- **Quando o orçamento do mês está quase no fim,** o site para de aceitar pagamentos
  (`RENDER_MONTHLY_BUDGET_USD`). A conta é uma estimativa. Se aumentar o orçamento no Modal, aumente essa variável
  junto. Se um pedido pago não puder ser renderizado, o valor é estornado.
- **O plano grátis do Render dorme** após 15 minutos sem visitas. A primeira visita demora cerca de um minuto, e um
  estorno automático pode esperar até o site acordar.
- **Sem e-mail,** o cliente acessa o pedido pelo link. Contas e créditos ficam escondidos até configurar um
  provedor de e-mail.
- **Arquivos de até 250 MB e 300 quadros,** ajustáveis em `render.yaml`.
