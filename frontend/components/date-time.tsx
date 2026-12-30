import { formatDateTime } from "@/lib/format";

/** Local time, with the exact UTC time on hover. */
export function DateTime({ value }: { value: string }) {
  return (
    <time dateTime={value} title={value} className="whitespace-nowrap">
      {formatDateTime(value)}
    </time>
  );
}
