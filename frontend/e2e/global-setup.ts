import { execFileSync } from "node:child_process";
import { mkdirSync, rmSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

export default function globalSetup(): void {
  const here = dirname(fileURLToPath(import.meta.url));
  const frontend = resolve(here, "..");
  const backend = resolve(frontend, "..", "backend");
  const python = resolve(backend, ".venv", "Scripts", "python.exe");
  const cache = resolve(here, ".cache");
  const storage = resolve(cache, "storage");
  const emails = resolve(storage, ".dev_emails.jsonl");
  const fixture = resolve(cache, "cube_3f.blend");
  const databaseUrl = process.env.E2E_DATABASE_URL?.trim();

  if (!databaseUrl) {
    throw new Error("E2E_DATABASE_URL must target a dedicated disposable E2E database.");
  }

  mkdirSync(storage, { recursive: true });
  rmSync(emails, { force: true });

  execFileSync(python, ["-m", "alembic", "upgrade", "head"], {
    cwd: backend,
    env: { ...process.env, DATABASE_URL: databaseUrl },
    stdio: "inherit",
  });

  execFileSync(python, [resolve(here, "fixtures", "make_fixture.py"), fixture], {
    cwd: backend,
    env: process.env,
    stdio: "inherit",
  });
}
