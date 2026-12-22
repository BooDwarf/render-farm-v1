import { ChevronDown, LogOut, Menu, User as UserIcon, Wallet, X } from "lucide-react";
import type { ReactNode } from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link, NavLink, useLocation, useNavigate } from "react-router-dom";
import { canSignIn, useAppConfig } from "../../context/AppConfigContext";
import { useAuth } from "../../context/AuthContext";
import { formatBrlFromCents } from "../../utils/format";
import { AuthModal } from "../AuthModal";
import { DemoAccountModal } from "../DemoAccountModal";
import { ResumeOrderModal } from "../ResumeOrderModal";
import { LogoMark } from "./LogoMark";

const REPOSITORY_URL = "https://github.com/BooDwarf/render-farm-v1";

const SITE_PAGES = [
  { to: "/como-funciona", label: "Como funciona" },
  { to: "/precos", label: "Preços" },
  { to: "/duvidas", label: "Dúvidas" },
  { to: "/sobre", label: "Sobre" },
];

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
  const { config } = useAppConfig();
  const [isResumeOpen, setIsResumeOpen] = useState(false);
  const [isNavOpen, setIsNavOpen] = useState(false);
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const accountMenuRef = useRef<HTMLDivElement | null>(null);
  const closeResume = useCallback(() => setIsResumeOpen(false), []);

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

  const closeNav = () => setIsNavOpen(false);

  const handleLogout = async () => {
    setAccountMenuOpen(false);
    closeNav();
    await logout();
    if (location.pathname.startsWith("/conta")) {
      navigate("/");
    }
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
            {SITE_PAGES.map((page) => (
              <NavLink key={page.to} to={page.to}>
                {page.label}
              </NavLink>
            ))}
          </nav>

          <div className="header__actions">
            {user ? (
              <>
                <Link to="/conta/pedidos" className="btn btn--ghost header__desktop-only">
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
                      {config.demo && (
                        <Link
                          to="/admin"
                          role="menuitem"
                          className="account-menu__item"
                          onClick={() => setAccountMenuOpen(false)}
                        >
                          Painel administrativo
                        </Link>
                      )}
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
                  onClick={() => setIsResumeOpen(true)}
                >
                  Retomar pedido
                </button>
                {canSignIn(config) && (
                  <button
                    type="button"
                    className="btn btn--ghost header__mobile-keep"
                    onClick={() => openAuthModal()}
                  >
                    Entrar
                  </button>
                )}
              </>
            )}
            <Link to="/#comecar" className="btn btn--secondary header__desktop-only">
              Novo pedido
            </Link>
            <button
              type="button"
              className="btn btn--ghost nav-toggle"
              aria-expanded={isNavOpen}
              aria-controls="mobile-nav"
              aria-label={isNavOpen ? "Fechar menu" : "Abrir menu"}
              onClick={() => setIsNavOpen((open) => !open)}
            >
              {isNavOpen ? <X size={20} strokeWidth={1.6} /> : <Menu size={20} strokeWidth={1.6} />}
            </button>
          </div>
        </div>

        {isNavOpen && (
          <nav id="mobile-nav" className="mobile-nav" aria-label="Menu">
            <div className="container">
              <Link to="/#comecar" onClick={closeNav}>
                Novo pedido
              </Link>
              {SITE_PAGES.map((page) => (
                <NavLink key={page.to} to={page.to} onClick={closeNav}>
                  {page.label}
                </NavLink>
              ))}
              {user ? (
                <>
                  <Link to="/conta/pedidos" onClick={closeNav}>
                    Meus pedidos
                  </Link>
                  <Link to="/conta/creditos" onClick={closeNav}>
                    Créditos ({formatBrlFromCents(user.credit_balance_centavos)})
                  </Link>
                  {config.demo && (
                    <Link to="/admin" onClick={closeNav}>
                      Painel administrativo
                    </Link>
                  )}
                  <button type="button" onClick={() => void handleLogout()}>
                    Sair
                  </button>
                </>
              ) : (
                <button
                  type="button"
                  onClick={() => {
                    closeNav();
                    setIsResumeOpen(true);
                  }}
                >
                  Retomar pedido
                </button>
              )}
            </div>
          </nav>
        )}
      </header>

      {config.demo && (
        <div className="demobar">
          <div className="container">
            Demonstração: o Pix é simulado e nada é cobrado. <Link to="/sobre">Saiba mais</Link>
          </div>
        </div>
      )}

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
              <Link to="/#comecar">Novo pedido</Link>
              <Link to="/como-funciona">Como funciona</Link>
              <Link to="/precos">Preços</Link>
              <Link to="/duvidas">Dúvidas frequentes</Link>
            </div>

            <div>
              <h3>Pedidos</h3>
              <button type="button" onClick={() => setIsResumeOpen(true)}>
                Retomar pedido
              </button>
              {user ? (
                <>
                  <Link to="/conta/pedidos">Meus pedidos</Link>
                  <Link to="/conta/creditos">Créditos</Link>
                </>
              ) : (
                canSignIn(config) && (
                  <button type="button" onClick={() => openAuthModal()}>
                    {config.demo ? "Entrar com conta demo" : "Entrar ou criar conta"}
                  </button>
                )
              )}
            </div>

            <div>
              <h3>Projeto</h3>
              <Link to="/sobre">Sobre o projeto</Link>
              <a href={REPOSITORY_URL} target="_blank" rel="noreferrer">
                Código no GitHub
              </a>
              <Link to="/termos">Termos de uso</Link>
              <Link to="/privacidade">Privacidade</Link>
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

      {isResumeOpen && <ResumeOrderModal onClose={closeResume} />}

      {config.demo ? <DemoAccountModal /> : <AuthModal />}
    </div>
  );
}
