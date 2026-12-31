"use client";

import { useId } from "react";

import { Link } from "@/components/link";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";

export const MAX_REASON = 300;
export const REASON_MISSING = "Say why you want this change.";

/** Why someone changes a rule, and whether it can wait for another admin. */
export function ReasonFields({
  reason,
  applyNow,
  needsApproval,
  applied,
  otherAdmins,
  changeWaits,
  error,
}: {
  reason: React.ComponentProps<"input">;
  applyNow: React.ComponentProps<"input">;
  /** Whether this change does. Many don't. */
  needsApproval: boolean;
  /** Whether "apply it now" is chosen. */
  applied: boolean;
  otherAdmins: number;
  /** Another admin still has to decide on an earlier change to this rule. */
  changeWaits: boolean;
  error?: string;
}) {
  const id = useId();
  return (
    <div className="space-y-3">
      <Field data-invalid={!!error}>
        <FieldLabel htmlFor={id}>
          {needsApproval ? "Reason" : "Reason (optional)"}
        </FieldLabel>
        <Input
          id={id}
          maxLength={MAX_REASON}
          autoComplete="off"
          aria-invalid={!!error}
          {...reason}
        />
        <FieldError errors={[error ? { message: error } : undefined]} />
        <FieldDescription>
          {needsApproval && !applied
            ? "Another admin has to approve this first, and sees your reason."
            : "It's kept in the rule's history."}
        </FieldDescription>
      </Field>
      {needsApproval && (
        <Field>
          <label className="flex items-center gap-2 text-sm font-medium">
            <input
              type="checkbox"
              className="size-4 accent-[var(--ring)]"
              {...applyNow}
            />
            Apply it now, without approval
          </label>
          <FieldDescription>
            Only for emergencies. It counts from the next event, and stays
            marked until another admin has approved it.
          </FieldDescription>
        </Field>
      )}
      {changeWaits && (
        <p className="text-sm font-medium">
          {needsApproval && !applied
            ? "Another change to this rule waits for approval. It has to be decided first."
            : "Another change to this rule waits for approval. It ends if you save this one."}
        </p>
      )}
      {needsApproval && otherAdmins === 0 && (
        <p className="text-sm font-medium">
          You&apos;re the only admin, so nobody can approve this yet. You can
          add another one under{" "}
          <Link href="/settings" className="text-link hover:underline">
            Settings
          </Link>
          .
        </p>
      )}
    </div>
  );
}
