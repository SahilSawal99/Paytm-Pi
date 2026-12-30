import "server-only";

import { cookies } from "next/headers";
import { cache } from "react";

import { BACKEND_URL } from "./backend-url";
import type { CurrentUser } from "./types";

/** The signed-in user, or null. Throws if the API can't answer. */
export const getCurrentUser = cache(async (): Promise<CurrentUser | null> => {
  const cookie = (await cookies()).toString();
  if (!cookie) return null;

  const response = await fetch(`${BACKEND_URL}/api/auth/me`, {
    headers: { cookie },
    cache: "no-store",
    signal: AbortSignal.timeout(5000),
  });
  if (response.status === 401) return null;
  if (!response.ok) throw new Error(`Session check failed: ${response.status}`);
  return (await response.json()) as CurrentUser;
});
