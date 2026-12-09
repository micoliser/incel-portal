"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";

import { EvidenceDrop } from "@/components/service-requests/wizard/evidence-drop";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { fieldErrors } from "@/lib/api/clients";
import {
  checkPayout,
  describeProofs,
  payOutRefund,
  uploadProofs,
  type ProofFile,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";

/**
 * Tourism Accounts marks an approved refund transfer paid out, with the proof.
 * It is checked first, the proof uploaded only then, and the payout saved last.
 */
export function PayoutDialog({
  request,
  amount,
  open,
  onOpenChange,
  onPaid,
}: {
  request: ServiceRequestDetail;
  /** The refund amount, already formatted. */
  amount: string;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onPaid: (request: ServiceRequestDetail) => void;
}) {
  const [files, setFiles] = useState<ProofFile[]>([]);
  const [errors, setErrors] = useState<Record<string, string>>({});
  const [stage, setStage] = useState<"" | "checking" | "uploading" | "saving">("");
  const refund = request.refund;

  async function save() {
    if (!files.length) {
      setErrors({ evidence: "Attach the proof of the transfer (an image or a PDF)." });
      return;
    }
    setErrors({});
    try {
      setStage("checking");
      await checkPayout(request.id, describeProofs(files));
      setStage("uploading");
      // Each upload is kept, so a retry does not upload it again.
      const uploaded = await uploadProofs(files, (id, evidence) =>
        setFiles((current) => current.map((item) => (item.id === id ? { ...item, file: null, kept: evidence } : item))),
      );
      setStage("saving");
      onPaid(await payOutRefund(request.id, uploaded));
    } catch (error) {
      const byField = fieldErrors(error);
      if (Object.keys(byField).length) setErrors(byField);
      else setErrors({ form: extractApiErrorMessage(error, "It was not marked paid out. Try again.") });
    } finally {
      setStage("");
    }
  }

  const busy = stage !== "";
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Mark the refund paid out</DialogTitle>
          <DialogDescription>
            After transferring {amount}, attach the proof. The submitter and everyone involved are told.
          </DialogDescription>
        </DialogHeader>
        {refund ? (
          <dl className="grid gap-1.5 rounded-lg border border-border px-4 py-3 text-sm">
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Bank</dt>
              <dd className="text-right">{refund.bank_name}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Account number</dt>
              <dd className="font-mono tracking-wide">{refund.account_number}</dd>
            </div>
            <div className="flex justify-between gap-3">
              <dt className="text-muted-foreground">Account name</dt>
              <dd className="text-right">{refund.account_name}</dd>
            </div>
            <div className="flex justify-between gap-3 border-t border-border pt-1.5 font-semibold">
              <dt>Amount</dt>
              <dd className="tabular-nums">{amount}</dd>
            </div>
          </dl>
        ) : null}
        <div>
          <p className="mb-2 text-sm font-medium text-foreground">Proof of transfer</p>
          <EvidenceDrop
            files={files}
            onChange={(next) => {
              setFiles(next);
              setErrors((current) => ({ ...current, evidence: "" }));
            }}
            label="Proof of transfer"
            prompt="Drop the transfer receipts here"
            keptText="uploaded, saved when marked paid out"
            error={errors.evidence}
            onError={(message) => setErrors((current) => ({ ...current, evidence: message }))}
          />
          {errors.evidence ? <p className="mt-2 text-xs text-destructive-text">{errors.evidence}</p> : null}
        </div>
        {errors.form ? <p className="text-sm text-destructive-text">{errors.form}</p> : null}
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Go back
          </Button>
          <Button onClick={save} disabled={busy} className="bg-[#0d47a1] text-white hover:bg-[#0a3880]">
            {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
            {stage === "uploading" ? "Uploading proof…" : stage === "saving" ? "Saving…" : stage === "checking" ? "Checking…" : "Mark paid out"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
