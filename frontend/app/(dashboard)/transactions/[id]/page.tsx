import type { Metadata } from "next";

import { TransactionView } from "./transaction-view";

export const metadata: Metadata = { title: "Transaction" };

export default async function TransactionPage({
  params,
}: PageProps<"/transactions/[id]">) {
  return <TransactionView id={(await params).id} />;
}
