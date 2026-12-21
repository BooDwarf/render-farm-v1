import { Check, ChevronDown } from "lucide-react";
import { useNavigate } from "react-router-dom";
import { PageShell } from "../components/ui/PageShell";
import { Stepper } from "../components/ui/Stepper";
import { UploadZone } from "../components/UploadZone";

const HOW_IT_WORKS_STEPS = [
  {
    title: "Envie o arquivo",
    detail: "Suba o .blend com texturas empacotadas para análise automática.",
  },
  {
    title: "Veja as prévias e o preço fechado",
    detail: "Renderizamos amostras e calculamos o valor exato antes de você pagar.",
  },
  {
    title: "Pague com Pix",
    detail: "Confirmação em segundos e garantia de que o valor não muda.",
  },
  {
    title: "Baixe os quadros",
    detail: "Receba tudo em .zip; os quadros da prévia já contam na entrega.",
  },
];

const GUARANTEES = [
  "Preço fechado antes de começar, sem cobrança adicional depois.",
  "Arquivos enviados e quadros finais apagados automaticamente em 24 h.",
  "Pagamento via Pix com liberação automática.",
];

export function HomePage() {
  const navigate = useNavigate();

  return (
    <PageShell>
      <div className="pagehead pagehead--home">
        <p className="eyebrow">Renderização Cycles sob demanda</p>
        <h1 className="h1">Seu .blend renderizado sem deixar sua máquina presa.</h1>
        <p className="lead">
          Envie a cena, confira prévias reais e receba um preço fechado antes de pagar.
        </p>
        <ul className="proofline" aria-label="Informações principais do serviço">
          <li>Blender 4.2+ e 5.x</li>
          <li>Preço fechado antes do Pix</li>
          <li>Arquivos apagados em 24 h</li>
        </ul>
      </div>

      <Stepper currentStep={1} />

      <div className="layout">
        <main className="layout__main">
          <UploadZone
            onJobReady={(jobId, accessToken, initialError) => {
              navigate(`/jobs/${jobId}#token=${encodeURIComponent(accessToken)}`, {
                state: initialError ? { initialError } : undefined,
              });
            }}
          />
        </main>

        <aside className="aside" id="como-funciona">
          <section className="sidecard howto-desktop" aria-label="Como funciona">
            <h2 className="h2">Como funciona</h2>
            <ol className="howto">
              {HOW_IT_WORKS_STEPS.map((step) => (
                <li key={step.title}>
                  <div>
                    <strong>{step.title}</strong>
                    {step.detail}
                  </div>
                </li>
              ))}
            </ol>
          </section>

          <details className="sidecard howto-mobile">
            <summary>
              <span>Como funciona</span>
              <ChevronDown size={18} strokeWidth={1.5} aria-hidden="true" />
            </summary>
            <ol className="howto">
              {HOW_IT_WORKS_STEPS.map((step) => (
                <li key={step.title}>
                  <div>
                    <strong>{step.title}</strong>
                    {step.detail}
                  </div>
                </li>
              ))}
            </ol>
          </details>

          <section className="sidecard" aria-label="Garantias">
            <h2 className="h2">Garantias</h2>
            <ul className="checks">
              {GUARANTEES.map((item) => (
                <li key={item}>
                  <Check size={16} strokeWidth={1.75} aria-hidden="true" />
                  <span>{item}</span>
                </li>
              ))}
            </ul>
          </section>
        </aside>
      </div>
    </PageShell>
  );
}
