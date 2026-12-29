import { Loader2, RefreshCw, ShieldAlert, Wrench } from "lucide-react";
import { useCallback, useEffect, useMemo, useState } from "react";
import {
  adjustAdminCredits,
  ApiError,
  getAdminJobs,
  getAdminOverview,
  reconcileAdminJob,
  runAdminCleanup,
  runAdminReconcile,
} from "../api/client";
import type { AdminJobFilters, AdminJobItem, AdminJobsPage, AdminOverview } from "../api/types";
import { Button } from "../components/ui/Button";
import { Input } from "../components/ui/Input";
import { Message } from "../components/ui/Message";
import { PageShell } from "../components/ui/PageShell";
import { Panel } from "../components/ui/Panel";
import { useAppConfig } from "../context/AppConfigContext";
import { useAuth } from "../context/AuthContext";
import { formatBrlFromCents, formatDateTimeBr, formatDurationSec } from "../utils/format";

const JOB_STATUSES = [
  "",
  "CREATED",
  "UPLOADED",
  "INSPECTING",
  "INSPECTED",
  "REJECTED",
  "PREVIEWING",
  "AWAITING_PAYMENT",
  "PAID",
  "QUEUED",
  "RENDERING",
  "PACKAGING",
  "DONE",
  "PAUSED_BUDGET_CAP",
  "FAILED",
  "EXPIRED",
];

function parseBrlToCentavos(raw: string): number | null {
  const trimmed = raw.trim().replace(/^R\$\s*/i, "").replace(/\./g, "").replace(",", ".");
  const sign = trimmed.startsWith("-") ? -1 : 1;
  const unsigned = trimmed.replace(/^-/, "");
  if (!unsigned || !/^\d+(\.\d{1,2})?$/.test(unsigned)) return null;
  const [wholeStr, centsStr = ""] = unsigned.split(".");
  const whole = Number.parseInt(wholeStr, 10);
  const cents = Number.parseInt(centsStr.padEnd(2, "0"), 10);
  if (Number.isNaN(whole) || Number.isNaN(cents)) return null;
  const value = sign * (whole * 100 + cents);
  return value === 0 ? null : value;
}

function summarizeActions(actions: string[]): string {
  if (actions.length === 0) return "Nenhuma ação executada.";
  return actions.slice(0, 4).join(" · ") + (actions.length > 4 ? ` · +${actions.length - 4}` : "");
}

function statusClass(status: string): string {
  if (status === "FAILED" || status === "EXPIRED") return "admin-status admin-status--danger";
  if (status === "DONE") return "admin-status admin-status--success";
  if (["PAID", "QUEUED", "RENDERING", "PACKAGING", "PREVIEWING"].includes(status)) {
    return "admin-status admin-status--active";
  }
  return "admin-status";
}

function MetricCard({ label, value, note }: { label: string; value: string; note?: string }) {
  return (
    <article className="admin-metric">
      <span className="label">{label}</span>
      <strong>{value}</strong>
      {note && <small>{note}</small>}
    </article>
  );
}

type Notice = { variant: "info" | "success" | "danger"; text: string } | null;
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function newIdempotencyKey(): string {
  return typeof crypto !== "undefined" && typeof crypto.randomUUID === "function"
    ? `admin-adjust-${crypto.randomUUID()}`
    : `admin-adjust-${Date.now()}-${Math.random().toString(36).slice(2, 10)}`;
}

