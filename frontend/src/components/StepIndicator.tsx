import { Check } from "lucide-react";
import type { JobStatus } from "../api/types";

const STEPS = [
  { id: 1, label: "Upload" },
  { id: 2, label: "Diagnóstico" },
  { id: 3, label: "Prévias e Orçamento" },
  { id: 4, label: "Pix" },
  { id: 5, label: "Acompanhamento" },
] as const;

export function getActiveStepFromStatus(
  status: JobStatus | null,
  hasActivePix: boolean,
): number {
  if (!status || status === "CREATED" || status === "UPLOADED") return 1;
  if (status === "INSPECTING" || status === "INSPECTED" || status === "REJECTED") return 2;
  if (status === "PREVIEWING") return 3;
  if (status === "AWAITING_PAYMENT") return hasActivePix ? 4 : 3;
  return 5;
}

interface StepIndicatorProps {
  currentStep: number;
}

export function StepIndicator({ currentStep }: StepIndicatorProps) {
  return (
    <nav aria-label="Etapas do pedido" className="w-full">
      <ol className="grid grid-cols-5 gap-2">
        {STEPS.map((step) => {
          const isDone = step.id < currentStep;
          const isCurrent = step.id === currentStep;
          return (
            <li key={step.id} className="flex flex-col items-center gap-2 text-center">
              <div className="flex w-full items-center">
                <div
                  className={`h-0.5 flex-1 ${
                    step.id === 1
                      ? "bg-transparent"
                      : isDone || isCurrent
                        ? "bg-orange-500"
                        : "bg-slate-800"
                  }`}
                />
                <div
                  className={`flex h-8 w-8 shrink-0 items-center justify-center rounded-full border text-xs font-semibold transition-colors ${
                    isDone
                      ? "border-emerald-500 bg-emerald-500/20 text-emerald-300"
                      : isCurrent
                        ? "border-orange-500 bg-orange-500 text-slate-950"
                        : "border-slate-700 bg-slate-900 text-slate-500"
                  }`}
                >
                  {isDone ? <Check className="h-4 w-4" /> : step.id}
                </div>
                <div
                  className={`h-0.5 flex-1 ${
                    step.id === STEPS.length
                      ? "bg-transparent"
                      : isDone
                        ? "bg-orange-500"
                        : "bg-slate-800"
                  }`}
                />
              </div>
              <span
                className={`text-xs font-medium leading-tight ${
                  isCurrent
                    ? "text-orange-400"
                    : isDone
                      ? "text-slate-200"
                      : "text-slate-500"
                }`}
              >
                {step.label}
              </span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
