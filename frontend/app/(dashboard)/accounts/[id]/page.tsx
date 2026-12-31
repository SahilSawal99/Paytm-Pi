import type { Metadata } from "next";

import { idFromPath } from "@/lib/format";

import { AccountView } from "./account-view";

export const metadata: Metadata = { title: "Account" };

export default async function AccountPage({
  params,
}: PageProps<"/accounts/[id]">) {
  return <AccountView id={idFromPath((await params).id)} />;
}
