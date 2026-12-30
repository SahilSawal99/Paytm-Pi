"use client";

import { LogOut } from "lucide-react";
import { useRouter } from "next/navigation";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";

export function SignOutButton() {
  const router = useRouter();
  const [state, setState] = useState<"idle" | "busy" | "failed">("idle");

  async function signOut() {
    setState("busy");
    try {
      await api("/auth/logout", { method: "POST" });
    } catch (error) {
      // 401 means the session had already ended, which is what we want.
      if (!(error instanceof ApiError && error.status === 401)) {
        setState("failed");
        return;
      }
    }
    router.replace("/login");
    router.refresh();
  }

  return (
    <div>
      <Button
        variant="ghost"
        onClick={signOut}
        disabled={state === "busy"}
        className="w-full justify-start hover:bg-sidebar-accent hover:text-sidebar-accent-foreground"
      >
        <LogOut aria-hidden="true" />
        Sign out
      </Button>
      {state === "failed" && (
        <p role="alert" className="mt-1 text-sm">
          Couldn&apos;t sign out. Please try again.
        </p>
      )}
    </div>
  );
}
