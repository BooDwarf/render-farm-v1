import type { InputHTMLAttributes } from "react";

interface InputProps extends InputHTMLAttributes<HTMLInputElement> {
  id: string;
  label: string;
  error?: string | null;
  helper?: string;
}

export function Input({ id, label, error, helper, className = "", ...rest }: InputProps) {
  const hasError = Boolean(error);
  const describedBy = hasError ? `${id}-error` : helper ? `${id}-helper` : undefined;

  return (
    <div className="field">
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        aria-invalid={hasError || undefined}
        aria-describedby={describedBy}
        {...rest}
        className={`input ${hasError ? "input--error" : ""} ${className}`.trim()}
      />
      {hasError ? (
        <p id={`${id}-error`} className="error-text">
          {error}
        </p>
      ) : helper ? (
        <p id={`${id}-helper`} className="caption">
          {helper}
        </p>
      ) : null}
    </div>
  );
}
