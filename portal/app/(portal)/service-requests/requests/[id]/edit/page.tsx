"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { toast } from "sonner";

import { valuesFrom, type TicketValues } from "@/components/service-requests/wizard/model";
import { refundValuesFrom, type RefundValues } from "@/components/service-requests/wizard/refund-model";
import { RefundWizard } from "@/components/service-requests/wizard/refund-wizard";
import { TicketWizard } from "@/components/service-requests/wizard/ticket-wizard";
import { PageErrorCard } from "@/components/page-error-card";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchClient } from "@/lib/api/clients";
import { fetchRefundInfo, fetchRequest, SERVICES, type ServiceRequestDetail } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";

/** The submitter's changes after the reviewer asked for them: the same form, opened on its review step. */
export default function EditRequestPage() {
  const router = useRouter();
  const { id } = useParams<{ id: string }>();
  const [loaded, setLoaded] = useState<
    { request: ServiceRequestDetail; values: TicketValues; refund?: never } | { request: ServiceRequestDetail; refund: RefundValues; values?: never } | null
  >(null);
  const [error, setError] = useState("");

  useEffect(() => {
    let cancelled = false;
    async function load() {
      try {
        const request = await fetchRequest(id);
        if (!request.allowed.resubmit) {
          if (!cancelled)
            setError(
              "This request can be changed only by its submitter, after it is sent back, the reviewer asks for changes or grants an edit the submitter asked for.",
            );
          return;
        }
        if (request.refund) {
          // Its own amount is left out of what can still be refunded.
          const info = await fetchRefundInfo(request.refund.original.id, request.id);
          if (!cancelled) setLoaded({ request, refund: refundValuesFrom(request, info) });
          return;
        }
        let client = request.payment_type === "credit" && request.client_id ? await fetchClient(request.client_id) : null;
        if (client && request.credit && request.status !== "sent_back") {
          // The client's credit already includes this request (it went through); show what it would be without it.
          // A request sent back was never charged.
          const used = Number(client.credit_utilization) - Number(request.credit.requested_amount);
          client = { ...client, credit_utilization: used.toFixed(2) };
        }
        if (!cancelled) setLoaded({ request, values: valuesFrom(request, client) });
      } catch (err) {
        if (!cancelled) setError(extractApiErrorMessage(err, "The request could not be loaded."));
      }
    }
    void load();
    return () => {
      cancelled = true;
    };
  }, [id]);

  if (error) {
    return <PageErrorCard title="Cannot change this request" message={error} onRetry={() => router.refresh()} />;
  }

  return (
    <div className="space-y-6 max-w-full">
      <Link
        href={`/service-requests/requests/${id}`}
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        Back to the request
      </Link>

      <div>
        <h1 className="text-2xl font-bold tracking-tight text-foreground">
          {loaded ? `Change ${loaded.request.reference}` : "Change request"}
        </h1>
        {loaded ? (
          <div className="mt-1 space-y-1 text-sm text-muted-foreground">
            {loaded.request.status === "sent_back" ? (
              <p>
                Sent back for changes: <span className="text-foreground">{loaded.request.closed_reason}</span>
              </p>
            ) : loaded.request.edit_status === "granted" ? (
              <p>
                Edit granted. You asked: <span className="text-foreground">{loaded.request.edit_reason}</span>
                {loaded.request.review_status === "reviewed"
                  ? " Tourism Accounts and everyone told about it hear of the change."
                  : ""}
              </p>
            ) : (
              <p>
                The reviewer asked: <span className="text-foreground">{loaded.request.review_note}</span>
              </p>
            )}
            {loaded.refund ? (
              <p>
                The transaction refunded stays as it is. Everything else can be changed; it then starts again at the head of
                Operations&apos; review.
              </p>
            ) : (
            <p>
              The service ({SERVICES[loaded.request.service].label.toLowerCase()}), cash or credit
              {loaded.request.payment_type === "credit" ? " and the credit client" : ""} stay as they are. Everything else can be
              changed; it is checked again and goes back for review.
            </p>
            )}
          </div>
        ) : null}
      </div>

      {loaded?.refund ? (
        <RefundWizard
          initial={loaded.refund}
          editing={loaded.request.id}
          onSubmitted={(saved) => {
            toast.success(`${saved.reference} changed and sent for approval.`);
            router.push(`/service-requests/requests/${saved.id}`);
          }}
        />
      ) : loaded ? (
        <TicketWizard
          initial={loaded.values!}
          createdFrom={null}
          editing={loaded.request.id}
          onSubmitted={(saved) => {
            toast.success(
              saved.status === "pending_approval" ? `${saved.reference} changed and sent for approval.` : `${saved.reference} resubmitted.`,
            );
            router.push(`/service-requests/requests/${saved.id}`);
          }}
        />
      ) : (
        <div className="space-y-4">
          <Skeleton className="h-10 rounded-lg" />
          <Skeleton className="h-80 rounded-xl" />
        </div>
      )}
    </div>
  );
}
