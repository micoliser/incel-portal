"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Download, Loader2, Search } from "lucide-react";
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
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import {
  checkExportRange,
  createExportPreset,
  deleteExportPreset,
  exportChosen,
  exportTransactions,
  fetchExportChoices,
  fetchExportPresets,
  fieldsOnSheets,
  fullChoice,
  presetChoice,
  sameChoice,
  updateExportPreset,
  type ExportChoice,
  type ExportChoices,
  type ExportPreset,
  type ExportScope,
} from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";
import { cn } from "@/lib/utils";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  /** The day the dialog starts on (YYYY-MM-DD). */
  day: string;
  /** Today in Lagos (YYYY-MM-DD): the last day that can be exported. */
  today: string;
  /** The reviewed transactions, or every request submitted in the days. */
  scope?: ExportScope;
};

const NO_PRESET = "none";

/**
 * Downloads the reviewed transactions (or, with `scope="all"`, every request
 * submitted) of one day, or of up to a year, as an .xlsx file: every sheet and field, or only the ones chosen (and saved as a
 * named preset for the team).
 */
export function ExportDialog({ open, onOpenChange, day, today, scope = "reviewed" }: Props) {
  const [start, setStart] = useState(day);
  const [end, setEnd] = useState(day);
  // Everything from the first day with data to today, past the one-year limit.
  const [allTime, setAllTime] = useState(false);
  const [errors, setErrors] = useState<{ start?: string; end?: string; sheets?: string }>({});
  const [busy, setBusy] = useState(false);

  const [mode, setMode] = useState<"all" | "choose">("all");
  const [choices, setChoices] = useState<ExportChoices | null>(null);
  const [presets, setPresets] = useState<ExportPreset[]>([]);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [choice, setChoice] = useState<ExportChoice>({ sheets: [], fields: [] });
  const [presetId, setPresetId] = useState(NO_PRESET);
  const [search, setSearch] = useState("");
  const [newName, setNewName] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    if (open) {
      setStart(day);
      setEnd(day);
      setAllTime(false);
      setErrors({});
      setMode("all");
      setPresetId(NO_PRESET);
      setSearch("");
      setNewName(null);
    }
  }, [open, day]);

  // The choices and presets load when someone first chooses fields.
  useEffect(() => {
    if (!open || mode !== "choose" || choices) return;
    let cancelled = false;
    setLoadError(null);
    Promise.all([fetchExportChoices(scope), fetchExportPresets()])
      .then(([loaded, saved]) => {
        if (cancelled) return;
        setChoices(loaded);
        setPresets(saved);
        setChoice(fullChoice(loaded));
      })
      .catch((error) => {
        if (!cancelled) setLoadError(extractApiErrorMessage(error, "The sheets and fields could not be loaded."));
      });
    return () => {
      cancelled = true;
    };
  }, [open, mode, choices, scope]);

  const preset = presets.find((item) => String(item.id) === presetId) ?? null;
  const presetChanged = Boolean(preset && choices && !sameChoice(presetChoice(preset, choices), choice));

  const groups = useMemo(() => {
    if (!choices) return [];
    const words = search.trim().toLowerCase();
    return fieldsOnSheets(choices, choice.sheets)
      .map((group) => ({
        ...group,
        fields: words ? group.fields.filter((field) => field.label.toLowerCase().includes(words)) : group.fields,
      }))
      .filter((group) => group.fields.length > 0);
  }, [choices, choice.sheets, search]);

  const shown = groups.flatMap((group) => group.fields);
  const picked = new Set(choice.fields);
  const shownPicked = shown.filter((field) => field.always || picked.has(field.key)).length;

  function setFields(keys: string[], on: boolean) {
    setChoice((current) => {
      const next = new Set(current.fields);
      for (const key of keys) {
        if (on) next.add(key);
        else next.delete(key);
      }
      return { ...current, fields: [...next] };
    });
  }

  function toggleSheet(key: string, on: boolean) {
    setChoice((current) => ({
      ...current,
      sheets: on ? [...current.sheets, key] : current.sheets.filter((sheet) => sheet !== key),
    }));
    setErrors((current) => ({ ...current, sheets: undefined }));
  }

  function pickPreset(value: string) {
    // Radix's hidden form <select> reports "" when the value is set to an
    // option added in the same render (a preset just saved): not a pick.
    if (!value) return;
    setPresetId(value);
    setNewName(null);
    if (!choices) return;
    const found = presets.find((item) => String(item.id) === value);
    setChoice(found ? presetChoice(found, choices) : fullChoice(choices));
    setErrors((current) => ({ ...current, sheets: undefined }));
  }

  async function savePreset(event?: React.FormEvent) {
    event?.preventDefault();
    if (saving) return;
    setSaving(true);
    try {
      if (newName !== null) {
        const created = await createExportPreset(newName, choice);
        setPresets((current) => [...current, created].sort((a, b) => a.name.localeCompare(b.name)));
        setPresetId(String(created.id));
        setNewName(null);
        toast.success(`Saved the preset "${created.name}".`);
      } else if (preset) {
        const updated = await updateExportPreset(preset.id, choice);
        setPresets((current) => current.map((item) => (item.id === updated.id ? updated : item)));
        toast.success(`Saved the changes to "${updated.name}".`);
      }
    } catch (error) {
      toast.error(extractApiErrorMessage(error, "The preset could not be saved."));
    } finally {
      setSaving(false);
    }
  }

  async function removePreset() {
    if (!preset || saving) return;
    if (!window.confirm(`Delete the preset "${preset.name}" for everyone?`)) return;
    setSaving(true);
    try {
      await deleteExportPreset(preset.id);
      setPresets((current) => current.filter((item) => item.id !== preset.id));
      setPresetId(NO_PRESET);
      toast.success(`Deleted the preset "${preset.name}".`);
    } catch (error) {
      toast.error(extractApiErrorMessage(error, "The preset could not be deleted."));
    } finally {
      setSaving(false);
    }
  }

  async function download(event: React.FormEvent) {
    event.preventDefault();
    const problems: typeof errors = allTime ? {} : checkExportRange(start, end, today);
    if (mode === "choose" && choices && choice.sheets.length === 0) problems.sheets = "Choose at least one sheet.";
    setErrors(problems);
    if (Object.keys(problems).length) return;
    if (mode === "choose" && !choices) return;
    setBusy(true);
    try {
      const file =
        mode === "all"
          ? await exportTransactions(start, allTime ? today : end, allTime, scope)
          : await exportChosen(start, allTime ? today : end, choice, allTime, scope);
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

  const dateField = (name: "start" | "end", label: string, value: string, set: (value: string) => void) => (
    <div className="space-y-1.5">
      <Label htmlFor={`export-${name}`}>{label}</Label>
      <Input
        id={`export-${name}`}
        type="date"
        value={value}
        max={today}
        disabled={allTime}
        onChange={(event) => {
          set(event.target.value);
          setErrors((current) => ({ ...current, start: undefined, end: undefined }));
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
    <Dialog open={open} onOpenChange={(next) => !busy && !saving && onOpenChange(next)}>
      <DialogContent className={cn(mode === "choose" && "max-w-3xl")}>
        <form onSubmit={download} noValidate className="min-w-0">
          <DialogHeader>
            <DialogTitle>{scope === "own" ? "Export my clients' requests" : scope === "all" ? "Export all requests" : "Export transactions"}</DialogTitle>
            <DialogDescription>
              {scope === "own"
                ? "An Excel file of your clients' requests submitted on one day, over up to a year, or of all time, whatever their status, with your clients' details and repayments. Its totals count only the transactions that went through. The export is recorded with your name."
                : scope === "all"
                ? "An Excel file of every request submitted on one day, over up to a year, or of all time, whatever its status, with who each one is waiting for. Its totals count only the transactions that went through. The export is recorded with your name."
                : "An Excel file of the reviewed transactions of one day, of up to a year, or of all time. Transactions not reviewed yet are left out. The export is recorded with your name."}
            </DialogDescription>
          </DialogHeader>
          <div className="mt-5 grid gap-4 sm:grid-cols-2">
            {dateField("start", "From", start, setStart)}
            {dateField("end", "To", end, setEnd)}
          </div>
          <label className="mt-3 flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={allTime}
              onChange={(event) => {
                setAllTime(event.target.checked);
                setErrors((current) => ({ ...current, start: undefined, end: undefined }));
              }}
              className="size-4 shrink-0 accent-[#0d47a1]"
            />
            All time
          </label>

          <fieldset className="mt-5">
            <legend className="mb-2 text-sm font-medium">What to include</legend>
            <div className="grid gap-2 sm:grid-cols-2" role="radiogroup">
              {(
                [
                  ["all", "Every sheet and field"],
                  ["choose", "Choose sheets and fields"],
                ] as const
              ).map(([value, label]) => (
                <label
                  key={value}
                  className={cn(
                    "flex cursor-pointer items-center gap-2 rounded-lg border px-3 py-2.5 text-sm",
                    mode === value ? "border-[#0d47a1] bg-[#0d47a1]/5" : "border-input",
                  )}
                >
                  <input
                    type="radio"
                    name="export-mode"
                    value={value}
                    checked={mode === value}
                    onChange={() => setMode(value)}
                    className="size-4 accent-[#0d47a1]"
                  />
                  {label}
                </label>
              ))}
            </div>
          </fieldset>

          {mode === "choose" ? (
            loadError ? (
              <p className="mt-4 text-sm text-destructive-text">{loadError}</p>
            ) : !choices ? (
              <p className="mt-4 flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="size-4 animate-spin" /> Loading the sheets and fields…
              </p>
            ) : (
              <div className="mt-5 space-y-5">
                <PresetBar
                  presets={presets}
                  presetId={presetId}
                  onPick={pickPreset}
                  preset={preset}
                  changed={presetChanged}
                  newName={newName}
                  setNewName={setNewName}
                  saving={saving}
                  onSave={savePreset}
                  onDelete={removePreset}
                />

                <fieldset>
                  <legend className="mb-2 text-sm font-medium">Sheets</legend>
                  <div className="grid grid-cols-2 gap-x-4 gap-y-1.5 sm:grid-cols-3 md:grid-cols-5">
                    {choices.sheets.map((sheet) => (
                      <label key={sheet.key} className="flex cursor-pointer items-center gap-2 text-sm">
                        <input
                          type="checkbox"
                          checked={choice.sheets.includes(sheet.key)}
                          onChange={(event) => toggleSheet(sheet.key, event.target.checked)}
                          className="size-4 shrink-0 accent-[#0d47a1]"
                        />
                        {sheet.label}
                      </label>
                    ))}
                  </div>
                  {errors.sheets ? <p className="mt-1.5 text-xs text-destructive-text">{errors.sheets}</p> : null}
                </fieldset>

                <fieldset>
                  <legend className="sr-only">Fields</legend>
                  <div className="mb-2 flex flex-wrap items-center gap-x-3 gap-y-2">
                    <span className="text-sm font-medium" aria-hidden>
                      Fields
                    </span>
                    <span className="text-xs text-muted-foreground tabular-nums">
                      {shownPicked} of {shown.length} {search.trim() ? "shown" : ""} chosen
                    </span>
                    <div className="ml-auto flex gap-1">
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setFields(shown.map((field) => field.key), true)}
                      >
                        Select all
                      </Button>
                      <Button
                        type="button"
                        variant="ghost"
                        size="sm"
                        onClick={() => setFields(shown.filter((field) => !field.always).map((field) => field.key), false)}
                      >
                        Clear
                      </Button>
                    </div>
                  </div>
                  <div className="relative mb-3">
                    <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted-foreground" />
                    <Input
                      value={search}
                      onChange={(event) => setSearch(event.target.value)}
                      placeholder="Find a field"
                      aria-label="Find a field"
                      className="pl-9"
                    />
                  </div>
                  <div className="max-h-[38vh] space-y-4 overflow-y-auto rounded-lg border border-input p-3">
                    {groups.length === 0 ? (
                      <p className="text-sm text-muted-foreground">
                        {choice.sheets.length === 0
                          ? "Choose a sheet to see its fields."
                          : search.trim()
                            ? "No field matches."
                            : "The chosen sheets have no fields to choose (Summary has none)."}
                      </p>
                    ) : (
                      groups.map((group) => {
                        const optional = group.fields.filter((field) => !field.always);
                        const on = optional.filter((field) => picked.has(field.key)).length;
                        return (
                          <div key={group.label}>
                            <label className="mb-1.5 flex cursor-pointer items-center gap-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                              <GroupCheck
                                checked={optional.length > 0 && on === optional.length}
                                mixed={on > 0 && on < optional.length}
                                disabled={optional.length === 0}
                                onChange={(next) => setFields(optional.map((field) => field.key), next)}
                              />
                              {group.label}
                            </label>
                            <div className="grid gap-x-4 gap-y-1 pl-6 sm:grid-cols-2 md:grid-cols-3">
                              {group.fields.map((field) => (
                                <label
                                  key={field.key}
                                  className={cn(
                                    "flex items-start gap-2 text-sm",
                                    field.always ? "text-muted-foreground" : "cursor-pointer",
                                  )}
                                  title={field.always ? "Always in the file" : undefined}
                                >
                                  <input
                                    type="checkbox"
                                    checked={field.always || picked.has(field.key)}
                                    disabled={field.always}
                                    onChange={(event) => setFields([field.key], event.target.checked)}
                                    className="mt-0.5 size-4 shrink-0 accent-[#0d47a1]"
                                  />
                                  <span className="min-w-0 break-words">{field.label}</span>
                                </label>
                              ))}
                            </div>
                          </div>
                        );
                      })
                    )}
                  </div>
                  <p className="mt-2 text-xs text-muted-foreground">
                    A field is kept or left out on every sheet that has it. Reference is always in the file.
                  </p>
                </fieldset>
              </div>
            )
          ) : null}

          <DialogFooter className="mt-6">
            <Button type="button" variant="outline" onClick={() => onOpenChange(false)} disabled={busy}>
              Cancel
            </Button>
            <Button
              type="submit"
              disabled={busy || (mode === "choose" && !choices)}
              className="bg-[#0d47a1] hover:bg-[#0a3880] text-white"
            >
              {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : <Download className="mr-1.5 size-4" />}
              Download
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** A group's checkbox: ticked, clear, or mixed when only some of its fields are chosen. */
function GroupCheck({
  checked,
  mixed,
  disabled,
  onChange,
}: {
  checked: boolean;
  mixed: boolean;
  disabled: boolean;
  onChange: (checked: boolean) => void;
}) {
  const ref = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (ref.current) ref.current.indeterminate = mixed;
  }, [mixed]);
  return (
    <input
      ref={ref}
      type="checkbox"
      checked={checked}
      disabled={disabled}
      onChange={(event) => onChange(event.target.checked)}
      className="size-4 shrink-0 accent-[#0d47a1]"
    />
  );
}

/** Pick a saved preset, save the choice as a new one, or change or delete your own. */
function PresetBar({
  presets,
  presetId,
  onPick,
  preset,
  changed,
  newName,
  setNewName,
  saving,
  onSave,
  onDelete,
}: {
  presets: ExportPreset[];
  presetId: string;
  onPick: (value: string) => void;
  preset: ExportPreset | null;
  changed: boolean;
  newName: string | null;
  setNewName: (name: string | null) => void;
  saving: boolean;
  onSave: (event?: React.FormEvent) => void;
  onDelete: () => void;
}) {
  return (
    <div className="space-y-2">
      <Label htmlFor="export-preset">Preset</Label>
      <div className="flex flex-wrap items-center gap-2">
        <Select value={presetId} onValueChange={onPick}>
          <SelectTrigger id="export-preset" className="h-10 w-full rounded-lg sm:w-72">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value={NO_PRESET}>No preset (start from everything)</SelectItem>
            {presets.map((item) => (
              <SelectItem key={item.id} value={String(item.id)}>
                {item.name}
                {item.created_by && !item.can_change ? (
                  <span className="text-muted-foreground"> · {item.created_by.full_name}</span>
                ) : null}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
        {newName === null ? (
          <>
            {preset?.can_change ? (
              <>
                <Button type="button" variant="outline" size="sm" disabled={!changed || saving} onClick={() => onSave()}>
                  Save changes
                </Button>
                <Button type="button" variant="ghost" size="sm" disabled={saving} onClick={onDelete}>
                  Delete
                </Button>
              </>
            ) : null}
            <Button type="button" variant="ghost" size="sm" disabled={saving} onClick={() => setNewName("")}>
              Save as new preset
            </Button>
          </>
        ) : null}
      </div>
      {newName !== null ? (
        <div className="flex flex-wrap items-center gap-2">
          <Input
            autoFocus
            value={newName}
            maxLength={80}
            onChange={(event) => setNewName(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                if (newName.trim()) onSave();
              }
              if (event.key === "Escape") {
                event.preventDefault();
                event.stopPropagation();
                setNewName(null);
              }
            }}
            placeholder="Name, e.g. Accounts reconciliation"
            aria-label="Preset name"
            className="h-9 w-full sm:w-72"
          />
          <Button type="button" size="sm" disabled={!newName.trim() || saving} onClick={() => onSave()}>
            {saving ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
            Save preset
          </Button>
          <Button type="button" variant="ghost" size="sm" disabled={saving} onClick={() => setNewName(null)}>
            Cancel
          </Button>
        </div>
      ) : (
        <p className="text-xs text-muted-foreground">
          Presets are shared with everyone who exports. Only whoever saved a preset can change or delete it.
        </p>
      )}
    </div>
  );
}
