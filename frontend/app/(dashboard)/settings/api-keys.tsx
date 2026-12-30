"use client";

import { type UseQueryResult, useQueryClient } from "@tanstack/react-query";
import { CircleCheck, CircleOff, Plus } from "lucide-react";
import { useId, useState } from "react";

import { AskButton } from "@/components/ask-button";
import { ConfirmDialog } from "@/components/confirm-dialog";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Message, QueryView } from "@/components/query-view";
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
import { api, type ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { ApiKey, NewApiKey } from "@/lib/types";
import { useApi } from "@/lib/use-api";

const OLD_KEY_STOPS = {
  now: "At once, because it may have leaked",
  in_24_hours: "After 24 hours, so there's time to switch",
};

type LastEvents = Record<string, string | null>;
type Change = (path: string, body?: unknown) => Promise<void>;

/** The keys that other systems use to send events, and what an admin can do about them. */
export function ApiKeys() {
  const queryClient = useQueryClient();
  const keys = useApi<ApiKey[]>("/api-keys");
  // Apart from the list, which has to work even if this is slow.
  const lastEvents = useApi<LastEvents>("/api-keys/last-events");
  // Kept here and not in a row, because the rows change as soon as the list is loaded again.
  const [given, setGiven] = useState<NewApiKey | null>(null);

  const refresh = () => void queryClient.invalidateQueries();

  /** Make a change, and show the key if there is a new one. */
  const change: Change = async (path, body) => {
    const answer = await api<ApiKey | NewApiKey>(`/api-keys${path}`, {
      method: "POST",
      body,
    });
    if ("key" in answer) setGiven(answer);
    refresh();
  };

  return (
    <section aria-labelledby="api-keys" className="space-y-3">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 id="api-keys" className="font-medium">
            API keys
          </h2>
          <p className="text-sm text-muted-foreground">
            Give each system that sends events a key of its own. It can report
            only on its own payments.
          </p>
        </div>
        <AddKey onAdd={(name) => change("", { name })} onCancel={refresh} />
      </div>
      <QueryView query={keys}>
        {(keys) =>
          keys.length === 0 ? (
            <Message>
              <p>No API keys yet, so nothing can send events.</p>
            </Message>
          ) : (
            <div className="overflow-hidden rounded-xl border bg-card">
              <Table>
                <TableHeader className="bg-muted">
                  <TableRow>
                    <TableHead>Name</TableHead>
                    <TableHead>Works</TableHead>
                    <TableHead>Last event</TableHead>
                    <TableHead>Change</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {keys.map((key) => (
                    <TableRow key={key.id}>
                      <TableCell className="min-w-56 whitespace-normal">
                        <p className="font-medium wrap-anywhere">{key.name}</p>
                        <p className="text-muted-foreground">
                          Added <DateTime value={key.created_at} />
                        </p>
                      </TableCell>
                      <TableCell className="min-w-48 whitespace-normal">
                        <KeyStatus apiKey={key} />
                      </TableCell>
                      <TableCell>
                        <LastEvent query={lastEvents} id={key.id} />
                      </TableCell>
                      <TableCell>
                        <Actions
                          apiKey={key}
                          change={change}
                          refresh={refresh}
                        />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )
        }
      </QueryView>
      {given && (
        <SecretDialog
          title={`New key for ${given.name}`}
          description={
            given.old_key_works_until
              ? `Put it in the system that sends the events before ${formatDateTime(given.old_key_works_until)}. The old key stops then.`
              : "Put it in the system that sends the events. Until then, everything that system sends is refused."
          }
          label="API key"
          secret={given.key}
          onDone={() => setGiven(null)}
        />
      )}
    </section>
  );
}

function KeyStatus({ apiKey }: { apiKey: ApiKey }) {
  if (!apiKey.is_active) {
    return (
      <Badge variant="outline" className="gap-1 bg-card">
        <CircleOff aria-hidden="true" />
        Switched off
      </Badge>
    );
  }
  return (
    <>
      <Badge className="gap-1 bg-green-100 text-green-900">
        <CircleCheck aria-hidden="true" />
        On
      </Badge>
      {apiKey.old_key_works_until && (
        <p className="text-muted-foreground">
          Old key works until <DateTime value={apiKey.old_key_works_until} />
        </p>
      )}
    </>
  );
}

function LastEvent({
  query,
  id,
}: {
  query: UseQueryResult<LastEvents, ApiError>;
  id: string;
}) {
  if (query.isPending) return "Loading…";
  if (query.isError) return "Unknown";
  const at = query.data[id];
  return at ? <DateTime value={at} /> : "None in 30 days";
}

function AddKey({
  onAdd,
  onCancel,
}: {
  onAdd: (name: string) => Promise<void>;
  onCancel: () => void;
}) {
  const nameId = useId();
  const [name, setName] = useState("");

  return (
    <ConfirmDialog
      trigger={
        <Button size="lg">
          <Plus aria-hidden="true" />
          Add key
        </Button>
      }
      title="Add an API key"
      description="You see the key once. Name it after the system that will use it, because the name can't be changed later."
      confirmLabel="Add"
      ready={name.trim() !== ""}
      onCancel={onCancel}
      onConfirm={async () => {
        await onAdd(name);
        setName("");
      }}
    >
      <div className="space-y-1">
        <Label htmlFor={nameId}>Name</Label>
        <Input
          id={nameId}
          autoComplete="off"
          maxLength={100}
          value={name}
          onChange={(event) => setName(event.target.value)}
        />
      </div>
    </ConfirmDialog>
  );
}

function Actions({
  apiKey: { id, name, is_active, version, old_key_works_until },
  change,
  refresh,
}: {
  apiKey: ApiKey;
  change: Change;
  refresh: () => void;
}) {
  const [stops, setStops] = useState("");
  // Refreshed only when the dialog is closed, or it could disappear before it explains a refusal.
  const row = { about: name, onCancel: refresh };

  if (!is_active) {
    return (
      <AskButton
        {...row}
        text="Switch on"
        title={`Switch on “${name}” again?`}
        description="Its old key stays invalid. You get a new one, which can still report on earlier payments."
        onConfirm={() => change(`/${id}/enable`)}
      />
    );
  }
  return (
    <div className="flex gap-2">
      <AskButton
        {...row}
        text="Replace"
        title={`Replace the key of “${name}”?`}
        description={`You get a new key, which can still report on earlier payments.${
          old_key_works_until ? " The key from before this one stops now." : ""
        }`}
        // Nothing is chosen in advance: one stops payments, and the other leaves a leak.
        ready={stops !== ""}
        onConfirm={async () => {
          await change(`/${id}/replace`, { version, old_key_stops: stops });
          setStops("");
        }}
      >
        <FilterSelect
          label="When should the old key stop?"
          value={stops}
          onChange={setStops}
          options={OLD_KEY_STOPS}
          all="Choose…"
        />
      </AskButton>
      <AskButton
        {...row}
        text="Switch off"
        title={`Switch off “${name}”?`}
        description="Everything that uses it is refused at once: payments, reports, check results, and customers who want to stop their payments."
        onConfirm={() => change(`/${id}/disable`)}
      />
    </div>
  );
}
