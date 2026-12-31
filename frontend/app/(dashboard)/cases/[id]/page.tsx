import type { Metadata } from "next";

import { getCurrentUser } from "@/lib/session";

import { CaseView } from "./case-view";

export const metadata: Metadata = { title: "Case" };

export default async function CasePage({ params }: PageProps<"/cases/[id]">) {
  const user = await getCurrentUser();
  return <CaseView id={(await params).id} me={user?.email} />;
}
