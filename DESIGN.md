# DESIGN.md — Render Farm (Blender Cycles on demand, Pix payments)

> This file is the single source of truth for all UI. Read it fully before writing any UI code.
> If something is not defined here, choose the simplest option that follows the principles below. Do not invent new colors, fonts, radii or shadows.
> UI copy is in Brazilian Portuguese (pt-BR). This document is in English.

---

## 1. Product and tone

A self-serve service: upload a `.blend` file, see watermarked previews and a fixed price, pay with Pix, download the final frames.

- Audience: Blender hobbyists, freelancers and small studios. They are technical and impatient. They want to know **what it costs, what happens next, and whether it worked**.
- Personality: calm, precise, trustworthy. Like a good tool, not like a startup landing page. Quiet confidence, no hype.
- It is a **task flow first, marketing page second**. Every screen has one job and one primary action.
- Feeling references: a well-made desk instrument. Warm graphite and paper-white, one burnt-orange accent used like a highlighter.

## 2. Reference principles (extract the idea, never the look)

These are principles learned from well-regarded product sites. Apply the *principle*. Never reuse any site's colors, copy, logo, illustrations or layout.

| Reference | Principle to borrow |
|---|---|
| **Linear** | Restraint. One accent color. Hierarchy built from size, weight and spacing, not from color or boxes. Hairline 1px borders. Dense but never cramped. |
| **Stripe (Checkout and docs)** | Payment screens are a single calm column. The price is always visible. One obvious next action. Generous whitespace around the money step. |
| **Vercel / Geist** | Mostly neutrals. Accent color reserved for actions and state. Tabular numerals for data. Text and dividers do the work that other sites give to cards. |
| **Railway / Render / Modal** | Usage-based infrastructure earns trust by showing real status: honest progress, plain-language states, no fake activity. |
| **Blender.org** (mood only) | Charcoal and warm orange as a pairing, with orange used sparingly. Do NOT use the Blender logo, its exact orange, or its layout. |
| **Blendergrid** | Seen earlier as a category reference. Do NOT copy anything from it: not layout, colors, copy or imagery. This product must look like its own thing. |

## 3. Anti-slop contract (hard bans)

If any of these appear, the screen is rejected and must be fixed before moving on.

**Color**
- No gradients anywhere: not on backgrounds, buttons, progress bars or text.
- No glow, no colored drop shadows, no neon borders.
- No more than ONE accent color. No purple, blue, cyan or teal.
- No pure `#000` or pure `#fff` for text or large backgrounds, except white as the card surface.

**Shape and layout**
- No card inside a card. No card around every section. Group with whitespace and 1px dividers first; use a surface only when grouping truly needs it.
- No icon-in-a-colored-square tiles.
- No row of 3–6 identical stat boxes. Use a plain key/value list with hairline separators.
- No pill badges on everything, no "v1.0" or "beta" decorative tags in the header.
- No centered-everything layouts. Left-align text. Center only a short empty state or a loading state.
- No stacked rounded rows that should be a table.

**Type**
- No monospace for UI text. Monospace is allowed ONLY for: the Pix copy-paste code, file IDs, and file names when they must be copied.
- No Inter, Roboto, Arial or system default as the visible font. Use the font defined in section 5.
- No gradient text, no text glow, no all-caps labels except the tiny field labels defined in section 5.

**Motion and copy**
- No bounce, spring or elastic easing. No animating everything at once. No parallax.
- No emoji in UI. No exclamation marks except the single success message.
- No technical jargon in user-facing copy ("worker", "fila de GPU", "payload", "overdraft"). Say what happens in plain words.

## 4. Color system

One warm-neutral scale plus one accent. Defined as CSS variables; map them into the Tailwind theme (`tailwind.config`) so no other colors can be used.

The accent is a **muted burnt orange**, a calmer cousin of Blender's signature orange (`#E87D0D`). It is deliberately darker and less saturated for readability and to avoid looking like a copy of the Blender brand.

### Light theme (build this first, it is the default)

