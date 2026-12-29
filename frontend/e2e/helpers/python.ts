import { existsSync } from "node:fs";
import { resolve } from "node:path";

/** Python of the backend's virtual environment, or E2E_PYTHON, or whatever is on the PATH. */
export function findBackendPython(backendDir: string): string {
  if (process.env.E2E_PYTHON) return process.env.E2E_PYTHON;
  const candidates = [
    resolve(backendDir, ".venv", "Scripts", "python.exe"),
    resolve(backendDir, ".venv", "bin", "python"),
  ];
  return candidates.find((path) => existsSync(path)) ?? "python";
}
