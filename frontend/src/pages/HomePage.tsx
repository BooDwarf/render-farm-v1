import { Check } from "lucide-react";
import { Link, useNavigate } from "react-router-dom";
import { Faq } from "../components/site/Faq";
import { HowItWorks } from "../components/site/HowItWorks";
import { SampleScenes } from "../components/site/SampleScenes";
import { PageShell } from "../components/ui/PageShell";
import { Stepper } from "../components/ui/Stepper";
import { UploadZone } from "../components/UploadZone";
import { useAppConfig } from "../context/AppConfigContext";
import { formatHoursPt } from "../utils/format";
import { useDocumentTitle } from "../utils/useDocumentTitle";

const HOME_FAQ_ENTRIES = 5;

export function HomePage() {
  useDocumentTitle(null);
  const navigate = useNavigate();
  const { config, ready } = useAppConfig();

  const guarantees = [
    "Preço fechado antes de começar, sem cobrança depois.",
    "Valor devolvido automaticamente se o render falhar.",
    `Arquivos apagados em até ${formatHoursPt(config.retention_hours)}.`,
  ];

  return (
    <PageShell>
      <section className="hero">
        <div>
          <p className="eyebrow">Renderização Cycles sob demanda</p>
          <h1 className="h1">Seu .blend renderizado sem deixar sua máquina presa.</h1>
          <p className="lead">
            Envie a cena, confira prévias reais e receba um preço fechado antes de pagar.
          </p>
          <div className="hero__actions">
            <Link to="/#comecar" className="btn btn--primary">
              {config.demo ? "Testar com uma cena pronta" : "Enviar meu arquivo"}
            </Link>
            <Link to="/como-funciona" className="btn btn--secondary">
              Como funciona
            </Link>
          </div>
        </div>
        <figure className="hero__media">
          <picture>
            <source media="(prefers-reduced-motion: reduce)" srcSet="/samples/onda.jpg" />
            <img
              src="/samples/onda.webp"
              alt="Animação renderizada em Cycles: uma onda atravessa um campo de blocos"
              width={640}
              height={360}
            />
          </picture>
          <figcaption className="caption">
            Cena de exemplo, renderizada com o Blender para este site.
          </figcaption>
        </figure>
      </section>

      <section id="comecar" className="section">
        {!ready ? (
          <p className="caption">Carregando</p>
        ) : config.uploads_enabled ? (
          <>
            <Stepper currentStep={1} />
            <div className="layout">
              <div className="layout__main">
                <UploadZone
                  onJobReady={(jobId, accessToken, initialError) => {
                    navigate(`/jobs/${jobId}#token=${encodeURIComponent(accessToken)}`, {
                      state: initialError ? { initialError } : undefined,
                    });
                  }}
                />
              </div>
              <aside className="aside">
                <section className="sidecard" aria-label="Garantias">
                  <h2 className="h2">Garantias</h2>
                  <ul className="checks">
                    {guarantees.map((item) => (
                      <li key={item}>
                        <Check size={16} strokeWidth={1.75} aria-hidden="true" />
                        <span>{item}</span>
                      </li>
                    ))}
                  </ul>
                </section>
              </aside>
            </div>
          </>
        ) : (
          <>
            <h2 className="section__title">Escolha uma cena para começar</h2>
            <p className="lead">
              Você passa por todas as etapas de um pedido: diagnóstico do arquivo, prévias, preço,
              Pix simulado e download dos quadros. Leva de um a dois minutos.
            </p>
            <SampleScenes />
          </>
        )}
      </section>

      <section className="section" aria-labelledby="home-how">
        <h2 id="home-how" className="section__title">
          Como funciona
        </h2>
        <HowItWorks />
      </section>

      <section className="section" aria-labelledby="home-faq">
        <h2 id="home-faq" className="section__title">
          Dúvidas frequentes
        </h2>
        <Faq limit={HOME_FAQ_ENTRIES} />
        <p style={{ marginTop: 20 }}>
          <Link to="/duvidas" className="text-link">
            Ver todas as dúvidas
          </Link>
        </p>
      </section>
    </PageShell>
  );
}
