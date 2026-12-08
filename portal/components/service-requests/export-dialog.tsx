"use client";

import { useEffect, useState } from "react";
import { Download, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { EXPORT_MAX_DAYS, checkExportRange, exportTransactions } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The day the dialog starts on (YYYY-MM-DD). */
  day: string;
  /** Today in Lagos (YYYY-MM-DD): the last day that can be exported. */
  today: string;
};

/** Downloads the reviewed transactions of one day, or of up to 31 days, as an .xlsx file. */
export function ExportDialog({ open, onOpenChange, day, today }: Props) {
  const [start, setStart] = useState(day);
  const [end, setEnd] = useState(day);
  const [errors, setErrors] = useState<{ start?: string; end?: string }>({});
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (open) {
      setStart(day);
      setEnd(day);
      setErrors({});
    }
  }, [open, day]);

  async function download(event: React.FormEvent) {
    event.preventDefault();
    const problems = checkExportRange(start, end, today);
    setErrors(problems);
    if (Object.keys(problems).length) return;
    setBusy(true);
    try {
      const file = await exportTransactions(start, end);
      const url = URL.createObjectURL(file.blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = file.name;
      link.click();
      URL.revokeObjectURL(url);
      toast.success(`Downloaded ${file.name}.`);
      onOpenChange(false);
    } catch (error) {
      toast.error(extractApiErrorMessage(error, "The transactions could not be exported."));
    } finally {
      setBusy(false);
    }
  }

  const field = (name: "start" | "end", label: string, value: string, set: (value: string) => void) => (
    <div className="space-y-1.5">
      <Label htmlFor={`export-${name}`}>{label}</Label>
      <Input
        id={`export-${name}`}
        type="date"
        value={value}
        max={today}
        onChange={(event) => {
          set(event.target.value);
          setErrors({});
        }}
        aria-invalid={Boolean(errors[name])}
        aria-describedby={errors[name] ? `export-${name}-error` : undefined}
        className={cn(errors[name] && "border-destructive")}
      />
      {errors[name] ? (
        <p id={`export-${name}-error`} className="text-xs text-destructive-text">
          {errors[name]}
        </p>
      ) : null}
    </div>
  );

  return (
    <Dialog open={open} onOpenChange={(next) => !busy && onOpenChange(next)}>
      <DialogContent>
        <form onSubmit={download} noValidate>
          <DialogHeader>
            <DialogTitle>Export transactions</DialogTitle>
            <DialogDescription>
              An Excel file of the reviewed transactions of one day, or of up to {EXPORT_MAX_DAYS} days: every
              transaction, the components of travel packages, and a summary. Transactions not reviewed yet are left
              out. The export is recorded with your name.
            </DialogDescription>
          </DialogHeader>
          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            {field("start", "From", start, setStart)}
            {field("end", "To", end, setEnd)}
          </div>
          <DialogFooter className="mt-6">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <Download className="mr-1.5 size-4" />}
              Download
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
