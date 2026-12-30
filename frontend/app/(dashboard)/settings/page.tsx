import type { Metadata } from "next";

import { PageHeader } from "@/components/page-header";
import { PasswordForm } from "@/components/password-form";
import {
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import { getCurrentUser } from "@/lib/session";

import { ApiKeys } from "./api-keys";
import { Staff } from "./staff";

export const metadata: Metadata = { title: "Settings" };

export default async function SettingsPage() {
  const user = await getCurrentUser();
  if (!user) return null; // The layout sends them to the sign-in page.

  return (
    <>
      <PageHeader title="Settings" />
      <div className="space-y-8">
        <Card className="max-w-lg">
          <CardHeader>
            <CardTitle>
              <h2>Your password</h2>
            </CardTitle>
            <CardDescription>
              Changing it signs you out on all your other devices.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <PasswordForm email={user.email} />
          </CardContent>
        </Card>
        {user.role === "admin" && (
          <>
            <Staff ownId={user.id} />
            <ApiKeys />
          </>
        )}
      </div>
    </>
  );
}
