"use client";

import { Suspense, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { ArrowLeft } from "lucide-react";
import { toast } from "sonner";

import { emptyValues, valuesFrom, type TicketValues } from "@/components/service-requests/wizard/model";
import { TicketWizard } from "@/components/service-requests/wizard/ticket-wizard";
import { PageErrorCard } from "@/components/page-error-card";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchClient } from "@/lib/api/clients";
import { SERVICES, fetchRequest, type WizardService } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { useMe } from "@/lib/use-me";

const isService = (value: string | null): value is WizardService =>
  value !== null && value !== "refund" && value in SERVICES;

function NewRequest() {
  const router = useRouter();
  const me = useMe();
  const params = useSearchParams();
  const fromId = params.get("from");
  const serviceParam = params.get("service");
  const chosen = isService(serviceParam) ? serviceParam : null;
  const [copied, setCopied] = useState<{ values: TicketValues; reference: string } | null>(null);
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

  if (error) {
    return <PageErrorCard title="Cannot copy that request" message={error} onRetry={() => router.refresh()} />;
  }

  const initial = fromId ? copied?.values ?? null : emptyValues(chosen ?? "ticket");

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
        <h1 className="text-2xl font-bold tracking-tight text-foreground">New service request</h1>
        <p className="mt-1 text-sm text-muted-foreground">
          {fromId
            ? `Copied from ${copied?.reference ?? "an earlier request"}. Change what was wrong, then submit.`
            : "Seven short steps, starting with the service. You can go back to any step you have done."}
        </p>
      </div>

      {initial ? (
        <TicketWizard
          initial={initial}
          createdFrom={fromId}
          serviceChosen={Boolean(chosen)}
          allowedServices={me?.submit_services}
          onSubmitted={(created) => {
            toast.success(
              created.status === "pending_approval" ? `${created.reference} sent for approval.` : `${created.reference} submitted.`,
            );
            router.push(`/service-requests/requests/${created.id}`);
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

export default function NewRequestPage() {
  // useSearchParams needs a Suspense boundary in the App Router.
  return (
    <Suspense fallback={<Skeleton className="h-80 rounded-xl" />}>
      <NewRequest />
    </Suspense>
  );
}
