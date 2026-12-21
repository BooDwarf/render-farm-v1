import { Check } from "lucide-react";
import { useState } from "react";
import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { KeyValueList } from "../components/ui/KeyValueList";
import { Message } from "../components/ui/Message";
import { PageShell } from "../components/ui/PageShell";
import { Panel } from "../components/ui/Panel";
import { Progress } from "../components/ui/Progress";
import { Stepper } from "../components/ui/Stepper";

const SWATCHES = [
  { name: "--bg", hex: "#F6F5F3" },
  { name: "--surface", hex: "#FFFFFF" },
  { name: "--surface-muted", hex: "#EFEDEA" },
  { name: "--border", hex: "#E3E0DB" },
  { name: "--border-strong", hex: "#CFCBC4" },
  { name: "--text", hex: "#1C1B19" },
  { name: "--text-2", hex: "#4A4640" },
  { name: "--text-3", hex: "#6B665F" },
  { name: "--accent", hex: "#B8500E" },
  { name: "--accent-tint", hex: "#FBEFE4" },
  { name: "--success", hex: "#2E7D4F" },
  { name: "--danger", hex: "#B3261E" },
];

export function StyleguidePage() {
  const [sampleEmail, setSampleEmail] = useState("artista@estudio.com.br");
  const [loadingDemo, setLoadingDemo] = useState(false);

  return (
    <PageShell>
      <div className="pagehead">
        <p className="eyebrow">Sistema visual</p>
        <h1 className="h1">Guia visual</h1>
        <p className="lead">
          Tokens de cor, tipografia Geist, grade de viewport e componentes base do RenderFarm.
        </p>
      </div>

      <Stepper currentStep={3} />

      <div className="layout">
        <main className="layout__main">
          <Panel>
            <div>
              <h2 className="h2">Cores</h2>
              <div className="swatches">
                {SWATCHES.map((swatch) => (
                  <div key={swatch.name} className="space-y-1">
                    <div
                      className="swatch__chip"
                      style={{ backgroundColor: `var(${swatch.name})` }}
                    />
                    <p style={{ margin: 0, fontSize: 13, fontWeight: 500, color: "var(--text)" }}>
                      {swatch.name}
                    </p>
                    <p className="caption mono">{swatch.hex}</p>
                  </div>
                ))}
              </div>
            </div>

            <hr className="divider" />

            <div className="space-y-3">
              <h2 className="h2">Tipografia</h2>
              <p className="h1">Título principal (32/38 · 600)</p>
              <p className="h2">Subseção (20/26 · 600)</p>
              <p className="price">R$ 4,90</p>
              <p style={{ margin: 0, color: "var(--text-2)", maxWidth: "65ch" }}>
                Texto de corpo padrão (16/24 · 400) em Geist com números tabulares como 120 quadros
                e 4,9 s por quadro.
              </p>
              <p className="caption">Legenda e texto auxiliar (13/18)</p>
              <p className="label">RÓTULO DE CAMPO (12/16)</p>
            </div>

            <hr className="divider" />

            <div className="space-y-4">
              <h2 className="h2">Botões</h2>
              <div className="flex flex-wrap items-center gap-3">
                <Button variant="secondary">Ação secundária</Button>
                <Button variant="ghost">Link discreto</Button>
                <Button variant="primary" disabled>
                  Desabilitado
                </Button>
                <Button
                  variant="secondary"
                  loading={loadingDemo}
                  onClick={() => {
                    setLoadingDemo(true);
                    setTimeout(() => setLoadingDemo(false), 1200);
                  }}
                >
                  Testar loading
                </Button>
              </div>
            </div>

            <hr className="divider" />

            <div className="space-y-4">
              <h2 className="h2">Campos</h2>
              <Input
                id="sg-email"
                label="Seu e-mail"
                value={sampleEmail}
                onChange={(e) => setSampleEmail(e.target.value)}
                helper="Enviamos o link do pedido para este endereço."
              />
              <Input
                id="sg-email-err"
                label="Campo com erro"
                defaultValue="email-invalido"
                error="Informe um endereço de e-mail válido."
              />
            </div>

            <hr className="divider" />

            <div className="space-y-6">
              <h2 className="h2">Progresso e tabela</h2>
              <Progress label="3 de 5 quadros" percent={60} />

              <div className="overflow-x-auto">
                <table className="table">
                  <thead>
                    <tr>
                      <th>Quadro</th>
                      <th>Situação</th>
                      <th>Observação</th>
                    </tr>
                  </thead>
                  <tbody>
                    <tr>
                      <td>Quadro 1</td>
                      <td>
                        <span className="inline-flex items-center gap-1.5">
                          <Check size={16} strokeWidth={1.75} style={{ color: "var(--success)" }} />
                          Pronto
                        </span>
                      </td>
                      <td style={{ color: "var(--text-3)" }}>Já pronto da prévia</td>
                    </tr>
                    <tr>
                      <td>Quadro 2</td>
                      <td style={{ color: "var(--text-2)" }}>Pendente</td>
                      <td style={{ color: "var(--text-3)" }}>—</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </div>

            <hr className="divider" />

            <div className="space-y-3">
              <h2 className="h2">Mensagens</h2>
              <Message variant="info">
                Você pode fechar esta página; o link do pedido continua funcionando.
              </Message>
              <Message variant="success">
                3 quadros limpos da prévia já estão salvos e não serão cobrados de novo.
              </Message>
              <Message variant="danger">
                Não foi possível abrir o arquivo enviado. Verifique se ele foi salvo corretamente.
              </Message>
            </div>
          </Panel>
        </main>

        <aside className="aside">
          <section className="quote" aria-label="Exemplo de orçamento">
            <p className="label">VALOR FECHADO</p>
            <p className="price">R$ 4,90</p>
            <p className="quote__note">Você nunca paga além do valor fechado.</p>
            <KeyValueList
              items={[
                { label: "Tempo por quadro", value: "4,9 s" },
                { label: "Quadros já prontos", value: "3 de 15" },
                { label: "Quadros restantes", value: "12" },
                { label: "Tempo máximo contratado", value: "1 min 48 s" },
              ]}
            />
            <Button type="button" variant="primary">
              Aprovar e pagar com Pix
            </Button>
          </section>

          <section className="sidecard" aria-label="Garantias">
            <h2 className="h2">Card lateral claro</h2>
            <ul className="checks">
              <li>
                <Check size={16} strokeWidth={1.75} aria-hidden="true" />
                <span>Máximo de um card grafite por tela.</span>
              </li>
              <li>
                <Check size={16} strokeWidth={1.75} aria-hidden="true" />
                <span>Linhas de 52 px nas listas chave/valor.</span>
              </li>
            </ul>
          </section>
        </aside>
      </div>
    </PageShell>
  );
}
