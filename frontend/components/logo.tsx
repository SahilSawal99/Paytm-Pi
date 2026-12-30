import { cn } from "@/lib/utils";

export function Logo({ className }: { className?: string }) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-2 text-lg font-semibold",
        className,
      )}
    >
      <svg viewBox="0 0 32 32" className="size-7" aria-hidden="true">
        <path
          d="M16 2 4.5 6.2v8.6c0 7 4.7 12.6 11.5 15.2 6.8-2.6 11.5-8.2 11.5-15.2V6.2L16 2Z"
          fill="#00BAF2"
        />
        <path
          d="M8.5 17h4l2.3-6 3.4 10.5 2.1-4.5h3.2"
          fill="none"
          stroke="#002970"
          strokeWidth="2.4"
          strokeLinecap="round"
          strokeLinejoin="round"
        />
      </svg>
      RiskShield
    </span>
  );
}
