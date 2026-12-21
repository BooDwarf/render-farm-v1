import { expect, type APIRequestContext } from "@playwright/test";

const API_BASE = "http://127.0.0.1:8001";

export interface DevEmail {
  timestamp: string;
  to_email: string;
  subject: string;
  text_body: string;
  links: string[];
  otp_codes: string[];
}

export async function latestEmailFor(
  request: APIRequestContext,
  email: string,
  subjectIncludes?: string,
): Promise<DevEmail> {
  let match: DevEmail | undefined;
  await expect
    .poll(
      async () => {
        const response = await request.get(`${API_BASE}/api/v1/dev/emails?limit=200`);
        if (!response.ok()) return false;
        const body = (await response.json()) as { emails: DevEmail[] };
        match = body.emails.find(
          (item) =>
            item.to_email.toLowerCase() === email.toLowerCase() &&
            (!subjectIncludes || item.subject.includes(subjectIncludes)),
        );
        return Boolean(match);
      },
      { timeout: 15_000, intervals: [100, 250, 500, 1000] },
    )
    .toBe(true);
  return match!;
}

export function extractOtp(email: DevEmail): string {
  const code = email.otp_codes.find((value) => /^\d{6}$/.test(value));
  if (!code) throw new Error(`No six-digit OTP found in ${email.subject}`);
  return code;
}

export function extractRecoveryLink(email: DevEmail): string {
  const link = email.links.find((value) => value.includes("/recuperar"));
  if (!link) throw new Error(`No recovery link found in ${email.subject}`);
  return link;
}
