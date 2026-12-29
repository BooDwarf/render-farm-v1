import { Download, Loader2 } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { Link, useNavigate } from "react-router-dom";
import { ApiError, getAccountJobs } from "../api/client";
import type { AccountJobItem, AccountJobsPage as AccountJobsPageData } from "../api/types";
import { Button, LinkButton } from "../components/ui/Button";
import { Message } from "../components/ui/Message";
import { PageShell } from "../components/ui/PageShell";
import { Panel } from "../components/ui/Panel";
import { useAppConfig } from "../context/AppConfigContext";
import { useAuth } from "../context/AuthContext";
import { formatBrlFromCents, formatDateTimeBr } from "../utils/format";
import { formatJobStatusLabelPt, formatTimeRemainingPt } from "../utils/recentJobs";

function formatPaymentMethodPt(method: string | null): string | null {
  if (method === "pix_direct") return "Pix";
  if (method === "credits") return "Créditos";
  return null;
}

function formatHistoryStatusPt(item: AccountJobItem): string {
  if (item.status === "EXPIRED") {
    return item.had_delivered_output
      ? "Concluído (arquivos removidos)"
      : "Expirado (arquivos removidos)";
  }
  return formatJobStatusLabelPt(item.status);
}

function formatRefundNotePt(item: AccountJobItem): string | null {
  if (!item.refunded_amount_cents || item.refunded_amount_cents <= 0) return null;
  const val = formatBrlFromCents(item.refunded_amount_cents);
  return item.refund_type === "partial"
    ? `Estorno parcial · ${val}`
    : `Estornado · ${val}`;
}

function formatPriceColumn(item: AccountJobItem): {
  primary: string;
  secondary: string | null;
  refundNote: string | null;
} {
  const cents = item.paid_amount_cents ?? item.quoted_price_cents;
  const primary = cents != null ? formatBrlFromCents(cents) : "—";
  const methodLabel = formatPaymentMethodPt(item.payment_method);
  return { primary, secondary: methodLabel, refundNote: formatRefundNotePt(item) };
}

function formatFramesColumn(item: AccountJobItem): string {
  if (item.total_frames <= 0) return "—";
  if (item.total_frames === 1) return "1 quadro";
  if (item.rendered_frames > 0 && item.rendered_frames < item.total_frames) {
    return `${item.rendered_frames} de ${item.total_frames}`;
  }
  return `${item.total_frames} quadros`;
}

