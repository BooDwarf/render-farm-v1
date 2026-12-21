export function formatBytes(bytes: number): string {
  if (bytes <= 0) return "0 B";
  const units = ["B", "KB", "MB", "GB"];
  const idx = Math.min(units.length - 1, Math.floor(Math.log(bytes) / Math.log(1024)));
  const value = bytes / 1024 ** idx;
  const formatted =
    idx === 0 ? String(Math.round(value)) : value.toFixed(1).replace(/\.0$/, "").replace(".", ",");
  return `${formatted} ${units[idx]}`;
}

export function formatBrlFromCents(cents: number | null | undefined): string {
  if (cents == null) return "—";
  return new Intl.NumberFormat("pt-BR", {
    style: "currency",
    currency: "BRL",
  }).format(cents / 100);
}

export function formatSecondsPt(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  return `${seconds.toFixed(1).replace(".", ",")} s`;
}

export function formatDurationSec(seconds: number | null | undefined): string {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  if (seconds < 60) {
    return `${seconds.toFixed(1).replace(/\.0$/, "").replace(".", ",")} s`;
  }
  const mins = Math.floor(seconds / 60);
  const remSec = Math.round(seconds % 60);
  if (mins < 60) {
    return remSec > 0 ? `${mins} min ${remSec} s` : `${mins} min`;
  }
  const hours = Math.floor(mins / 60);
  const remMins = mins % 60;
  return remMins > 0 ? `${hours} h ${remMins} min` : `${hours} h`;
}

export function formatDateTimeBr(isoString: string | null | undefined): string {
  if (!isoString) return "—";
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "—";
  return new Intl.DateTimeFormat("pt-BR", {
    dateStyle: "short",
    timeStyle: "short",
  }).format(date);
}

export function formatHoursPt(hours: number): string {
  return hours === 1 ? "1 hora" : `${hours} horas`;
}

/** "5.3.31" becomes "5.3": the last number in a .blend is an internal file revision. */
export function formatBlenderVersion(version: string): string {
  return version.split(".").slice(0, 2).join(".");
}
