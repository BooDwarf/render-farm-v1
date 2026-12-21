import { Check, Copy, Loader2, RefreshCw } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import {
  ApiError,
  createPixTopup,
  getCreditBalance,
  getCreditLedger,
  getCreditTopup,
  mockApproveCreditTopup,
  syncCreditTopup,
} from "../api/client";
import type { CreditLedgerItem, CreditLedgerPage, CreditTopup } from "../api/types";
import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { KeyValueList } from "../components/ui/KeyValueList";
import { Message } from "../components/ui/Message";
import { PageShell } from "../components/ui/PageShell";
import { Panel } from "../components/ui/Panel";
import { useAppConfig } from "../context/AppConfigContext";
import { useAuth } from "../context/AuthContext";
import { formatBrlFromCents, formatDateTimeBr } from "../utils/format";
import { canSimulatePayments } from "../utils/mockPayments";

const PRESET_TOPUP_CENTAVOS = [2000, 5000, 10000];

const LEDGER_TYPE_LABEL_PT: Record<string, string> = {
  TOPUP_PIX: "Recarga Pix",
  TOPUP_CARD: "Recarga Cartão",
  JOB_HOLD: "Render",
  JOB_REFUND: "Estorno",
  JOB_PARTIAL_REFUND: "Estorno parcial",
  CHARGEBACK_REVERSAL: "Reversão",
  ADMIN_ADJUSTMENT: "Ajuste",
  DEMO_GRANT: "Créditos de demonstração",
};

function parseBrlInputToCentavos(raw: string): number | null {
  const cleaned = raw.trim().replace(/^R\$\s*/i, "").replace(/\./g, "").replace(",", ".");
  if (!cleaned || !/^\d+(\.\d{1,2})?$/.test(cleaned)) {
    return null;
  }
  const [wholeStr, fracStr = ""] = cleaned.split(".");
  const whole = Number.parseInt(wholeStr, 10);
  const frac = Number.parseInt(fracStr.padEnd(2, "0"), 10);
  if (Number.isNaN(whole) || Number.isNaN(frac)) return null;
  return whole * 100 + frac;
}

function formatLedgerDelta(cents: number): string {
  const absFormatted = formatBrlFromCents(Math.abs(cents));
  return cents >= 0 ? `+${absFormatted}` : `−${absFormatted}`;
}

