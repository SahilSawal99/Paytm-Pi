import type { Metadata } from "next";

import { idFromPath } from "@/lib/format";

import { DeviceView } from "./device-view";

export const metadata: Metadata = { title: "Device" };

export default async function DevicePage({
  params,
}: PageProps<"/devices/[id]">) {
  return <DeviceView id={idFromPath((await params).id)} />;
}
