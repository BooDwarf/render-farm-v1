# DESIGN-FIX.md — corrige o frontend atual (leia junto com DESIGN.md)

O resultado atual está errado: parece uma folha de papel sem hierarquia. Problemas confirmados nas capturas de tela:

1. O Panel tem a mesma cor do fundo da página (precisa ser BRANCO `#FFFFFF` com borda 1px).
2. Todo o texto tem o mesmo tamanho e peso. Títulos, preço e labels não se diferenciam.
3. O botão primário não tem preenchimento laranja (parece texto solto).
4. Os swatches do /styleguide aparecem vazios, ou seja, os tokens de cor não estão sendo aplicados.
5. Os rótulos do stepper estão truncados ("Prévias e orçam...", "Acompanhame...") e não há linha de 2px.
6. A página não tem nenhum peso visual: o cabeçalho e o rodapé somem no fundo.

## Passo 0: diagnóstico (faça antes de mudar qualquer coisa)

- Abra `tailwind.config.js`. Se `colors`, `fontSize`, `fontWeight`, `spacing` ou `borderRadius` estão dentro de `theme:` e NÃO dentro de `theme.extend`, eles substituíram os padrões do Tailwind e classes como `text-2xl`, `font-semibold`, `bg-white` pararam de existir. Corrija isso.
- Confirme no navegador (DevTools) que `getComputedStyle(document.body).backgroundColor` é `rgb(246, 245, 243)` e que o botão primário tem `background-color: rgb(184, 80, 14)`.
- Não use classes Tailwind para as cores e tipografia abaixo. Use o CSS deste arquivo (cole em `index.css`) e aplique as classes `.btn`, `.panel`, `.stepper` etc. Tailwind fica só para layout (flex, grid, gap).

## Regras de hierarquia visual (obrigatórias)

- Cada tela tem um título H1 de 32/38, peso 600, `--text`, com 8px de espaço abaixo e uma linha de apoio em `--text-2`.
- Peso 600 para títulos e valores importantes, 500 para UI, 400 para corpo. Se tudo parece igual, está errado.
- O botão primário é um bloco sólido laranja (`--accent`) com texto branco. É o elemento mais forte da tela.
- A página é cinza-quente (`--bg`), o painel é branco (`--surface`) com borda. Esse contraste é o que cria a estrutura.
- Cabeçalho e rodapé em grafite escuro (`#1C1B19`) com texto claro. Isso dá a identidade cinza/preto/laranja/branco sem usar laranja forte.
- O preço é o maior número da tela (40/44, peso 600, tabular).
- Labels do stepper nunca truncam: use `Envio · Diagnóstico · Orçamento · Pagamento · Acompanhar`.

## CSS (colar em index.css, depois dos tokens `:root` do DESIGN.md)

