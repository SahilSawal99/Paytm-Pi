"use client";

import "@xyflow/react/style.css";

import {
  Controls,
  type Edge,
  Handle,
  MarkerType,
  type Node,
  type NodeProps,
  Position,
  ReactFlow,
} from "@xyflow/react";
import { useMemo } from "react";

import { VERDICT_STYLES } from "@/components/badges";
import { Link } from "@/components/link";
import { accountPath, formatNumber, formatPaise } from "@/lib/format";
import { ACCOUNT_VERDICTS } from "@/lib/labels";
import type { AccountLink, AccountNetwork, AccountVerdict } from "@/lib/types";
import { cn } from "@/lib/utils";

const WIDTH = 190;
const HEIGHT = 50;
const ROW = HEIGHT + 12;
const COLUMN = WIDTH + 24;
/** Between the account in the middle and the nearest column. */
const SPACE = 130;
const ROWS_PER_COLUMN = 12;

type AccountNode = Node<
  {
    accountId: string;
    verdict: AccountVerdict | null;
    detail: string;
    /** The account this page is about. */
    isMain: boolean;
  },
  "account"
>;

const nodeTypes = { account: AccountBox };

/** Senders on the left, receivers on the right, the largest amounts nearest the middle. */
export function MoneyGraph({
  id,
  network,
}: {
  id: string;
  network: AccountNetwork;
}) {
  const { nodes, edges, height } = useMemo(
    () => layOut(id, network),
    [id, network],
  );
  return (
    <div
      role="group"
      aria-label="Graph of the accounts in the table below"
      className="rounded-lg border bg-background"
      style={{ height }}
    >
      <ReactFlow
        // Start again when accounts come or go, so all of them are in view.
        key={nodes.map((node) => node.id).join(" ")}
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        forceColorMode="light"
        fitView
        fitViewOptions={FIT}
        minZoom={0.2}
        nodesDraggable={false}
        nodesConnectable={false}
        nodesFocusable={false}
        edgesFocusable={false}
        elementsSelectable={false}
        // The page still scrolls when the pointer is over the graph.
        zoomOnScroll={false}
        zoomOnDoubleClick={false}
        preventScrolling={false}
      >
        <Controls showInteractive={false} fitViewOptions={FIT} />
      </ReactFlow>
    </div>
  );
}

const FIT = { padding: "5%", maxZoom: 1 } as const;

function layOut(id: string, { senders, receivers }: AccountNetwork) {
  const nodes: AccountNode[] = [
    {
      ...box("main", 0, 0),
      data: { accountId: id, verdict: null, detail: "This account", isMain: true },
    },
  ];
  const edges: Edge[] = [];

  function addSide(links: AccountLink[], side: "in" | "out") {
    const columns = Math.ceil(links.length / ROWS_PER_COLUMN);
    const rows = Math.ceil(links.length / Math.max(columns, 1));
    links.forEach((link, index) => {
      const column = Math.floor(index / rows);
      const inColumn = Math.min(rows, links.length - column * rows);
      const x = WIDTH + SPACE + column * COLUMN;
      const y = ((index % rows) - (inColumn - 1) / 2) * ROW;
      const nodeId = `${side} ${link.account_id}`;
      nodes.push({
        ...box(nodeId, side === "in" ? -x : x, y),
        data: {
          accountId: link.account_id,
          verdict: link.verdict,
          detail: `${formatPaise(link.amount_paise)} in ${formatNumber(link.payments)} ${link.payments === 1 ? "payment" : "payments"}`,
          isMain: false,
        },
      });
      edges.push({
        id: nodeId,
        source: side === "in" ? nodeId : "main",
        target: side === "in" ? "main" : nodeId,
        style: { stroke: "var(--input)", strokeWidth: 1.5 },
        markerEnd: { type: MarkerType.ArrowClosed, color: "var(--input)" },
      });
    });
    return rows;
  }

  const rows = Math.max(addSide(senders, "in"), addSide(receivers, "out"));
  return {
    nodes,
    edges,
    height: Math.min(Math.max(rows * ROW + 60, 260), 640),
  };
}

const box = (id: string, x: number, y: number) => ({
  id,
  type: "account" as const,
  position: { x, y },
  width: WIDTH,
  height: HEIGHT,
});

function AccountBox({ data }: NodeProps<AccountNode>) {
  const { accountId, verdict, detail, isMain } = data;
  const Icon = verdict && VERDICT_STYLES[verdict].icon;
  const content = (
    <>
      <span className="flex items-center gap-1 font-medium">
        {verdict && Icon && (
          <Icon
            className="size-4 shrink-0"
            role="img"
            aria-label={ACCOUNT_VERDICTS[verdict]}
          />
        )}
        <span className="truncate">{accountId}</span>
      </span>
      <span className="truncate text-xs">{detail}</span>
    </>
  );
  const className = cn(
    "flex size-full flex-col justify-center rounded-lg border px-3 text-sm",
    isMain
      ? "bg-foreground text-background"
      : (verdict && VERDICT_STYLES[verdict].className) || "bg-card",
  );

  return (
    <>
      <Handle
        type="target"
        position={Position.Left}
        isConnectable={false}
        className="opacity-0"
      />
      {isMain ? (
        <div className={className}>{content}</div>
      ) : (
        <Link
          href={accountPath(accountId)}
          title={accountId}
          className={cn(
            className,
            // The graph ignores the pointer on boxes, so links turn it back on.
            "nopan pointer-events-auto outline-none hover:border-ring focus-visible:ring-3 focus-visible:ring-ring",
          )}
        >
          {content}
        </Link>
      )}
      <Handle
        type="source"
        position={Position.Right}
        isConnectable={false}
        className="opacity-0"
      />
    </>
  );
}
