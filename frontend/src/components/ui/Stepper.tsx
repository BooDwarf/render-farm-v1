import { Check } from "lucide-react";
import type { JobStatus } from "../../api/types";

export const FLOW_STEPS = [
  { id: 1, label: "Envio" },
  { id: 2, label: "Diagnóstico" },
  { id: 3, label: "Orçamento" },
  { id: 4, label: "Pagamento" },
  { id: 5, label: "Acompanhar" },
] as const;

export function getFlowStep(status: JobStatus | null, hasActivePix: boolean): number {
  if (!status || status === "CREATED" || status === "UPLOADED") return 1;
  if (status === "INSPECTING" || status === "INSPECTED" || status === "REJECTED") return 2;
  if (status === "PREVIEWING") return 3;
  if (status === "AWAITING_PAYMENT") return hasActivePix ? 4 : 3;
  return 5;
}

interface StepperProps {
  currentStep: number;
}

export function Stepper({ currentStep }: StepperProps) {
  const clamped = Math.min(FLOW_STEPS.length, Math.max(1, currentStep));
  const active = FLOW_STEPS[clamped - 1];

  return (
    <nav aria-label="Etapas do pedido">
      <ol className="stepper">
        {FLOW_STEPS.map((step) => {
          const isDone = step.id < clamped;
          const isCurrent = step.id === clamped;
          const stepClass = isDone
            ? "step step--done"
            : isCurrent
              ? "step step--current"
              : "step";

          return (
            <li
              key={step.id}
              aria-current={isCurrent ? "step" : undefined}
              className={stepClass}
            >
              {isDone && <Check size={14} strokeWidth={1.75} aria-hidden="true" />}
              <span>{step.label}</span>
            </li>
          );
        })}
      </ol>

      <div className="stepper-mobile">
        <span>
          Etapa {clamped} de {FLOW_STEPS.length} · {active.label}
        </span>
        <div className="segbar" aria-hidden="true">
          {FLOW_STEPS.map((step) => (
            <i key={step.id} className={step.id <= clamped ? "on" : undefined} />
          ))}
        </div>
      </div>
    </nav>
  );
}
