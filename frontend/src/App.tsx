import { BrowserRouter, Route, Routes } from "react-router-dom";
import { DevPreviewPage } from "./pages/DevPreviewPage";
import { HomePage } from "./pages/HomePage";
import { JobPage } from "./pages/JobPage";
import { StyleguidePage } from "./pages/StyleguidePage";

export function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<HomePage />} />
        <Route path="/jobs/:jobId" element={<JobPage />} />
        <Route path="/styleguide" element={<StyleguidePage />} />
        {import.meta.env.DEV && (
          <Route path="/preview/:step" element={<DevPreviewPage />} />
        )}
        <Route path="*" element={<HomePage />} />
      </Routes>
    </BrowserRouter>
  );
}

export default App;