```css
html { background: var(--bg); }
body {
  margin: 0; color: var(--text); background: var(--bg);
  font-family: "Geist", "Instrument Sans", system-ui, sans-serif;
  font-size: 16px; line-height: 24px; font-variant-numeric: tabular-nums;
  -webkit-font-smoothing: antialiased;
}

/* ---------- shell ---------- */
.app { min-height: 100vh; display: flex; flex-direction: column; }
.topbar { background: #1C1B19; color: #EDEAE5; height: 56px; }
.topbar__inner { max-width: 720px; margin: 0 auto; padding: 0 24px; height: 100%;
  display: flex; align-items: center; justify-content: space-between; }
.wordmark { font-size: 17px; font-weight: 600; letter-spacing: -0.01em; color: #fff; }
.wordmark b { color: #E8873A; font-weight: 600; }          /* "Farm" em laranja claro */
.topbar a { color: #C4BFB7; font-size: 14px; font-weight: 500; text-decoration: none; }
.topbar a:hover { color: #fff; }
.main { flex: 1; width: 100%; max-width: 720px; margin: 0 auto; padding: 40px 24px 64px; box-sizing: border-box; }
.footer { background: #1C1B19; color: #9A948B; font-size: 13px; line-height: 18px; }
.footer__inner { max-width: 720px; margin: 0 auto; padding: 24px; }

/* ---------- type ---------- */
.h1 { font-size: 32px; line-height: 38px; font-weight: 600; letter-spacing: -0.015em; margin: 0 0 8px; }
.lead { font-size: 16px; color: var(--text-2); margin: 0 0 32px; }
.h2 { font-size: 20px; line-height: 26px; font-weight: 600; margin: 0 0 12px; }
.caption { font-size: 13px; line-height: 18px; color: var(--text-3); }
.label { font-size: 12px; line-height: 16px; font-weight: 500; letter-spacing: .04em; text-transform: uppercase; color: var(--text-3); }
.price { font-size: 40px; line-height: 44px; font-weight: 600; letter-spacing: -0.02em; }
.mono { font-family: "Geist Mono", ui-monospace, Menlo, monospace; }

/* ---------- stepper ---------- */
.stepper { display: grid; grid-template-columns: repeat(5, 1fr); gap: 8px; margin-bottom: 32px; list-style: none; padding: 0; }
.step { padding-bottom: 10px; border-bottom: 2px solid var(--border); font-size: 14px; font-weight: 500;
  color: var(--text-3); white-space: nowrap; display: flex; align-items: center; gap: 6px; }
.step--done { color: var(--text-2); border-bottom-color: var(--text-3); }
.step--current { color: var(--text); border-bottom-color: var(--accent); font-weight: 600; }
@media (max-width: 600px) {
  .stepper { display: none; }
  .stepper-mobile { display: block; font-size: 14px; font-weight: 500; margin-bottom: 24px; }
}
.stepper-mobile { display: none; }

/* ---------- panel ---------- */
.panel { background: var(--surface); border: 1px solid var(--border); border-radius: 10px; padding: 32px; }
.panel > * + * { margin-top: 32px; }
.divider { height: 1px; background: var(--border); border: 0; margin: 0; }

/* ---------- buttons ---------- */
.btn { height: 44px; padding: 0 20px; border-radius: 6px; font: inherit; font-size: 15px; font-weight: 600;
  display: inline-flex; align-items: center; justify-content: center; gap: 8px; cursor: pointer;
  border: 1px solid transparent; transition: background-color 150ms ease-out, border-color 150ms ease-out; }
.btn:focus-visible, .input:focus-visible { outline: 2px solid var(--focus-ring); outline-offset: 2px; }
.btn--primary { background: var(--accent); color: var(--on-accent); }
.btn--primary:hover { background: var(--accent-hover); }
.btn--primary:disabled { background: var(--surface-muted); color: var(--text-3); cursor: not-allowed; }
.btn--secondary { background: var(--surface); color: var(--text); border-color: var(--border-strong); }
.btn--secondary:hover { background: var(--surface-muted); }
.btn--ghost { background: transparent; color: var(--accent); padding: 0 8px; font-weight: 500; }
.btn--ghost:hover { text-decoration: underline; }
.btn--block { width: 100%; }
.actions { display: flex; justify-content: flex-end; gap: 12px; }
@media (max-width: 600px) { .actions { flex-direction: column-reverse; } .actions .btn { width: 100%; } }

/* ---------- inputs ---------- */
.field { display: grid; gap: 6px; }
.field > label { font-size: 14px; font-weight: 500; }
.input { height: 44px; padding: 0 12px; border: 1px solid var(--border-strong); border-radius: 6px;
  background: var(--surface); font: inherit; font-size: 15px; color: var(--text); }
.input:focus { border-color: var(--accent); }
.input--error { border-color: var(--danger); }
.error-text { font-size: 13px; color: var(--danger); }

/* ---------- dropzone ---------- */
.dropzone { min-height: 200px; border: 1.5px dashed var(--border-strong); border-radius: 10px;
  background: var(--surface-muted); padding: 32px; display: flex; flex-direction: column;
  justify-content: center; gap: 8px; cursor: pointer; transition: border-color 150ms, background-color 150ms; }
.dropzone:hover, .dropzone--over { border-color: var(--accent); background: var(--accent-tint); }
.dropzone strong { font-size: 17px; font-weight: 600; }

/* ---------- key/value ---------- */
.kv { margin: 0; }
.kv > div { display: flex; justify-content: space-between; align-items: center; min-height: 48px;
  border-bottom: 1px solid var(--border); font-size: 15px; }
.kv > div:first-child { border-top: 1px solid var(--border); }
.kv dt { color: var(--text-2); }
.kv dd { margin: 0; font-weight: 600; }

/* ---------- progress ---------- */
.progress__meta { display: flex; justify-content: space-between; font-size: 14px; font-weight: 500; margin-bottom: 8px; }
.progress__track { height: 6px; background: var(--border); border-radius: 3px; overflow: hidden; }
.progress__fill { height: 100%; background: var(--accent); transition: width 180ms ease-out; }
.progress--done .progress__fill { background: var(--success); }

/* ---------- table ---------- */
.table { width: 100%; border-collapse: collapse; font-size: 14px; }
.table th { text-align: left; background: var(--surface-muted); padding: 10px 12px; font-size: 12px; font-weight: 500;
  letter-spacing: .04em; text-transform: uppercase; color: var(--text-3); }
.table td { padding: 12px; border-bottom: 1px solid var(--border); height: 44px; box-sizing: border-box; }

/* ---------- messages ---------- */
.msg { display: flex; gap: 10px; align-items: flex-start; font-size: 14px; border-radius: 6px; padding: 12px 16px; }
.msg--success { background: var(--success-tint); color: #1E5A38; border: 1px solid rgba(46,125,79,.25); }
.msg--error { background: var(--danger-tint); color: #8A1C16; border: 1px solid rgba(179,38,30,.25); }

/* ---------- previews ---------- */
.previews { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; }
.preview img { width: 100%; display: block; border: 1px solid var(--border); border-radius: 6px; aspect-ratio: 16/9; object-fit: cover; }
.preview figcaption { margin-top: 8px; font-size: 13px; color: var(--text-2); }
@media (max-width: 600px) { .previews { grid-template-columns: 1fr; } }

/* ---------- pix ---------- */
.pix { display: grid; grid-template-columns: 200px 1fr; gap: 24px; }
.pix__qr { background: #fff; border: 1px solid var(--border); border-radius: 10px; padding: 12px; }
.pix__code { background: var(--surface-muted); border: 1px solid var(--border); border-radius: 6px; padding: 12px;
  font-family: "Geist Mono", ui-monospace, monospace; font-size: 12px; line-height: 18px; word-break: break-all; margin: 8px 0 12px; }
@media (max-width: 600px) { .pix { grid-template-columns: 1fr; } }
.devstrip { margin-top: 24px; border: 1px dashed var(--border-strong); border-radius: 6px; padding: 12px 16px;
  font-size: 13px; color: var(--text-2); display: flex; justify-content: space-between; align-items: center; }
```

