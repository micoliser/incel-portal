"use client";

import { useState } from "react";
import Link from "next/link";
import { Download, Plus } from "lucide-react";

import { ExportDialog } from "@/components/service-requests/export-dialog";
import { RequestList } from "@/components/service-requests/request-list";
import { Button } from "@/components/ui/button";
import { lagosToday } from "@/lib/api/service-requests";
import { useMe } from "@/lib/use-me";

export default function RequestsPage() {
  const me = useMe();
  const canSubmit = Boolean(me?.can_submit_requests);
  const ownClients = Boolean(me?.own_clients_only);
  // Salespeople who export nothing else still export their own clients' requests.
  const exportsOwn = !me?.can_export_requests && Boolean(me?.can_export_own_clients);
  const [exporting, setExporting] = useState(false);
  const today = lagosToday();

  return (
    <div className="space-y-6 max-w-full">
      <div className="flex flex-col sm:flex-row sm:items-center sm:justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-foreground">Requests</h1>
          <p className="mt-1 text-sm text-muted-foreground">
            {ownClients
              ? "The requests of your clients, whatever their status. Open one to see its details and history, or to comment."
              : "Every ticket, visa, hotel and other service request, from submission to completion. Open one to see its details and history."}
          </p>
        </div>
        <div className="flex flex-wrap items-center gap-2.5">
          {me?.can_export_requests || exportsOwn ? (
            <Button variant="outline" size="sm" onClick={() => setExporting(true)} className="rounded-lg h-9.5 text-xs sm:text-sm font-medium">
              <Download className="mr-1.5 size-4" />
              {exportsOwn ? "Export my clients" : "Export"}
            </Button>
          ) : null}
          {canSubmit ? (
            <Button
              asChild
              size="sm"
              className="bg-[#0d47a1] hover:bg-[#0a3880] text-white rounded-lg px-4 h-9.5 text-xs sm:text-sm font-semibold shadow-sm"
            >
              <Link href="/service-requests/requests/new">
                <Plus className="mr-1.5 size-4" />
                New request
              </Link>
            </Button>
          ) : null}
        </div>
      </div>
      <RequestList
        empty={{
          title: "No requests yet",
          message: canSubmit
            ? "Start one with New request."
            : ownClients
              ? "Your clients' requests appear here once Tourism / Operations submits them."
              : "Requests appear here once Tourism / Operations submits them.",
        }}
      />
      <ExportDialog open={exporting} onOpenChange={setExporting} day={today} today={today} scope={exportsOwn ? "own" : "all"} />
    </div>
  );
}
