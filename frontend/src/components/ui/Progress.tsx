interface ProgressProps {
  label: string;
  percent: number;
  done?: boolean;
}

export function Progress({ label, percent, done = false }: ProgressProps) {
  const clamped = Math.min(100, Math.max(0, Math.round(percent)));

  return (
    <div className={done ? "progress progress--done" : "progress"} aria-live="polite">
      <div className="progress__meta">
        <span>{label}</span>
        <span>{clamped}%</span>
      </div>
      <div
        role="progressbar"
        aria-valuenow={clamped}
        aria-valuemin={0}
        aria-valuemax={100}
        aria-label={label}
        className="progress__track"
      >
        <div className="progress__fill" style={{ width: `${clamped}%` }} />
      </div>
    </div>
  );
}
