"use client";

import { useRef, useState } from "react";
import { Loader2 } from "lucide-react";

import { EvidenceDrop } from "@/components/service-requests/wizard/evidence-drop";
import { newToken } from "@/components/service-requests/wizard/ticket-wizard";
import { Field, Toggle } from "@/components/service-requests/wizard/parts";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { fieldErrors, formatMoney } from "@/lib/api/clients";
import {
  addPayment,
  checkPayment,
  lagosToday,
  describeProofs,
  FOREIGN_CURRENCIES,
  proofFields,
  rateWarning,
  uploadProofs,
  type PaymentPayload,
  type ProofFile,
  type ServiceRequestDetail,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { useLastRates } from "@/lib/use-last-rates";
import { cn } from "@/lib/utils";

type Errors = Record<string, string>;

/**
 * Adds the later payment the head of Operations granted: the amount (in Naira
 * or another currency with that day's rate) and its proof. The payment is
 * checked first, the proof uploaded only then, and the payment saved last.
 */
export function AddPaymentDialog({
  request,
  open,
  onOpenChange,
  onAdded,
}: {
  request: ServiceRequestDetail;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onAdded: (request: ServiceRequestDetail) => void;
}) {
  const [amount, setAmount] = useState("");
  const [foreign, setForeign] = useState(false);
  const [currency, setCurrency] = useState(request.pricing_currency);
  const [rate, setRate] = useState(request.pricing_rate ?? "");
  const [files, setFiles] = useState<ProofFile[]>([]);
  // The new day the client will pay, when this payment still leaves something owed (2026-12-18).
  const [payBy, setPayBy] = useState("");
  const [errors, setErrors] = useState<Errors>({});
  const [stage, setStage] = useState<"" | "checking" | "uploading" | "saving">("");
  const owed = request.balance_due;
  const lastRates = useLastRates();
  const rateCaution = foreign && !errors.rate ? rateWarning(currency, rate, lastRates) : "";
  // One per payment: a retry after a lost response finds the payment already saved.
  const clientToken = useRef<string>(newToken());

  function check(): Errors {
    const problems: Errors = {};
    const value = Number(amount.replace(/,/g, ""));
    if (!amount.trim()) problems.amount = "Enter the amount received.";
    else if (!Number.isFinite(value) || value <= 0) problems.amount = "The amount must be more than 0.";
    if (foreign) {
      if (!currency) problems.currency = "Choose the currency.";
      const rateValue = Number(rate.replace(/,/g, ""));
      if (!rate.trim()) problems.rate = "Exchange rate is required.";
      else if (!Number.isFinite(rateValue) || rateValue <= 0) problems.rate = "Exchange rate must be more than 0.";
    }
    if (!files.length) problems.evidence = "Attach the payment evidence (an image or a PDF).";
    return problems;
  }

  async function save() {
    const problems = check();
    setErrors(problems);
    if (Object.keys(problems).length) return;
    const base = {
      client_token: clientToken.current,
      amount: amount.replace(/,/g, "").trim(),
      currency: foreign ? currency : "",
      rate: foreign ? rate.replace(/,/g, "").trim() : null,
      pay_by: payBy || null,
    };
    try {
      setStage("checking");
      await checkPayment(request.id, { ...base, ...proofFields(describeProofs(files)) });
      setStage("uploading");
      // Each upload is kept, so a retry does not upload it again.
      const uploaded = await uploadProofs(files, (id, evidence) =>
        setFiles((current) => current.map((item) => (item.id === id ? { ...item, file: null, kept: evidence } : item))),
      );
      setStage("saving");
      const payload: PaymentPayload = { ...base, ...proofFields(uploaded) };
      const saved = await addPayment(request.id, payload);
      clientToken.current = newToken();
      onAdded(saved);
    } catch (error) {
      const byField = fieldErrors(error);
      if (Object.keys(byField).length) setErrors(byField);
      else setErrors({ form: extractApiErrorMessage(error, "The payment was not saved. Try again.") });
    } finally {
      setStage("");
    }
  }

  const busy = stage !== "";
  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent className="sm:max-w-lg">
        <DialogHeader>
          <DialogTitle>Add a payment</DialogTitle>
          <DialogDescription>
            {owed && Number(owed.amount) > 0 ? `${formatMoney(owed.amount, owed.currency)} is still owed. ` : ""}
            The head of Operations reviews it again, and Tourism Accounts is told.
          </DialogDescription>
        </DialogHeader>
        <div className="space-y-5">
          <Toggle checked={foreign} onChange={setForeign} label="Paid in another currency" />
          {foreign ? (
            <div className="grid gap-x-4 gap-y-5 sm:grid-cols-2">
              <Field id="payment-currency" label="Currency" required error={errors.currency}>
                <Select value={currency || undefined} onValueChange={setCurrency}>
                  <SelectTrigger id="payment-currency" className="w-full" aria-invalid={Boolean(errors.currency)}>
                    <SelectValue placeholder="Choose" />
                  </SelectTrigger>
                  <SelectContent>
                    {FOREIGN_CURRENCIES.map((option) => (
                      <SelectItem key={option} value={option}>
                        {option}
                      </SelectItem>
                    ))}
                  </SelectContent>
                </Select>
              </Field>
              <Field id="payment-rate" label={`Rate (₦ per ${currency || "unit"})`} required error={errors.rate}>
                <Input
                  id="payment-rate"
                  value={rate}
                  inputMode="decimal"
                  onChange={(event) => setRate(event.target.value)}
                  aria-invalid={Boolean(errors.rate)}
                  className={cn(errors.rate && "border-destructive", rateCaution && "border-amber-500")}
                />
                {rateCaution ? (
                  <p role="status" className="text-xs text-amber-800 dark:text-amber-200">
                    {rateCaution}
                  </p>
                ) : null}
              </Field>
            </div>
          ) : null}
          <Field id="payment-amount" label={`Amount received (${foreign ? currency || "currency" : "₦"})`} required error={errors.amount}>
            <Input
              id="payment-amount"
              value={amount}
              inputMode="decimal"
              onChange={(event) => setAmount(event.target.value)}
              aria-invalid={Boolean(errors.amount)}
              className={cn("max-w-xs", errors.amount && "border-destructive")}
            />
          </Field>
          <Field
            id="payment-pay_by"
            label="Client will pay the rest by"
            error={errors.pay_by}
            hint="Needed if something is still owed after this payment. Everyone told about it is reminded on that day."
          >
            <Input
              id="payment-pay_by"
              type="date"
              value={payBy}
              min={lagosToday()}
              onChange={(event) => setPayBy(event.target.value)}
              aria-invalid={Boolean(errors.pay_by)}
              className={cn("max-w-xs", errors.pay_by && "border-destructive")}
            />
          </Field>
          <div>
            <p className="mb-2 text-sm font-medium text-foreground">Payment evidence</p>
            <EvidenceDrop
              files={files}
              onChange={(next) => {
                setFiles(next);
                setErrors((current) => ({ ...current, evidence: "" }));
              }}
              keptText="uploaded, saved with the payment"
              error={errors.evidence}
              onError={(message) => setErrors((current) => ({ ...current, evidence: message }))}
            />
            {errors.evidence ? <p className="mt-2 text-xs text-destructive-text">{errors.evidence}</p> : null}
          </div>
          {errors.form ? <p className="text-sm text-destructive-text">{errors.form}</p> : null}
        </div>
        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
            Go back
          </Button>
          <Button onClick={save} disabled={busy} className="bg-[#0d47a1] text-white hover:bg-[#0a3880]">
            {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
            {stage === "uploading" ? "Uploading evidence…" : stage === "saving" ? "Saving…" : stage === "checking" ? "Checking…" : "Add payment"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
