import { formatNumber } from "@/lib/format";

/** Shown instead of a result when no past event could be checked. */
export function NothingChecked({ skipped }: { skipped: number }) {
  return (
    <p className="text-muted-foreground">
      {skipped > 0 ? (
        <>
          Every event of this type in this period is from before RiskShield
          recorded the facts this rule uses, so there&apos;s nothing to test on
          yet. Events left out: {formatNumber(skipped)}.
        </>
      ) : (
        <>
          There were no events of this type in this period, so there&apos;s
          nothing to test on.
        </>
      )}
    </p>
  );
}

export function LeftOut({ skipped }: { skipped: number }) {
  if (skipped === 0) return null;
  return (
    <p className="text-sm text-muted-foreground">
      Left out: {formatNumber(skipped)} older{" "}
      {skipped === 1 ? "event" : "events"}, from before RiskShield recorded the
      facts this rule uses.
    </p>
  );
}
