import { BrowserRouter, Route, Routes } from "react-router-dom";
import { ScrollManager } from "./components/ScrollManager";
import { AppConfigProvider } from "./context/AppConfigContext";
import { AuthProvider } from "./context/AuthContext";
import { AboutPage } from "./pages/AboutPage";
import { AccountCreditsPage } from "./pages/AccountCreditsPage";
import { AccountJobsPage } from "./pages/AccountJobsPage";
import { AdminPage } from "./pages/AdminPage";
import { DevPreviewPage } from "./pages/DevPreviewPage";
import { FaqPage } from "./pages/FaqPage";
import { HomePage } from "./pages/HomePage";
import { HowItWorksPage } from "./pages/HowItWorksPage";
import { JobPage } from "./pages/JobPage";
import { NotFoundPage } from "./pages/NotFoundPage";
import { PricingPage } from "./pages/PricingPage";
import { PrivacyPage } from "./pages/PrivacyPage";
import { RecoveryPage } from "./pages/RecoveryPage";
import { StyleguidePage } from "./pages/StyleguidePage";
import { TermsPage } from "./pages/TermsPage";

export function App() {
  return (
    <AppConfigProvider>
      <AuthProvider>
        <BrowserRouter>
          <ScrollManager />
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/como-funciona" element={<HowItWorksPage />} />
            <Route path="/precos" element={<PricingPage />} />
            <Route path="/duvidas" element={<FaqPage />} />
            <Route path="/sobre" element={<AboutPage />} />
            <Route path="/termos" element={<TermsPage />} />
            <Route path="/privacidade" element={<PrivacyPage />} />
            <Route path="/jobs/:jobId" element={<JobPage />} />
            <Route path="/recuperar" element={<RecoveryPage />} />
            <Route path="/conta/pedidos" element={<AccountJobsPage />} />
            <Route path="/conta/creditos" element={<AccountCreditsPage />} />
            <Route path="/admin" element={<AdminPage />} />
            <Route path="/styleguide" element={<StyleguidePage />} />
            {import.meta.env.DEV && (
              <Route path="/preview/:step" element={<DevPreviewPage />} />
            )}
            <Route path="*" element={<NotFoundPage />} />
          </Routes>
        </BrowserRouter>
      </AuthProvider>
    </AppConfigProvider>
  );
}

export default App;
