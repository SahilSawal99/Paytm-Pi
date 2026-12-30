import { Message } from "@/components/query-view";

export function AdminsOnly() {
  return (
    <Message>
      <h1 className="font-semibold text-foreground">Admins only</h1>
      <p>Ask an admin if you need something from this page.</p>
    </Message>
  );
}
