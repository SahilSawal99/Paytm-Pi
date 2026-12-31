"use client";

import { useEffect, useState } from "react";

import { formatTimeLeft } from "@/lib/format";

/** "5 hours left". Counts down by itself, because the rest of the page only changes with new data. */
export function TimeLeft({ until }: { until: string }) {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 10_000);
    return () => clearInterval(timer);
  }, []);
  return formatTimeLeft(new Date(until).getTime() - now);
}
