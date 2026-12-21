import { AlertCircle, Check, Info } from "lucide-react";
import type { ReactNode } from "react";

interface MessageProps {
  variant: "info" | "success" | "danger";
  children: ReactNode;
}

export function Message({ variant, children }: MessageProps) {
  if (variant === "info") {
    return (
      <div className="msg msg--info">
        <Info
          size={16}
          strokeWidth={1.5}
          style={{ marginTop: 2, flexShrink: 0, color: "var(--text-3)" }}
        />
        <span>{children}</span>
      </div>
    );
  }

  if (variant === "success") {
    return (
      <div role="status" className="msg msg--success">
        <Check
          size={16}
          strokeWidth={1.75}
          style={{ marginTop: 2, flexShrink: 0, color: "var(--success)" }}
        />
        <span>{children}</span>
      </div>
    );
  }

  return (
    <div role="alert" className="msg msg--error">
      <AlertCircle
        size={16}
        strokeWidth={1.75}
        style={{ marginTop: 2, flexShrink: 0, color: "var(--danger)" }}
      />
      <span>{children}</span>
    </div>
  );
}