export function AccountJobsPage() {
  const navigate = useNavigate();
  const { user, loading: authLoading, openAuthModal } = useAuth();
  const { config } = useAppConfig();
  const [page, setPage] = useState(1);
  const [data, setData] = useState<AccountJobsPageData | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const fetchHistory = useCallback(async () => {
    if (!user) return;
    setLoading(true);
    setError(null);
    try {
      const res = await getAccountJobs(page, 20);
      setData(res);
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Não foi possível carregar o histórico de pedidos.");
      }
    } finally {
      setLoading(false);
    }
  }, [user, page]);

  useEffect(() => {
    if (user) {
      void fetchHistory();
    } else {
      setData(null);
    }
  }, [user, fetchHistory]);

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
          <p className="caption">Verificando sessão</p>
        </div>
      </PageShell>
    );
  }

  if (!user) {
    return (
      <PageShell>
        <div className="pagehead">
          <p className="eyebrow">Sua conta</p>
          <h1 className="h1">Meus pedidos</h1>
          <p className="lead">
            Entre na sua conta para consultar todos os seus pedidos e baixar arquivos disponíveis.
          </p>
        </div>

        <div style={{ marginTop: 32, maxWidth: 680 }}>
          <Panel>
            <p style={{ margin: 0, color: "var(--text-2)" }}>
              O histórico dos seus pedidos permanece salvo mesmo depois que os arquivos são
              apagados.
            </p>
            <div className="actions">
              <Button type="button" variant="secondary" onClick={() => navigate("/#comecar")}>
                Novo pedido
              </Button>
              <Button type="button" variant="primary" onClick={() => openAuthModal()}>
                {config.demo ? "Entrar com conta demo" : "Entrar com código no e-mail"}
              </Button>
            </div>
          </Panel>
        </div>
      </PageShell>
    );
  }

  const items = data?.items ?? [];
  const totalCount = data?.total ?? 0;

  return (
    <PageShell>
      <div className="pagehead">
        <p className="eyebrow">Sua conta</p>
        <h1 className="h1">Meus pedidos</h1>
        <p className="lead">
          <span className="mono">{user.email}</span>
          {data && (
            <>
              {" · "}
              {totalCount === 1 ? "1 pedido registrado" : `${totalCount} pedidos registrados`}
            </>
          )}
        </p>
      </div>

      <div style={{ marginTop: 32 }}>
        <Panel>
          {error && <Message variant="danger">{error}</Message>}

          {loading && !data ? (
            <div className="space-y-3 py-10 text-center">
              <Loader2
                size={20}
                strokeWidth={1.5}
                className="mx-auto animate-spin"
                style={{ color: "var(--accent)" }}
              />
              <p className="caption">Carregando histórico</p>
            </div>
          ) : items.length === 0 ? (
            <div className="space-y-4">
              <p style={{ margin: 0, color: "var(--text-2)" }}>
                Você ainda não tem pedidos vinculados a esta conta.
              </p>
              <div className="actions">
                <Button type="button" variant="primary" onClick={() => navigate("/#comecar")}>
                  Enviar primeiro .blend
                </Button>
              </div>
            </div>
          ) : (
            <>
              <div className="history-desktop">
                <table className="table history-table">
                  <thead>
                    <tr>
                      <th>Arquivo</th>
                      <th>Data</th>
                      <th>Quadros</th>
                      <th>Valor</th>
                      <th>Situação</th>
                      <th style={{ textAlign: "right" }}>Ação</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.map((item) => {
                      const price = formatPriceColumn(item);
                      const statusText = formatHistoryStatusPt(item);
                      const isExpired = item.status === "EXPIRED";

                      return (
                        <tr key={item.id}>
                          <td className="history-table__file">
                            <span className="kv__filename" title={item.original_filename}>
                              {item.original_filename}
                            </span>
                            <span className="caption mono">{item.id.slice(0, 8)}</span>
                          </td>
                          <td style={{ whiteSpace: "nowrap", color: "var(--text-2)" }}>
                            {formatDateTimeBr(item.created_at)}
                          </td>
                          <td style={{ whiteSpace: "nowrap" }}>{formatFramesColumn(item)}</td>
                          <td style={{ whiteSpace: "nowrap" }}>
                            <div>{price.primary}</div>
                            {price.secondary && <span className="caption">{price.secondary}</span>}
                            {price.refundNote && (
                              <div className="caption ledger-amount--pos">{price.refundNote}</div>
                            )}
                          </td>
                          <td>
                            <div
                              style={{
                                color: isExpired ? "var(--text-3)" : "var(--text)",
                                fontWeight: isExpired ? 400 : 500,
                              }}
                            >
                              {statusText}
                            </div>
                            {item.files_available && item.expires_at && (
                              <span className="caption">
                                Disponível · {formatTimeRemainingPt(item.expires_at)}
                              </span>
                            )}
                          </td>
                          <td style={{ textAlign: "right", whiteSpace: "nowrap" }}>
                            <div className="history-actions">
                              {item.files_available && item.output_download_url ? (
                                <>
                                  <LinkButton
                                    href={item.output_download_url}
                                    download
                                    variant="primary"
                                    style={{ height: 36, padding: "0 14px", fontSize: 13 }}
                                  >
                                    <Download size={14} strokeWidth={1.75} />
                                    Baixar .zip
                                  </LinkButton>
                                  <Link
                                    to={`/jobs/${item.id}`}
                                    className="btn btn--ghost"
                                    style={{ height: 36, fontSize: 13 }}
                                  >
                                    Detalhes
                                  </Link>
                                </>
                              ) : isExpired ? (
                                <Link
                                  to={`/jobs/${item.id}`}
                                  className="btn btn--ghost"
                                  style={{ height: 36, fontSize: 13 }}
                                >
                                  Ver registro
                                </Link>
                              ) : (
                                <Link
                                  to={`/jobs/${item.id}`}
                                  className="btn btn--secondary"
                                  style={{ height: 36, padding: "0 14px", fontSize: 13 }}
                                >
                                  Abrir pedido
                                </Link>
                              )}
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>

              <div className="history-mobile">
                {items.map((item) => {
                  const price = formatPriceColumn(item);
                  const statusText = formatHistoryStatusPt(item);
                  const isExpired = item.status === "EXPIRED";

                  return (
                    <article key={item.id} className="history-card">
                      <div className="history-card__top">
                        <strong className="history-card__name mono" title={item.original_filename}>
                          {item.original_filename}
                        </strong>
                        <span className="caption mono">{item.id.slice(0, 8)}</span>
                      </div>

                      <p
                        className="history-card__status"
                        style={{ color: isExpired ? "var(--text-3)" : "var(--text)" }}
                      >
                        {statusText}
                      </p>

                      {item.files_available && item.expires_at && (
                        <p className="caption">
                          Disponível · {formatTimeRemainingPt(item.expires_at)}
                        </p>
                      )}

                      <dl className="history-card__meta">
                        <div>
                          <dt>Data</dt>
                          <dd>{formatDateTimeBr(item.created_at)}</dd>
                        </div>
                        <div>
                          <dt>Quadros</dt>
                          <dd>{formatFramesColumn(item)}</dd>
                        </div>
                        <div>
                          <dt>Valor</dt>
                          <dd>
                            {price.primary}
                            {price.secondary ? ` · ${price.secondary}` : ""}
                          </dd>
                        </div>
                        {price.refundNote && (
                          <div>
                            <dt>Estorno</dt>
                            <dd className="ledger-amount--pos">{price.refundNote}</dd>
                          </div>
                        )}
                      </dl>

                      <div className="history-card__actions">
                        {item.files_available && item.output_download_url ? (
                          <>
                            <LinkButton
                              href={item.output_download_url}
                              download
                              variant="primary"
                              block
                            >
                              <Download size={15} strokeWidth={1.75} />
                              Baixar .zip
                            </LinkButton>
                            <Link to={`/jobs/${item.id}`} className="btn btn--secondary btn--block">
                              Ver detalhes
                            </Link>
                          </>
                        ) : isExpired ? (
                          <Link to={`/jobs/${item.id}`} className="btn btn--secondary btn--block">
                            Ver registro
                          </Link>
                        ) : (
                          <Link to={`/jobs/${item.id}`} className="btn btn--secondary btn--block">
                            Abrir pedido
                          </Link>
                        )}
                      </div>
                    </article>
                  );
                })}
              </div>

              {data && data.total_pages > 1 && (
                <div className="actions actions--between" style={{ paddingTop: 8 }}>
                  <span className="caption">
                    Página {data.page} de {data.total_pages}
                  </span>
                  <div className="flex items-center gap-2">
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={page <= 1 || loading}
                      onClick={() => setPage((p) => Math.max(1, p - 1))}
                    >
                      Anterior
                    </Button>
                    <Button
                      type="button"
                      variant="secondary"
                      disabled={page >= data.total_pages || loading}
                      onClick={() => setPage((p) => Math.min(data.total_pages, p + 1))}
                    >
                      Próxima
                    </Button>
                  </div>
                </div>
              )}
            </>
          )}
        </Panel>
      </div>
    </PageShell>
  );
}
