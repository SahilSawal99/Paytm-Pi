import type { Metadata } from "next";

import { getCurrentUser } from "@/lib/session";

import { RulesView } from "./rules-view";

export const metadata: Metadata = { title: "Rules" };

export default async function RulesPage() {
  const user = await getCurrentUser();
  return <RulesView canEdit={user?.role === "admin"} />;
}
