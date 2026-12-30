import { RowsSkeleton } from "@/components/query-view";

export default function Loading() {
  return (
    <div role="status" aria-label="Loading">
      <RowsSkeleton />
    </div>
  );
}
