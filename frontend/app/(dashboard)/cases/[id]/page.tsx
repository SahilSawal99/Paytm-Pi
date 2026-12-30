import type { Metadata } from "next";

import { CaseView } from "./case-view";

export const metadata: Metadata = { title: "Case" };

export default async function CasePage({ params }: PageProps<"/cases/[id]">) {
  return <CaseView id={(await params).id} />;
}
