"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useState } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";

import { Alert, AlertDescription } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import {
  Field,
  FieldDescription,
  FieldError,
  FieldGroup,
  FieldLabel,
} from "@/components/ui/field";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";

const NONE = { current: "", chosen: "", repeated: "" };

/** For choosing a new password. The API checks the same things again. */
export function PasswordForm({
  email,
  temporary = false,
  onChanged,
}: {
  email: string;
  /** The current one was given to them by an admin. */
  temporary?: boolean;
  onChanged?: () => void;
}) {
  const [changed, setChanged] = useState(false);
  const schema = z
    .object({
      current: z
        .string()
        .min(1, `Enter your ${temporary ? "temporary" : "current"} password.`),
      chosen: z.string().min(12, "Use at least 12 characters.").max(256),
      repeated: z.string(),
    })
    .refine(({ chosen }) => chosen.trim().toLowerCase() !== email, {
      path: ["chosen"],
      message: "Your password can't be your email.",
    })
    .refine(({ current, chosen }) => chosen !== current, {
      path: ["chosen"],
      message: "Choose a password that differs from your current one.",
    })
    .refine(({ chosen, repeated }) => chosen === repeated, {
      path: ["repeated"],
      message: "The two passwords aren't the same.",
    });

  const {
    register,
    handleSubmit,
    reset,
    setError,
    formState: { errors, isSubmitting },
  } = useForm<z.infer<typeof schema>>({
    resolver: zodResolver(schema),
    defaultValues: NONE,
  });

  async function onSubmit({ current, chosen }: z.infer<typeof schema>) {
    setChanged(false);
    try {
      await api("/auth/password", {
        method: "POST",
        body: { current_password: current, new_password: chosen },
      });
    } catch (error) {
      if (error instanceof ApiError && error.status === 401) {
        // The session ended in the meantime.
        // eslint-disable-next-line @next/next/no-location-assign-relative-destination
        window.location.assign("/login");
        return;
      }
      setError("root", {
        message: error instanceof Error ? error.message : "Please try again.",
      });
      return;
    }
    reset(NONE);
    setChanged(true);
    onChanged?.();
  }

  const fields = [
    {
      name: "current",
      label: temporary ? "Temporary password" : "Current password",
      autoComplete: "current-password",
    },
    {
      name: "chosen",
      label: "New password",
      autoComplete: "new-password",
      hint: "At least 12 characters. A few random words work well.",
    },
    {
      name: "repeated",
      label: "New password again",
      autoComplete: "new-password",
    },
  ] as const;

  return (
    // method="post" keeps the passwords out of the URL if JavaScript hasn't loaded.
    <form method="post" onSubmit={handleSubmit(onSubmit)} noValidate>
      <FieldGroup>
        {errors.root && (
          <Alert variant="destructive">
            <AlertDescription>{errors.root.message}</AlertDescription>
          </Alert>
        )}
        {changed && (
          <Alert role="status">
            <AlertDescription>
              Your password was changed, and your other devices were signed out.
            </AlertDescription>
          </Alert>
        )}
        {/* Tells password managers whose password this is. */}
        <input
          type="text"
          autoComplete="username"
          value={email}
          readOnly
          hidden
        />
        {fields.map((field) => {
          const error = errors[field.name];
          const hint = "hint" in field ? field.hint : undefined;
          const described = [
            hint && `${field.name}-hint`,
            error && `${field.name}-error`,
          ].filter(Boolean);
          return (
            <Field key={field.name} data-invalid={!!error}>
              <FieldLabel htmlFor={field.name}>{field.label}</FieldLabel>
              <Input
                id={field.name}
                type="password"
                autoComplete={field.autoComplete}
                aria-invalid={!!error}
                aria-describedby={described.join(" ") || undefined}
                {...register(field.name)}
              />
              {hint && (
                <FieldDescription id={`${field.name}-hint`}>
                  {hint}
                </FieldDescription>
              )}
              <FieldError id={`${field.name}-error`} errors={[error]} />
            </Field>
          );
        })}
        <Button type="submit" disabled={isSubmitting} className="self-start">
          {isSubmitting ? "Saving…" : "Change password"}
        </Button>
      </FieldGroup>
    </form>
  );
}
