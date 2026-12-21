import { ArrowRight, ChevronDown, LogOut, User as UserIcon, Wallet, X } from "lucide-react";
import type { ReactNode } from "react";
import { useEffect, useRef, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import {
  ApiError,
  parseManualJobLink,
  requestRecoveryEmail,
  saveJobSession,
} from "../../api/client";
import { useAuth } from "../../context/AuthContext";
import { formatBrlFromCents } from "../../utils/format";
import {
  clearRecentJobs,
  formatJobStatusLabelPt,
  formatTimeRemainingPt,
  listRecentJobs,
  RECENT_JOBS_UPDATED_EVENT,
  type RecentJobEntry,
} from "../../utils/recentJobs";
import { AuthModal } from "../AuthModal";
import {
  isTurnstileEnabled,
  TURNSTILE_PENDING_MESSAGE,
  TurnstileWidget,
  type TurnstileWidgetHandle,
} from "../TurnstileWidget";
import { Button } from "./Button";
import { Input } from "./Input";
import { KeyValueList } from "./KeyValueList";
import { LogoMark } from "./LogoMark";
import { Message } from "./Message";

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
  const { user, logout, openAuthModal } = useAuth();
  const [infoModal, setInfoModal] = useState<InfoModalTab>(null);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const [recentJobs, setRecentJobs] = useState<RecentJobEntry[]>(() => listRecentJobs());

  // Email recovery state
  const [recoveryEmail, setRecoveryEmail] = useState("");
  const [recoveryError, setRecoveryError] = useState<string | null>(null);
  const [recoverySuccess, setRecoverySuccess] = useState<string | null>(null);
  const [isSendingRecovery, setIsSendingRecovery] = useState(false);
  const [recoveryTurnstileToken, setRecoveryTurnstileToken] = useState<string | null>(null);
  const recoveryTurnstileRef = useRef<TurnstileWidgetHandle | null>(null);

  // Manual link fallback state
  const [resumeLinkInput, setResumeLinkInput] = useState("");
  const [resumeLinkError, setResumeLinkError] = useState<string | null>(null);

  useEffect(() => {
    const syncRecent = () => setRecentJobs(listRecentJobs());
    window.addEventListener(RECENT_JOBS_UPDATED_EVENT, syncRecent);
    window.addEventListener("storage", syncRecent);
    return () => {
      window.removeEventListener(RECENT_JOBS_UPDATED_EVENT, syncRecent);
      window.removeEventListener("storage", syncRecent);
    };
  }, []);

  useEffect(() => {
    if (!infoModal) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setInfoModal(null);
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [infoModal]);

  useEffect(() => {
    if (!accountMenuOpen) return;
    const onOutsideClick = (event: MouseEvent) => {
      if (accountMenuRef.current && !accountMenuRef.current.contains(event.target as Node)) {
        setAccountMenuOpen(false);
      }
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setAccountMenuOpen(false);
    };
    document.addEventListener("mousedown", onOutsideClick);
    window.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("mousedown", onOutsideClick);
      window.removeEventListener("keydown", onKeyDown);
    };
  }, [accountMenuOpen]);

  const handleLogout = async () => {
    setAccountMenuOpen(false);
    await logout();
    if (location.pathname.startsWith("/conta")) {
      navigate("/");
    }
  };

  const openModal = (tab: Exclude<InfoModalTab, null>) => {
    if (tab === "retomar") {
      setRecentJobs(listRecentJobs());
      setRecoveryError(null);
      setRecoverySuccess(null);
      setResumeLinkError(null);
    }
    setInfoModal(tab);
  };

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
    openModal(tab);
  };

  const handleOpenRecentJob = (entry: RecentJobEntry) => {
    saveJobSession(entry.jobId, entry.accessToken);
    setInfoModal(null);
    navigate(`/jobs/${entry.jobId}`);
  };

  const handleClearRecent = () => {
    clearRecentJobs();
    setRecentJobs([]);
  };

  const handleRecoveryEmailSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setRecoveryError(null);
    setRecoverySuccess(null);

    const trimmed = recoveryEmail.trim().toLowerCase();
    if (!trimmed || !trimmed.includes("@") || !trimmed.split("@")[1]?.includes(".")) {
      setRecoveryError("Informe um endereço de e-mail válido.");
      return;
    }
    if (isTurnstileEnabled() && !recoveryTurnstileToken) {
      setRecoveryError(TURNSTILE_PENDING_MESSAGE);
      return;
    }

    setIsSendingRecovery(true);
    try {
      const res = await requestRecoveryEmail(trimmed, recoveryTurnstileToken);
      setRecoverySuccess(res.message);
    } catch (err) {
      if (err instanceof ApiError) {
        setRecoveryError(err.message);
      } else {
        setRecoveryError("Não foi possível enviar o link agora. Tente novamente.");
      }
    } finally {
      setIsSendingRecovery(false);
      recoveryTurnstileRef.current?.reset();
    }
  };

  const handleResumeSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    setResumeLinkError(null);
    const trimmed = resumeLinkInput.trim();
    if (!trimmed) {
      setResumeLinkError("Cole o link completo do pedido.");
      return;
    }
    const parsed = parseManualJobLink(trimmed);
    if (!parsed) {
      setResumeLinkError("Esse link não parece ser de um pedido válido.");
      return;
    }
    if (parsed.token) {
      saveJobSession(parsed.jobId, parsed.token);
    }
    setInfoModal(null);
    setResumeLinkInput("");
    navigate(
      parsed.token
        ? `/jobs/${parsed.jobId}#token=${encodeURIComponent(parsed.token)}`
        : `/jobs/${parsed.jobId}`,
    );
  };

  return (
    <div className={mobileBar ? "app has-mobilebar" : "app"}>
      <header className="header">
        <div className="container header__inner">
          <Link to="/" className="brand">
            <LogoMark />
            <span className="brand__wordmark">
              Render<b>Farm</b>
              <small>Cycles sob demanda</small>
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
            {user ? (
              <>
                <Link to="/conta/pedidos" className="btn btn--ghost header__mobile-keep">
                  Meus pedidos
                </Link>
                <Link
                  to="/conta/creditos"
                  className="balance-pill header__desktop-only"
                  title="Saldo de créditos"
                >
                  <Wallet size={14} strokeWidth={1.6} aria-hidden="true" />
                  <span>{formatBrlFromCents(user.credit_balance_centavos)}</span>
                </Link>
                <div className="account-menu header__desktop-only" ref={accountMenuRef}>
                  <button
                    type="button"
                    className="btn btn--ghost account-menu__trigger"
                    aria-expanded={accountMenuOpen}
                    aria-haspopup="menu"
                    onClick={() => setAccountMenuOpen((prev) => !prev)}
                  >
                    <UserIcon size={15} strokeWidth={1.6} aria-hidden="true" />
                    <span className="account-menu__email">{user.email}</span>
                    <ChevronDown size={14} strokeWidth={1.6} aria-hidden="true" />
                  </button>
                  {accountMenuOpen && (
                    <div className="account-menu__panel" role="menu">
                      <div className="account-menu__identity">
                        <span className="label">Conta conectada</span>
                        <strong className="mono">{user.email}</strong>
                      </div>
                      <Link
                        to="/conta/pedidos"
                        role="menuitem"
                        className="account-menu__item"
                        onClick={() => setAccountMenuOpen(false)}
                      >
                        Meus pedidos
                      </Link>
                      <Link
                        to="/conta/creditos"
                        role="menuitem"
                        className="account-menu__item"
                        onClick={() => setAccountMenuOpen(false)}
                      >
                        Créditos ({formatBrlFromCents(user.credit_balance_centavos)})
                      </Link>
                      <button
                        type="button"
                        role="menuitem"
                        className="account-menu__item account-menu__item--danger"
                        onClick={() => void handleLogout()}
                      >
                        <LogOut size={14} strokeWidth={1.6} aria-hidden="true" />
                        Sair
                      </button>
                    </div>
                  )}
                </div>
              </>
            ) : (
              <>
                <button
                  type="button"
                  className="btn btn--ghost header__desktop-only"
                  onClick={() => openModal("retomar")}
                >
                  Retomar pedido
                </button>
                <button
                  type="button"
                  className="btn btn--ghost header__mobile-keep"
                  onClick={() => openAuthModal()}
                >
                  Entrar
                </button>
              </>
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
                <span className="brand__wordmark">
                  Render<b>Farm</b>
                  <small>Cycles sob demanda</small>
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
              <a href="/#retomar" onClick={handleOpenSection("retomar")}>
                Retomar pedido
              </a>
              {user ? (
                <>
                  <Link to="/conta/pedidos">Meus pedidos</Link>
                  <Link to="/conta/creditos">
                    Créditos ({formatBrlFromCents(user.credit_balance_centavos)})
                  </Link>
                  <a
                    href="/#sair"
                    onClick={(e) => {
                      e.preventDefault();
                      void handleLogout();
                    }}
                  >
                    Sair ({user.email})
                  </a>
                </>
              ) : (
                <a
                  href="/#entrar"
                  onClick={(e) => {
                    e.preventDefault();
                    openAuthModal();
                  }}
                >
                  Entrar ou criar conta
                </a>
              )}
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
                      {
                        label: "Exemplo (15 quadros · 4,9 s/quadro)",
                        value: "12 quadros restantes",
                      },
                      { label: "Quadros salvos da prévia", value: "3 quadros (inclusos)" },
                      { label: "Valor fechado no Pix", value: "R$ 4,90" },
                    ]}
                  />
                </div>
              )}

              {infoModal === "retomar" && (
                <div className="modal-stack">
                  <section className="modal-section" aria-label="Pedidos salvos neste navegador">
                    <div className="modal-section__head">
                      <h3 className="label">Neste navegador</h3>
                      {recentJobs.length > 0 && (
                        <button
                          type="button"
                          className="btn btn--ghost"
                          style={{ height: "auto", padding: 0, fontSize: 13 }}
                          onClick={handleClearRecent}
                        >
                          Limpar lista deste dispositivo
                        </button>
                      )}
                    </div>

                    {recentJobs.length > 0 ? (
                      <div className="recent-jobs">
                        {recentJobs.map((item) => (
                          <button
                            key={item.jobId}
                            type="button"
                            className="recent-job"
                            onClick={() => handleOpenRecentJob(item)}
                          >
                            <div className="recent-job__main">
                              <span className="recent-job__name mono" title={item.filename}>
                                {item.filename}
                              </span>
                              <span className="recent-job__meta">
                                <span className="mono">{item.jobId.slice(0, 8)}</span>
                                <span>·</span>
                                <span>{formatJobStatusLabelPt(item.status)}</span>
                                <span>·</span>
                                <span>{formatTimeRemainingPt(item.expiresAt)}</span>
                              </span>
                            </div>
                            <ArrowRight
                              size={16}
                              strokeWidth={1.5}
                              className="recent-job__arrow"
                              aria-hidden="true"
                            />
                          </button>
                        ))}
                      </div>
                    ) : (
                      <p className="caption">Nenhum pedido ativo salvo neste navegador.</p>
                    )}
                  </section>

                  <hr className="divider" />

                  <section className="modal-section" aria-label="Receber meus pedidos por e-mail">
                    <h3 className="label">Receber meus pedidos por e-mail</h3>
                    <p style={{ margin: 0, fontSize: 14, color: "var(--text-2)" }}>
                      Fechou a aba ou trocou de aparelho? Enviamos um link de acesso para os seus
                      pedidos ativos.
                    </p>
                    <form onSubmit={handleRecoveryEmailSubmit} className="space-y-3" noValidate>
                      <Input
                        id="recovery-email"
                        type="email"
                        label="E-mail usado no envio"
                        placeholder="voce@estudio.com.br"
                        value={recoveryEmail}
                        onChange={(e) => {
                          setRecoveryEmail(e.target.value);
                          if (recoveryError) setRecoveryError(null);
                        }}
                        error={recoveryError}
                      />
                      {recoverySuccess && <Message variant="success">{recoverySuccess}</Message>}
                      <TurnstileWidget
                        ref={recoveryTurnstileRef}
                        onToken={setRecoveryTurnstileToken}
                      />
                      <div className="actions">
                        <Button type="submit" variant="primary" loading={isSendingRecovery}>
                          Enviar link de acesso
                        </Button>
                      </div>
                    </form>
                  </section>

                  <details className="faq-item modal-manual">
                    <summary>
                      <span>Colar link do pedido</span>
                      <ChevronDown size={16} strokeWidth={1.5} />
                    </summary>
                    <form onSubmit={handleResumeSubmit} className="space-y-3" style={{ marginTop: 12 }}>
                      <Input
                        id="resume-link"
                        name="rf_manual_link_paste"
                        type="text"
                        autoComplete="off"
                        spellCheck={false}
                        label="Link do pedido"
                        placeholder="https://.../jobs/...#token=..."
                        helper="Links ficam válidos por 24 h após a conclusão do render."
                        value={resumeLinkInput}
                        onChange={(e) => {
                          setResumeLinkInput(e.target.value);
                          if (resumeLinkError) setResumeLinkError(null);
                        }}
                        error={resumeLinkError}
                      />
                      <div className="actions">
                        <Button type="submit" variant="secondary">
                          Abrir pedido
                        </Button>
                      </div>
                    </form>
                  </details>
                </div>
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

      <AuthModal />
    </div>
  );
}
