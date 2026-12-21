# DESIGN-V3.md — layout desktop de verdade, logo, personalidade e mobile

Leia junto com DESIGN.md e DESIGN-FIX.md. Este arquivo SOBRESCREVE o que o DESIGN-FIX.md definiu para `.topbar`, `.footer`, `.main` e o layout de página. Todo o resto (botões, inputs, tabela, progress, mensagens, tokens) continua valendo.

A direção visual está aprovada: manter paleta, tipografia e tom. O que muda agora:

1. Sem faixas pretas em cima e embaixo. Header e footer passam a ser CLAROS.
2. O desktop usa a largura toda: coluna principal + coluna lateral (aside) de 360px. Acabou o "cartão de celular no meio da tela".
3. Logo próprio, nunca o da Blender (marca registrada). Ver seção 1.
4. Detalhes de personalidade discretos (seção 4). Nada de poluição.
5. Mais respiro na área de preço.
6. Versão mobile pensada de verdade (seção 7), não apenas o desktop espremido.

## Regras que continuam proibidas
Gradientes visíveis, brilhos, sombras coloridas, card dentro de card, ícone em quadrado colorido, pills, emoji, jargão técnico. Única exceção: o `mask-image` com degradê da grade de fundo (seção 4), que é invisível como degradê e só faz a grade sumir suavemente.

## 1. Logo (SVG próprio) e wordmark

Salve como `src/assets/logo-mark.svg` e use também como favicon. NÃO use o logo da Blender, nem círculo com órbita, nem nada que lembre o logo deles.

```svg
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32" width="28" height="28" aria-hidden="true">
  <polygon points="16,3 28,10 16,17 4,10" fill="#1C1B19"/>
  <polygon points="4,10 16,17 16,29 4,22" fill="#6B665F"/>
  <polygon points="28,10 16,17 16,29 28,22" fill="#B8500E"/>
</svg>
```

Wordmark: marca + "Render" em `--text` peso 600 + "Farm" em `--accent` peso 600, 18px, letter-spacing -0.01em. Gap de 10px entre marca e texto.

## 2. Estrutura de página (desktop)

```tsx
<div className="app">
  <header className="header">
    <div className="container header__inner">
      <a className="brand" href="/"><LogoMark /><span>Render<b>Farm</b></span></a>
      <nav className="nav">
        <a href="/#como-funciona">Como funciona</a>
        <a href="/#precos">Preços</a>
        <a href="/#duvidas">Dúvidas</a>
      </nav>
      <a className="btn btn--ghost" href="/retomar">Retomar pedido</a>
      <a className="btn btn--secondary" href="/">Novo envio</a>
    </div>
  </header>

  <div className="page">                       {/* a grade de fundo vive aqui */}
    <div className="container">
      <div className="pagehead">
        <p className="eyebrow">Etapa 3 de 5</p>
        <h1 className="h1">Prévias e orçamento</h1>
        <p className="lead">Cycles · Blender 5.3 · 512 × 512 · 5 quadros</p>
      </div>

      <Stepper />                                {/* desktop: 5 rótulos com linha; mobile: barra segmentada */}

      <div className="layout">
        <main className="layout__main"> {/* 1 Panel com o conteúdo principal da etapa */} </main>
        <aside className="aside">        {/* ver conteúdo por etapa abaixo */} </aside>
      </div>
    </div>
  </div>

  <footer className="footer"> ... </footer>
  <div className="mobilebar"> ... </div>        {/* só aparece no mobile, ver seção 7 */}
</div>
```

### Conteúdo do aside por etapa
- **Envio:** card branco "Como funciona" (lista numerada de 4 passos) + card branco "Garantias" (3 linhas com ícone inline 16px: preço fechado, arquivos apagados em 24h, pagamento via Pix).
- **Diagnóstico:** card branco "Resumo do arquivo" (KeyValueList: nome, tamanho, versão do Blender, resolução, quadros).
- **Orçamento:** card GRAFITE `.quote` com valor fechado, KeyValueList e o botão primário "Aprovar e pagar com Pix". Esse é o foco da tela. A coluna principal fica só com as 3 prévias.
- **Pix:** card GRAFITE `.quote` com o total + texto "O que acontece depois" (2 linhas). A coluna principal fica com QR e código.
- **Acompanhamento:** card branco "Resumo do pedido" (arquivo, ID, quadros, valor pago, botão "Copiar link do pedido"). Quando concluir: card GRAFITE com "Baixar quadros (.zip)" como botão primário e a validade de 24h.

