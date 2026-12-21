import { Loader2 } from "lucide-react";
import type { AnchorHTMLAttributes, ButtonHTMLAttributes, ReactNode } from "react";

export type ButtonVariant = "primary" | "secondary" | "ghost";

const VARIANT_MAP: Record<ButtonVariant, string> = {
  primary: "btn btn--primary",
  secondary: "btn btn--secondary",
  ghost: "btn btn--ghost",
};

interface ButtonProps extends ButtonHTMLAttributes<HTMLButtonElement> {
  variant?: ButtonVariant;
  loading?: boolean;
  block?: boolean;
  children: ReactNode;
}

export function Button({
  variant = "primary",
  loading = false,
  block = false,
  disabled,
  className = "",
  children,
  ...rest
}: ButtonProps) {
  const classes = [VARIANT_MAP[variant], block ? "btn--block" : "", className]
    .filter(Boolean)
    .join(" ");

  return (
    <button {...rest} disabled={disabled || loading} className={classes}>
      <span
        className="inline-flex items-center gap-2"
        style={{ opacity: loading ? 0 : 1 }}
      >
        {children}
      </span>
      {loading && (
        <span
          className="absolute inset-0 flex items-center justify-center"
          aria-hidden="true"
        >
          <Loader2 size={16} strokeWidth={1.5} className="animate-spin" />
        </span>
      )}
    </button>
  );
}

interface LinkButtonProps extends AnchorHTMLAttributes<HTMLAnchorElement> {
  variant?: ButtonVariant;
  block?: boolean;
  children: ReactNode;
}

export function LinkButton({
  variant = "primary",
  block = false,
  className = "",
  children,
  ...rest
}: LinkButtonProps) {
  const classes = [VARIANT_MAP[variant], block ? "btn--block" : "", className]
    .filter(Boolean)
    .join(" ");

  return (
    <a {...rest} className={classes}>
      <span className="inline-flex items-center gap-2">{children}</span>
    </a>
  );
}
