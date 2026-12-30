import type { Metadata } from "next";

import { AccountView } from "./account-view";

export const metadata: Metadata = { title: "Account" };

export default async function AccountPage({
  params,
}: PageProps<"/accounts/[id]">) {
  return <AccountView id={decode((await params).id)} />;
}

/** IDs such as "name@bank" arrive encoded. An impossible one is left to say it's unknown. */
function decode(id: string): string {
  try {
    return decodeURIComponent(id);
  } catch {
    return id;
  }
}
