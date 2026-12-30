"use client";

import { useQueryClient, type UseQueryResult } from "@tanstack/react-query";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Skeleton } from "@/components/ui/skeleton";
import type { ApiError } from "@/lib/api";
import { cn } from "@/lib/utils";

/** Shows a query's loading, error and loaded states the same way on every page. */
export function QueryView<T>({
  query,
  loading,
  notFound,
  children,
}: {
  query: UseQueryResult<T, ApiError>;
  loading?: React.ReactNode;
  /** Message for an ID that doesn't exist. */
  notFound?: string;
  children: (data: T) => React.ReactNode;
}) {
  const queryClient = useQueryClient();

  /** Everything on the page that failed, so one click is enough. */
  const retry = () =>
    queryClient.refetchQueries({
      type: "active",
      predicate: ({ state }) => state.status === "error",
    });

  if (query.data !== undefined) {
    return (
      <div
        aria-busy={query.isPlaceholderData}
        className={cn(
          "transition-opacity",
          query.isPlaceholderData && "opacity-60",
        )}
      >
        {query.isError && (
          <Alert variant="destructive" className="mb-4">
            <AlertDescription>
              Couldn&apos;t refresh, so this may be out of date.{" "}
              {query.error.message}
            </AlertDescription>
          </Alert>
        )}
        {children(query.data)}
      </div>
    );
  }

  if (query.isError) {
    const missing =
      notFound && (query.error.status === 404 || query.error.status === 422);
    return (
      <Message role="alert">
        <p>{missing ? notFound : query.error.message}</p>
        {!missing && (
          <Button onClick={retry} disabled={query.isFetching}>
            {query.isFetching ? "Trying…" : "Try again"}
          </Button>
        )}
      </Message>
    );
  }

  return (
    <div role="status" aria-label="Loading">
      {loading ?? <RowsSkeleton />}
    </div>
  );
}

export function RowsSkeleton() {
  return (
    <div className="space-y-2">
      {Array.from({ length: 8 }, (_, index) => (
        <Skeleton key={index} className="h-10 w-full" />
      ))}
    </div>
  );
}

/** A centred message in place of content, such as "No cases yet". */
export function Message(props: React.ComponentProps<"div">) {
  return (
    <div
      {...props}
      className="flex flex-col items-center gap-3 rounded-xl border bg-card p-10 text-center text-muted-foreground"
    />
  );
}
