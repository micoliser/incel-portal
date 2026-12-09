"use client";

import { useRef, useState } from "react";
import { FileText, ImageIcon, Plus, Upload, X } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  EVIDENCE_ACCEPT,
  EVIDENCE_MAX_BYTES,
  EVIDENCE_TYPES,
  MAX_EVIDENCE_FILES,
  proofFromFile,
  type ProofFile,
} from "@/lib/api/service-requests";
import { cn } from "@/lib/utils";

function size(bytes: number) {
  return bytes >= 1024 * 1024 ? `${(bytes / 1024 / 1024).toFixed(1)} MB` : `${Math.max(1, Math.round(bytes / 1024))} KB`;
}

type Props = {
  files: ProofFile[];
  onChange: (files: ProofFile[]) => void;
  error?: string;
  onError: (message: string) => void;
  /** What the files are, for screen readers: "Payment evidence", "Proof of transfer"… */
  label?: string;
  /** Shown in the empty drop area. */
  prompt?: string;
  /** Where a file shown as kept comes from. */
  keptText?: string;
};

/**
 * Drop or choose the proof: up to five images or PDFs, 5 MB each (2026-12-09).
 * The files stay in the browser until the form is sent; nothing is uploaded
 * before then.
 */
export function EvidenceDrop({
  files,
  onChange,
  error,
  onError,
  label = "Payment evidence",
  prompt = "Drop the receipts or bank statement excerpts here",
  keptText = "already attached",
}: Props) {
  const input = useRef<HTMLInputElement | null>(null);
  const [over, setOver] = useState(false);
  const room = MAX_EVIDENCE_FILES - files.length;

  function take(list: FileList | null | undefined) {
    const chosen = Array.from(list ?? []);
    if (input.current) input.current.value = "";
    if (!chosen.length) return;
    const problems: string[] = [];
    const good: File[] = [];
    for (const file of chosen) {
      if (!EVIDENCE_TYPES.includes(file.type)) problems.push(`${file.name}: must be an image or a PDF.`);
      else if (file.size > EVIDENCE_MAX_BYTES) problems.push(`${file.name}: must be 5 MB or smaller.`);
      else good.push(file);
    }
    if (good.length > room) {
      problems.push(`At most ${MAX_EVIDENCE_FILES} files: ${good.length - room} not added.`);
      good.splice(room);
    }
    if (good.length) onChange([...files, ...good.map(proofFromFile)]);
    // After the change (which clears the earlier message): React applies both in this order.
    if (problems.length) onError(problems.join(" "));
  }

  const fileInput = (
    <input
      ref={input}
      id="ticket-evidence"
      type="file"
      multiple
      accept={EVIDENCE_ACCEPT}
      className="sr-only"
      aria-label={label}
      aria-describedby={error ? "ticket-evidence-error" : undefined}
      disabled={room <= 0}
      onChange={(event) => take(event.target.files)}
    />
  );

  const dropProps = {
    onDragOver: (event: React.DragEvent) => {
      event.preventDefault();
      if (room > 0) setOver(true);
    },
    onDragLeave: () => setOver(false),
    onDrop: (event: React.DragEvent) => {
      event.preventDefault();
      setOver(false);
      if (room > 0) take(event.dataTransfer.files);
    },
  };

  if (!files.length) {
    return (
      <div
        {...dropProps}
        className={cn(
          "flex flex-col items-center justify-center gap-2 rounded-lg border border-dashed px-4 py-8 text-center transition-colors",
          over ? "border-[#0d47a1] bg-[#0d47a1]/[0.04]" : error ? "border-destructive/60" : "border-border",
        )}
      >
        {fileInput}
        <span className="flex size-10 items-center justify-center rounded-full bg-muted text-muted-foreground">
          <Upload className="size-5" aria-hidden="true" />
        </span>
        <p className="text-sm text-foreground">{prompt}</p>
        <p className="text-xs text-muted-foreground">
          Up to {MAX_EVIDENCE_FILES} images or PDFs, 5 MB each. They are uploaded when you submit.
        </p>
        <Button type="button" variant="outline" size="sm" className="mt-1" onClick={() => input.current?.click()}>
          Choose files
        </Button>
      </div>
    );
  }

  return (
    <div
      {...dropProps}
      className={cn(
        "rounded-lg border transition-colors",
        over ? "border-[#0d47a1] bg-[#0d47a1]/[0.04]" : error ? "border-destructive/60" : "border-border",
      )}
    >
      {fileInput}
      <ol className="divide-y divide-border" aria-label={label}>
        {files.map((item, index) => {
          const Icon = item.type === "application/pdf" ? FileText : ImageIcon;
          return (
            <li key={item.id} className="flex items-center gap-3 px-3 py-2.5">
              <span className="flex size-9 shrink-0 items-center justify-center rounded-md bg-[#0d47a1]/10 text-[#0d47a1] dark:text-[#38bdf8]">
                <Icon className="size-4" aria-hidden="true" />
              </span>
              <span className="min-w-0 flex-1">
                <span className="block truncate text-sm font-medium text-foreground">{item.name}</span>
                <span className="block text-xs text-muted-foreground">
                  {size(item.size)} · {item.kept ? keptText : "uploaded when you submit"}
                </span>
              </span>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                aria-label={`Remove ${item.name}`}
                onClick={() => onChange(files.filter((_, i) => i !== index))}
              >
                <X className="size-4" />
              </Button>
            </li>
          );
        })}
      </ol>
      <div className="flex flex-wrap items-center justify-between gap-2 border-t border-border px-3 py-2">
        <span className="text-xs text-muted-foreground tabular-nums">
          {files.length} of {MAX_EVIDENCE_FILES} files
        </span>
        {room > 0 ? (
          <Button
            type="button"
            variant="ghost"
            size="sm"
            className="text-[#0d47a1] dark:text-[#38bdf8]"
            onClick={() => input.current?.click()}
          >
            <Plus className="mr-1.5 size-3.5" />
            Add another file
          </Button>
        ) : null}
      </div>
    </div>
  );
}
