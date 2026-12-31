"use client";

import { DeviceVerdictBadge } from "@/components/badges";
import { DateTime } from "@/components/date-time";
import { FilterSelect } from "@/components/filter-select";
import { Link } from "@/components/link";
import { PageHeader } from "@/components/page-header";
import { QueryView } from "@/components/query-view";
import { Reviews } from "@/components/reviews";
import { Stat } from "@/components/stat";
import { TransactionsTable } from "@/components/transactions-table";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { accountPath, devicePath, formatNumber } from "@/lib/format";
import { DEVICE_VERDICTS, PAYMENT_VERDICTS } from "@/lib/labels";
import type { DeviceDetail, Page, TransactionSummary } from "@/lib/types";
import { useApi } from "@/lib/use-api";
import { useUrlFilters, withQuery } from "@/lib/use-url-filters";

import { ReviewButtons } from "./review-buttons";

export function DeviceView({ id }: { id: string }) {
  const query = useApi<DeviceDetail>(devicePath(id), { live: true });
  const device = query.data;

  return (
    <>
      <PageHeader
        back={{ href: "/devices", label: "Devices" }}
        title={
          device ? (
            <>
              <span className="break-all">{device.device_id}</span>
              {device.verdict && (
                <DeviceVerdictBadge verdict={device.verdict} />
              )}
            </>
          ) : (
            "Device"
          )
        }
        description={
          device && (
            <>
              First used on <DateTime value={device.first_used_at} />, last on{" "}
              <DateTime value={device.last_used_at} />
            </>
          )
        }
      >
        {device && <ReviewButtons device={device} />}
      </PageHeader>
      <QueryView query={query} notFound="No event has come from this device.">
        {(data) => (
          <div className="space-y-4">
            <div className="grid gap-4 sm:grid-cols-2">
              <Stat label="Customers" value={formatNumber(data.customers)}>
                {data.long_time_customers === 0
                  ? "None"
                  : formatNumber(data.long_time_customers)}{" "}
                for more than 30 days
              </Stat>
              <Stat
                label="Customers with fraud"
                value={formatNumber(data.customers_with_fraud_30d)}
              >
                In payments from this device in the last 30 days
              </Stat>
            </div>
            <UsedBy device={data} />
            <Reviews
              reviews={data.reviews}
              labels={DEVICE_VERDICTS}
              empty="Nobody has reviewed this device yet."
            />
            <Payments id={id} />
          </div>
        )}
      </QueryView>
    </>
  );
}

function UsedBy({ device }: { device: DeviceDetail }) {
  const shown = device.used_by.length;
  return (
    <Card>
      <CardHeader>
        <CardTitle>
          <h2>Who used this device</h2>
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-4">
        {shown < device.customers && (
          <p className="text-muted-foreground">
            Showing {formatNumber(shown)} of {formatNumber(device.customers)}{" "}
            customers: those with the most fraud first, then those who used it
            last.
          </p>
        )}
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Customer</TableHead>
              <TableHead className="text-right">Payments</TableHead>
              <TableHead className="text-right">Marked as fraud</TableHead>
              <TableHead>First used</TableHead>
              <TableHead>Last used</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {device.used_by.map((customer) => (
              <TableRow key={customer.customer_id}>
                <TableCell className="max-w-60 truncate">
                  <Link
                    href={accountPath(customer.customer_id)}
                    title={customer.customer_id}
                    className="text-link hover:underline"
                  >
                    {customer.customer_id}
                  </Link>
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatNumber(customer.payments)}
                </TableCell>
                <TableCell className="text-right tabular-nums">
                  {formatNumber(customer.fraud_payments)}
                </TableCell>
                <TableCell>
                  <DateTime value={customer.first_used_at} />
                </TableCell>
                <TableCell>
                  <DateTime value={customer.last_used_at} />
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </CardContent>
    </Card>
  );
}

function Payments({ id }: { id: string }) {
  const filters = useUrlFilters();
  const verdict = filters.get("verdict");
  const query = useApi<Page<TransactionSummary>>(
    withQuery("/transactions", {
      device: id,
      type: "payment",
      verdict,
      page: filters.get("page"),
      page_size: "10",
    }),
    { live: true, list: true },
  );

  return (
    <section aria-labelledby="payments">
      <div className="mt-8 mb-4 flex flex-wrap items-end justify-between gap-3">
        <h2 id="payments" className="text-lg font-semibold">
          Payments from this device
        </h2>
        <FilterSelect
          label="Verdict"
          value={verdict}
          onChange={(value) => filters.update({ verdict: value })}
          options={PAYMENT_VERDICTS}
          all="Any or none"
        />
      </div>
      <QueryView query={query}>
        {(data) => (
          <TransactionsTable
            data={data}
            onPage={(page) => filters.update({ page: String(page) })}
            empty={
              <p>
                {verdict
                  ? "No payments from this device have this verdict."
                  : "No payments have come from this device yet."}
              </p>
            }
            paymentsOnly
          />
        )}
      </QueryView>
    </section>
  );
}