Regra: no máximo UM card grafite por tela. Ele é o único elemento escuro dentro da página clara; é o que dá o contraste cinza/preto/laranja sem faixas pretas gigantes.

## 3. CSS (sobrescreve shell, header, footer, layout)

```css
:root { --container: 1120px; --grid: rgba(28,27,25,.05); }

.app { min-height: 100vh; display: flex; flex-direction: column; background: var(--bg); }
.container { width: 100%; max-width: var(--container); margin: 0 auto; padding: 0 32px; box-sizing: border-box; }

/* ---------- header (claro) ---------- */
.header { background: var(--surface); border-top: 3px solid var(--accent); border-bottom: 1px solid var(--border);
  position: sticky; top: 0; z-index: 20; }
.header__inner { height: 64px; display: flex; align-items: center; gap: 12px; }
.brand { display: flex; align-items: center; gap: 10px; text-decoration: none; color: var(--text);
  font-size: 18px; font-weight: 600; letter-spacing: -0.01em; }
.brand svg { width: 28px; height: 28px; display: block; }
.brand b { color: var(--accent); font-weight: 600; }
.nav { display: flex; gap: 28px; margin: 0 auto 0 40px; }
.nav a { font-size: 14px; font-weight: 500; color: var(--text-2); text-decoration: none; padding: 6px 0;
  border-bottom: 2px solid transparent; transition: color 150ms, border-color 150ms; }
.nav a:hover { color: var(--text); border-bottom-color: var(--accent); }
.header .btn { height: 38px; font-size: 14px; }

/* ---------- page + motivo de grade (viewport 3D) ---------- */
.page { position: relative; flex: 1; }
.page::before { content: ""; position: absolute; left: 0; right: 0; top: 0; height: 380px; pointer-events: none;
  background-image: linear-gradient(var(--grid) 1px, transparent 1px), linear-gradient(90deg, var(--grid) 1px, transparent 1px);
  background-size: 32px 32px;
  -webkit-mask-image: linear-gradient(to bottom, #000 0%, transparent 100%);
          mask-image: linear-gradient(to bottom, #000 0%, transparent 100%); }
.page > .container { position: relative; }
.pagehead { padding: 56px 0 8px; }
.eyebrow { margin: 0 0 12px; font-size: 12px; font-weight: 500; letter-spacing: .06em; text-transform: uppercase; color: var(--accent); }
.pagehead .h1 { margin-bottom: 8px; }
.pagehead .lead { margin-bottom: 0; }

/* stepper com mais espaço no desktop */
.stepper { margin: 32px 0 40px; }

/* ---------- layout 2 colunas ---------- */
.layout { display: grid; grid-template-columns: minmax(0, 1fr) 360px; gap: 32px; align-items: start; padding-bottom: 24px; }
.layout__main > .panel { padding: 32px; }
.aside { position: sticky; top: 96px; display: grid; gap: 16px; }

/* cards laterais claros */
.sidecard { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 24px; }
.sidecard .h2 { font-size: 16px; line-height: 22px; margin-bottom: 16px; }
.howto { list-style: none; margin: 0; padding: 0; display: grid; gap: 20px; counter-reset: s; }
.howto li { display: grid; grid-template-columns: 28px 1fr; gap: 12px; counter-increment: s; font-size: 14px; color: var(--text-2); }
.howto li::before { content: counter(s); width: 28px; height: 28px; border: 1px solid var(--border-strong); border-radius: 6px;
  display: grid; place-items: center; font-size: 13px; font-weight: 600; color: var(--text); }
.howto strong { display: block; color: var(--text); font-weight: 600; margin-bottom: 2px; }
.checks { list-style: none; margin: 0; padding: 0; display: grid; gap: 14px; font-size: 14px; color: var(--text-2); }
.checks li { display: flex; gap: 10px; align-items: flex-start; }
.checks svg { width: 16px; height: 16px; flex: none; margin-top: 3px; color: var(--success); }

/* ---------- card grafite do preço (o único elemento escuro) ---------- */
.quote { background: #1C1B19; color: #EDEAE5; border-radius: 10px; padding: 32px; }
.quote .label { color: #9A948B; }
.quote .price { color: #fff; font-size: 44px; line-height: 48px; margin: 12px 0 12px; }
.quote__note { margin: 0 0 28px; font-size: 14px; line-height: 20px; color: #C4BFB7; }
.quote .kv > div { border-color: #34312E; min-height: 52px; font-size: 14px; }
.quote .kv > div:first-child { border-top-color: #34312E; }
.quote .kv dt { color: #9A948B; }
.quote .kv dd { color: #fff; }
.quote .btn--primary { width: 100%; margin-top: 28px; height: 48px; }
.quote .btn--primary:hover { background: #C95F14; }
.quote .caption { color: #9A948B; margin: 16px 0 0; }

/* ---------- previews com marcas de enquadramento ---------- */
.previews { gap: 20px; }
.preview__frame { position: relative; aspect-ratio: 16/10; border: 1px solid var(--border); border-radius: 6px; overflow: hidden; background: #3a3a3a; }
.preview__frame img { width: 100%; height: 100%; object-fit: cover; display: block; border: 0; border-radius: 0; aspect-ratio: auto; }
.preview__frame::before, .preview__frame::after { content: ""; position: absolute; width: 12px; height: 12px; border: 2px solid rgba(255,255,255,.75); z-index: 1; }
.preview__frame::before { top: 8px; left: 8px; border-right: 0; border-bottom: 0; }
.preview__frame::after { bottom: 8px; right: 8px; border-left: 0; border-top: 0; }
.preview { cursor: zoom-in; }
.preview:hover .preview__frame { border-color: var(--accent); }
.preview figcaption { margin-top: 10px; display: flex; justify-content: space-between; font-size: 13px; color: var(--text-2); }
.preview figcaption b { color: var(--text); font-weight: 600; }

/* ---------- stepper numerado discreto (desktop) ---------- */
.step { font-size: 14px; padding-bottom: 12px; }

/* ---------- footer (claro, com colunas) ---------- */
.footer { background: var(--surface); border-top: 1px solid var(--border); margin-top: 64px; color: var(--text-2); font-size: 14px; }
.footer__grid { display: grid; grid-template-columns: 2fr 1fr 1fr; gap: 40px; padding: 48px 0 32px; }
.footer__grid p { margin: 12px 0 0; max-width: 360px; line-height: 22px; }
.footer__grid h3 { margin: 0 0 12px; font-size: 12px; font-weight: 500; letter-spacing: .06em; text-transform: uppercase; color: var(--text-3); }
.footer__grid a { display: block; color: var(--text-2); text-decoration: none; padding: 4px 0; }
.footer__grid a:hover { color: var(--accent); }
.footer__legal { border-top: 1px solid var(--border); padding: 20px 0 28px; font-size: 13px; line-height: 18px; color: var(--text-3); }

/* ---------- respiro nas áreas de preço e listas ---------- */
.kv > div { min-height: 52px; }
.panel > * + * { margin-top: 32px; }
.layout__main .h2 { margin-bottom: 16px; }

/* barra mobile escondida no desktop */
.mobilebar { display: none; }
.stepper-mobile { display: none; }
```

