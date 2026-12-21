"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { ArrowLeft, Pencil } from "lucide-react";

import { CashClientFormDialog } from "@/components/clients/cash-client-form-dialog";
import { ClientFigures } from "@/components/clients/client-figures";
import { ClientHistory, formatWhen } from "@/components/clients/client-history";
import { ClientTransactions } from "@/components/clients/client-transactions";
import { personName } from "@/components/clients/staff-picker";
import { PageErrorCard } from "@/components/page-error-card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import { fetchCashClient, fetchCashClientHistory, type CashClient } from "@/lib/api/clients";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { useMe } from "@/lib/use-me";

function Detail({ label, children, className }: { label: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={className}>
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="mt-1 text-sm text-foreground break-words">{children || <span className="text-muted-foreground">—</span>}</dd>
    </div>
  );
}

export default function CashClientDetailPage() {
  const { id } = useParams<{ id: string }>();
  const me = useMe();
  const [client, setClient] = useState<CashClient | null>(null);
  const [error, setError] = useState("");
  const [editOpen, setEditOpen] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const loadHistory = useCallback((page: number) => fetchCashClientHistory(id, page), [id]);

  useEffect(() => {
    let cancelled = false;
    fetchCashClient(id)
      .then((data) => !cancelled && (setClient(data), setError("")))
      .catch((err) => !cancelled && setError(extractApiErrorMessage(err, "This client could not be loaded.")));
    return () => {
      cancelled = true;
    };
  }, [id, reloadKey]);

  if (error && !client) {
    return <PageErrorCard title="Client not available" message={error} onRetry={() => setReloadKey((key) => key + 1)} />;
  }

  if (!client) {
    return (
      <div className="space-y-6">
        <Skeleton className="h-8 w-64" />
        <Skeleton className="h-48 rounded-xl" />
        <Skeleton className="h-64 rounded-xl" />
      </div>
    );
  }

  return (
    <div className="space-y-6 max-w-full">
      <Link
        href="/service-requests/clients/cash"
        className="inline-flex items-center gap-1.5 text-sm text-muted-foreground hover:text-foreground"
      >
        <ArrowLeft className="size-4" />
        All cash clients
      </Link>

      <div className="flex flex-col sm:flex-row sm:items-start sm:justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="text-2xl font-bold tracking-tight text-foreground break-words">{client.name}</h1>
            <Badge variant={client.status === "active" ? "success" : "secondary"}>
              {client.status === "active" ? "Active" : "Inactive"}
            </Badge>
          </div>
          <p className="mt-1 text-sm text-muted-foreground">
            Cash client ·{" "}
            {client.tin ? (
              <>
                TIN <span className="font-mono">{client.tin}</span>
              </>
            ) : (
              "No TIN"
            )}
          </p>
        </div>
        {me?.can_manage_cash_clients ? (
          <Button variant="outline" size="sm" onClick={() => setEditOpen(true)} className="rounded-lg h-9.5">
            <Pencil className="mr-1.5 size-4" />
            Edit client
          </Button>
        ) : null}
      </div>

      <Card className="gap-0 rounded-xl border border-border bg-card p-5 shadow-xs">
        <h2 className="text-sm font-semibold text-foreground">Details</h2>
        <dl className="mt-4 grid gap-x-6 gap-y-4 sm:grid-cols-2">
          <Detail label="Contact person">{client.contact_person}</Detail>
          <Detail label="Phone">{client.phone}</Detail>
          <Detail label="Email">
            {client.email ? (
              <a href={`mailto:${client.email}`} className="hover:underline">
                {client.email}
              </a>
            ) : null}
          </Detail>
          <Detail label="Address">{client.address}</Detail>
          <Detail label="Relationship manager">{client.relationship_manager ? personName(client.relationship_manager) : null}</Detail>
          <Detail label="Referrer">{client.referrer ? personName(client.referrer) : null}</Detail>
          <Detail label="Notes" className="sm:col-span-2">
            {client.notes ? <span className="whitespace-pre-wrap">{client.notes}</span> : null}
          </Detail>
          <Detail label="Added">
            {formatWhen(client.created_at)}
            {client.created_by ? ` by ${client.created_by.full_name}` : ""}
          </Detail>
          <Detail label="Last changed">
            {formatWhen(client.updated_at)}
            {client.updated_by ? ` by ${client.updated_by.full_name}` : ""}
          </Detail>
        </dl>
      </Card>

      <ClientFigures id={client.id} kind="cash" reloadKey={reloadKey} />

      <ClientHistory load={loadHistory} reloadKey={reloadKey} />

      <ClientTransactions id={client.id} kind="cash" />

      <CashClientFormDialog
        open={editOpen}
        onOpenChange={setEditOpen}
        client={client}
        onSaved={(saved) => {
          setClient(saved);
          setReloadKey((key) => key + 1);
        }}
      />
    </div>
  );
}
