import { X } from "lucide-react";
import { useEffect, useState } from "react";
import { ApiError, startDemoSession } from "../api/client";
import { useAuth } from "../context/AuthContext";
import { Button } from "./ui/Button";
import { Message } from "./ui/Message";

/** The demo sends no e-mail, so it opens a throwaway account instead of asking for a code. */
export function DemoAccountModal() {
  const { isAuthModalOpen, closeAuthModal, refreshUser } = useAuth();
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isAuthModalOpen) return;
    setError(null);
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") closeAuthModal();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [isAuthModalOpen, closeAuthModal]);

  if (!isAuthModalOpen) return null;

  const handleStart = async () => {
    setError(null);
    setIsSubmitting(true);
    try {
      await startDemoSession();
      await refreshUser();
      closeAuthModal();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Não foi possível abrir a conta agora.");
    } finally {
      setIsSubmitting(false);
    }
  };

  return (
    <div className="overlay" onClick={closeAuthModal}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label="Entrar com conta demo"
        className="overlay__box overlay__box--narrow"
        onClick={(event) => event.stopPropagation()}
      >
        <div className="overlay__header">
          <span>Entrar com conta demo</span>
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
        <div className="overlay__body space-y-4">
          <p style={{ margin: 0, color: "var(--text-2)" }}>
            Criamos uma conta temporária só para você, com créditos fictícios. Não pedimos e-mail
            nem senha.
          </p>
          <p className="caption">
            Fora da demonstração, a entrada usa um código de 6 dígitos enviado por e-mail.
          </p>
          {error && <Message variant="danger">{error}</Message>}
          <div className="actions">
            <Button type="button" variant="secondary" onClick={closeAuthModal}>
              Cancelar
            </Button>
            <Button type="button" loading={isSubmitting} onClick={() => void handleStart()}>
              Criar conta demo
            </Button>
          </div>
        </div>
      </div>
    </div>
  );
}
