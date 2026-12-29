# Revisão técnica — render-farm-v1

Revisão de código do backend e do worker, feita em 05/12/2026. Leitura estática: nada foi executado em produção. O frontend, a migração do banco e os ADRs 0002 e 0003 não foram lidos a fundo.

## 1. Resumo

A arquitetura é boa para um projeto gerado com IA: upload direto por URL assinada, worker sem acesso a banco ou chaves, máquina de estados rígida, webhook Pix idempotente com polling de fallback. O problema está nas bordas: há caminhos em que o cliente paga e não recebe nada, caminhos em que você perde dinheiro, e configurações padrão que falham aberto.

## 2. Como o projeto funciona

1. O cliente cria um job e recebe uma URL assinada para enviar o .blend direto ao R2.
2. A API confirma o upload (tamanho e assinatura do arquivo) e inspeciona o .blend com o Blender (motor Cycles, câmera, texturas empacotadas, intervalo de frames).
3. Um worker na GPU renderiza 1 a 3 frames de teste com marca d'água. O tempo medido define o preço.
4. O cliente paga por Pix (Mercado Pago). O webhook, ou o polling a cada 15s, marca o job como pago e dispara o render completo.
5. O worker renderiza os frames restantes (reaproveitando os de teste), monta um zip e sobe para o R2.
6. O cliente baixa o zip. Em 24h tudo é apagado.

Imagem única e animação funcionam. A imagem única é tratada como um job de 1 frame (a prévia dela é feita a 25% da resolução).

## 3. Achados críticos

**C1. Cliente paga e não recebe, sem reembolso.** Não existe código que inicie reembolso. Casos: (a) se o despacho para o provedor falha depois de PAID, o job vira FAILED (job\_service.dispatch\_full\_render); (b) se o servidor cai entre o commit de PAID e o despacho, o job fica preso em PAID para sempre; (c) no PAUSED\_BUDGET\_CAP o worker não monta o zip e nenhuma rota entrega os frames prontos; (d) se o webhook chega antes do Payment ser salvo, o evento é marcado como consumido e só o polling com a aba aberta recupera; (e) Pix pago depois do job expirar é aceito pelo gateway mas ignorado. Correção: reconciliador periódico (reenviar PAID parados, sincronizar pagamentos pendentes, marcar travados como FAILED e reembolsar), reembolso automático via API do gateway, entrega de zip parcial no teto de orçamento.

**C2. Preço subestimado.** O worker roda um processo novo do Blender por frame. O preço usa só o tempo puro do Cycles (sem startup, carga do arquivo, BVH, upload) mais 25s fixos no total, mas o teto de orçamento (1,35x) conta o tempo real. Exemplo ilustrativo: frames de 10s com 5s de overhead estouram o teto a partir de 22 frames, e o cliente recebe render incompleto. Correção: medir o overhead real no preview (tempo total menos tempo puro) e somar por frame no orçamento.

**C3. A limpeza de 24h apaga job pago.** cleanup\_service lista todo job com expires\_at vencido, de qualquer status, e o prazo conta da criação. Um job pago na hora 23 pode ter o .blend apagado durante o render, e o zip some logo depois de pronto. Correção: não limpar estados ativos, renovar o prazo ao pagar e ao concluir, e apagar por prefixo jobs/{id}/ (hoje só apaga chaves registradas no banco, deixando órfãos).

**C4. A inspeção roda o Blender dentro do servidor da API.** inspection\_service usa subprocess.Popen sem sanitizar o ambiente, então o Blender herda DATABASE\_URL, SECRET\_KEY, MERCADOPAGO\_ACCESS\_TOKEN etc., sem limite de memória e sem limite de concorrência. Um arquivo zstd que expande muito (bomba de descompressão) pode derrubar a API. Correção mínima aplicada: ambiente sanitizado, limite de memória (POSIX), semáforo de concorrência. Correção ideal: rodar a inspeção em um worker isolado (ver seção 8).

**C5. Sem limite de frames, resolução ou amostras.** Um .blend com intervalo de 1 milhão de frames faz start\_preview criar 1 milhão de linhas no banco e o payload do worker carregar URLs assinadas demais. Correção: limites configuráveis rejeitados na inspeção.

**C6. Padrões que falham aberto.** Sem variáveis de ambiente o app sobe com app\_env=development (rate limit desligado), pagamento mock, storage local e segredos padrão. Correção: validação de inicialização que recusa subir em produção/staging com configuração insegura, e default seguro.

**C7. Rate limit burlável.** O IP vem do X-Forwarded-For (o cliente forja) e o e-mail é livre; criar jobs não tem limite nenhum. Um preview custa no máximo cerca de R$0,23 com os valores do .env (180s a US$0,80/h, dólar a 5,80), então é incômodo e não catástrofe, mas escala. Correção: confiar no cabeçalho só com proxy configurado, limite de criação de jobs por IP, captcha (Turnstile) no frontend.

**C8. Tempo e tamanho.** (a) As URLs assinadas do worker duram 1h (presigned\_url\_expires\_seconds), então render maior que isso falha no upload final; (b) o timeout do Modal é fixo em 3600s, e job com orçamento maior nunca termina e fica preso em RENDERING; (c) o upload simples do R2/S3 tem teto de 5 GB, então zip grande de EXR falha; (d) nada rejeita job cujo orçamento excede o tempo máximo do provedor. Correção: TTL das URLs = orçamento + folga, rejeitar orçamento acima do máximo do provedor, limitar o tamanho do zip.

## 4. Achados médios

