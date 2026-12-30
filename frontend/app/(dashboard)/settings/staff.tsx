"use client";

import { useQueryClient } from "@tanstack/react-query";
import { CircleCheck, UserPlus, UserX } from "lucide-react";
import { useId, useState } from "react";

import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { QueryView } from "@/components/query-view";
import { SecretDialog } from "@/components/secret-dialog";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { api } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { ROLES } from "@/lib/labels";
import type { Role, StaffMember, TemporaryPassword } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const WHAT_ROLES_DO =
  "Analysts work on cases, accounts and payments. Admins can also change rules and staff, and read the audit log.";

type Change = (
  path: string,
  options?: { method?: "PATCH"; body?: unknown },
) => Promise<void>;

/** Everyone who can sign in, and what an admin can do about it. */
export function Staff({ ownId }: { ownId: string }) {
  const queryClient = useQueryClient();
  const staff = useApi<StaffMember[]>("/staff");
  // Kept here and not in a row, because the rows change as soon as the list is loaded again.
  const [given, setGiven] = useState<TemporaryPassword | null>(null);

  const refresh = () => void queryClient.invalidateQueries();

  /** Make a change, and show the password if there is a new one. */
  const change: Change = async (path, options) => {
    const answer = await api<StaffMember | TemporaryPassword>(`/staff${path}`, {
      method: "POST",
      ...options,
    });
    if ("password" in answer) setGiven(answer);
    refresh();
  };

  return (
    <section aria-labelledby="staff" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="staff" className="font-medium">
            Staff
          </h2>
          <p className="text-sm text-muted-foreground">{WHAT_ROLES_DO}</p>
        </div>
        <AddPerson
          onAdd={(email, role) => change("", { body: { email, role } })}
          onCancel={refresh}
        />
      </div>
      <QueryView query={staff}>
        {(members) => (
          <div className="overflow-hidden rounded-xl border bg-card">
            <Table>
              <TableHeader className="bg-muted">
                <TableRow>
                  <TableHead>Email</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Sign-in</TableHead>
                  <TableHead>Change</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {members.map((member) => (
                  <TableRow key={member.id}>
                    <TableCell className="min-w-56 whitespace-normal">
                      <p className="font-medium wrap-anywhere">
                        {member.email}
                      </p>
                      <p className="text-muted-foreground">
                        Added <DateTime value={member.created_at} />
                      </p>
                    </TableCell>
                    <TableCell>{ROLES[member.role]}</TableCell>
                    <TableCell className="min-w-48 whitespace-normal">
                      <SignInStatus member={member} />
                    </TableCell>
                    <TableCell>
                      {member.id === ownId ? (
                        <span className="text-muted-foreground">
                          This is you. Only another admin can change it.
                        </span>
                      ) : (
                        <Actions
                          member={member}
                          change={change}
                          refresh={refresh}
                        />
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
        )}
      </QueryView>
      {given && (
        <SecretDialog
          title={`Temporary password for ${given.email}`}
          description={`Give it to them yourself, for example by phone. It works until ${formatDateTime(given.expires_at)}, and they choose their own when they sign in.`}
          label="Temporary password"
          secret={given.password}
          onDone={() => setGiven(null)}
        />
      )}
    </section>
  );
}

function SignInStatus({ member }: { member: StaffMember }) {
  if (!member.is_active) {
    return (
      <Badge variant="outline" className="gap-1 bg-card">
        <UserX aria-hidden="true" />
        Disabled
      </Badge>
    );
  }
  return (
    <>
      <Badge className="gap-1 bg-green-100 text-green-900">
        <CircleCheck aria-hidden="true" />
        Enabled
      </Badge>
      {member.password_expires_at && (
        <p className="text-muted-foreground">
          {member.password_expired ? (
            "Temporary password ran out"
          ) : (
            <>
              Temporary password until{" "}
              <DateTime value={member.password_expires_at} />
            </>
          )}
        </p>
      )}
    </>
  );
}

function AddPerson({
  onAdd,
  onCancel,
}: {
  onAdd: (email: string, role: Role) => Promise<void>;
  onCancel: () => void;
}) {
  const emailId = useId();
  const [email, setEmail] = useState("");
  const [role, setRole] = useState<Role>("analyst");

  return (
    <ConfirmDialog
      trigger={
        <Button size="lg">
          <UserPlus aria-hidden="true" />
          Add someone
        </Button>
      }
      title="Add someone to the staff"
      description="They get a temporary password, which you see once. Check the email, because it can't be changed later."
      confirmLabel="Add"
      onCancel={onCancel}
      ready={email.trim() !== ""}
      onConfirm={async () => {
        // The API is stricter, but can't say what is wrong in a sentence.
        if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email.trim())) {
          throw new Error("Enter a full email, such as name@company.com.");
        }
        await onAdd(email, role);
        setEmail("");
        setRole("analyst");
      }}
    >
      <div className="space-y-4">
        <div className="space-y-1">
          <Label htmlFor={emailId}>Email</Label>
          <Input
            id={emailId}
            type="email"
            autoComplete="off"
            maxLength={254}
            value={email}
            onChange={(event) => setEmail(event.target.value)}
          />
        </div>
        <FilterSelect
          label="Role"
          value={role}
          onChange={(value) => setRole(value as Role)}
          options={ROLES}
        />
      </div>
    </ConfirmDialog>
  );
}

function Actions({
  member: { id, email, role, is_active },
  change,
  refresh,
}: {
  member: StaffMember;
  change: Change;
  refresh: () => void;
}) {
  const other = role === "admin" ? "analyst" : "admin";

  /** A button that asks first. */
  const ask = (
    text: string,
    dialog: {
      title: string;
      description: string;
      onConfirm: () => Promise<void>;
    },
  ) => (
    <ConfirmDialog
      key={text}
      trigger={
        <Button variant="outline" size="sm" aria-label={`${text}: ${email}`}>
          {text}
        </Button>
      }
      confirmLabel={text}
      // If it was refused, another admin was probably first. Not sooner, because this row may then
      // lose the button, and with it the dialog that explains why.
      onCancel={refresh}
      {...dialog}
    />
  );

  return (
    <div className="flex gap-2">
      {ask(`Make ${ROLES[other].toLowerCase()}`, {
        title: `Make ${email} an ${other}?`,
        description:
          other === "admin"
            ? "They can then change rules and staff, including you, and read the audit log. It counts at once."
            : "They can no longer change rules and staff, or read the audit log. It counts at once.",
        onConfirm: () =>
          change(`/${id}/role`, { method: "PATCH", body: { role: other } }),
      })}
      {is_active &&
        ask("Reset password", {
          title: `Reset the password of ${email}?`,
          description:
            "Their password stops working and they are signed out everywhere. You get a temporary password to give them.",
          onConfirm: () => change(`/${id}/password`),
        })}
      {is_active
        ? ask("Disable", {
            title: `Disable ${email}?`,
            description:
              "They are signed out everywhere and can't sign in any more. Everything they did stays on record, and you can enable them again.",
            onConfirm: () => change(`/${id}/disable`),
          })
        : ask("Enable", {
            title: `Enable ${email} again?`,
            description: `They can sign in again as an ${role}. Their old password stays invalid. You get a temporary one to give them.`,
            onConfirm: () => change(`/${id}/enable`),
          })}
    </div>
  );
}
