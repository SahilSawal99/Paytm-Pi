"use client";

import { keepPreviousData, useQuery } from "@tanstack/react-query";

import { api, type ApiError } from "./api";

export const LIVE_REFRESH_MS = 5000;
const SOON_MS = 1000;

/** Read from the API. Lists stay on screen while their next page or filter loads. */
export function useApi<T>(
  path: string,
  options: {
    live?: boolean;
    /** Ask again after this many milliseconds. */
    every?: number;
    list?: boolean;
    fresh?: boolean;
    /** Whether something is about to change, so it's worth asking every second. */
    soon?: (data: T) => boolean;
  } = {},
) {
  return useQuery<T, ApiError>({
    queryKey: [path],
    queryFn: ({ signal }) => api<T>(path, { signal }),
    refetchInterval: ({ state }) =>
      state.data !== undefined && options.soon?.(state.data)
        ? SOON_MS
        : options.live
          ? LIVE_REFRESH_MS
          : (options.every ?? false),
    placeholderData: options.list ? keepPreviousData : undefined,
    // For forms: always start from the server's copy, then leave it alone while editing.
    ...(options.fresh && {
      gcTime: 0,
      staleTime: Infinity,
      refetchOnWindowFocus: false,
      refetchOnReconnect: false,
    }),
  });
}