- **M1. Worker não confiável.** Os callbacks aceitam qualquer r2\_clean\_key/r2\_watermarked\_key sem validar o prefixo jobs/{id}/, e a API gera URL de download para essa chave: um worker comprometido leria arquivo de outro job. Também aceita frame\_number arbitrário e valores inf/nan no tempo (o job trava em PREVIEWING).
- **M2. Sem retry no worker.** \_post\_callback e \_upload\_file não repetem. Se a API estiver acordando de cold start (planos gratuitos), o render inteiro falha. \_upload\_file lê o arquivo todo na RAM.
- **M3. Fallback para CPU na GPU.** Falha de VRAM cai para CPU (muito mais lenta) e queima o orçamento em tarifa de GPU.
- **M4. Um frame com erro derruba o job inteiro**, sem tentar de novo.
- **M5. Corridas.** Só o pagamento usa UPDATE condicional. inspect, preview e dispatch podem executar duas vezes com dois cliques simultâneos. get\_for\_update existe e nunca é usado.
- **M6. Pix.** A chave de idempotência (pix-{job}-{preço}) não muda depois que a cobrança expira, então o gateway devolve a mesma cobrança cancelada e o insert viola a unicidade de external\_payment\_id. A cobrança também não define date\_of\_expiration.
- **M7. Tarifa única de GPU.** provider\_hourly\_usd não depende do provedor nem da GPU (L4 x L40S), então trocar de GPU vende abaixo do custo.
- **M8. Upload.** A URL assinada de PUT assina só o ContentType, não o tamanho. confirm\_upload só confere o tamanho depois, e só se for chamado.
- **M9. Cadeia de suprimento.** O Blender é baixado no build da imagem sem conferir checksum.
- **M10. docker-compose.** O Postgres expõe a porta 5432 em todas as interfaces com senha padrão.
- **M11. Webhook.** Não há tolerância de timestamp na assinatura, e o id do pagamento vem do corpo (não assinado) enquanto a assinatura cobre o data.id da query.
- **M12. Token na URL.** O link compartilhável usa ?token=, que fica em histórico e logs. Prefira cabeçalho (já suportado) e links curtos de expiração.

## 5. O que já está bom

- URLs assinadas e worker sem credenciais (ADR 0001), com teste AST que proíbe imports do app.
- --disable-autoexec e --factory-startup em toda chamada do Blender.
- Webhook com assinatura HMAC, tabela de eventos única, verificação do status direto no gateway e UPDATE condicional contra despacho duplo.
- Máquina de estados que rejeita transição inválida.
- Tokens de acesso com hash SHA-256 e comparação em tempo constante; tokens de callback por job com expiração.
- Testes cobrindo validador, parser, preço, pagamento e limpeza.

## 6. Rapidez e custo

- **Paralelismo.** Com 1 GPU por job, 250 frames de 60s levam mais de 4h. Dividir em N containers custa o mesmo em GPU-segundos e termina N vezes mais rápido (mais o overhead de cada container).
- **Um Blender por faixa de frames** (--render-anim com início e fim) em vez de um por frame elimina o overhead repetido.
- **Inspeção em CPU barato** em vez de dentro da API.
- Confira as tarifas atuais do provedor na página de preços dele; elas não foram verificadas nesta revisão.

## 7. Créditos (design recomendado)

- Pix e cartão apenas compram crédito. Um único fluxo de pagamento.
- Livro-razão que só recebe lançamentos novos (compra, reserva, cobrança, estorno), nunca uma coluna de saldo editável.
- Ao iniciar o job, reserve o orçamento máximo. No fim, cobre o custo real e devolva a sobra.
- Trava de linha no banco ao reservar e chave de idempotência em toda compra.
- Cartão traz risco de chargeback: o cliente gasta o crédito e contesta depois. Considere lançar com Pix e adicionar cartão na fase 2, com checkout hospedado.
- Regras de consumidor (direito de arrependimento de 7 dias, validade de crédito, reembolso de saldo) devem ser confirmadas com um profissional. Esta revisão não é aconselhamento jurídico nem contábil.

## 8. Outros provedores além do Modal

Já existe a interface RenderProvider e uma factory, e o worker se comunica só por HTTP (callbacks e URLs assinadas), o que é a parte difícil de trocar e está certa. O acoplamento ao Modal está em: modal\_app.py (imagem e função), o Literal local|modal da configuração, a tarifa única de GPU, a inspeção que não passa por provedor, e a falta de consulta de status e cancelamento. O plano é: capacidades por provedor (tempo máximo, tarifa), registro de provedores, interface de status/cancelamento, uma imagem Docker do worker neutra com servidor HTTP autenticado, um provedor HTTP genérico, e a inspeção também atrás de uma interface.

## 9. Comparação com outros projetos

O Cloud-Blender-Render é um container que o próprio usuário aluga numa GPU (Runpod, vast.ai), sem cobrança, filas ou pagamento. O seu é o modelo intermediário, mais difícil, e os achados acima são o preço disso. BlendLink e Renderacre (encontrados em busca) são agentes para fazenda privada, sem conta ou cobrança.

## 10. Ordem de correção

1. Validação de configuração, limites de frames e resolução, ambiente do Blender sanitizado.
2. Reconciliador, reembolso automático, zip parcial no teto de orçamento.
3. Preço com overhead medido, retenção por status, URLs assinadas com TTL correto.
4. Rate limit confiável, validação de callbacks do worker, retry no worker.
5. Provedores neutros, inspeção remota.
6. Créditos.

## 11. Limites desta revisão

Não rodei o sistema ponta a ponta, não testei contra o Mercado Pago, o Modal nem o R2 reais, e não verifiquei preços de nenhum provedor. As correções entregues em seguida são testadas com os testes unitários do projeto, não em produção.