```css
:root {
  /* surfaces */
  --bg:            #F6F5F3; /* page canvas, warm paper gray */
  --surface:       #FFFFFF; /* the one allowed raised surface */
  --surface-muted: #EFEDEA; /* subtle fills: table header, dropzone, code box */

  /* lines */
  --border:        #E3E0DB; /* default 1px divider/border */
  --border-strong: #CFCBC4; /* inputs, secondary buttons */

  /* text */
  --text:          #1C1B19; /* graphite, primary text */
  --text-2:        #4A4640; /* secondary text */
  --text-3:        #6B665F; /* captions, helper text (still AA on --bg) */

  /* accent: burnt orange, used for actions and state only */
  --accent:        #B8500E; /* primary button fill, links, active step, progress */
  --accent-hover:  #9F430A;
  --accent-tint:   #FBEFE4; /* very light fill for selected/active rows only */
  --on-accent:     #FFFFFF;

  /* semantic (only when meaning requires it) */
  --success:       #2E7D4F;
  --success-tint:  #E8F3EC;
  --danger:        #B3261E;
  --danger-tint:   #FBEAE8;

  --focus-ring:    #B8500E;
}
```

### Dark theme (optional, define tokens now, build after light is approved)

```css
[data-theme="dark"] {
  --bg:#141413; --surface:#1C1B1A; --surface-muted:#242321;
  --border:#2C2A28; --border-strong:#3D3A37;
  --text:#EDEAE5; --text-2:#C4BFB7; --text-3:#9A948B;
  --accent:#E8873A; --accent-hover:#F09A55; --accent-tint:#2E2218; --on-accent:#1C1B19;
  --success:#5FB782; --success-tint:#16261D; --danger:#F07A72; --danger-tint:#2A1816;
  --focus-ring:#E8873A;
}
```

### Color usage rules
- Accent covers **less than 5%** of any screen: the primary button, the active step, the progress fill, links. Never large areas, never decoration.
- Hierarchy comes from `--text`, `--text-2`, `--text-3` and weight, not from more colors.
- Success green is used only for "render complete" and the saved-frames note. Danger red only for errors.
- Never put `--text-3` on `--accent-tint` or on colored fills.

## 5. Typography

- **Font:** `Geist` (Google Fonts), weights 400, 500, 600. Fallback: `"Instrument Sans", system-ui, sans-serif`.
- **Mono (limited use, see bans):** `Geist Mono`, fallback `ui-monospace, Menlo, monospace`.
- Numbers (prices, times, percentages, frame counts) always use tabular figures: `font-variant-numeric: tabular-nums;`.
- Body text color is `--text`, never lighter than `--text-2` for paragraphs.

| Role | Size / line-height | Weight | Letter-spacing | Use |
|---|---|---|---|---|
| Display (landing hero only) | 44 / 48 | 600 | -0.02em | One headline per site |
| Page title | 32 / 38 | 600 | -0.015em | Top of each flow screen |
| Section title | 24 / 30 | 600 | -0.01em | Section headings |
| Subsection | 20 / 26 | 600 | -0.005em | Panel headings |
| Body | 16 / 24 | 400 | 0 | Default text |
| UI / small | 14 / 20 | 500 | 0 | Buttons, labels, table cells |
| Caption | 13 / 18 | 400 | 0 | Helper text, footnotes |
| Field label | 12 / 16 | 500 | +0.04em, uppercase | Tiny labels only (e.g. "PIX COPIA E COLA") |

Price figure: 32 / 38, weight 600, tabular. Max line length for paragraphs: 65 characters.

## 6. Spacing, layout, shape

- **Spacing scale (4px base):** 4, 8, 12, 16, 24, 32, 48, 64, 96. Use only these.
- **Radius:** inputs and buttons `6px`; surfaces/panels `10px`; tiny elements (tags, checkboxes) `4px`. Never 16px+, never full pills (except a 4px-high progress bar).
- **Shadow:** none by default. Surfaces rely on `1px solid var(--border)`. One allowed shadow for popovers/menus: `0 4px 16px rgba(28,27,25,0.08)`. No other shadows.
- **Containers:**
  - Flow screens (upload → download): single centered column, `max-width: 720px`, page padding 24px (16px on mobile).
  - Landing page: `max-width: 1120px`, 12-column grid, left-aligned content.
- **Vertical rhythm:** 64–96px between landing sections, 32–48px between blocks inside a flow screen.
- **Breakpoints:** 390 (mobile), 768, 1120. Design mobile-first; every screen must work at 390px with no horizontal scroll.

## 7. Components

