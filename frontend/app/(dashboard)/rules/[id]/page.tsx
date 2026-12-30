import type { Metadata } from "next";

import { getCurrentUser } from "@/lib/session";

import { EditRuleView } from "../rule-editor";

export const metadata: Metadata = { title: "Rule" };

export default async function RulePage({ params }: PageProps<"/rules/[id]">) {
  const user = await getCurrentUser();
  return (
    <EditRuleView id={(await params).id} canEdit={user?.role === "admin"} />
  );
}
