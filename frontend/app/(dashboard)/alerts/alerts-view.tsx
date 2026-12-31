"use client";

import { SlackBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { PagedTable } from "@/components/paged-table";
import { QueryView } from "@/components/query-view";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { TableCell, TableHead, TableRow } from "@/components/ui/table";
import { accountPath, formatNumber, formatShare } from "@/lib/format";
import { ALERT_KINDS, RULE_CHANGE_STATUSES } from "@/lib/labels";
import type { AlertItem, AlertsPage } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

export function AlertsView() {
  const filters = useUrlFilters();
  const kind = filters.get("kind");
  const query = useApi<AlertsPage>(
    withQuery("/alerts", { kind, page: filters.get("page") }),
    { live: true, list: true },
  );

  return (
    <>
      <PageHeader
        title="Alerts"
        description="What needed someone's attention, newest first. Updates by itself."
      />
      <div className="mb-4">
        <FilterSelect
          label="Show"
          value={kind}
          onChange={(value) => filters.update({ kind: value })}
          options={ALERT_KINDS}
          all="Everything"
        />
      </div>
      <QueryView query={query}>
        {(data) => (
          <>
            {!data.running && (
              <Alert className="mb-4">
                <AlertDescription>
                  Nothing is looking for new alerts right now, because the
                  alerts program isn&apos;t running.
                </AlertDescription>
              </Alert>
            )}
            <PagedTable
              data={data}
              onPage={(page) => filters.update({ page: String(page) })}
              empty={
                kind ? (
                  <p>No alerts of this kind yet.</p>
                ) : (
                  <p>
                    No alerts yet. There will be one when many payments are
                    stopped, when a customer&apos;s payments are stopped, when a
                    case waits too long, or when a change to a rule needs
                    another admin.
                  </p>
                )
              }
              header={
                <TableRow>
                  <TableHead className="max-sm:hidden">Time</TableHead>
                  <TableHead>Alert</TableHead>
                  <TableHead className="max-sm:hidden">Slack</TableHead>
                </TableRow>
              }
              row={(alert) => (
                <TableRow key={alert.id}>
                  <TableCell className="align-top max-sm:hidden">
                    <DateTime value={alert.created_at} />
                  </TableCell>
                  <TableCell className="space-y-1 wrap-anywhere whitespace-normal">
                    <p className="font-medium">{ALERT_KINDS[alert.kind]}</p>
                    {/* A phone has no room for the other columns, and Slack's links open there. */}
                    <p className="flex flex-wrap items-center gap-2 text-muted-foreground sm:hidden">
                      <DateTime value={alert.created_at} />
                      <SlackBadge status={alert.slack} />
                    </p>
                    <p>{alert.message}</p>
                    <Details alert={alert} />
                  </TableCell>
                  <TableCell className="align-top max-sm:hidden">
                    <SlackBadge status={alert.slack} />
                  </TableCell>
                </TableRow>
              )}
            />
          </>
        )}
      </QueryView>
    </>
  );
}

/** What Slack isn't told, and where to go from here. */
function Details({ alert }: { alert: AlertItem }) {
  if (alert.many_stopped) {
    const { many_stopped: many } = alert;
    return (
      <>
        <p className="text-muted-foreground">
          {formatNumber(many.customers_stopped)} of{" "}
          {formatNumber(many.customers_paying)} paying customers (
          {formatShare(many.customers_stopped, many.customers_paying)}).
          {many.usual_customers_paying > 0 &&
            ` Usually ${formatShare(many.usual_customers_stopped, many.usual_customers_paying)}.`}
        </p>
        <p className="flex flex-wrap gap-x-4">
          <TextLink href="/cases">Open cases</TextLink>
          <TextLink href={`/rules/${many.rule_id}`}>
            Rule “{many.rule}”
          </TextLink>
        </p>
      </>
    );
  }
  if (alert.kind === "cases_waiting")
    return <TextLink href="/cases">Open cases</TextLink>;

  if (alert.rule_changes.length > 0) {
    return (
      <ul>
        {alert.rule_changes.map(
          ({ rule_id, rule, asked_by, status }, index) => (
            <li key={index}>
              <TextLink href={`/rules/${rule_id}`}>Rule “{rule}”</TextLink>{" "}
              <span className="text-muted-foreground">
                {alert.kind === "rule_waiting" ? "asked by" : "changed by"}{" "}
                {asked_by}, {RULE_CHANGE_STATUSES[status]}
              </span>
            </li>
          ),
        )}
        <More count={alert.total_rule_changes - alert.rule_changes.length} />
      </ul>
    );
  }

  return (
    <ul>
      {alert.accounts.map(({ account_id, stopped_by }, index) => (
        <li key={index}>
          <TextLink href={accountPath(account_id)}>{account_id}</TextLink>{" "}
          <span className="text-muted-foreground">
            stopped by {stopped_by ?? "the customer"}
          </span>
        </li>
      ))}
      <More count={alert.total_accounts - alert.accounts.length} />
    </ul>
  );
}

function More({ count }: { count: number }) {
  if (count <= 0) return null;
  return (
    <li className="text-muted-foreground">and {formatNumber(count)} more</li>
  );
}

function TextLink(props: { href: string; children: React.ReactNode }) {
  return <Link {...props} className="text-link hover:underline" />;
}
