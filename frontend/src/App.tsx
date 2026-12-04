import { Flame } from "lucide-react";
import { BrowserRouter, Link, Route, Routes } from "react-router-dom";
import { HomePage } from "./pages/HomePage";
import { JobPage } from "./pages/JobPage";

export function App() {
  return (
    <BrowserRouter>
      <div className="flex min-h-screen flex-col bg-slate-950 text-slate-100">
        <header className="border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
          <div className="mx-auto flex max-w-5xl items-center justify-between px-4 py-4 sm:px-6">
            <Link to="/" className="flex items-center gap-2.5">
              <div className="flex h-9 w-9 items-center justify-center rounded-xl bg-gradient-to-br from-orange-500 to-amber-500 text-slate-950 shadow-md shadow-orange-500/20">
                <Flame className="h-5 w-5" />
              </div>
              <div>
                <span className="block text-sm font-bold tracking-tight text-white">
                  Render Farm Cycles
                </span>
                <span className="block text-[11px] text-slate-400">
                  Blender sob demanda • Pix
                </span>
              </div>
            </Link>

            <span className="rounded-lg border border-slate-800 bg-slate-900 px-2.5 py-1 font-mono text-[11px] text-slate-400">
              v1.0 • Cycles Only
            </span>
          </div>
        </header>

        <main className="mx-auto w-full max-w-5xl flex-1 px-4 py-8 sm:px-6 sm:py-10">
          <Routes>
            <Route path="/" element={<HomePage />} />
            <Route path="/jobs/:jobId" element={<JobPage />} />
            <Route path="*" element={<HomePage />} />
          </Routes>
        </main>

        <footer className="border-t border-slate-900 py-5 text-center text-xs text-slate-500">
          Exclusivo para Blender (Cycles) • Arquivos removidos automaticamente após 24 horas.
        </footer>
      </div>
    </BrowserRouter>
  );
}

export default App;