export function AccountCreditsPage() {
  const { user, loading: authLoading, refreshUser, openAuthModal } = useAuth();
  const { config } = useAppConfig();

  const [balanceCentavos, setBalanceCentavos] = useState<number>(
    user?.credit_balance_centavos ?? 0,
  );
  const [minTopup, setMinTopup] = useState(1000);
  const [maxTopup, setMaxTopup] = useState(200_000);

  const [selectedCentavos, setSelectedCentavos] = useState<number | null>(5000);
  const [customInput, setCustomInput] = useState("");
  const [activeTopup, setActiveTopup] = useState<CreditTopup | null>(null);
  const [copied, setCopied] = useState(false);

  const [isCreatingTopup, setIsCreatingTopup] = useState(false);
  const [isSyncingTopup, setIsSyncingTopup] = useState(false);
  const [isMockApproving, setIsMockApproving] = useState(false);
  const [topupError, setTopupError] = useState<string | null>(null);
  const [topupNotice, setTopupNotice] = useState<{
    variant: "info" | "success";
    text: string;
  } | null>(null);

  const [page, setPage] = useState(1);
  const [ledger, setLedger] = useState<CreditLedgerPage | null>(null);
  const [ledgerLoading, setLedgerLoading] = useState(false);
  const [ledgerError, setLedgerError] = useState<string | null>(null);

  const loadWalletAndLedger = useCallback(async () => {
    if (!user) return;
    setLedgerLoading(true);
    setLedgerError(null);
    try {
      const [bal, entries] = await Promise.all([
        getCreditBalance(),
        getCreditLedger(page, 20),
      ]);
      setBalanceCentavos(bal.credit_balance_centavos);
      setMinTopup(bal.min_topup_centavos);
      setMaxTopup(bal.max_topup_centavos);
      setLedger(entries);
    } catch (err) {
      setLedgerError(
        err instanceof ApiError ? err.message : "Não foi possível carregar o extrato de créditos.",
      );
    } finally {
      setLedgerLoading(false);
    }
  }, [user, page]);

  useEffect(() => {
    if (user) {
      setBalanceCentavos(user.credit_balance_centavos);
      void loadWalletAndLedger();
    }
  }, [user, loadWalletAndLedger]);

  // Poll PENDING topup every 3s until PAID or EXPIRED
  useEffect(() => {
    if (!activeTopup || activeTopup.status !== "PENDING") return;
    const timer = window.setInterval(() => {
      void getCreditTopup(activeTopup.id)
        .then((updated) => {
          setActiveTopup(updated);
          if (updated.status === "PAID") {
            setBalanceCentavos(updated.credit_balance_centavos);
            setTopupNotice({
              variant: "success",
              text: `Recarga de ${formatBrlFromCents(updated.amount_centavos)} confirmada na sua carteira.`,
            });
            void refreshUser();
            void loadWalletAndLedger();
          }
        })
        .catch(() => {
          // Transient polling error ignored
        });
    }, 3000);
    return () => window.clearInterval(timer);
  }, [activeTopup, refreshUser, loadWalletAndLedger]);

  const handleCreateTopup = async (e: React.FormEvent) => {
    e.preventDefault();
    setTopupError(null);
    setTopupNotice(null);

    const amount =
      selectedCentavos !== null ? selectedCentavos : parseBrlInputToCentavos(customInput);
    if (amount === null || amount < minTopup || amount > maxTopup) {
      setTopupError(
        `Informe um valor entre ${formatBrlFromCents(minTopup)} e ${formatBrlFromCents(maxTopup)}.`,
      );
      return;
    }

    setIsCreatingTopup(true);
    try {
      const created = await createPixTopup(amount);
      setActiveTopup(created);
    } catch (err) {
      setTopupError(
        err instanceof ApiError ? err.message : "Não foi possível gerar o Pix de recarga.",
      );
    } finally {
      setIsCreatingTopup(false);
    }
  };

  const handleSyncTopup = async () => {
    if (!activeTopup) return;
    setTopupError(null);
    setTopupNotice(null);
    setIsSyncingTopup(true);
    try {
      const updated = await syncCreditTopup(activeTopup.id);
      setActiveTopup(updated);
      if (updated.status === "PAID") {
        setBalanceCentavos(updated.credit_balance_centavos);
        setTopupNotice({
          variant: "success",
          text: `Recarga de ${formatBrlFromCents(updated.amount_centavos)} confirmada na sua carteira.`,
        });
        await refreshUser();
        await loadWalletAndLedger();
      } else {
        setTopupNotice({
          variant: "info",
          text: "Pagamento ainda não confirmado. Se acabou de pagar, aguarde alguns segundos e tente novamente.",
        });
      }
    } catch (err) {
      setTopupError(
        err instanceof ApiError ? err.message : "Não foi possível verificar a recarga agora.",
      );
    } finally {
      setIsSyncingTopup(false);
    }
  };

  const handleMockApprove = async () => {
    if (!activeTopup) return;
    setTopupError(null);
    setTopupNotice(null);
    setIsMockApproving(true);
    try {
      const updated = await mockApproveCreditTopup(activeTopup.id);
      setActiveTopup(updated);
      setBalanceCentavos(updated.credit_balance_centavos);
      setTopupNotice({
        variant: "success",
        text: `Recarga de ${formatBrlFromCents(updated.amount_centavos)} creditada no saldo.`,
      });
      await refreshUser();
      await loadWalletAndLedger();
    } catch (err) {
      setTopupError(
        err instanceof ApiError ? err.message : "Não foi possível simular a aprovação.",
      );
    } finally {
      setIsMockApproving(false);
    }
  };

  const handleCopyPix = async () => {
    if (!activeTopup?.qr_code) return;
    try {
      await navigator.clipboard.writeText(activeTopup.qr_code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2500);
    } catch {
      // Clipboard blocked
    }
  };

  if (authLoading) {
    return (
      <PageShell>
        <div className="space-y-3 py-20 text-center">
          <Loader2
            size={20}
            strokeWidth={1.5}
            className="mx-auto animate-spin"
            style={{ color: "var(--accent)" }}
          />
          <p className="caption">Carregando carteira</p>
        </div>
      </PageShell>
    );
  }

  if (!user) {
    return (
      <PageShell>
        <div className="pagehead">
          <p className="eyebrow">Sua conta</p>
          <h1 className="h1">Créditos</h1>
          <p className="lead">
            Entre na sua conta para recarregar créditos e pagar renders em 1 clique.
          </p>
        </div>

        <div style={{ marginTop: 32, maxWidth: 680 }}>
          <Panel>
            <p style={{ margin: 0, color: "var(--text-2)" }}>
              Cada movimentação fica registrada em extrato permanente na sua conta.
            </p>
            <div className="actions">
              <Button type="button" variant="primary" onClick={() => openAuthModal()}>
                {config.demo ? "Entrar com conta demo" : "Entrar com código no e-mail"}
              </Button>
            </div>
          </Panel>
        </div>
      </PageShell>
    );
  }

  const showDevMockStrip =
    activeTopup !== null &&
    activeTopup.status === "PENDING" &&
    activeTopup.gateway === "mock" &&
    canSimulatePayments(config);

  const qrImageSrc = activeTopup?.qr_code_base64
    ? activeTopup.qr_code_base64.startsWith("data:")
      ? activeTopup.qr_code_base64
      : `data:image/png;base64,${activeTopup.qr_code_base64}`
    : null;

  const entries: CreditLedgerItem[] = ledger?.items ?? [];

  return (
    <PageShell>
      <div className="pagehead">
        <p className="eyebrow">Sua conta</p>
        <h1 className="h1">Créditos</h1>
        <p className="lead">
          Recarregue via Pix para aprovar renders em 1 clique. Estornos automáticos retornam para
          este saldo.
        </p>
      </div>

      <div className="layout" style={{ marginTop: 32 }}>
        <main className="layout__main space-y-6">
          <Panel>
            {activeTopup && activeTopup.status === "PENDING" ? (
              <div className="space-y-4">
                <div>
                  <h2 className="h2">
                    Pague o Pix de {formatBrlFromCents(activeTopup.amount_centavos)}
                  </h2>
                  <p className="caption">
                    Assim que o Pix for confirmado, o valor entra automaticamente no seu saldo.
                  </p>
                </div>

                <div className="pix">
                  {qrImageSrc && (
                    <div className="pix__qr">
                      <img src={qrImageSrc} alt="QR Code Pix para recarga de créditos" />
                    </div>
                  )}
                  <div>
                    <p className="label">PIX COPIA E COLA</p>
                    <div className="pix__code">{activeTopup.qr_code || "—"}</div>
                    <div className="flex flex-wrap items-center gap-2">
                      <Button type="button" variant="secondary" onClick={handleCopyPix}>
                        {copied ? (
                          <>
                            <Check size={15} strokeWidth={1.75} />
                            Código copiado
                          </>
                        ) : (
                          <>
                            <Copy size={15} strokeWidth={1.5} />
                            Copiar código Pix
                          </>
                        )}
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        loading={isSyncingTopup}
                        onClick={() => void handleSyncTopup()}
                      >
                        <RefreshCw size={14} strokeWidth={1.6} />
                        Já paguei, verificar
                      </Button>
                    </div>
                  </div>
                </div>

                <div
                  className="flex items-center gap-2"
                  style={{ fontSize: 14, color: "var(--text-2)" }}
                  aria-live="polite"
                >
                  <Loader2
                    size={16}
                    strokeWidth={1.5}
                    className="animate-spin"
                    style={{ color: "var(--accent)", flexShrink: 0 }}
                  />
                  <span>Aguardando confirmação do pagamento</span>
                </div>

                {topupError && <Message variant="danger">{topupError}</Message>}
                {topupNotice && (
                  <Message variant={topupNotice.variant}>{topupNotice.text}</Message>
                )}

                <hr className="divider" />

                <div className="actions actions--between">
                  <p className="caption">
                    Quer outro valor? Cobranças Pix não pagas expiram sozinhas em{" "}
                    {config.pix_expiration_minutes} min sem custo.
                  </p>
                  <Button
                    type="button"
                    variant="secondary"
                    onClick={() => {
                      setActiveTopup(null);
                      setTopupError(null);
                      setTopupNotice(null);
                    }}
                  >
                    Escolher outro valor
                  </Button>
                </div>
              </div>
            ) : (
              <>
                <div>
                  <h2 className="h2">Recarregar via Pix</h2>
                  <p className="caption">
                    Escolha um pacote ou informe um valor livre entre {formatBrlFromCents(minTopup)}{" "}
                    e {formatBrlFromCents(maxTopup)}.
                  </p>
                </div>

                <form onSubmit={handleCreateTopup} className="space-y-4" noValidate>
                  <div
                    className="topup-presets"
                    role="group"
                    aria-label="Valores sugeridos de recarga"
                  >
                    {PRESET_TOPUP_CENTAVOS.map((cents) => {
                      const active = selectedCentavos === cents;
                      return (
                        <button
                          key={cents}
                          type="button"
                          className={`topup-preset ${active ? "topup-preset--active" : ""}`}
                          onClick={() => {
                            setSelectedCentavos(cents);
                            setCustomInput("");
                            setTopupError(null);
                          }}
                        >
                          {formatBrlFromCents(cents)}
                        </button>
                      );
                    })}
                    <button
                      type="button"
                      className={`topup-preset ${selectedCentavos === null ? "topup-preset--active" : ""}`}
                      onClick={() => {
                        setSelectedCentavos(null);
                        setTopupError(null);
                      }}
                    >
                      Outro valor
                    </button>
                  </div>

                  {selectedCentavos === null && (
                    <Input
                      id="custom-topup-amount"
                      type="text"
                      inputMode="decimal"
                      label="Valor em reais (R$)"
                      placeholder="35,00"
                      helper={`Mínimo ${formatBrlFromCents(minTopup)} · Máximo ${formatBrlFromCents(maxTopup)}`}
                      value={customInput}
                      onChange={(e) => {
                        setCustomInput(e.target.value);
                        if (topupError) setTopupError(null);
                      }}
                    />
                  )}

                  {topupError && <Message variant="danger">{topupError}</Message>}
                  {topupNotice && (
                    <Message variant={topupNotice.variant}>{topupNotice.text}</Message>
                  )}

                  <div className="actions">
                    <Button type="submit" variant="primary" loading={isCreatingTopup}>
                      Gerar Pix de recarga
                    </Button>
                  </div>
                </form>
              </>
            )}
          </Panel>

          {showDevMockStrip && (
            <aside aria-label="Pagamento simulado" className="devstrip">
              <span>Este Pix é simulado. Aprove aqui para receber os créditos, sem pagar nada.</span>
              <Button
                type="button"
                variant="primary"
                loading={isMockApproving}
                onClick={() => void handleMockApprove()}
              >
                Simular aprovação
              </Button>
            </aside>
          )}

          <Panel>
            <div>
              <h2 className="h2">Extrato</h2>
              <p className="caption">Registro imutável de todas as entradas, débitos e estornos.</p>
            </div>

            {ledgerError && <Message variant="danger">{ledgerError}</Message>}

            {ledgerLoading && !ledger ? (
              <div className="space-y-2 py-8 text-center">
                <Loader2
                  size={18}
                  strokeWidth={1.5}
                  className="mx-auto animate-spin"
                  style={{ color: "var(--accent)" }}
                />
                <p className="caption">Carregando extrato</p>
              </div>
            ) : entries.length === 0 ? (
              <p style={{ margin: 0, color: "var(--text-2)", fontSize: 15 }}>
                Nenhuma movimentação registrada ainda.
              </p>
            ) : (
              <>
                <div className="history-desktop">
                  <table className="table">
                    <thead>
                      <tr>
                        <th>Data</th>
                        <th>Tipo</th>
                        <th>Referência</th>
                        <th style={{ textAlign: "right" }}>Valor</th>
                        <th style={{ textAlign: "right" }}>Saldo após</th>
                      </tr>
                    </thead>
                    <tbody>
                      {entries.map((entry) => {
                        const isCredit = entry.amount_centavos > 0;
                        return (
                          <tr key={entry.id}>
                            <td style={{ whiteSpace: "nowrap", color: "var(--text-2)" }}>
                              {formatDateTimeBr(entry.created_at)}
                            </td>
                            <td style={{ whiteSpace: "nowrap", fontWeight: 500 }}>
                              {LEDGER_TYPE_LABEL_PT[entry.entry_type] ?? entry.entry_type}
                            </td>
                            <td>
                              <div style={{ color: "var(--text-2)" }}>
                                {entry.description || "—"}
                              </div>
                              {entry.job_id && (
                                <Link
                                  to={`/jobs/${entry.job_id}`}
                                  className="caption mono"
                                  style={{ color: "var(--accent)", textDecoration: "none" }}
                                >
                                  Pedido {entry.job_id.slice(0, 8)}
                                </Link>
                              )}
                            </td>
                            <td
                              style={{ textAlign: "right", whiteSpace: "nowrap", fontWeight: 600 }}
                              className={isCredit ? "ledger-amount--pos" : "ledger-amount--neg"}
                            >
                              {formatLedgerDelta(entry.amount_centavos)}
                            </td>
                            <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                              {formatBrlFromCents(entry.balance_after_centavos)}
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                </div>

                <div className="history-mobile">
                  {entries.map((entry) => {
                    const isCredit = entry.amount_centavos > 0;
                    return (
                      <article key={entry.id} className="history-card">
                        <div className="history-card__top">
                          <strong>
                            {LEDGER_TYPE_LABEL_PT[entry.entry_type] ?? entry.entry_type}
                          </strong>
                          <strong
                            className={isCredit ? "ledger-amount--pos" : "ledger-amount--neg"}
                          >
                            {formatLedgerDelta(entry.amount_centavos)}
                          </strong>
                        </div>
                        {entry.description && <p className="caption">{entry.description}</p>}
                        <dl className="history-card__meta">
                          <div>
                            <dt>Data</dt>
                            <dd>{formatDateTimeBr(entry.created_at)}</dd>
                          </div>
                          <div>
                            <dt>Saldo após</dt>
                            <dd>{formatBrlFromCents(entry.balance_after_centavos)}</dd>
                          </div>
                          {entry.job_id && (
                            <div>
                              <dt>Pedido</dt>
                              <dd>
                                <Link
                                  to={`/jobs/${entry.job_id}`}
                                  className="mono"
                                  style={{ color: "var(--accent)" }}
                                >
                                  {entry.job_id.slice(0, 8)}
                                </Link>
                              </dd>
                            </div>
                          )}
                        </dl>
                      </article>
                    );
                  })}
                </div>

                {ledger && ledger.total_pages > 1 && (
                  <div className="actions actions--between">
                    <span className="caption">
                      Página {ledger.page} de {ledger.total_pages}
                    </span>
                    <div className="flex items-center gap-2">
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={page <= 1 || ledgerLoading}
                        onClick={() => setPage((p) => Math.max(1, p - 1))}
                      >
                        Anterior
                      </Button>
                      <Button
                        type="button"
                        variant="secondary"
                        disabled={page >= ledger.total_pages || ledgerLoading}
                        onClick={() => setPage((p) => Math.min(ledger.total_pages, p + 1))}
                      >
                        Próxima
                      </Button>
                    </div>
                  </div>
                )}
              </>
            )}
          </Panel>
        </main>

        <aside className="aside">
          <section className="quote" aria-label="Saldo de créditos">
            <p className="label">SALDO DISPONÍVEL</p>
            <p className="price">{formatBrlFromCents(balanceCentavos)}</p>
            <p className="quote__note">
              Aprovação imediata nos seus próximos renders sem gerar um novo Pix a cada pedido.
            </p>
            <KeyValueList
              items={[
                { label: "Conta", value: <span className="kv__filename">{user.email}</span> },
                { label: "Recarga mínima", value: formatBrlFromCents(minTopup) },
                { label: "Recarga máxima", value: formatBrlFromCents(maxTopup) },
                { label: "Estornos", value: "Automáticos no saldo" },
              ]}
            />
          </section>
        </aside>
      </div>
    </PageShell>
  );
}
