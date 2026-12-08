"use client";

import { Suspense, useCallback, useEffect, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { CalendarCheck2, CalendarDays, ClipboardCheck, Download, Loader2, Lock } from "lucide-react";
import { toast } from "sonner";

import { ExportDialog } from "@/components/service-requests/export-dialog";
import { RequestList } from "@/components/service-requests/request-list";
import { PageErrorCard } from "@/components/page-error-card";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";
import { closeDay, fetchReviewDays, reviewDay, type ReviewDay } from "@/lib/api/service-requests";
import { hasNextPage } from "@/lib/api/types";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { useMe } from "@/lib/use-me";
import { cn } from "@/lib/utils";

/** Today in Lagos, as YYYY-MM-DD: the day transactions are counted in. */
function lagosToday() {
  return new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lagos" }).format(new Date());
}

const longDay = (day: string) =>
  new Date(`${day}T00:00:00`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
const shortDay = (day: string) =>
  new Date(`${day}T00:00:00`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short" });
const when = (iso: string) => new Date(iso).toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short" });
const plural = (count: number, word: string) => `${count} ${word}${count === 1 ? "" : "s"}`;

/** Where a day stands, in a few words. */
function dayState(day: ReviewDay): { label: string; tone: "done" | "closed" | "open" | "attention" } {
  if (day.closed_at) return { label: "Closed", tone: "closed" };
  const open = day.total - day.reviewed;
  if (open === 0) return { label: "All reviewed", tone: "done" };
  if (day.changes_requested || day.pending_approval) return { label: `${open} not reviewed`, tone: "attention" };
  return { label: `${day.awaiting} to review`, tone: "open" };
}

const TONES = {
  done: "text-emerald-700 dark:text-emerald-300",
  closed: "text-muted-foreground",
  open: "text-[#0d47a1] dark:text-[#38bdf8]",
  attention: "text-amber-800 dark:text-amber-200",
} as const;

function Stat({ label, value, tone }: { label: string; value: number; tone?: string }) {
  return (
    <div className="min-w-0">
      <dt className="text-xs text-muted-foreground">{label}</dt>
      <dd className={cn("mt-0.5 text-xl font-semibold tabular-nums text-foreground", value > 0 && tone)}>{value}</dd>
    </div>
  );
}

function Review() {
  const router = useRouter();
  const params = useSearchParams();
  const me = useMe();
  const [days, setDays] = useState<ReviewDay[]>([]);
  const [page, setPage] = useState(1);
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [reloadKey, setReloadKey] = useState(0);
  // A day asked for by the link but not on the loaded pages.
  const [extra, setExtra] = useState<ReviewDay | null>(null);
  const [confirm, setConfirm] = useState<"review" | "close" | null>(null);
  const [busy, setBusy] = useState(false);
  const [exporting, setExporting] = useState(false);
  const today = lagosToday();

  useEffect(() => {
    let cancelled = false;
    async function load() {
      setLoading(true);
      try {
        const data = await fetchReviewDays({ page });
        if (cancelled) return;
        setDays((current) => (page === 1 ? data.results : [...current, ...data.results]));
        setHasMore(hasNextPage(data));
        setError("");
      } catch (err) {
        if (!cancelled) setError(extractApiErrorMessage(err, "The days could not be loaded."));
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [page, reloadKey]);

  const asked = params.get("day");
  const selectedDay = asked ?? days[0]?.day ?? null;
  const listed = days.find((day) => day.day === selectedDay) ?? null;
  const selected = listed ?? (extra?.day === selectedDay ? extra : null);

  useEffect(() => {
    if (!asked || loading || listed) return;
    let cancelled = false;
    fetchReviewDays({ day: asked })
      .then((data) => !cancelled && setExtra(data.results[0] ?? null))
      .catch(() => !cancelled && setExtra(null));
    return () => {
      cancelled = true;
    };
  }, [asked, loading, listed, reloadKey]);

  const choose = (day: string) => router.replace(`/service-requests/review?day=${day}`, { scroll: false });

  const reload = useCallback(() => {
    setPage(1);
    setReloadKey((key) => key + 1);
  }, []);

  async function run() {
    if (!selected || !confirm) return;
    setBusy(true);
    try {
      if (confirm === "review") {
        const count = await reviewDay(selected.day, selected.can_review_all);
        toast.success(`${plural(count, "transaction")} marked reviewed.`);
      } else {
        await closeDay(selected.day);
        toast.success(`${shortDay(selected.day)} is closed.`);
      }
      setConfirm(null);
    } catch (err) {
      toast.error(extractApiErrorMessage(err, confirm === "review" ? "The day could not be reviewed." : "The day could not be closed."));
      setConfirm(null);
    } finally {
      setBusy(false);
      reload();
    }
  }

  const closer = Boolean(me?.can_close_days);
  const notReviewed = selected ? selected.total - selected.reviewed : 0;
  const closeHint =
    !selected || selected.closed_at || selected.can_close || !closer
      ? ""
      : selected.day >= today
        ? "A day can be closed once it is over."
        : `${plural(notReviewed, "transaction")} still ${notReviewed === 1 ? "needs" : "need"} review before the day can be closed.`;

  return (
    <div className="space-y-6 max-w-full">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <h1 className="text-2xl font-bold tracking-tight text-foreground">Daily review</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            Each day&apos;s transactions: what was submitted, or given its final approval, that day (Lagos time).
            {closer ? " Close a day once it is over and everything in it is reviewed." : ""}
          </p>
        </div>
        {me?.can_export_requests ? (
          <Button variant="outline" onClick={() => setExporting(true)}>
            <Download className="mr-1.5 size-4" />
            Export
          </Button>
        ) : null}
      </div>

      {error && days.length === 0 ? (
        <PageErrorCard title="The days could not be loaded" message={error} onRetry={reload} />
      ) : (
        <div className="grid gap-6 lg:grid-cols-[17rem_minmax(0,1fr)] lg:items-start">
          <Card className="gap-0 py-0 overflow-hidden rounded-xl border border-border bg-card shadow-xs">
            <div className="border-b border-border px-4 py-2.5 text-xs font-medium text-muted-foreground">Days</div>
            {loading && days.length === 0 ? (
              <div className="space-y-2 p-3">
                {Array.from({ length: 5 }).map((_, index) => (
                  <Skeleton key={index} className="h-12 rounded-lg" />
                ))}
              </div>
            ) : days.length === 0 ? (
              <div className="px-4 py-10 text-center text-sm text-muted-foreground">
                <CalendarDays className="mx-auto mb-2 size-7 opacity-40" aria-hidden="true" />
                No transactions yet.
              </div>
            ) : (
              <ul className="max-h-[28rem] overflow-y-auto p-1.5 lg:max-h-[calc(100vh-16rem)]">
                {days.map((day) => {
                  const state = dayState(day);
                  const active = day.day === selectedDay;
                  return (
                    <li key={day.day}>
                      <button
                        type="button"
                        onClick={() => choose(day.day)}
                        aria-current={active ? "true" : undefined}
                        className={cn(
                          "flex w-full items-center justify-between gap-3 rounded-lg px-3 py-2.5 text-left transition-colors",
                          "focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring",
                          active ? "bg-[#0d47a1]/[0.07] dark:bg-[#38bdf8]/10" : "hover:bg-muted/50",
                        )}
                      >
                        <span className="min-w-0">
                          <span className={cn("block text-sm text-foreground", active && "font-semibold")}>
                            {shortDay(day.day)}
                            {day.day === today ? <span className="ml-1.5 text-xs text-muted-foreground">Today</span> : null}
                          </span>
                          <span className={cn("block text-xs", TONES[state.tone])}>{state.label}</span>
                        </span>
                        <span className="flex shrink-0 items-center gap-1.5 text-xs tabular-nums text-muted-foreground">
                          {day.closed_at ? <Lock className="size-3.5" aria-label="Closed" /> : null}
                          {day.total}
                        </span>
                      </button>
                    </li>
                  );
                })}
                {hasMore ? (
                  <li className="p-1.5">
                    <Button
                      variant="ghost"
                      size="sm"
                      className="w-full text-xs"
                      disabled={loading}
                      onClick={() => setPage((current) => current + 1)}
                    >
                      {loading ? <Loader2 className="mr-1.5 size-3.5 animate-spin" /> : null}
                      Earlier days
                    </Button>
                  </li>
                ) : null}
              </ul>
            )}
          </Card>

          <div className="min-w-0 space-y-5">
            {selected ? (
              <Card className="gap-0 rounded-xl border border-border bg-card p-5 shadow-xs">
                <div className="flex flex-wrap items-start justify-between gap-4">
                  <div className="min-w-0">
                    <h2 className="text-lg font-semibold tracking-tight text-foreground">{longDay(selected.day)}</h2>
                    <p className={cn("mt-0.5 text-sm", TONES[dayState(selected).tone])}>
                      {selected.closed_at
                        ? `Closed by ${selected.closed_by?.full_name ?? "Tourism Accounts"}, ${when(selected.closed_at)}`
                        : dayState(selected).label}
                    </p>
                  </div>
                  <div className="flex flex-wrap gap-2">
                    {selected.can_review_all > 0 ? (
                      <Button
                        onClick={() => setConfirm("review")}
                        disabled={busy}
                        className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
                      >
                        <ClipboardCheck className="mr-1.5 size-4" />
                        Review all ({selected.can_review_all})
                      </Button>
                    ) : null}
                    {selected.can_close ? (
                      <Button onClick={() => setConfirm("close")} disabled={busy} variant="outline">
                        <CalendarCheck2 className="mr-1.5 size-4" />
                        Close day
                      </Button>
                    ) : null}
                  </div>
                </div>
                <dl className="mt-5 grid grid-cols-2 gap-4 border-t border-border pt-4 sm:grid-cols-5">
                  <Stat label="Transactions" value={selected.total} />
                  <Stat label="Awaiting review" value={selected.awaiting} tone="text-[#0d47a1] dark:text-[#38bdf8]" />
                  <Stat label="Changes requested" value={selected.changes_requested} tone="text-amber-800 dark:text-amber-200" />
                  <Stat label="Pending approval" value={selected.pending_approval} tone="text-amber-800 dark:text-amber-200" />
                  <Stat label="Reviewed" value={selected.reviewed} />
                </dl>
                {closeHint ? <p className="mt-4 text-sm text-muted-foreground">{closeHint}</p> : null}
              </Card>
            ) : loading ? (
              <Skeleton className="h-40 rounded-xl" />
            ) : selectedDay ? (
              <Card className="rounded-xl border border-border bg-card p-5 text-sm text-muted-foreground shadow-xs">
                No transactions on {longDay(selectedDay)}.
              </Card>
            ) : null}

            {selectedDay && selected ? (
              <RequestList
                key={`${selectedDay}-${reloadKey}`}
                reviewDay={selectedDay}
                empty={{ title: "Nothing to show", message: "You can see this day's transactions once they are reviewed." }}
              />
            ) : null}
          </div>
        </div>
      )}

      <ExportDialog
        open={exporting}
        onOpenChange={setExporting}
        day={selectedDay && selectedDay <= today ? selectedDay : today}
        today={today}
      />

      <Dialog open={confirm !== null} onOpenChange={(open) => !busy && !open && setConfirm(null)}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>{confirm === "close" ? "Close this day" : "Review the whole day"}</DialogTitle>
            <DialogDescription>
              {selected && confirm === "review"
                ? `Mark all ${plural(selected.can_review_all, "transaction")} awaiting review on ${longDay(selected.day)} reviewed. Only do this once you have checked them.`
                : selected
                  ? `Close ${longDay(selected.day)} with its ${plural(selected.total, "transaction")}. Nothing in it can change afterwards: a correction is made with a new, linked transaction.`
                  : ""}
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setConfirm(null)} disabled={busy}>
              Cancel
            </Button>
            <Button onClick={run} disabled={busy} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
              {confirm === "close" ? "Close day" : `Mark ${selected?.can_review_all ?? ""} reviewed`}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}

export default function ReviewPage() {
  // useSearchParams needs a Suspense boundary in the App Router.
  return (
    <Suspense fallback={<Skeleton className="h-80 rounded-xl" />}>
      <Review />
    </Suspense>
  );
}
