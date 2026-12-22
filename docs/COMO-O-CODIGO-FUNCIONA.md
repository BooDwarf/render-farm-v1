# Como o código funciona

Este guia segue um pedido do clique até o download. Abra cada arquivo citado enquanto lê. Na primeira vez, leia só
as funções citadas e ignore o resto.

## As quatro partes

| Pasta | O que é |
| --- | --- |
| `frontend/` | O site. Só mostra telas e chama a API. |
| `backend/app/` | A API. Decide tudo: estados, preços, pagamentos. |
| `backend/worker/` | O programa que roda o Blender. Fica em outra máquina e não conhece o banco. |
| `blender-addon/` | Um botão dentro do Blender que faz o mesmo que a tela de envio. |

Dentro de `backend/app/`, cada pedido HTTP passa por três camadas:

1. `api/routes/` recebe a requisição, confere quem está chamando e devolve JSON.
2. `services/` tem as regras do negócio. É onde vale a pena gastar tempo.
3. `db/repositories.py` faz as consultas ao banco. As tabelas estão em `db/models.py`.

A pasta `providers/` guarda as peças trocáveis. O pagamento, por exemplo, tem uma classe base e duas versões:
Mercado Pago e simulador. As regras usam a base e não sabem qual das duas está ligada. Quem escolhe é
`providers/factory.py`, a partir das variáveis de ambiente lidas em `core/config.py`.

## Um pedido, passo a passo

O pedido é uma linha da tabela `render_jobs`, e a coluna `status` diz em que etapa ele está. As mudanças permitidas
estão em `services/state_machine.py`. Leia esse arquivo primeiro, porque ele é curto e resume o sistema.

| Etapa | Status depois | Onde está |
| --- | --- | --- |
| 1. Criar o pedido e receber um link de envio | `CREATED` | `JobService.create_job` |
| 2. O navegador envia o arquivo direto para o armazenamento | `UPLOADED` | `JobService.confirm_upload` |
| 3. O Blender abre a cena e lista os problemas | `INSPECTED` ou `REJECTED` | `JobService.inspect_job` |
| 4. O worker renderiza a prévia | `PREVIEWING` | `JobService.start_preview` |
| 5. O tempo medido vira preço | `AWAITING_PAYMENT` | `calculate_price_quote`, em `pricing_service.py` |
| 6. O pagamento é confirmado | `PAID` | `PaymentService._confirm_payment_and_dispatch` |
| 7. O worker renderiza o resto | `QUEUED`, `RENDERING`, `PACKAGING` | `JobService.dispatch_full_render` |
| 8. O `.zip` fica pronto | `DONE` | `JobService.handle_worker_complete_callback` |
| 9. O prazo acaba e os arquivos são apagados | `EXPIRED` | `CleanupService.cleanup_expired_jobs` |

No site, a página `frontend/src/pages/JobPage.tsx` pergunta à API de tempos em tempos qual é o status e escolhe a
tela correspondente.

## As cinco ideias que explicam as partes difíceis

### 1. O arquivo não passa pela API

A API entrega um link assinado e temporário, e o navegador envia o `.blend` direto para o armazenamento. Assim, um
arquivo de 1 GB não ocupa o servidor. O worker também recebe só links temporários.

**Onde:** `providers/storage/`. **Por quê:** [ADR 0001](adr/0001-presigned-urls-and-worker-isolation.md).

### 2. Um .blend pode conter código

Quem envia o arquivo é um desconhecido, e o Blender roda Python. Por isso o worker fica isolado, sem senha do
banco nem chave de pagamento. Se alguém tomar o controle dele, não há o que roubar.

**Onde:** `worker/render_worker.py`, que nunca importa `app`.

### 3. A mesma notícia pode chegar duas vezes

O Mercado Pago pode avisar duas vezes sobre o mesmo pagamento, e o site pode perguntar ao mesmo tempo. Para o
render não começar em dobro, a mudança para `PAID` é um `UPDATE` com a condição "somente se ainda estiver
`AWAITING_PAYMENT`". O banco garante que só um dos dois consegue. O nome disso é idempotência.

**Onde:** `_confirm_payment_and_dispatch`. **Teste:** `tests/test_payment_idempotency.py`.

### 4. O saldo é um extrato

O saldo de créditos nunca muda sozinho. Toda mudança grava uma linha nova em `credit_ledger_entries`, na mesma
transação, com uma chave única. Um estorno repetido tenta gravar a mesma chave, e o banco recusa.

**Onde:** `CreditService._apply_ledger_entry_in_tx`. **Teste:** `tests/test_frente_c_credits_and_ledger.py`.

### 5. Tudo pode falhar no meio

O servidor pode cair logo depois do pagamento e antes do render. Uma rotina periódica procura pedidos parados e
resolve cada um: tenta de novo ou devolve o dinheiro. Um pedido com problema não impede os outros de serem
resolvidos.

**Onde:** `services/reconcile_service.py`. **Teste:** `tests/test_money_safety.py`.

## No site de verdade

Com `APP_ENV=production` (veja `render.yaml`), a inspeção e o render rodam no Modal (`worker/modal_app.py`), os
arquivos ficam no R2 e o Pix passa pelo Mercado Pago. Antes de gerar uma prévia ou uma cobrança,
`services/render_budget.py` estima quanto do orçamento de GPU do mês já foi comprometido. Se não couber, o site
recusa antes de receber o dinheiro.

## O que muda na demonstração

Com `APP_ENV=demo`, três peças de `providers/` são trocadas: o Pix vira simulador, os e-mails são desligados e o
render usa `providers/render/replay.py`. Esse último roda o worker verdadeiro, mas, no lugar de chamar o Blender,
copia um quadro que o Blender já renderizou. As cenas estão em `backend/demo/scenes`, e
`backend/demo/build_samples.py` é o script que criou todas elas.

`Settings._validate_demo`, em `core/config.py`, impede o servidor de ligar se a demonstração estiver configurada com
pagamento ou e-mail de verdade.

## Um roteiro para estudar

1. Rode a demonstração e faça um pedido com a aba Rede do navegador aberta. Relacione cada chamada com a tabela
   acima.
2. Leia `state_machine.py` e `pricing_service.py`. São curtos e não dependem de quase nada.
3. Leia `tests/test_money_safety.py`. Cada teste conta uma história que já foi um erro neste projeto.
4. Quebre algo de propósito: tire a condição `status == AWAITING_PAYMENT` do `UPDATE` da ideia 3, rode os testes e
   veja quais falham.
5. Faça uma mudança pequena do começo ao fim, como mostrar a data de criação no resumo do pedido.

## Perguntas prováveis em uma entrevista

**O que acontece se o pagamento for confirmado e o render falhar?**
O pedido vai para `FAILED` e a rotina de reconciliação devolve o valor. A chave única impede devolver duas vezes.

**Por que não usar uma fila, como RabbitMQ ou Celery?**
O volume é pequeno, e o estado já precisa estar no banco. Uma rotina que consulta o banco dá a mesma garantia com
uma peça a menos para manter. Com muitos pedidos por minuto, a fila passaria a valer a pena.

**Como você sabe que o preço cobre o custo?**
O tempo é medido na própria cena, com margem, e o worker para quando atinge o teto de tempo do pedido. O prejuízo
máximo de cada pedido é conhecido antes de ele começar.

**Qual é a maior limitação hoje?**
Cada pedido usa uma GPU só, então animações longas demoram. O próximo passo seria dividir os quadros entre várias
máquinas.
