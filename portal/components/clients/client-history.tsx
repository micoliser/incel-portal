"use client";

import { useEffect, useState } from "react";
import { ClipboardList, FileSpreadsheet, History, Loader2, Pencil, PlusCircle } from "lucide-react";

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

/**
 * A client's changes, newest first: who added, edited or imported it and the
 * old and new values. `reloadKey` starts again from the first page.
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
        History
      </h2>
      {loading && history.length === 0 ? (
        <div className="mt-4 space-y-3">
          <Skeleton className="h-12" />
          <Skeleton className="h-12" />
        </div>
      ) : history.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No changes recorded.</p>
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
                    : Pencil;
            const who = entry.changed_by?.full_name ?? "Someone";
            const what =
              entry.source === "created"
                ? "added this client"
                : entry.source === "imported"
                  ? Object.keys(entry.changes).length
                    ? `updated it from ${entry.file_name ?? "an import"}`
                    : `imported it from ${entry.file_name ?? "a spreadsheet"}`
                  : entry.source === "request"
                    ? `changed its balance: ${entry.note}`
                    : "edited it";
            return (
              <li key={entry.id} className="flex gap-3">
                <span className="mt-0.5 flex size-7 shrink-0 items-center justify-center rounded-full bg-muted text-muted-foreground">
                  <Icon className="size-3.5" aria-hidden="true" />
                </span>
                <div className="min-w-0 flex-1">
                  <p className="text-sm text-foreground">
                    <span className="font-medium">{who}</span> {what}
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
          Show older changes
        </Button>
      ) : null}
    </Card>
  );
}