## 4. Personalidade (3 detalhes, sem exagero)

1. **Grade de viewport 3D** no topo da página (`.page::before`), em 5% de opacidade, que some em 380px. É a única textura do site. Nunca em cards.
2. **Marcas de enquadramento** (cantos em L) nas miniaturas de prévia, como as guias de câmera do render. Só nas imagens.
3. **Linha laranja de 3px** no topo do header + o logo cubo + o "Farm" em laranja. Fora isso o laranja só aparece em ação e estado.

Proibido adicionar mais: sem ilustrações, sem blobs, sem partículas, sem emoji, sem fotos de stock, sem animação decorativa.

## 5. Mais respiro (preços)

- Rótulo "VALOR FECHADO" → 12px de espaço → preço (44/48) → 12px → frase de garantia → 28px → lista chave/valor com linhas de 52px → 28px → botão.
- Padding interno do card grafite: 32px. Nunca menos.
- Entre blocos do painel principal: 32px (já definido em `.panel > * + *`).
- Evite áreas vazias grandes: o aside sticky e o resumo preenchem a coluna direita, então a tela nunca fica com um cartão pequeno perdido no meio.

## 6. Tela de Upload (com mais conteúdo útil, sem poluir)

Coluna principal: dropzone (min-height 240px, ícone de upload 24px alinhado à esquerda, título 18/600, dica de "Empacotar recursos" em 13px, e abaixo uma linha com 3 restrições separadas por "·"), campo de e-mail, botão primário. Aside: "Como funciona" (4 passos: Envie o arquivo / Veja as prévias e o preço fechado / Pague com Pix / Baixe os quadros) + "Garantias".

