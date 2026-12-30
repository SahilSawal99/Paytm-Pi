"use client";

import { Check, Copy } from "lucide-react";
import { useId, useState } from "react";

import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";

/** Shows something that RiskShield itself can't show again. */
export function SecretDialog({
  title,
  description,
  label,
  secret,
  onDone,
}: {
  title: string;
  description: string;
  label: string;
  secret: string;
  onDone: () => void;
}) {
  const secretId = useId();
  const [copied, setCopied] = useState<boolean | null>(null);

  async function copy() {
    try {
      await navigator.clipboard.writeText(secret);
      setCopied(true);
    } catch {
      // Browsers allow it only over HTTPS or on this computer, and the reader can forbid it.
      setCopied(false);
    }
  }

  return (
    <AlertDialog open>
      {/* Escape is too easy to press by accident, because this can't be opened again. */}
      <AlertDialogContent onEscapeKeyDown={(event) => event.preventDefault()}>
        <AlertDialogHeader>
          <AlertDialogTitle className="wrap-anywhere">{title}</AlertDialogTitle>
          <AlertDialogDescription>{description}</AlertDialogDescription>
        </AlertDialogHeader>
        <div className="space-y-1">
          <Label htmlFor={secretId}>{label}</Label>
          <div className="flex gap-2">
            <Input
              id={secretId}
              readOnly
              value={secret}
              className="font-mono"
              onFocus={(event) => event.target.select()}
            />
            <Button variant="outline" onClick={copy}>
              {copied ? (
                <Check aria-hidden="true" />
              ) : (
                <Copy aria-hidden="true" />
              )}
              {copied ? "Copied" : "Copy"}
            </Button>
          </div>
          <p role="status" className="text-sm text-muted-foreground">
            {copied === false
              ? "Your browser didn't allow copying. Select it and copy it yourself."
              : "RiskShield won't show it again."}
          </p>
        </div>
        <AlertDialogFooter>
          <AlertDialogAction onClick={onDone}>Done</AlertDialogAction>
        </AlertDialogFooter>
      </AlertDialogContent>
    </AlertDialog>
  );
}
