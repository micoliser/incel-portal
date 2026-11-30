"use client";

import { useRef, useState } from "react";
import { FileText, ImageIcon, RefreshCw, Upload, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import { EVIDENCE_ACCEPT, EVIDENCE_MAX_BYTES, EVIDENCE_TYPES } from "@/lib/api/service-requests";
import { cn } from "@/lib/utils";

function size(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

/** What is attached: a file chosen now (uploaded on submit), or one kept from an earlier request. */
export type AttachedEvidence = { name: string; type: string; size: number; kept: boolean } | null;

type Props = {
  attached: AttachedEvidence;
  onChoose: (file: File) => void;
  onRemove: () => void;
  error?: string;
  onError: (message: string) => void;
};

/**
 * Drop or choose the proof of payment. The file stays in the browser until the
 * request is submitted; nothing is uploaded before then.
 */
export function EvidenceDrop({ attached, onChoose, onRemove, error, onError }: Props) {
  const input = useRef<HTMLInputElement | null>(null);
  const [over, setOver] = useState(false);

  function take(file: File | undefined) {
    if (!file) return;
    if (!EVIDENCE_TYPES.includes(file.type)) return onError("Payment evidence must be an image or a PDF.");
    if (file.size > EVIDENCE_MAX_BYTES) return onError("Payment evidence must be 5 MB or smaller.");
    onChoose(file);
    if (input.current) input.current.value = "";
  }

  const fileInput = (
    <input
      ref={input}
      id="ticket-evidence"
      type="file"
      accept={EVIDENCE_ACCEPT}
      className="sr-only"
      aria-label="Payment evidence"
      aria-describedby={error ? "ticket-evidence-error" : undefined}
      onChange={(event) => take(event.target.files?.[0])}
    />
  );

  if (attached) {
    const Icon = attached.type === "application/pdf" ? FileText : ImageIcon;
    return (
      <div className="flex items-center gap-3 rounded-lg border border-border bg-background px-3 py-2.5">
        {fileInput}
        <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]">
          <Icon className="size-4" aria-hidden="true" />
        </span>
        <span className="min-w-0 flex-1">
          <span className="block truncate text-sm font-medium text-foreground">{attached.name}</span>
          <span className="block text-xs text-muted-foreground">
            {size(attached.size)} · {attached.kept ? "from the earlier request" : "uploaded when you submit"}
          </span>
        </span>
        <Button type="button" variant="ghost" size="sm" onClick={() => input.current?.click()}>
          <RefreshCw className="size-4" />
          <span className="sr-only sm:not-sr-only sm:ml-1.5">Replace</span>
        </Button>
        <Button type="button" variant="ghost" size="sm" aria-label="Remove payment evidence" onClick={onRemove}>
          <X className="size-4" />
        </Button>
      </div>
    );
  }

  return (
    <div
      onDragOver={(event) => {
        event.preventDefault();
        setOver(true);
      }}
      onDragLeave={() => setOver(false)}
      onDrop={(event) => {
        event.preventDefault();
        setOver(false);
        take(event.dataTransfer.files?.[0]);
      }}
      className={cn(
        "flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed px-4 py-8 text-center transition-colors",
        over ? "border-[#0d47a1] bg-[#0d47a1]/[0.04]" : error ? "border-destructive/60" : "border-border",
      )}
    >
      {fileInput}
      <span className="flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
        <Upload className="size-5" aria-hidden="true" />
      </span>
      <p className="text-sm text-foreground">Drop the receipt or bank statement excerpt here</p>
      <p className="text-xs text-muted-foreground">An image or a PDF, up to 5 MB. It is uploaded when you submit.</p>
      <Button type="button" variant="outline" size="sm" className="mt-1" onClick={() => input.current?.click()}>
        Choose file
      </Button>
    </div>
  );
}
