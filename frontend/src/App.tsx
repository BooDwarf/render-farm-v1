import { BrowserRouter, Route, Routes } from "react-router-dom";
import { AuthProvider } from "./context/AuthContext";
import { AccountCreditsPage } from "./pages/AccountCreditsPage";
import { AccountJobsPage } from "./pages/AccountJobsPage";
import { AdminPage } from "./pages/AdminPage";
import { DevPreviewPage } from "./pages/DevPreviewPage";
import { HomePage } from "./pages/HomePage";
import { JobPage } from "./pages/JobPage";
import { RecoveryPage } from "./pages/RecoveryPage";
import { StyleguidePage } from "./pages/StyleguidePage";

export function App() {
  return (
    <AuthProvider>
      <BrowserRouter>
        <Routes>
          <Route path="/" element={<HomePage />} />
          <Route path="/jobs/:jobId" element={<JobPage />} />
          <Route path="/recuperar" element={<RecoveryPage />} />
          <Route path="/conta/pedidos" element={<AccountJobsPage />} />
          <Route path="/conta/creditos" element={<AccountCreditsPage />} />
          <Route path="/admin" element={<AdminPage />} />
          <Route path="/styleguide" element={<StyleguidePage />} />
          {import.meta.env.DEV && (
            <Route path="/preview/:step" element={<DevPreviewPage />} />
          )}
          <Route path="*" element={<HomePage />} />
        </Routes>
      </BrowserRouter>
    </AuthProvider>
  );
}

export default App;