### Header
- Height 56px, `--surface` background, 1px bottom border. Left: text wordmark in 16px/600 (no icon tile, no logo square). Right: at most one plain text link. No version tag, no pills.

### Stepper (Upload → Diagnóstico → Prévias e orçamento → Pix → Acompanhamento)
- A horizontal row of five text labels (14px/500) evenly spaced, with a 2px line under the whole row.
- Completed step: `--text-2` label with a 14px check icon before it, 2px line segment in `--text-3`.
- Current step: `--text` label, line segment in `--accent`.
- Upcoming step: `--text-3` label, line segment in `--border`.
- No numbered circles, no glowing dots. On mobile show only "Etapa 3 de 5 · Prévias e orçamento" plus a 2px segmented line.

### Buttons (height 40px, padding 0 16px, 14px/500, radius 6px)
- **Primary:** `--accent` fill, `--on-accent` text. Hover `--accent-hover`. Disabled: `--surface-muted` fill, `--text-3` text. One primary button per screen.
- **Secondary:** `--surface` fill, 1px `--border-strong`, `--text`. Hover `--surface-muted`.
- **Ghost/link:** no border, `--accent` text, underline on hover.
- Focus (all interactive): `outline: 2px solid var(--focus-ring); outline-offset: 2px`.
- Loading: replace label with a 16px spinner and keep width. Never move layout.

### Inputs and dropzone
- Input: 40px high, `--surface`, 1px `--border-strong`, radius 6px; focus border `--accent` plus the focus ring. Error: border `--danger` and message below in `--danger` 13px.
- Dropzone: `--surface-muted` fill, 1px dashed `--border-strong`, radius 10px, min-height 200px, left-aligned text: title 16/600, helper 13 `--text-3`. Drag-over: border `--accent`, fill `--accent-tint`.

### Panel (the one allowed surface)
- `--surface`, 1px `--border`, radius 10px, padding 24px. Only one panel per screen as the main container. Inside it, separate sections with 1px dividers and 32px spacing, never with nested panels.

### Key/value list (replaces stat boxes)
- Rows of label (left, `--text-2`, 14px) and value (right, `--text`, 14px/500, tabular). Each row 44px high, separated by 1px `--border`. No fills, no icons.

### Progress
- 4px high bar, `--border` track, `--accent` solid fill, radius 2px, transition width 180ms ease-out. Text above: "3 de 5 quadros" on the left, "60%" on the right, tabular.
- Per-frame status: a simple row or table (Quadro 1 · Pronto · reaproveitado da prévia). Status text in `--text-2`; "Pronto" gets a small check in `--success`. No chips, no glowing states.

### Messages
- Info/neutral: plain text with a 16px icon, no box.
- Success/error: one line with `--success-tint` / `--danger-tint` fill, 1px matching border at 20% opacity, radius 6px, padding 12px 16px. Only for a result the user must notice.

### Tables and lists
- Real `<table>` for tabular data. Header 12px field-label style on `--surface-muted`; rows 44px with 1px dividers; no zebra stripes.

### Icons
- Lucide, 16px (20px max), stroke 1.5, `currentColor`. Used inline next to text only. Never inside a colored tile or circle.

### Motion
- Only opacity, color and width transitions, 120–180ms, `ease-out`. No transforms on hover. Respect `prefers-reduced-motion` (disable all transitions).

## 8. Screen specs (the app flow)

Every screen: header, stepper, then ONE panel at 720px max.

**1. Upload**
Title "Envie seu arquivo .blend". Dropzone first, then a single line of constraints (max size, Cycles only, files deleted after 24 h). Email field below. Primary button "Enviar e analisar". Nothing else.

**2. Diagnóstico**
Plain checklist with check/alert icons: Cycles detected, frame range, resolution, GPU compatibility. Problems are written as a sentence plus how to fix. Primary button "Continuar".

**3. Prévias e orçamento**
- Row of three preview thumbnails (equal size, 1px border, radius 6px, no shadow), caption under each: "Quadro 1 · 4,9 s". Click opens a larger view in a simple overlay.
- Below, a divider, then the quote block: label "Valor fechado" (field label style), the price at 32/38 tabular, and one sentence under it: "Você nunca paga além do valor fechado."
- Then the key/value list: tempo por quadro, quadros já prontos, quadros restantes, tempo máximo contratado.
- One plain success line: "3 quadros limpos da prévia já estão salvos e não serão cobrados de novo."
- The primary button "Aprovar e pagar com Pix" is right-aligned on desktop and full width on mobile, directly under the price block so price and action sit together.