export function AdminPage() {
  const { user, loading: authLoading, openAuthModal } = useAuth();
  const { config } = useAppConfig();
  // The API also refuses these actions for demo visitors; hiding them avoids dead buttons.
  const canOperate = !config.demo;
  const [overview, setOverview] = useState<AdminOverview | null>(null);
  const [jobsPage, setJobsPage] = useState<AdminJobsPage | null>(null);
  const [draftFilters, setDraftFilters] = useState<AdminJobFilters>({});
  const [filters, setFilters] = useState<AdminJobFilters>({});
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [accessDenied, setAccessDenied] = useState(false);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [maintenanceBusy, setMaintenanceBusy] = useState<"reconcile" | "cleanup" | null>(null);
  const [rowBusyId, setRowBusyId] = useState<string | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [adjustUserId, setAdjustUserId] = useState("");
  const [adjustAmount, setAdjustAmount] = useState("");
  const [adjustReason, setAdjustReason] = useState("");
  const [adjustKey, setAdjustKey] = useState(newIdempotencyKey);
  const [adjustBusy, setAdjustBusy] = useState(false);
  const [adjustError, setAdjustError] = useState<string | null>(null);
  const [adjustNotice, setAdjustNotice] = useState<string | null>(null);

  const loadAll = useCallback(async () => {
    if (!user) return;
    setLoading(true);
    setLoadError(null);
    try {
      const [nextOverview, nextJobs] = await Promise.all([
        getAdminOverview(),
        getAdminJobs(filters, page, 25),
      ]);
      setOverview(nextOverview);
      setJobsPage(nextJobs);
      setAccessDenied(false);
    } catch (err) {
      if (err instanceof ApiError && [401, 403, 404].includes(err.status)) {
        setAccessDenied(true);
      } else {
        setLoadError(
          err instanceof ApiError ? err.message : "Não foi possível carregar o painel administrativo.",
        );
      }
    } finally {
      setLoading(false);
    }
  }, [user, filters, page]);

  useEffect(() => {
    if (user) void loadAll();
  }, [user, loadAll]);

  const statusRows = useMemo(
    () => overview ? Object.entries(overview.jobs_by_status).sort((a, b) => b[1] - a[1]) : [],
    [overview],
  );

  const applyFilters = (event: React.FormEvent) => {
    event.preventDefault();
    setPage(1);
    setFilters({ ...draftFilters });
  };

  const clearFilters = () => {
    setDraftFilters({});
    setFilters({});
    setPage(1);
  };

  const runMaintenance = async (kind: "reconcile" | "cleanup") => {
    if (kind === "cleanup" && !window.confirm("Expirar pedidos vencidos e apagar seus arquivos agora?")) {
      return;
    }
    setMaintenanceBusy(kind);
    setNotice(null);
    try {
      if (kind === "reconcile") {
        const result = await runAdminReconcile();
        setNotice({
          variant: "success",
          text: `Reconciliação concluída: ${result.synced_payments} pagamentos, ${result.synced_topups} recargas, ${result.retried_paid_dispatches} reenvios e ${result.refunded_payments + result.refunded_credit_jobs} estornos. ${summarizeActions(result.actions)}`,
        });
      } else {
        const result = await runAdminCleanup();
        setNotice({
          variant: "success",
          text: `Limpeza concluída: ${result.expired_jobs_count} pedidos expirados e ${result.deleted_objects_count} arquivos removidos.`,
        });
      }
      await loadAll();
    } catch (err) {
      setNotice({
        variant: "danger",
        text: err instanceof ApiError ? err.message : "A rotina de manutenção falhou.",
      });
    } finally {
      setMaintenanceBusy(null);
    }
  };

  const reconcileRow = async (job: AdminJobItem) => {
    setRowBusyId(job.id);
    setNotice(null);
    try {
      const result = await reconcileAdminJob(job.id);
      setNotice({
        variant: "success",
        text: `Pedido ${job.id.slice(0, 8)} reconciliado. ${summarizeActions(result.actions)}`,
      });
      await loadAll();
    } catch (err) {
      setNotice({
        variant: "danger",
        text: err instanceof ApiError ? err.message : "Não foi possível reconciliar o pedido.",
      });
    } finally {
      setRowBusyId(null);
    }
  };

  const prefillAdjust = (userId: string) => {
    setAdjustUserId(userId);
    setAdjustError(null);
    setAdjustNotice(null);
    document.getElementById("admin-adjust")?.scrollIntoView({ behavior: "smooth" });
  };

  const submitAdjustment = async (event: React.FormEvent) => {
    event.preventDefault();
    setAdjustError(null);
    setAdjustNotice(null);
    const userId = adjustUserId.trim();
    const amount = parseBrlToCentavos(adjustAmount);
    const reason = adjustReason.trim();
    if (!UUID_RE.test(userId)) {
      setAdjustError("Informe o ID da conta (UUID) do cliente.");
      return;
    }
    if (amount === null) {
      setAdjustError("Informe um valor diferente de zero, como 10,00 ou -5,00.");
      return;
    }
    if (reason.length < 3) {
      setAdjustError("Descreva o motivo do ajuste com pelo menos 3 caracteres.");
      return;
    }
    const operation = amount > 0 ? "creditar" : "debitar";
    if (!window.confirm(`Confirmar: ${operation} ${formatBrlFromCents(Math.abs(amount))} na conta ${userId.slice(0, 8)}?`)) {
      return;
    }
    setAdjustBusy(true);
    try {
      const result = await adjustAdminCredits(userId, {
        amountCentavos: amount,
        reason,
        idempotencyKey: adjustKey,
      });
      setAdjustNotice(
        `${result.created ? "Ajuste registrado" : "Ajuste já registrado"}. Saldo após: ${formatBrlFromCents(result.balance_after_centavos)}.`,
      );
      setAdjustKey(newIdempotencyKey());
      setAdjustAmount("");
      setAdjustReason("");
      await loadAll();
    } catch (err) {
      setAdjustError(
        err instanceof ApiError ? err.message : "Não foi possível registrar o ajuste de créditos.",
      );
    } finally {
      setAdjustBusy(false);
    }
  };

  if (authLoading) {
    return (
      <PageShell>
        <div className="py-20 text-center">
          <Loader2 size={20} className="mx-auto animate-spin" style={{ color: "var(--accent)" }} />
          <p className="caption">Verificando acesso administrativo</p>
        </div>
      </PageShell>
    );
  }

  if (!user) {
    return (
      <PageShell>
        <div className="pagehead">
          <p className="eyebrow">Operações</p>
          <h1 className="h1">Painel administrativo</h1>
          <p className="lead">Entre com uma conta autorizada para acessar as rotinas operacionais.</p>
        </div>
        <Panel className="admin-section">
          <div className="admin-denied">
            <ShieldAlert size={20} style={{ color: "var(--text-3)", flexShrink: 0 }} />
            <div>
              <h2 className="h2">Autenticação necessária</h2>
              <p className="caption">
                {config.demo
                  ? "Na demonstração, qualquer conta demo pode ver o painel, sem alterar nada."
                  : "O acesso é liberado somente para e-mails na lista administrativa."}
              </p>
            </div>
          </div>
          <div className="actions">
            <Button type="button" onClick={() => openAuthModal()}>
              {config.demo ? "Entrar com conta demo" : "Entrar com código no e-mail"}
            </Button>
          </div>
        </Panel>
      </PageShell>
    );
  }

  if (accessDenied) {
    return (
      <PageShell>
        <div className="pagehead">
          <p className="eyebrow">Operações</p>
          <h1 className="h1">Acesso negado</h1>
          <p className="lead">A conta conectada não tem permissão para abrir este painel.</p>
        </div>
        <Panel className="admin-section">
          <div className="admin-denied">
            <ShieldAlert size={20} style={{ color: "var(--danger)", flexShrink: 0 }} />
            <p style={{ margin: 0, color: "var(--text-2)" }}>
              Confirme se <span className="mono">{user.email}</span> está configurado em ADMIN_EMAILS.
            </p>
          </div>
        </Panel>
      </PageShell>
    );
  }

  return (
    <PageShell>
      <div className="pagehead">
        <p className="eyebrow">Operações</p>
        <h1 className="h1">Painel administrativo</h1>
        <p className="lead">Acompanhe receita, pedidos travados e rotinas de recuperação.</p>
      </div>

      {loadError && <Message variant="danger">{loadError}</Message>}
      {notice && <div className="admin-section"><Message variant={notice.variant}>{notice.text}</Message></div>}

      <section className="admin-metrics admin-section" aria-label="Visão geral">
        <MetricCard label="Receita total" value={formatBrlFromCents(overview?.total_revenue_centavos)} note={`Pix ${formatBrlFromCents(overview?.pix_revenue_centavos)} · Créditos ${formatBrlFromCents(overview?.credits_revenue_centavos)}`} />
        <MetricCard label="Pedidos" value={String(overview?.total_jobs ?? 0)} note={statusRows.slice(0, 3).map(([status, count]) => `${status} ${count}`).join(" · ") || "Nenhum pedido"} />
        <MetricCard label="Travados" value={String(overview?.stuck_jobs_count ?? 0)} note={`${overview?.failed_jobs_count ?? 0} pedidos com falha`} />
        <MetricCard label="Créditos em carteira" value={formatBrlFromCents(overview?.total_user_credit_liability_centavos)} note="Passivo total dos clientes" />
      </section>

      <Panel className="admin-section">
        <div className="panel-heading">
          <div><p className="label">MANUTENÇÃO</p><h2 className="h2">Rotinas operacionais</h2></div>
          <Button type="button" variant="ghost" loading={loading} onClick={() => void loadAll()}>
            <RefreshCw size={15} /> Atualizar
          </Button>
        </div>
        {!canOperate ? (
          <p className="caption">
            Somente leitura na demonstração. O servidor roda estas rotinas sozinho a cada minuto.
          </p>
        ) : (
        <div className="admin-bar">
          <Button type="button" variant="secondary" loading={maintenanceBusy === "reconcile"} disabled={maintenanceBusy !== null} onClick={() => void runMaintenance("reconcile")}>
            <Wrench size={15} /> Reconciliar pagamentos e jobs
          </Button>
          <Button type="button" variant="secondary" loading={maintenanceBusy === "cleanup"} disabled={maintenanceBusy !== null} onClick={() => void runMaintenance("cleanup")}>
            Executar limpeza de expirados
          </Button>
        </div>
        )}
      </Panel>

      <Panel className="admin-section">
        <div><h2 className="h2">Pedidos</h2><p className="caption">Filtre por estado, cliente ou provedor e reconcilie um pedido específico.</p></div>
        <form className="admin-filters" onSubmit={applyFilters}>
          <div className="field">
            <label htmlFor="admin-status">Estado</label>
            <select id="admin-status" className="input admin-select" value={draftFilters.status ?? ""} onChange={(e) => setDraftFilters((current) => ({ ...current, status: e.target.value }))}>
              {JOB_STATUSES.map((status) => <option key={status || "all"} value={status}>{status || "Todos"}</option>)}
            </select>
          </div>
          <Input id="admin-email" label="E-mail" placeholder="cliente@exemplo.com" value={draftFilters.email ?? ""} onChange={(e) => setDraftFilters((current) => ({ ...current, email: e.target.value }))} />
          <Input id="admin-provider" label="Provedor" placeholder="local ou modal" value={draftFilters.provider ?? ""} onChange={(e) => setDraftFilters((current) => ({ ...current, provider: e.target.value }))} />
          <label className="admin-check"><input type="checkbox" checked={Boolean(draftFilters.stuckOnly)} onChange={(e) => setDraftFilters((current) => ({ ...current, stuckOnly: e.target.checked }))} />Só travados</label>
          <div className="admin-filters__actions"><Button type="submit" variant="secondary">Filtrar</Button><Button type="button" variant="ghost" onClick={clearFilters}>Limpar</Button></div>
        </form>
        {loading && !jobsPage ? (
          <div className="py-8 text-center">
            <Loader2 size={18} className="mx-auto animate-spin" style={{ color: "var(--accent)" }} />
            <p className="caption">Carregando pedidos</p>
          </div>
        ) : !jobsPage?.items.length ? (
          <p style={{ margin: 0, color: "var(--text-2)" }}>Nenhum pedido encontrado.</p>
        ) : (
          <>
            <div className="admin-table-wrap">
              <table className="table">
                <thead>
                  <tr>
                    <th>Pedido / cliente</th>
                    <th>Estado</th>
                    <th>Valor</th>
                    <th>GPU / provedor</th>
                    <th>Atualizado</th>
                    <th aria-label="Ações" />
                  </tr>
                </thead>
                <tbody>
                  {jobsPage.items.map((job) => (
                    <tr key={job.id}>
                      <td>
                        <strong className="mono" style={{ display: "block", fontSize: 13 }}>{job.id.slice(0, 8)}</strong>
                        <span style={{ display: "block", color: "var(--text-2)" }}>{job.user_email}</span>
                        <span className="caption mono" title={job.original_filename}>{job.original_filename}</span>
                      </td>
                      <td>
                        <span className={statusClass(job.status)}>{job.status}</span>
                        {job.is_stuck && <span style={{ display: "block", color: "var(--danger)", fontSize: 12 }}>Travado</span>}
                        {job.error_message && <span className="caption" title={job.error_message} style={{ display: "block", maxWidth: 180 }}>Com erro</span>}
                      </td>
                      <td>
                        {formatBrlFromCents(job.quoted_price_centavos)}
                        <span className="caption" style={{ display: "block" }}>
                          {job.payment_method === "credits" ? "Créditos" : job.payment_method === "pix_direct" ? "Pix" : job.payment_method || "—"}
                        </span>
                      </td>
                      <td>
                        {formatDurationSec(job.estimated_gpu_seconds)}
                        <span className="caption" style={{ display: "block" }}>{job.provider || "—"}</span>
                      </td>
                      <td style={{ whiteSpace: "nowrap" }}>{formatDateTimeBr(job.updated_at)}</td>
                      <td style={{ textAlign: "right" }}>
                        <div className="admin-row-actions">
                          {canOperate && job.user_id && (
                            <Button type="button" variant="ghost" onClick={() => prefillAdjust(job.user_id!)}>
                              Ajustar saldo
                            </Button>
                          )}
                          {canOperate && (
                            <Button type="button" variant="secondary" loading={rowBusyId === job.id} disabled={rowBusyId !== null} onClick={() => void reconcileRow(job)}>
                              Reconciliar
                            </Button>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="actions actions--between">
              <span className="caption">{jobsPage.total} pedidos · página {jobsPage.page} de {jobsPage.total_pages}</span>
              <div className="admin-bar">
                <Button type="button" variant="secondary" disabled={page <= 1 || loading} onClick={() => setPage((current) => Math.max(1, current - 1))}>Anterior</Button>
                <Button type="button" variant="secondary" disabled={page >= jobsPage.total_pages || loading} onClick={() => setPage((current) => Math.min(jobsPage.total_pages, current + 1))}>Próxima</Button>
              </div>
            </div>
          </>
        )}
      </Panel>

      {canOperate && <Panel className="admin-section">
        <div>
          <h2 className="h2">Ajuste manual de créditos</h2>
          <p className="caption">Use valor positivo para crédito e negativo para débito. Cada envio usa uma chave idempotente.</p>
        </div>
        <form id="admin-adjust" className="admin-adjust" onSubmit={submitAdjustment} noValidate>
          <Input id="admin-adjust-user" label="ID da conta" placeholder="UUID do usuário" value={adjustUserId} onChange={(e) => { setAdjustUserId(e.target.value); setAdjustError(null); }} />
          <Input id="admin-adjust-amount" label="Valor em reais" placeholder="10,00 ou -5,00" inputMode="decimal" value={adjustAmount} onChange={(e) => { setAdjustAmount(e.target.value); setAdjustError(null); }} />
          <Input id="admin-adjust-reason" label="Motivo auditável" placeholder="Correção aprovada no atendimento" value={adjustReason} onChange={(e) => { setAdjustReason(e.target.value); setAdjustError(null); }} />
          <p className="caption mono">Chave: {adjustKey}</p>
          {adjustError && <Message variant="danger">{adjustError}</Message>}
          {adjustNotice && <Message variant="success">{adjustNotice}</Message>}
          <div className="actions">
            <Button type="submit" loading={adjustBusy}>Registrar ajuste</Button>
          </div>
        </form>
      </Panel>}
    </PageShell>
  );
}