## Estrutura de referência (uma tela, para o agente replicar)

```tsx
<div className="app">
  <header className="topbar"><div className="topbar__inner">
    <span className="wordmark">Render<b>Farm</b></span><a href="/retomar">Retomar pedido</a>
  </div></header>

  <main className="main">
    <ol className="stepper">
      <li className="step step--current">Envio</li>
      <li className="step">Diagnóstico</li>
      <li className="step">Orçamento</li>
      <li className="step">Pagamento</li>
      <li className="step">Acompanhar</li>
    </ol>
    <p className="stepper-mobile">Etapa 1 de 5 · Envio</p>

    <h1 className="h1">Envie seu arquivo .blend</h1>
    <p className="lead">Veja o preço fechado antes de pagar. Você só paga o que aprovar.</p>

    <section className="panel">
      <div className="dropzone">…</div>
      <div className="field"><label>Seu e-mail</label><input className="input" /></div>
      <div className="actions"><button className="btn btn--primary">Enviar e analisar</button></div>
    </section>
  </main>

  <footer className="footer"><div className="footer__inner">Serviço independente. Não é afiliado à Blender Foundation.</div></footer>
</div>
```

Na tela de orçamento, o preço usa `.label` ("VALOR FECHADO") seguido de `.price`, depois `.kv`, depois a mensagem de sucesso e o botão `.btn--primary` em `.actions`.

## Critério de aceite (rode o loop de screenshots da seção 12 do DESIGN.md)

Só diga que terminou se, nos screenshots de desktop e 390px:
- O painel é visivelmente branco sobre o fundo cinza-quente, com borda fina.
- Cabeçalho e rodapé são grafite escuro, com wordmark branco.
- O título H1 é claramente maior e mais pesado que o resto.
- O botão principal é um bloco laranja sólido com texto branco.
- O stepper mostra uma linha de 2px por etapa, com a atual em laranja e nenhum rótulo truncado.
- Os swatches do /styleguide mostram as cores reais.
- Mostre os screenshots antes e depois e liste o que mudou.
