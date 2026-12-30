/** Where FastAPI runs. Used by the Next.js server only, never by the browser. */
export const BACKEND_URL = process.env.BACKEND_URL ?? "http://127.0.0.1:8000";
