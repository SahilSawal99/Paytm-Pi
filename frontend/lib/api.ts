export class ApiError extends Error {
  constructor(
    message: string,
    /** HTTP status, or 0 when there was no answer at all. */
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

const UNREACHABLE = "RiskShield isn't responding. Please try again in a moment.";

/** Call the API from the browser. Throws ApiError with a message fit to show. */
export async function api<T>(
  path: string,
  options: {
    method?: "GET" | "POST" | "PUT" | "PATCH";
    body?: unknown;
    signal?: AbortSignal;
  } = {},
): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      method: options.method ?? "GET",
      signal: options.signal,
      headers:
        options.body === undefined
          ? undefined
          : { "Content-Type": "application/json" },
      body:
        options.body === undefined ? undefined : JSON.stringify(options.body),
    });
  } catch {
    throw new ApiError(UNREACHABLE, 0);
  }

  if (!response.ok) {
    const body: unknown = await response.json().catch(() => null);
    throw new ApiError(errorMessage(body, response.status), response.status);
  }
  return response.status === 204
    ? (undefined as T)
    : ((await response.json()) as T);
}

function errorMessage(body: unknown, status: number): string {
  if (typeof body === "object" && body !== null && "detail" in body) {
    if (typeof body.detail === "string") return body.detail;
  }
  return status === 422
    ? "Some of the details aren't valid. Please check them and try again."
    : UNREACHABLE;
}
