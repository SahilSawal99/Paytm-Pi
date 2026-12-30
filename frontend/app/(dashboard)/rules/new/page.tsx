import type { Metadata } from "next";

import { AdminsOnly } from "@/components/admins-only";
import { getCurrentUser } from "@/lib/session";

import { NewRuleView } from "../rule-editor";

export const metadata: Metadata = { title: "New rule" };

export default async function NewRulePage() {
  const user = await getCurrentUser();
  return user?.role === "admin" ? <NewRuleView /> : <AdminsOnly />;
}