## 7. Versão mobile (obrigatória, ≤ 960px e ≤ 600px)

```css
@media (max-width: 960px) {
  .container { padding: 0 20px; }
  .nav { display: none; }
  .header .btn--ghost { display: none; }
  .layout { grid-template-columns: 1fr; gap: 20px; }
  .aside { position: static; }
  .pagehead { padding: 32px 0 0; }
  .footer__grid { grid-template-columns: 1fr; gap: 24px; padding: 32px 0 16px; }

  /* o botão do card grafite vira barra fixa embaixo */
  .quote .btn--primary { display: none; }
  .mobilebar { display: flex; align-items: center; gap: 16px; position: fixed; left: 0; right: 0; bottom: 0; z-index: 30;
    background: var(--surface); border-top: 1px solid var(--border);
    padding: 12px 20px calc(12px + env(safe-area-inset-bottom)); }
  .mobilebar__price { display: grid; line-height: 1.1; }
  .mobilebar__price small { font-size: 12px; color: var(--text-3); }
  .mobilebar__price strong { font-size: 20px; font-weight: 600; }
  .mobilebar .btn { flex: 1; height: 48px; }
  .app.has-mobilebar .page { padding-bottom: 88px; }
}

@media (max-width: 600px) {
  .stepper { display: none; }
  .stepper-mobile { display: block; margin: 20px 0 24px; font-size: 13px; font-weight: 500; color: var(--text-2); }
  .segbar { display: grid; grid-template-columns: repeat(5, 1fr); gap: 4px; margin-top: 8px; }
  .segbar i { height: 3px; border-radius: 2px; background: var(--border); }
  .segbar i.on { background: var(--accent); }

  .h1 { font-size: 26px; line-height: 32px; }
  .eyebrow { margin-bottom: 8px; }
  .layout__main > .panel, .quote { padding: 20px; }
  .quote .price { font-size: 36px; line-height: 40px; }
  .previews { grid-template-columns: 1fr; gap: 16px; }
  .pix { grid-template-columns: 1fr; }
  .pix__qr { max-width: 240px; margin: 0 auto; }
  .pix .btn { width: 100%; }
  .dropzone { min-height: 180px; padding: 20px; }
  .table th:nth-child(3), .table td:nth-child(3) { display: none; }   /* some a coluna Observação */
  .actions { flex-direction: column-reverse; }
  .actions .btn { width: 100%; }
}
```

Mobile por tela:
- **Envio:** H1, dropzone, e-mail, botão cheio. O aside "Como funciona" vem DEPOIS do painel, recolhido num `<details>`.
- **Orçamento:** prévias em 1 coluna, depois card grafite com preço e lista; o botão "Aprovar e pagar" vai para a `.mobilebar` fixa com o preço à esquerda.
- **Pix:** QR centralizado em 240px, código em baixo, "Copiar código" em largura total; card grafite do total vem antes do QR.
- **Acompanhamento:** barra de progresso, tabela de quadros (sem coluna Observação), resumo do pedido embaixo. Ao concluir, o botão "Baixar quadros (.zip)" vai para a `.mobilebar`.
- Alvos de toque de 44px ou mais, sem scroll horizontal em 390px.

## 8. Critério de aceite (loop de screenshots obrigatório, desktop 1440px e mobile 390px)

Só diga que terminou se:
- Não existe nenhuma faixa preta larga em cima ou embaixo; header e footer são claros.
- O logo cubo aparece no header e no footer, e a linha laranja de 3px está no topo.
- No desktop o conteúdo usa a largura do container de 1120px com coluna principal + aside, e não há um cartão solitário no meio.
- Orçamento e Pix têm o card grafite com preço 44px e a lista com respiro (linhas de 52px).
- As prévias têm os cantos de enquadramento e a grade de fundo aparece suave no topo.
- No mobile: stepper em barra segmentada, `.mobilebar` com preço + botão, nada cortado, sem scroll horizontal.
- Mostre screenshots de antes e depois (desktop e mobile) de TODAS as 5 telas e liste o que mudou. Se algo aqui conflitar com o que parece melhor, siga este arquivo e avise.
