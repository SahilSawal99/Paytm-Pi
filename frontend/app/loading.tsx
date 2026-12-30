import { LoaderCircle } from "lucide-react";

export default function Loading() {
  return (
    <div
      role="status"
      className="flex flex-1 items-center justify-center gap-2 p-8 text-muted-foreground"
    >
      <LoaderCircle className="size-5 animate-spin" aria-hidden="true" />
      Loading
    </div>
  );
}
