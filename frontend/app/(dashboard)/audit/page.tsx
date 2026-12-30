import type { Metadata } from "next";

import { AdminsOnly } from "@/components/admins-only";
import { getCurrentUser } from "@/lib/session";

import { AuditView } from "./audit-view";

export const metadata: Metadata = { title: "Audit log" };

export default async function AuditPage() {
  const user = await getCurrentUser();
  return user?.role === "admin" ? <AuditView /> : <AdminsOnly />;
}
