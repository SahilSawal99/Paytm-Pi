"use client";

import { FilterSelect } from "@/components/filter-select";
import { PageHeader } from "@/components/page-header";
import { CASE_STATUSES, OUTCOMES } from "@/lib/labels";
import { useUrlFilters } from "@/lib/use-url-filters";

import { CaseTable } from "./case-table";
import { WaitingTable } from "./waiting-table";

const STATUS_OPTIONS = { ...CASE_STATUSES, all: "All cases" };
const OUTCOME_OPTIONS = { hold: OUTCOMES.hold, block: OUTCOMES.block };
const TAKEN_OPTIONS = { me: "Mine", nobody: "Not taken" };

/** Open cases are shown per customer, because staff handle them together. Others per payment. */
export function CasesView({ me }: { me: string | undefined }) {
  const filters = useUrlFilters();
  const status = filters.get("status") || "open";
  const outcome = filters.get("outcome");
  const taken = filters.get("taken");
  const page = filters.get("page");
  const onPage = (next: number) => filters.update({ page: String(next) });

  return (
    <>
      <PageHeader
        title="Cases"
        description={
          status === "open"
            ? "Customers with held or blocked payments to decide on. The shortest time left comes first."
            : "Held and blocked payments. The newest comes first."
        }
      />
      <div className="mb-4 flex flex-wrap items-end gap-3">
        <FilterSelect
          label="Status"
          value={status}
          // Nobody is working on a closed case any more.
          onChange={(value) => filters.update({ status: value, taken: "" })}
          options={STATUS_OPTIONS}
        />
        <FilterSelect
          label="Decision"
          value={outcome}
          onChange={(value) => filters.update({ outcome: value })}
          options={OUTCOME_OPTIONS}
          all="Hold and block"
        />
        {status === "open" && (
          <FilterSelect
            label="Show"
            value={taken}
            onChange={(value) => filters.update({ taken: value })}
            options={TAKEN_OPTIONS}
            all="Everyone's"
          />
        )}
      </div>
      {status === "open" ? (
        <WaitingTable
          me={me}
          filters={{ outcome, taken, page }}
          onPage={onPage}
        />
      ) : (
        <CaseTable
          me={me}
          filters={{ status: status === "all" ? "" : status, outcome, page }}
          onPage={onPage}
        />
      )}
    </>
  );
}
