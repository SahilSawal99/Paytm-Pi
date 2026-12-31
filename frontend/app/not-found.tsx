import { Link } from "@/components/link";
import { Button } from "@/components/ui/button";

export default function NotFound() {
  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-4 p-8 text-center">
      <h1 className="text-xl font-semibold">This page doesn&apos;t exist</h1>
      <Button asChild>
        <Link href="/">Go to Overview</Link>
      </Button>
    </main>
  );
}
