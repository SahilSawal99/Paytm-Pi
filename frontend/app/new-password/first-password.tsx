"use client";

import { useRouter } from "next/navigation";

import { PasswordForm } from "@/components/password-form";

export function FirstPassword({ email }: { email: string }) {
  const router = useRouter();
  return (
    <PasswordForm
      email={email}
      temporary
      onChanged={() => {
        router.replace("/");
        router.refresh();
      }}
    />
  );
}
