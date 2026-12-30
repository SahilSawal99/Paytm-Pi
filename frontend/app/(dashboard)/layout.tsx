import { redirect } from "next/navigation";

import { Logo } from "@/components/logo";
import { SignOutButton } from "@/components/sign-out-button";
import { getCurrentUser } from "@/lib/session";

export default async function DashboardLayout({ children }: LayoutProps<"/">) {
  // This decides what to show. The API checks the session again on every request.
  const user = await getCurrentUser();
  if (!user) redirect("/login");

  return (
    <div className="flex flex-1 flex-col md:flex-row">
      <aside className="flex items-center justify-between gap-4 bg-sidebar p-4 text-sidebar-foreground md:w-60 md:flex-col md:items-stretch">
        <Logo />
        <div className="flex min-w-0 items-center gap-3 md:flex-col md:items-stretch md:border-t md:border-sidebar-border md:pt-4">
          <div className="hidden min-w-0 text-sm sm:block">
            <p className="truncate" title={user.email}>
              {user.email}
            </p>
            <p className="text-sidebar-foreground/75 capitalize">{user.role}</p>
          </div>
          <SignOutButton />
        </div>
      </aside>
      <main className="min-w-0 flex-1 p-4 md:p-8">{children}</main>
    </div>
  );
}
