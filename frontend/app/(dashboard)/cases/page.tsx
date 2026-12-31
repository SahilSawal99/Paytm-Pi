import type { Metadata } from "next";

import { getCurrentUser } from "@/lib/session";

import { CasesView } from "./cases-view";

export const metadata: Metadata = { title: "Cases" };

export default async function CasesPage() {
  return <CasesView me={(await getCurrentUser())?.email} />;
}
