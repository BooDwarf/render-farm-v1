import { ChevronDown, X } from "lucide-react";
import type { ReactNode } from "react";
import { useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { loadLastJobSession } from "../../api/client";
import { Button } from "./Button";
import { Input } from "./Input";
import { KeyValueList } from "./KeyValueList";
import { LogoMark } from "./LogoMark";

type InfoModalTab = "como-funciona" | "precos" | "duvidas" | "retomar" | null;

export interface MobileBarConfig {
  caption: string;
  value: string;
  action: ReactNode;
}

interface PageShellProps {
  children: ReactNode;
  mobileBar?: MobileBarConfig | null;
}

export function PageShell({ children, mobileBar = null }: PageShellProps) {
  const location = useLocation();
  const navigate = useNavigate();
  const [infoModal, setInfoModal] = useState<InfoModalTab>(null);
  const [resumeLinkInput, setResumeLinkInput] = useState("");
  const [resumeLinkError, setResumeLinkError] = useState<string | null>(null);
  const lastJob = loadLastJobSession();
  const resumeHref = lastJob
    ? `/jobs/${lastJob.jobId}?token=${encodeURIComponent(lastJob.token)}`
    : "/";

  const handleOpenSection = (tab: Exclude<InfoModalTab, null>) => (e: React.MouseEvent) => {
    if (tab === "como-funciona" && location.pathname === "/") {
      const target = document.getElementById("como-funciona");
      if (target) {
        e.preventDefault();
        target.scrollIntoView({ behavior: "smooth", block: "start" });
        return;
      }
    }
    e.preventDefault();
    setResumeLinkError(null);
    setInfoModal(tab);
  };

  const handleResumeSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setResumeLinkError(null);
    const trimmed = resumeLinkInput.trim();
    if (!trimmed) {
      setResumeLinkError("Cole o link do pedido enviado ao seu navegador.");
      return;
    }
    try {
      const parsed = trimmed.startsWith("http")
        ? new URL(trimmed)
        : new URL(trimmed.startsWith("/") ? trimmed : `/${trimmed}`, window.location.origin);
      if (!parsed.pathname.startsWith("/jobs/")) {
        setResumeLinkError("Esse link não parece ser de um pedido válido.");
        return;
      }
      setInfoModal(null);
      setResumeLinkInput("");
      navigate(`${parsed.pathname}${parsed.search}`);
    } catch {
      setResumeLinkError("Não foi possível ler o link informado.");
    }
  };

  return (
    <div className={mobileBar ? "app has-mobilebar" : "app"}>
      <header className="header">
        <div className="container header__inner">
          <Link to="/" className="brand">
            <LogoMark />
            <span>
              Render<b>Farm</b>
            </span>
          </Link>

          <nav className="nav" aria-label="Navegação principal">
            <a href="/#como-funciona" onClick={handleOpenSection("como-funciona")}>
              Como funciona
            </a>
            <a href="/#precos" onClick={handleOpenSection("precos")}>
              Preços
            </a>
            <a href="/#duvidas" onClick={handleOpenSection("duvidas")}>
              Dúvidas
            </a>
          </nav>

          <div className="header__actions">
            {lastJob ? (
              <Link to={resumeHref} className="btn btn--ghost">
                Retomar pedido
              </Link>
            ) : (
              <button
                type="button"
                className="btn btn--ghost"
                onClick={() => {
                  setResumeLinkError(null);
                  setInfoModal("retomar");
                }}
              >
                Retomar pedido
              </button>
            )}
            <Link to="/" className="btn btn--secondary">
              Novo envio
            </Link>
          </div>
        </div>
      </header>

      <div className="page">
        <div className="container">{children}</div>
      </div>

      <footer className="footer">
        <div className="container">
          <div className="footer__grid">
            <div>
              <Link to="/" className="brand">
                <LogoMark />
                <span>
                  Render<b>Farm</b>
                </span>
              </Link>
              <p>
                Renderização em Cycles para arquivos Blender, com prévias visuais antes de pagar e
                preço fechado via Pix.
              </p>
            </div>

            <div>
              <h3>Produto</h3>
              <Link to="/">Novo envio</Link>
              <a href="/#como-funciona" onClick={handleOpenSection("como-funciona")}>
                Como funciona
              </a>
              <a href="/#precos" onClick={handleOpenSection("precos")}>
                Preços
              </a>
              <Link to="/styleguide">Guia visual</Link>
            </div>

            <div>
              <h3>Suporte</h3>
              <a href="/#duvidas" onClick={handleOpenSection("duvidas")}>
                Dúvidas frequentes
              </a>
              {lastJob && <Link to={resumeHref}>Retomar pedido</Link>}
              <a href="/#duvidas" onClick={handleOpenSection("duvidas")}>
                Privacidade e prazo de 24 h
              </a>
            </div>
          </div>

          <div className="footer__legal">
            Serviço independente. Não é afiliado à Blender Foundation. Blender é marca de seus
            respectivos donos.
          </div>
        </div>
      </footer>

      {mobileBar && (
        <div className="mobilebar">
          <div className="mobilebar__price">
            <small>{mobileBar.caption}</small>
            <strong>{mobileBar.value}</strong>
          </div>
          {mobileBar.action}
        </div>
      )}

      {infoModal && (
        <div className="overlay" onClick={() => setInfoModal(null)}>
          <div
            role="dialog"
            aria-modal="true"
            aria-label={
              infoModal === "como-funciona"
                ? "Como funciona"
                : infoModal === "precos"
                  ? "Preços"
                  : infoModal === "retomar"
                    ? "Retomar pedido"
                    : "Dúvidas frequentes"
            }
            className="overlay__box overlay__box--narrow"
            onClick={(e) => e.stopPropagation()}
          >
            <div className="overlay__header">
              <span>
                {infoModal === "como-funciona"
                  ? "Como funciona"
                  : infoModal === "precos"
                    ? "Como calculamos o preço"
                    : infoModal === "retomar"
                      ? "Retomar pedido"
                      : "Dúvidas frequentes"}
              </span>
              <button
                type="button"
                aria-label="Fechar janela"
                className="btn btn--secondary"
                style={{ height: 36, width: 36, padding: 0 }}
                onClick={() => setInfoModal(null)}
              >
                <X size={16} strokeWidth={1.5} />
              </button>
            </div>

            <div className="overlay__body">
              {infoModal === "como-funciona" && (
                <ol className="howto">
                  <li>
                    <div>
                      <strong>Envie o arquivo .blend</strong>
                      Validamos automaticamente Cycles, câmera ativa, texturas empacotadas e
                      quadros.
                    </div>
                  </li>
                  <li>
                    <div>
                      <strong>Veja as prévias e o preço fechado</strong>
                      Renderizamos quadros de amostra e medimos o tempo real de cada quadro antes
                      de cobrar.
                    </div>
                  </li>
                  <li>
                    <div>
                      <strong>Pague com Pix</strong>
                      Aprovação instantânea e preço fechado, sem cobranças adicionais.
                    </div>
                  </li>
                  <li>
                    <div>
                      <strong>Baixe os quadros</strong>
                      Os quadros da prévia já contam na entrega final em .zip, disponível por 24
                      horas.
                    </div>
                  </li>
                </ol>
              )}

              {infoModal === "precos" && (
                <div className="space-y-4">
                  <p style={{ margin: 0, fontSize: 15, color: "var(--text-2)" }}>
                    O valor é calculado apenas sobre o tempo real de renderização medido nas suas
                    prévias, multiplicado pelos quadros restantes. Pedido mínimo de R$ 4,90.
                  </p>
                  <p style={{ margin: 0, fontSize: 15, color: "var(--text-2)" }}>
                    Em animações, os quadros limpos renderizados na prévia já ficam salvos e não
                    são cobrados novamente.
                  </p>
                  <KeyValueList
                    items={[
                      { label: "Exemplo (15 quadros · 4,9 s/quadro)", value: "12 quadros restantes" },
                      { label: "Quadros salvos da prévia", value: "3 quadros (inclusos)" },
                      { label: "Valor fechado no Pix", value: "R$ 4,90" },
                    ]}
                  />
                </div>
              )}

              {infoModal === "retomar" && (
                <form onSubmit={handleResumeSubmit} className="space-y-4">
                  <p style={{ margin: 0, fontSize: 15, color: "var(--text-2)" }}>
                    Cole o link completo do seu pedido para voltar ao acompanhamento ou ao
                    download dos quadros.
                  </p>
                  <Input
                    id="resume-link"
                    type="text"
                    label="Link do pedido"
                    placeholder="https://.../jobs/...?token=..."
                    value={resumeLinkInput}
                    onChange={(e) => {
                      setResumeLinkInput(e.target.value);
                      if (resumeLinkError) setResumeLinkError(null);
                    }}
                    error={resumeLinkError}
                  />
                  <div className="actions">
                    <Button type="submit" variant="primary">
                      Abrir pedido
                    </Button>
                  </div>
                </form>
              )}

              {infoModal === "duvidas" && (
                <div className="faq-list">
                  <details className="faq-item" open>
                    <summary>
                      <span>Quais versões do Blender são aceitas?</span>
                      <ChevronDown size={16} strokeWidth={1.5} />
                    </summary>
                    <p>
                      Aceitamos arquivos salvos no Blender 4.2 LTS e 5.x configurados para Cycles.
                    </p>
                  </details>
                  <details className="faq-item">
                    <summary>
                      <span>Por quanto tempo meus arquivos ficam armazenados?</span>
                      <ChevronDown size={16} strokeWidth={1.5} />
                    </summary>
                    <p>
                      Todos os arquivos enviados e quadros gerados são excluídos automaticamente
                      após 24 horas.
                    </p>
                  </details>
                  <details className="faq-item">
                    <summary>
                      <span>O que acontece se a cena demorar mais que o estimado?</span>
                      <ChevronDown size={16} strokeWidth={1.5} />
                    </summary>
                    <p>
                      Você nunca paga além do valor fechado. Se o tempo máximo contratado for
                      atingido, os quadros concluídos ficam preservados.
                    </p>
                  </details>
                  <details className="faq-item">
                    <summary>
                      <span>Como funciona a confirmação do Pix?</span>
                      <ChevronDown size={16} strokeWidth={1.5} />
                    </summary>
                    <p>
                      A confirmação acontece em poucos segundos de forma automática. Caso prefira,
                      você também pode clicar em “Já paguei, verificar”.
                    </p>
                  </details>
                </div>
              )}
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
