import { redirect } from "next/navigation";

import { Logo } from "@/components/logo";
import { Nav } from "@/components/nav";
import { Providers } from "@/components/providers";
import { SignOutButton } from "@/components/sign-out-button";
import { getCurrentUser } from "@/lib/session";

export default async function DashboardLayout({ children }: LayoutProps<"/">) {
  // This decides what to show. The API checks the session again on every request.
  const user = await getCurrentUser();
  if (!user) redirect("/login");
  if (user.must_change_password) redirect("/new-password");

  return (
    <Providers>
      <div className="flex flex-1 flex-col md:flex-row">
        <aside className="flex flex-wrap items-center justify-between gap-3 bg-sidebar p-4 text-sidebar-foreground md:sticky md:top-0 md:h-screen md:w-60 md:shrink-0 md:flex-col md:flex-nowrap md:items-stretch md:gap-6">
          <Logo />
          <Nav
            role={user.role}
            className="order-last w-full md:order-none md:flex-1 md:flex-col"
          />
          <div className="flex min-w-0 items-center gap-3 md:flex-col md:items-stretch md:border-t md:border-sidebar-border md:pt-4">
            <div className="hidden min-w-0 text-sm sm:block">
              <p className="truncate" title={user.email}>
                {user.email}
              </p>
              <p className="text-sidebar-foreground/75 capitalize">
                {user.role}
              </p>
            </div>
            <SignOutButton />
          </div>
        </aside>
        <main className="min-w-0 flex-1 p-4 md:p-8">{children}</main>
      </div>
    </Providers>
  );
}
