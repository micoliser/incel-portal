"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { toast } from "sonner";

import { emptyValues, valuesFrom, type TicketValues } from "@/components/service-requests/wizard/model";
import { EMPTY_REFUND, withOriginal, type RefundValues } from "@/components/service-requests/wizard/refund-model";
import { RefundWizard } from "@/components/service-requests/wizard/refund-wizard";
import { TicketWizard } from "@/components/service-requests/wizard/ticket-wizard";
import { PageErrorCard } from "@/components/page-error-card";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchClient } from "@/lib/api/clients";
import { SERVICES, fetchRefundInfo, fetchRequest, type ServiceRequestDetail, type WizardService } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { useMe } from "@/lib/use-me";

const isService = (value: string | null): value is WizardService =>
  value !== null && value !== "refund" && value in SERVICES;

/** Which wizard is showing: a refund, or another service (picked elsewhere when `picked`). */
type Mode = { kind: "refund" } | { kind: "service"; service: WizardService | null; picked: boolean };

function NewRequest() {
  const router = useRouter();
  const me = useMe();
  const params = useSearchParams();
  const fromId = params.get("from");
  const refundOf = params.get("refund_of");
  const serviceParam = params.get("service");
  const chosen = isService(serviceParam) ? serviceParam : null;
  const [mode, setMode] = useState<Mode>(
    refundOf || serviceParam === "refund" ? { kind: "refund" } : { kind: "service", service: chosen, picked: false },
  );
  const [copied, setCopied] = useState<{ values: TicketValues; reference: string } | null>(null);
  const [refundStart, setRefundStart] = useState<RefundValues | null>(refundOf ? null : EMPTY_REFUND);
  const [error, setError] = useState("");

  // "New request from this one": start from the cancelled or rejected request.
  useEffect(() => {
    if (!fromId) return;
    let cancelled = false;
    async function load(id: string) {
      try {
        const source = await fetchRequest(id);
        const client = source.payment_type === "credit" && source.client_id ? await fetchClient(source.client_id) : null;
        if (!cancelled) setCopied({ values: valuesFrom(source, client), reference: source.reference });
      } catch (err) {
        if (!cancelled) setError(extractApiErrorMessage(err, "The earlier request could not be loaded."));
      }
    }
    void load(fromId);
    return () => {
      cancelled = true;
    };
  }, [fromId]);

  // "Request a refund" on a transaction: the refund wizard, with that transaction picked.
  useEffect(() => {
    if (!refundOf) return;
    let cancelled = false;
    async function load(id: string) {
      try {
        const info = await fetchRefundInfo(id);
        if (!cancelled) setRefundStart(withOriginal(EMPTY_REFUND, info));
      } catch (err) {
        if (!cancelled) setError(extractApiErrorMessage(err, "The transaction could not be loaded."));
      }
    }
    void load(refundOf);
    return () => {
      cancelled = true;
    };
  }, [refundOf]);

  if (error) {
    return <PageErrorCard title={refundOf ? "Cannot refund that transaction" : "Cannot copy that request"} message={error} onRetry={() => router.refresh()} />;
  }

  const onSubmitted = (created: ServiceRequestDetail) => {
    toast.success(created.status === "pending_approval" ? `${created.reference} sent for approval.` : `${created.reference} submitted.`);
    router.push(`/service-requests/requests/${created.id}`);
  };
  const refund = mode.kind === "refund";
  const initial = !refund ? (fromId ? copied?.values ?? null : emptyValues(mode.service ?? "ticket")) : null;
  const loading = refund ? !refundStart : !initial;

  return (
    <div className="space-y-6 max-w-full">
      <Link
        href="/service-requests/requests"
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        All requests
      </Link>

      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">{refund ? "New refund request" : "New service request"}</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {fromId
            ? `Copied from ${copied?.reference ?? "an earlier request"}. Change what was wrong, then submit.`
            : refund
              ? "Seven short steps, starting with the transaction refunded. You can go back to any step you have done."
              : "Seven short steps, starting with the service. You can go back to any step you have done."}
        </p>
      </div>

      {loading ? (
        <div className="space-y-4">
          <Skeleton className="h-10 rounded-lg" />
          <Skeleton className="h-80 rounded-xl" />
        </div>
      ) : refund ? (
        <RefundWizard
          initial={refundStart!}
          startAt={refundOf || serviceParam !== "refund" ? "transaction" : "service"}
          allowedServices={me?.submit_services}
          onChooseService={(service) => setMode({ kind: "service", service, picked: true })}
          onSubmitted={onSubmitted}
        />
      ) : (
        <TicketWizard
          key={mode.service ?? "none"}
          initial={initial!}
          createdFrom={fromId}
          serviceChosen={Boolean(mode.service)}
          startAt={mode.picked ? "payment" : undefined}
          allowedServices={me?.submit_services}
          onChooseRefund={
            fromId
              ? undefined
              : () => {
                  setRefundStart(EMPTY_REFUND);
                  setMode({ kind: "refund" });
                }
          }
          onSubmitted={onSubmitted}
        />
      )}
    </div>
  );
}

export default function NewRequestPage() {
  // useSearchParams needs a Suspense boundary in the App Router.
  return (
    <Suspense fallback={<Skeleton className="h-80 rounded-xl" />}>
      <NewRequest />
    </Suspense>
  );
}
