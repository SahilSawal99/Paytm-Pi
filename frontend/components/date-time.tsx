import { formatDateTime, formatTime } from "@/lib/format";

/** Local time, with the exact UTC time on hover. */
export function DateTime({
  value,
  timeOnly,
}: {
  value: string;
  /** Only for less than a day away, or it isn't clear which day it is. */
  timeOnly?: boolean;
}) {
  return (
    <time dateTime={value} title={value} className="whitespace-nowrap">
      {timeOnly ? formatTime(value) : formatDateTime(value)}
    </time>
  );
}
