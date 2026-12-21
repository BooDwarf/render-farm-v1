import { expect, type APIRequestContext, type APIResponse } from "@playwright/test";
import { readFileSync, statSync } from "node:fs";
import { dirname, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const API_BASE = "http://127.0.0.1:8001";
const fixturePath = resolve(dirname(fileURLToPath(import.meta.url)), "..", ".cache", "cube_3f.blend");

interface CreatedJob {
  job_id: string;
  access_token: string;
  upload: { url: string; headers: Record<string, string> };
}

export interface SeededJob {
  jobId: string;
  accessToken: string;
  email: string;
}

export function uniqueEmail(prefix: string): string {
  const suffix = Math.random().toString(36).slice(2, 9);
  return `${prefix}+${Date.now()}-${suffix}@e2e.test`;
}

async function checkedJson<T>(response: APIResponse): Promise<T> {
  if (!response.ok()) {
    throw new Error(`${response.url()} failed (${response.status()}): ${await response.text()}`);
  }
  return (await response.json()) as T;
}

export async function seedJobToAwaitingPayment(
  request: APIRequestContext,
  email: string,
): Promise<SeededJob> {
  const created = await checkedJson<CreatedJob>(
    await request.post(`${API_BASE}/api/v1/jobs`, {
      data: {
        customer_email: email,
        original_filename: "cube_3f.blend",
        file_size_bytes: statSync(fixturePath).size,
      },
    }),
  );

  const upload = await request.put(created.upload.url, {
    data: readFileSync(fixturePath),
    headers: created.upload.headers,
  });
  expect(upload.ok(), await upload.text()).toBe(true);

  const headers = { "X-Job-Token": created.access_token };
  await checkedJson(await request.post(`${API_BASE}/api/v1/jobs/${created.job_id}/confirm-upload`, { headers }));
  await checkedJson(await request.post(`${API_BASE}/api/v1/jobs/${created.job_id}/inspect`, { headers }));
  await checkedJson(await request.post(`${API_BASE}/api/v1/jobs/${created.job_id}/preview`, { headers }));

  await expect
    .poll(
      async () => {
        const response = await request.get(`${API_BASE}/api/v1/jobs/${created.job_id}`, { headers });
        if (!response.ok()) return `HTTP_${response.status()}`;
        return ((await response.json()) as { status: string }).status;
      },
      { timeout: 120_000, intervals: [500, 1000, 2000] },
    )
    .toBe("AWAITING_PAYMENT");

  return { jobId: created.job_id, accessToken: created.access_token, email };
}
