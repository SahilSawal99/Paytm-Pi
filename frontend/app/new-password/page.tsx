import type { Metadata } from "next";
import { redirect } from "next/navigation";

import { Logo } from "@/components/logo";
import { SignOutButton } from "@/components/sign-out-button";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { getCurrentUser } from "@/lib/session";

import { FirstPassword } from "./first-password";

export const metadata: Metadata = { title: "Choose your password" };

/** Where everyone with a temporary password ends up, whichever page they open. */
export default async function NewPasswordPage() {
  const user = await getCurrentUser();
  if (!user) redirect("/login");
  if (!user.must_change_password) redirect("/");

  return (
    <main className="flex flex-1 flex-col items-center justify-center gap-6 p-4">
      <Logo className="text-2xl" />
      <Card className="w-full max-w-sm">
        <CardHeader>
          <CardTitle>
            <h1>Choose your password</h1>
          </CardTitle>
          <CardDescription>
            You signed in as {user.email} with a temporary password. Choose your
            own to continue.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <FirstPassword email={user.email} />
        </CardContent>
      </Card>
      <SignOutButton />
    </main>
  );
}
