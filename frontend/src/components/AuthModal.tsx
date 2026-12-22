import { X } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { ApiError, requestAuthOtp, verifyAuthOtp } from "../api/client";
import type { ClaimJobPayload } from "../api/types";
import { useAuth } from "../context/AuthContext";
import { listRecentJobs } from "../utils/recentJobs";
import {
  isTurnstileEnabled,
  TURNSTILE_PENDING_MESSAGE,
  TurnstileWidget,
  type TurnstileWidgetHandle,
} from "./TurnstileWidget";
import { Button } from "./ui/Button";
import { Input } from "./ui/Input";
import { Message } from "./ui/Message";

export function AuthModal() {
  const {
    isAuthModalOpen,
    authModalInitialEmail,
    authModalAutoSend,
    closeAuthModal,
    setUser,
  } = useAuth();

  const [step, setStep] = useState<"email" | "otp">("email");
  const [email, setEmail] = useState("");
  const [code, setCode] = useState("");
  const [infoMessage, setInfoMessage] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [turnstileToken, setTurnstileToken] = useState<string | null>(null);
  const turnstileRef = useRef<TurnstileWidgetHandle | null>(null);

  const sendOtpForEmail = useCallback(async (targetEmail: string, token: string | null) => {
    setError(null);
    setInfoMessage(null);
    const trimmed = targetEmail.trim().toLowerCase();
    if (!trimmed || !trimmed.includes("@") || !trimmed.split("@")[1]?.includes(".")) {
      setError("Informe um endereço de e-mail válido.");
      return;
    }
    if (isTurnstileEnabled() && !token) {
      setError(TURNSTILE_PENDING_MESSAGE);
      return;
    }

    setIsSubmitting(true);
    try {
      const res = await requestAuthOtp(trimmed, token);
      setEmail(trimmed);
      setCode("");
      setInfoMessage(res.message);
      setStep("otp");
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível enviar o código agora. Tente novamente.",
      );
    } finally {
      setIsSubmitting(false);
      // Tokens are single-use; reset so "Reenviar" gets a fresh challenge
      turnstileRef.current?.reset();
    }
  }, []);

  useEffect(() => {
    if (!isAuthModalOpen) return;
    setStep("email");
    setEmail(authModalInitialEmail);
    setCode("");
    setError(null);
    setInfoMessage(null);
    // With Turnstile enabled there is no token yet on open, so the user confirms manually
    if (authModalInitialEmail && authModalAutoSend && !isTurnstileEnabled()) {
      void sendOtpForEmail(authModalInitialEmail, null);
    }
  }, [isAuthModalOpen, authModalInitialEmail, authModalAutoSend, sendOtpForEmail]);

  useEffect(() => {
    if (!isAuthModalOpen) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeAuthModal();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isAuthModalOpen, closeAuthModal]);

  if (!isAuthModalOpen) return null;

  const handleRequestSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    await sendOtpForEmail(email, turnstileToken);
  };

  const handleVerifySubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const digits = code.replace(/\D/g, "");
    if (digits.length !== 6) {
      setError("Digite os 6 dígitos enviados ao seu e-mail.");
      return;
    }

    const claimJobs: ClaimJobPayload[] = listRecentJobs().map((entry) => ({
      job_id: entry.jobId,
      access_token: entry.accessToken,
    }));

    setIsSubmitting(true);
    try {
      const res = await verifyAuthOtp(email, digits, claimJobs);
      setUser(res.user);
      closeAuthModal();
    } catch (err) {
      setError(
        err instanceof ApiError
          ? err.message
          : "Não foi possível validar o código. Tente novamente.",
      );
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="overlay" onClick={closeAuthModal}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Entrar ou criar conta"
        className="overlay__box overlay__box--narrow"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="overlay__header">
          <span>{step === "email" ? "Entrar ou criar conta" : "Confirme o código de 6 dígitos"}</span>
          <button
            type="button"
            aria-label="Fechar janela"
            className="btn btn--secondary"
            style={{ height: 36, width: 36, padding: 0 }}
            onClick={closeAuthModal}
          >
            <X size={16} strokeWidth={1.5} />
          </button>
        </div>

        <div className="overlay__body">
          {step === "email" ? (
            <form onSubmit={handleRequestSubmit} className="space-y-4" noValidate>
              <p style={{ margin: 0, fontSize: 15, color: "var(--text-2)" }}>
                Sem senha. Enviamos um código de 6 dígitos para o seu e-mail para guardar o
                histórico dos seus pedidos.
              </p>

              <Input
                id="auth-modal-email"
                type="email"
                autoComplete="email"
                label="Seu e-mail"
                placeholder="voce@estudio.com.br"
                value={email}
                onChange={(e) => {
                  setEmail(e.target.value);
                  if (error) setError(null);
                }}
                error={error}
              />

              <div className="actions">
                <Button type="button" variant="secondary" onClick={closeAuthModal}>
                  Cancelar
                </Button>
                <Button type="submit" variant="primary" loading={isSubmitting}>
                  Enviar código
                </Button>
              </div>
            </form>
          ) : (
            <form onSubmit={handleVerifySubmit} className="space-y-4" noValidate>
              {infoMessage && <Message variant="success">{infoMessage}</Message>}

              <p style={{ margin: 0, fontSize: 14, color: "var(--text-2)" }}>
                Código enviado para <strong className="mono">{email}</strong>.
              </p>

              <Input
                id="auth-modal-otp"
                type="text"
                inputMode="numeric"
                autoComplete="one-time-code"
                maxLength={6}
                label="Código de 6 dígitos"
                placeholder="000000"
                className="mono otp-input"
                value={code}
                onChange={(e) => {
                  const digits = e.target.value.replace(/\D/g, "").slice(0, 6);
                  setCode(digits);
                  if (error) setError(null);
                }}
                error={error}
              />

              <div className="actions actions--between">
                <Button
                  type="button"
                  variant="ghost"
                  style={{ paddingLeft: 0 }}
                  onClick={() => {
                    setStep("email");
                    setError(null);
                    setInfoMessage(null);
                  }}
                >
                  Trocar e-mail
                </Button>
                <div className="flex items-center gap-2">
                  <Button
                    type="button"
                    variant="secondary"
                    disabled={isSubmitting}
                    onClick={() => void sendOtpForEmail(email, turnstileToken)}
                  >
                    Reenviar
                  </Button>
                  <Button type="submit" variant="primary" loading={isSubmitting}>
                    Confirmar e entrar
                  </Button>
                </div>
              </div>
            </form>
          )}

          {/* Kept outside the step forms so "Reenviar" on the OTP step also has a token */}
          <TurnstileWidget ref={turnstileRef} onToken={setTurnstileToken} />
        </div>
      </div>
    </div>
  );
}
