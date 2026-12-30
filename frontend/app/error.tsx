"use client"; // Error boundaries must be Client Components

import { useEffect } from "react";

import { Button } from "@/components/ui/button";

export default function ErrorPage({
  error,
  retry,
}: {
  error: unknown;
  retry: () => void;
}) {
  useEffect(() => {
    console.error(error);
  }, [error]);

  return (
    <main
      role="alert"
      className="flex flex-1 flex-col items-center justify-center gap-4 p-8 text-center"
    >
      <h1 className="text-xl font-semibold">This page couldn&apos;t load</h1>
      <p className="max-w-md text-muted-foreground">
        RiskShield isn&apos;t responding. Check that the API is running, then
        try again.
      </p>
      <Button onClick={() => retry()}>Try again</Button>
    </main>
  );
}
