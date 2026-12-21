"use client";

import { useEffect, useState } from "react";
import { Banknote, ClipboardList, FileSpreadsheet, History, Loader2, Pencil, PlusCircle, Undo2 } from "lucide-react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { FIELD_LABELS, formatMoney, type ClientChange, type ClientField } from "@/lib/api/clients";
import type { Paginated } from "@/lib/api/types";
import { hasNextPage } from "@/lib/api/types";

const MONEY_FIELDS = new Set(["credit_limit", "credit_utilization"]);

export function formatWhen(iso: string) {
  return new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
}

function changeValue(field: string, value: string, currency: string) {
  if (value === "" || value === "None") return "(empty)";
  if (MONEY_FIELDS.has(field)) return formatMoney(value, currency);
  if (field === "status") return value === "active" ? "Active" : "Inactive";
  return value;
}

const REQUEST_VERBS: Record<string, string> = {
  submitted: "submitted",
  approved: "approved",
  cancelled: "cancelled",
  voided: "voided",
};

/**
 * A balance change a request made, with the request as the subject and the
 * person named for what they did to the request ("Credit charged for
 * TKT-2026-00039, submitted by Mercy Akawo"), not as if they set the balance.
 * Worked out from the note the API stores, so older entries read the same way.
 */
function describeRequestChange(entry: ClientChange, who: string) {
  const [before, after] = entry.changes.credit_utilization ?? ["0", "0"];
  const lead =
    Number(after) > Number(before)
      ? "Credit charged for"
      : Number(after) < Number(before)
        ? "Credit given back for"
        : "Credit balance moved by";
  const note = entry.note ?? "";
  // A give-back larger than what the client owed stops at 0 (see _move_utilization).
  const shortfall = /: gave back .* so it was set to 0\.00$/.test(note)
    ? " It gave back more than the client owed, so what it owes stopped at 0."
    : "";
  let reference = "";
  let extra = "";
  let action = "";
  let match: RegExpMatchArray | null;
  if ((match = note.match(/^(\S+): credit note for (\S+)/))) {
    [reference, extra, action] = [match[1], ` (credit note for ${match[2]})`, `approved by ${who}`];
  } else if ((match = note.match(/^(\S+) changed:/))) {
    [reference, action] = [match[1], `after a change saved by ${who}`];
  } else if ((match = note.match(/^(\S+) (submitted|approved|cancelled|voided)\b/))) {
    [reference, action] = [match[1], `${REQUEST_VERBS[match[2]]} by ${who}`];
  }
  if (!reference) {
    return (
      <>
        {lead.replace(/ (for|by)$/, "")}: {note} <span className="text-muted-foreground">({who})</span>
      </>
    );
  }
  return (
    <>
      {lead} <span className="font-medium">{reference}</span>
      {extra}, {action}.{shortfall}
    </>
  );
}

/**
 * A client's activity, newest first: who added, edited or imported it, the
 * balance changes its requests made, repayments and reversals, with the old
 * and new values. `reloadKey` starts again from the first page.
 */
export function ClientHistory({
  load,
  currency = "NGN",
  reloadKey = 0,
}: {
  /** The page of changes (the client's id is already in it). */
  load: (page: number) => Promise<Paginated<ClientChange>>;
  /** The currency money changes are shown in (credit clients). */
  currency?: string;
  reloadKey?: number;
}) {
  const [history, setHistory] = useState<ClientChange[]>([]);
  const [page, setPage] = useState(1);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadedKey, setLoadedKey] = useState(reloadKey);

  // A reload starts again from the first page.
  if (loadedKey !== reloadKey) {
    setLoadedKey(reloadKey);
    setPage(1);
  }

  useEffect(() => {
    let cancelled = false;
    async function run() {
      setLoading(true);
      try {
        const data = await load(page);
        if (cancelled) return;
        setHistory((current) => (page === 1 ? data.results : [...current, ...data.results]));
        setMore(hasNextPage(data));
      } catch {
        // The history is secondary; the client itself still shows.
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void run();
    return () => {
      cancelled = true;
    };
  }, [load, page, loadedKey]);

  return (
    <Card className="gap-0 rounded-xl border border-border bg-card p-5 shadow-xs">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
        <History className="size-4 text-muted-foreground" aria-hidden="true" />
        Activity
      </h2>
      {loading && history.length === 0 ? (
        <div className="mt-4 space-y-3">
          <Skeleton className="h-12" />
          <Skeleton className="h-12" />
        </div>
      ) : history.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No activity recorded.</p>
      ) : (
        <ol className="mt-4 space-y-4">
          {history.map((entry) => {
            const Icon =
              entry.source === "imported"
                ? FileSpreadsheet
                : entry.source === "created"
                  ? PlusCircle
                  : entry.source === "request"
                    ? ClipboardList
                    : entry.source === "repayment"
                      ? Banknote
                      : entry.source === "reversal"
                        ? Undo2
                        : Pencil;
            const who = entry.changed_by?.full_name ?? "Someone";
            const what: React.ReactNode =
              entry.source === "created"
                ? "added this client"
                : entry.source === "imported"
                  ? Object.keys(entry.changes).length
                    ? `updated it from ${entry.file_name ?? "an import"}`
                    : `imported it from ${entry.file_name ?? "a spreadsheet"}`
                  : entry.source === "repayment"
                    ? // "Repayment of USD 3,000.00, paid 18 Dec 2026"
                      `recorded a repayment of ${entry.note.replace(/^Repayment of /, "")}`
                    : entry.source === "reversal"
                      ? // "Repayment of NGN 250,000.00 reversed: why"
                        `reversed the repayment of ${entry.note.replace(/^Repayment of (.+?) reversed: /, "$1. Why: ")}`
                      : "edited it";
            return (
              <li key={entry.id} className="flex gap-3">
                <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground">
                  <Icon className="size-3.5" aria-hidden="true" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-foreground">
                    {entry.source === "request" ? (
                      describeRequestChange(entry, who)
                    ) : (
                      <>
                        <span className="font-medium">{who}</span> {what}
                      </>
                    )}
                    <span className="text-muted-foreground"> · {formatWhen(entry.created_at)}</span>
                  </p>
                  {Object.keys(entry.changes).length ? (
                    <ul className="mt-1.5 space-y-1 text-xs text-muted-foreground">
                      {Object.entries(entry.changes).map(([field, [before, after]]) => (
                        <li key={field} className="break-words">
                          <span className="font-medium text-foreground">{FIELD_LABELS[field as ClientField] ?? field}</span>
                          : {changeValue(field, before, currency)} →{" "}
                          <span className="text-foreground">{changeValue(field, after, currency)}</span>
                        </li>
                      ))}
                    </ul>
                  ) : null}
                </div>
              </li>
            );
          })}
        </ol>
      )}
      {more ? (
        <Button variant="ghost" size="sm" className="mt-4" disabled={loading} onClick={() => setPage((current) => current + 1)}>
          {loading ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
          Show older activity
        </Button>
      ) : null}
    </Card>
  );
}