**4. Pix**
Title "Pague com Pix". Two columns on desktop, stacked on mobile: left, the QR code on a white square with a 1px border (no shadow); right, the field label "PIX COPIA E COLA", the code in a `--surface-muted` mono box (wrap, small), and a secondary button "Copiar código". Under it the total in a plain line, a status text with a small spinner "Aguardando confirmação do pagamento", and a ghost link "Já paguei, verificar".
Developer-only mock controls (like "Simular aprovação") must render only when `NODE_ENV !== "production"` and sit in a visually separate, clearly marked dev strip outside the panel.

**5. Acompanhamento**
Status headline in plain words, never jargon: "Na fila", "Renderizando seus quadros", "Concluído". Progress bar and frame table as defined above. Reassurance line: "Você pode fechar esta página; o link do pedido continua funcionando."
On completion: single success line "Renderização concluída!", then primary button "Baixar quadros (.zip)", expiry text in `--text-3`, and a ghost link "Iniciar novo render".

## 9. Landing page (if building one)

Left-aligned, plenty of whitespace, no centered hero.

1. **Header:** wordmark, links "Como funciona", "Preços", "Dúvidas", one secondary button "Enviar arquivo".
2. **Hero (two columns):** left, display headline (plain benefit, e.g. "Renderize no Cycles sem montar uma máquina"), one sentence of support, primary button "Enviar arquivo .blend", small caption under it. Right, a real sample render image inside a 1px bordered frame. If no real image exists, use a neutral `--surface-muted` placeholder with the aspect ratio and a TODO comment. No 3D blobs, no abstract art, no generated illustrations.
3. **Como funciona:** four steps in a single row separated by vertical hairlines, each with a number (24px/600, `--text-3`), a title and one sentence. No cards, no icons.
4. **Preços:** explain the fixed-price model in two short paragraphs and one worked example in a key/value list. No pricing-card trio.
5. **Dúvidas:** accordion of 5–6 questions with 1px dividers (supported Blender versions, file privacy, refunds, how Pix confirmation works, file deletion).
6. **Footer:** `--bg` with top border. Contains the line "Serviço independente. Não é afiliado à Blender Foundation. Blender é marca de seus respectivos donos." Use the word "Blender" only descriptively ("para arquivos Blender"). Never use the Blender logo.

## 10. Accessibility and quality bar

- Text contrast at least 4.5:1 (7:1 for body when possible). All interactive elements keyboard reachable with visible focus.
- Hit targets at least 40px high. Never rely on color alone for status; pair with an icon or text.
- Empty, loading, error and success states are designed for every screen, not just the happy path.
- Semantic HTML (`button`, `table`, `ol`, `dl`), labels attached to inputs, `aria-live="polite"` on the progress status.

## 11. Implementation rules

- Stack: React or Next.js with Tailwind. Put all tokens from section 4 and 5 in the Tailwind theme and CSS variables. Using any hex value, font or radius outside this file is a bug.
- Components via shadcn/ui or Radix primitives, **restyled to match this file** so nothing looks stock.
- Load Geist and Geist Mono through `next/font` or Google Fonts with `display=swap`.
- Build the design tokens and base components (Button, Input, Panel, Stepper, KeyValueList, Progress) first, show them on a single `/styleguide` page, wait for my approval, then build the screens.

## 12. Review loop (mandatory after every screen)

1. Open the screen in the browser at desktop width and at 390px wide. Take screenshots.
2. Run this checklist against the screenshots:
   - Does any gradient, glow, nested card, icon tile, stat-box row or pill badge exist? (Must be no.)
   - Is accent used on less than 5% of the screen, and only for actions and state?
   - Is there exactly one primary button?
   - Are all numbers tabular, and is monospace used only where allowed?
   - Is everything left-aligned, with spacing only from the scale?
   - Is all user-facing copy plain pt-BR with no jargon?
3. List the 5 weakest points, fix them, take new screenshots, and show me the final before/after.
4. If a rule here conflicts with what looks better to you, follow this file and tell me about the conflict instead of deviating.
