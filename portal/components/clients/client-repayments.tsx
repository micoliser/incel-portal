"use client";

import { useEffect, useState } from "react";
import { Banknote, FileText, Loader2, Plus, Undo2 } from "lucide-react";

import { formatWhen } from "@/components/clients/client-history";
import { EvidenceDrop } from "@/components/service-requests/wizard/evidence-drop";
import { Field } from "@/components/service-requests/wizard/parts";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Textarea } from "@/components/ui/textarea";
import {
  checkRepayment,
  fetchRepayments,
  fieldErrors,
  formatMoney,
  recordRepayment,
  repaymentProofUrl,
  reverseRepayment,
  type CreditClient,
  type Repayment,
} from "@/lib/api/clients";
import { uploadProofs, type ProofFile } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { hasNextPage } from "@/lib/api/types";
import { cn } from "@/lib/utils";

type Errors = Record<string, string>;

function today() {
  const now = new Date();
  return new Date(now.getTime() - now.getTimezoneOffset() * 60000).toISOString().slice(0, 10);
}

function formatDay(day: string) {
  return new Date(`${day}T12:00:00`).toLocaleDateString("en-GB", { dateStyle: "medium" });
}

/**
 * Tourism Accounts records what the client paid back: the amount (at most
 * what it owes), the day it was paid, the proof and a note. The figures are
 * checked first, the proof uploaded only then, and the repayment saved last.
 */
