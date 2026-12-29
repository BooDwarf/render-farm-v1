import {
  createContext,
  type ReactNode,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
} from "react";
import { getAuthMe, logoutAuth } from "../api/client";
import type { AuthUser } from "../api/types";

interface AuthModalOptions {
  initialEmail?: string;
  autoSend?: boolean;
}

interface AuthContextValue {
  user: AuthUser | null;
  loading: boolean;
  isAuthModalOpen: boolean;
  authModalInitialEmail: string;
  authModalAutoSend: boolean;
  setUser: (user: AuthUser | null) => void;
  refreshUser: () => Promise<AuthUser | null>;
  logout: () => Promise<void>;
  openAuthModal: (options?: AuthModalOptions) => void;
  closeAuthModal: () => void;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const [isAuthModalOpen, setIsAuthModalOpen] = useState(false);
  const [authModalInitialEmail, setAuthModalInitialEmail] = useState("");
  const [authModalAutoSend, setAuthModalAutoSend] = useState(false);

  const refreshUser = useCallback(async () => {
    try {
      const me = await getAuthMe();
      setUser(me);
      return me;
    } catch {
      // getAuthMe already returns null for "not signed in". Anything else is a network or
      // server hiccup, and signing the person out on screen for that would be wrong.
      return null;
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refreshUser();
  }, [refreshUser]);

  const logout = useCallback(async () => {
    try {
      await logoutAuth();
    } finally {
      setUser(null);
    }
  }, []);

  const openAuthModal = useCallback((options?: AuthModalOptions) => {
    setAuthModalInitialEmail(options?.initialEmail ?? "");
    setAuthModalAutoSend(Boolean(options?.autoSend));
    setIsAuthModalOpen(true);
  }, []);

  const closeAuthModal = useCallback(() => {
    setIsAuthModalOpen(false);
    setAuthModalAutoSend(false);
  }, []);

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      loading,
      isAuthModalOpen,
      authModalInitialEmail,
      authModalAutoSend,
      setUser,
      refreshUser,
      logout,
      openAuthModal,
      closeAuthModal,
    }),
    [
      user,
      loading,
      isAuthModalOpen,
      authModalInitialEmail,
      authModalAutoSend,
      refreshUser,
      logout,
      openAuthModal,
      closeAuthModal,
    ],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth deve ser utilizado dentro de AuthProvider.");
  }
  return ctx;
}
