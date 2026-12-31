"use client";

import {
  ArrowLeftRight,
  Bell,
  FolderSearch,
  LayoutDashboard,
  ScrollText,
  Settings,
  SlidersHorizontal,
  Smartphone,
  Target,
  Users,
} from "lucide-react";
import Link from "next/link";
import { usePathname } from "next/navigation";

import type { Role, RuleChange } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { cn } from "@/lib/utils";

const LINKS = [
  { href: "/", label: "Overview", icon: LayoutDashboard },
  { href: "/transactions", label: "Transactions", icon: ArrowLeftRight },
  { href: "/cases", label: "Cases", icon: FolderSearch },
  { href: "/alerts", label: "Alerts", icon: Bell },
  { href: "/accounts", label: "Accounts", icon: Users },
  { href: "/devices", label: "Devices", icon: Smartphone },
  { href: "/rules", label: "Rules", icon: SlidersHorizontal },
  { href: "/results", label: "Results", icon: Target },
  { href: "/audit", label: "Audit log", icon: ScrollText, adminOnly: true },
  { href: "/settings", label: "Settings", icon: Settings },
];

const A_MINUTE_MS = 60_000;

/** How many changes to rules this admin can approve. Those they asked for need someone else. */
function ChangesToDecide() {
  // The Rules page says so if this can't be loaded.
  const { data = [] } = useApi<RuleChange[]>("/rule-changes", {
    every: A_MINUTE_MS,
  });
  const count = data.filter(({ mine }) => !mine).length;
  if (count === 0) return null;
  return (
    <span className="ml-auto rounded-full bg-sidebar-primary px-2 text-xs/5 font-medium text-sidebar-primary-foreground">
      {count}
      <span className="sr-only"> waiting for your decision</span>
    </span>
  );
}

export function Nav({ role, className }: { role: Role; className?: string }) {
  const pathname = usePathname();
  return (
    <nav
      aria-label="Main"
      className={cn("flex gap-1 overflow-x-auto", className)}
    >
      {LINKS.filter((link) => !link.adminOnly || role === "admin").map(
        ({ href, label, icon: Icon }) => {
          const active =
            href === "/" ? pathname === "/" : pathname.startsWith(href);
          return (
            <Link
              key={href}
              href={href}
              // The whole page in advance. Without this, the first click shows grey bars, and
              // React keeps those on screen for at least 0.3 seconds.
              prefetch
              aria-current={active ? "page" : undefined}
              className={cn(
                "flex items-center gap-2 rounded-lg px-3 py-2 text-sm whitespace-nowrap outline-none hover:bg-sidebar-accent focus-visible:ring-3 focus-visible:ring-sidebar-ring",
                active && "bg-sidebar-accent font-medium",
              )}
            >
              <Icon className="size-4" aria-hidden="true" />
              {label}
              {href === "/rules" && role === "admin" && <ChangesToDecide />}
            </Link>
          );
        },
      )}
    </nav>
  );
}