function RecordRepaymentDialog({
  client,
  open,
  onOpenChange,
  onRecorded,
}: {
  client: CreditClient;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onRecorded: () => void;
}) {
  const [amount, setAmount] = useState("");
  const [paidOn, setPaidOn] = useState(today());
  const [note, setNote] = useState("");
  const [files, setFiles] = useState<ProofFile[]>([]);
  const [errors, setErrors] = useState<Errors>({});
  const [stage, setStage] = useState<"" | "checking" | "uploading" | "saving">("");
  const busy = stage !== "";

  function reset() {
    setAmount("");
    setPaidOn(today());
    setNote("");
    setFiles([]);
    setErrors({});
  }

  function checkLocally(): Errors {
    const problems: Errors = {};
    const value = Number(amount.replace(/,/g, ""));
    if (!amount.trim()) problems.amount = "Enter the amount repaid.";
    else if (!Number.isFinite(value) || value <= 0) problems.amount = "The amount must be more than 0.";
    else if (value > Number(client.credit_utilization)) {
      problems.amount = `The client owes ${formatMoney(client.credit_utilization, client.currency)}: the repayment cannot be more.`;
    }
    if (!paidOn) problems.paid_on = "Enter the day it was paid.";
    else if (paidOn > today()) problems.paid_on = "The day it was paid cannot be in the future.";
    if (!files.length) problems.proof = "Attach the proof of repayment (an image or a PDF).";
    return problems;
  }

  async function save() {
    const problems = checkLocally();
    setErrors(problems);
    if (Object.keys(problems).length) return;
    const base = { amount: amount.replace(/,/g, "").trim(), paid_on: paidOn, note: note.trim() };
    try {
      setStage("checking");
      await checkRepayment(client.id, base);
      setStage("uploading");
      // Kept once uploaded, so a retry does not upload it again.
      const [proof] = await uploadProofs(files, (id, evidence) =>
        setFiles((current) => current.map((item) => (item.id === id ? { ...item, file: null, kept: evidence } : item))),
      );
      setStage("saving");
      await recordRepayment(client.id, { ...base, proof });
      reset();
      onRecorded();
    } catch (error) {
      const byField = fieldErrors(error);
      if (Object.keys(byField).length) setErrors(byField);
      else setErrors({ form: extractApiErrorMessage(error, "The repayment was not saved. Try again.") });
    } finally {
      setStage("");
    }
  }

  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Record a repayment</DialogTitle>
          <DialogDescription>
            {client.name} owes {formatMoney(client.credit_utilization, client.currency)}. The repayment lowers what it owes, and
            Internal Control, Accounts, the ED, the MD and its relationship manager and referrer are told. It cannot be changed
            once saved: a mistake is reversed with a reason.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-5">
          <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
            <Field id="repayment-amount" label={`Amount repaid (${client.currency})`} required error={errors.amount}>
              <Input
                id="repayment-amount"
                value={amount}
                inputMode="decimal"
                onChange={(event) => setAmount(event.target.value)}
                aria-invalid={Boolean(errors.amount)}
                className={cn(errors.amount && "border-destructive")}
              />
            </Field>
            <Field id="repayment-paid-on" label="Paid on" required error={errors.paid_on}>
              <Input
                id="repayment-paid-on"
                type="date"
                value={paidOn}
                max={today()}
                onChange={(event) => setPaidOn(event.target.value)}
                aria-invalid={Boolean(errors.paid_on)}
                className={cn(errors.paid_on && "border-destructive")}
              />
            </Field>
          </div>
          <Field id="repayment-note" label="Note" hint="Optional: a transfer reference, who paid…" error={errors.note}>
            <Textarea id="repayment-note" value={note} maxLength={1000} rows={2} onChange={(event) => setNote(event.target.value)} />
          </Field>
          <div>
            <p className="mb-2 text-sm font-medium text-foreground">
              Proof of repayment<span className="text-destructive-text"> *</span>
            </p>
            <EvidenceDrop
              files={files}
              onChange={(next) => {
                // One file: a new pick replaces the earlier one.
                setFiles(next.slice(-1));
                setErrors((current) => ({ ...current, proof: "" }));
              }}
              label="Proof of repayment"
              prompt="Drop the receipt or bank statement excerpt here"
              keptText="uploaded, saved with the repayment"
              error={errors.proof}
              onError={(message) => setErrors((current) => ({ ...current, proof: message }))}
            />
            {errors.proof ? <p className="mt-2 text-xs text-destructive-text">{errors.proof}</p> : null}
          </div>
          {errors.form ? <p className="text-sm text-destructive-text">{errors.form}</p> : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Go back
          </Button>
          <Button onClick={save} disabled={busy} className="bg-[#0d47a1] text-white hover:bg-[#0a3880]">
            {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
            {stage === "uploading" ? "Uploading proof…" : stage === "saving" ? "Saving…" : stage === "checking" ? "Checking…" : "Record repayment"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function ReverseDialog({
  client,
  entry,
  onOpenChange,
  onReversed,
}: {
  client: CreditClient;
  entry: Repayment | null;
  onOpenChange: (open: boolean) => void;
  onReversed: () => void;
}) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save() {
    if (!entry) return;
    if (!reason.trim()) {
      setError("Say why it is reversed.");
      return;
    }
    setBusy(true);
    try {
      await reverseRepayment(client.id, entry.id, reason.trim());
      setReason("");
      setError("");
      onReversed();
    } catch (failure) {
      setError(fieldErrors(failure).reason ?? extractApiErrorMessage(failure, "The repayment was not reversed. Try again."));
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={Boolean(entry)} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="sm:max-w-md">
        <DialogHeader>
          <DialogTitle>Reverse this repayment?</DialogTitle>
          <DialogDescription>
            {entry ? `${formatMoney(entry.amount, entry.currency)} paid ${formatDay(entry.paid_on)} ` : ""}is added back to what the
            client owes. The repayment stays on the list, marked reversed, and everyone told of it is told of this.
          </DialogDescription>
        </DialogHeader>
        <Field id="reverse-reason" label="Why" required error={error}>
          <Textarea
            id="reverse-reason"
            value={reason}
            maxLength={1000}
            rows={3}
            onChange={(event) => {
              setReason(event.target.value);
              setError("");
            }}
            aria-invalid={Boolean(error)}
          />
        </Field>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Go back
          </Button>
          <Button variant="destructive" onClick={save} disabled={busy}>
            {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
            Reverse repayment
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

/**
 * A credit client's repayments, newest first, each with its proof. Tourism
 * Accounts (`canRecord`) records them and reverses mistakes; `onChanged`
 * reloads the client, its figures and its activity.
 */
export function ClientRepayments({
  client,
  canRecord,
  reloadKey = 0,
  onChanged,
}: {
  client: CreditClient;
  canRecord: boolean;
  reloadKey?: number;
  onChanged: () => void;
}) {
  const [rows, setRows] = useState<Repayment[]>([]);
  const [page, setPage] = useState(1);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(true);
  const [loadedKey, setLoadedKey] = useState(reloadKey);
  const [recordOpen, setRecordOpen] = useState(false);
  const [reversing, setReversing] = useState<Repayment | null>(null);
  const [proofError, setProofError] = useState("");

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
        const data = await fetchRepayments(client.id, page);
        if (cancelled) return;
        setRows((current) => (page === 1 ? data.results : [...current, ...data.results]));
        setMore(hasNextPage(data));
      } catch {
        // Secondary: the client itself still shows.
      } finally {
        if (!cancelled) setLoading(false);
      }
    }
    void run();
    return () => {
      cancelled = true;
    };
  }, [client.id, page, loadedKey]);

  async function openProof(entry: Repayment) {
    setProofError("");
    // Opened before the link is fetched, so the browser does not block it as a pop-up.
    const tab = window.open("", "_blank");
    try {
      const url = await repaymentProofUrl(client.id, entry.id);
      if (tab) tab.location.href = url;
      else window.location.assign(url);
    } catch (error) {
      tab?.close();
      setProofError(extractApiErrorMessage(error, "The proof could not be opened. Try again."));
    }
  }

  const owes = Number(client.credit_utilization) > 0;

  return (
    <Card className="gap-0 rounded-xl border border-border bg-card p-5 shadow-xs">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-foreground">
          <Banknote className="size-4 text-muted-foreground" aria-hidden="true" />
          Repayments
        </h2>
        {canRecord ? (
          <Button
            size="sm"
            onClick={() => setRecordOpen(true)}
            disabled={!owes}
            title={owes ? undefined : "The client owes nothing."}
            className="bg-[#0d47a1] text-white hover:bg-[#0a3880]"
          >
            <Plus className="mr-1.5 size-4" />
            Record repayment
          </Button>
        ) : null}
      </div>
      {proofError ? <p className="mt-3 text-sm text-destructive-text">{proofError}</p> : null}
      {loading && rows.length === 0 ? (
        <div className="mt-4 space-y-3">
          <Skeleton className="h-12" />
        </div>
      ) : rows.length === 0 ? (
        <p className="mt-4 text-sm text-muted-foreground">No repayments recorded.</p>
      ) : (
        <ul className="mt-3 divide-y divide-border">
          {rows.map((entry) => (
            <li key={entry.id} className="py-3 text-sm">
              <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className={cn("font-semibold tabular-nums text-foreground", entry.reversed_at && "line-through text-muted-foreground")}>
                  {formatMoney(entry.amount, entry.currency)}
                </span>
                <span className="text-muted-foreground">paid {formatDay(entry.paid_on)}</span>
                {entry.reversed_at ? <Badge variant="secondary">Reversed</Badge> : null}
                <span className="flex-1" />
                <Button variant="ghost" size="sm" onClick={() => openProof(entry)} className="h-8">
                  <FileText className="mr-1.5 size-4" />
                  Proof
                </Button>
                {canRecord && !entry.reversed_at ? (
                  <Button variant="ghost" size="sm" onClick={() => setReversing(entry)} className="h-8 text-destructive-text">
                    <Undo2 className="mr-1.5 size-4" />
                    Reverse
                  </Button>
                ) : null}
              </div>
              <p className="mt-1 text-xs text-muted-foreground">
                Recorded by {entry.recorded_by?.full_name ?? "someone"} · {formatWhen(entry.created_at)} · owed{" "}
                {formatMoney(entry.utilization_before, entry.currency)} → {formatMoney(entry.utilization_after, entry.currency)}
              </p>
              {entry.note ? <p className="mt-1 whitespace-pre-wrap text-xs text-foreground">{entry.note}</p> : null}
              {entry.reversed_at ? (
                <p className="mt-1 text-xs text-muted-foreground">
                  Reversed by {entry.reversed_by?.full_name ?? "someone"} · {formatWhen(entry.reversed_at)}: {entry.reversal_reason}
                </p>
              ) : null}
            </li>
          ))}
        </ul>
      )}
      {more ? (
        <Button variant="ghost" size="sm" className="mt-3" disabled={loading} onClick={() => setPage((current) => current + 1)}>
          {loading ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
          Show older repayments
        </Button>
      ) : null}
      {canRecord ? (
        <>
          <RecordRepaymentDialog
            client={client}
            open={recordOpen}
            onOpenChange={setRecordOpen}
            onRecorded={() => {
              setRecordOpen(false);
              onChanged();
            }}
          />
          <ReverseDialog
            client={client}
            entry={reversing}
            onOpenChange={(open) => !open && setReversing(null)}
            onReversed={() => {
              setReversing(null);
              onChanged();
            }}
          />
        </>
      ) : null}
    </Card>
  );
}
