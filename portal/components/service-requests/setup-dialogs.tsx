"use client";

import { useState } from "react";
import { Loader2 } from "lucide-react";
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
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { UserCombobox, type UserOption } from "@/components/ui/user-combobox";
import { PEOPLE_ENDPOINT } from "@/lib/api/clients";
import {
  GROUP_KIND_LABELS,
  addBackup,
  addStageGroup,
  removeBackup,
  removeStageGroup,
  type GroupKind,
  type RequestSetup,
  type SetupBackup,
  type SetupOption,
  type SetupService,
  type SetupStage,
  type StageGroup,
} from "@/lib/api/request-setup";
import type { ServiceKind } from "@/lib/api/service-requests";
import { extractApiErrorMessage } from "@/lib/api-errors";

const KINDS = Object.keys(GROUP_KIND_LABELS) as GroupKind[];

/** Any active member of staff, searched by name. */
function PersonPicker({ id, person, onChange }: { id: string; person: UserOption | null; onChange: (person: UserOption | null) => void }) {
  return (
    <UserCombobox
      id={id}
      value={person ? String(person.id) : ""}
      defaultUser={person}
      apiEndpoint={PEOPLE_ENDPOINT}
      additionalParams={{ kind: "referrer" }}
      placeholder="Choose a member of staff"
      onChange={(_id, user) => onChange(user ?? null)}
    />
  );
}

/** Adds a person or a group to a stage, for one service or several. */
export function AddGroupDialog({
  setup,
  service,
  stage,
  onClose,
  onSaved,
}: {
  setup: RequestSetup;
  service: SetupService;
  stage: SetupStage;
  onClose: () => void;
  onSaved: (setup: RequestSetup) => void;
}) {
  const [kind, setKind] = useState<GroupKind>("person");
  const [person, setPerson] = useState<UserOption | null>(null);
  const [target, setTarget] = useState("");
  const [services, setServices] = useState<ServiceKind[]>([service.service]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const offered = setup.services.filter((item) => item.stages.some((each) => each.purpose === stage.purpose));
  const options: SetupOption[] =
    kind === "department_manager" ? setup.options.departments : kind === "role" ? setup.options.roles : setup.options.units;
  const chosen = options.find((option) => String(option.id) === target);
  const leader = kind === "unit_supervisor" ? chosen?.supervisor : kind === "department_manager" ? chosen?.manager : undefined;
  const targetLabel = kind === "department_manager" ? "Department" : kind === "role" ? "Role" : "Unit";

  async function save(event: React.FormEvent) {
    event.preventDefault();
    const targetId = kind === "person" ? Number(person?.id) : target;
    if (!targetId) {
      setError(kind === "person" ? "Choose a person." : `Choose a ${targetLabel.toLowerCase()}.`);
      return;
    }
    if (services.length === 0) {
      setError("Choose at least one service.");
      return;
    }
    setBusy(true);
    try {
      onSaved(await addStageGroup({ services, purpose: stage.purpose, kind, targetId }));
      toast.success(`Added to "${stage.label}".`);
      onClose();
    } catch (err) {
      setError(extractApiErrorMessage(err, "It was not added. Try again."));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !busy && !open && onClose()}>
      <DialogContent>
        <form onSubmit={save} noValidate className="min-w-0 space-y-5">
          <DialogHeader>
            <DialogTitle>Add to {stage.label}</DialogTitle>
            <DialogDescription>
              {stage.description} It applies at once, to requests already waiting too.
            </DialogDescription>
          </DialogHeader>
          <div className="space-y-1.5">
            <Label htmlFor="setup-kind">Who</Label>
            <Select
              value={kind}
              onValueChange={(value) => {
                setKind(value as GroupKind);
                setTarget("");
                setError("");
              }}
            >
              <SelectTrigger id="setup-kind">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {KINDS.map((key) => (
                  <SelectItem key={key} value={key}>
                    {GROUP_KIND_LABELS[key]}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          {kind === "person" ? (
            <div className="space-y-1.5">
              <Label htmlFor="setup-person">Person</Label>
              <PersonPicker
                id="setup-person"
                person={person}
                onChange={(user) => {
                  setPerson(user);
                  setError("");
                }}
              />
            </div>
          ) : (
            <div className="space-y-1.5">
              <Label htmlFor="setup-target">{targetLabel}</Label>
              <Select
                key={kind}
                value={target}
                onValueChange={(value) => {
                  setTarget(value);
                  setError("");
                }}
              >
                <SelectTrigger id="setup-target">
                  <SelectValue placeholder={`Choose a ${targetLabel.toLowerCase()}`} />
                </SelectTrigger>
                <SelectContent>
                  {options.map((option) => (
                    <SelectItem key={option.id} value={String(option.id)}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
              {leader !== undefined ? (
                <p className="text-xs text-muted-foreground">
                  {leader ? `Now: ${leader}.` : "Nobody holds this post now, so this adds no one until someone does."}
                </p>
              ) : null}
            </div>
          )}
          {offered.length > 1 ? (
            <fieldset>
              <legend className="mb-2 text-sm font-medium">Services</legend>
              <div className="grid gap-x-4 gap-y-1.5 sm:grid-cols-2">
                {offered.map((item) => (
                  <label key={item.service} className="flex cursor-pointer items-center gap-2 text-sm">
                    <input
                      type="checkbox"
                      checked={services.includes(item.service)}
                      onChange={(event) => {
                        const on = event.target.checked;
                        setServices((current) => (on ? [...current, item.service] : current.filter((key) => key !== item.service)));
                        setError("");
                      }}
                      className="size-4 shrink-0 accent-[#0d47a1]"
                    />
                    {item.label}
                  </label>
                ))}
              </div>
              <Button
                type="button"
                variant="ghost"
                size="sm"
                className="mt-2"
                onClick={() => setServices(offered.map((item) => item.service))}
              >
                Select every service
              </Button>
            </fieldset>
          ) : null}
          {error ? (
            <p role="alert" className="text-sm text-destructive-text">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
              Add
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

/** Confirms taking a group out of a stage, or a backup out of theirs. */
export function RemoveDialog({
  title,
  description,
  children,
  onClose,
  run,
}: {
  title: string;
  description: string;
  children?: React.ReactNode;
  onClose: () => void;
  run: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");

  async function confirm() {
    setBusy(true);
    try {
      await run();
      onClose();
    } catch (err) {
      setError(extractApiErrorMessage(err, "It was not removed. Try again."));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !busy && !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title}</DialogTitle>
          <DialogDescription>{description}</DialogDescription>
        </DialogHeader>
        {children}
        {error ? (
          <p role="alert" className="text-sm text-destructive-text">
            {error}
          </p>
        ) : null}
        <DialogFooter>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
          <Button variant="destructive" onClick={confirm} disabled={busy}>
            {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
            Remove
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function RemoveGroupDialog({
  service,
  stage,
  group,
  others,
  onClose,
  onSaved,
}: {
  service: SetupService;
  stage: SetupStage;
  group: StageGroup;
  /** The other services with the same group in this stage. */
  others: SetupService[];
  onClose: () => void;
  onSaved: (setup: RequestSetup) => void;
}) {
  const [everyService, setEveryService] = useState(false);
  return (
    <RemoveDialog
      title={`Remove from ${stage.label}`}
      description={`${group.label} leaves "${stage.label}" for ${service.label.toLowerCase()} requests. It applies at once, to requests already waiting too. You can add it again.`}
      onClose={onClose}
      run={async () => {
        onSaved(await removeStageGroup(group.id, everyService));
        toast.success(`Removed from "${stage.label}".`);
      }}
    >
      {others.length ? (
        <label className="flex cursor-pointer items-start gap-2 text-sm">
          <input
            type="checkbox"
            checked={everyService}
            onChange={(event) => setEveryService(event.target.checked)}
            className="mt-0.5 size-4 shrink-0 accent-[#0d47a1]"
          />
          <span>Also remove it from this stage for: {others.map((item) => item.label).join(", ")}</span>
        </label>
      ) : null}
    </RemoveDialog>
  );
}

export function RemoveBackupDialog({
  backup,
  onClose,
  onSaved,
}: {
  backup: SetupBackup;
  onClose: () => void;
  onSaved: (setup: RequestSetup) => void;
}) {
  return (
    <RemoveDialog
      title="Remove the backup"
      description={`${backup.person.full_name} no longer stands in for the supervisor of ${backup.unit.label}. It applies at once.`}
      onClose={onClose}
      run={async () => {
        onSaved(await removeBackup(backup.id));
        toast.success("Backup removed.");
      }}
    />
  );
}

export function AddBackupDialog({
  units,
  onClose,
  onSaved,
}: {
  units: SetupOption[];
  onClose: () => void;
  onSaved: (setup: RequestSetup) => void;
}) {
  const [unit, setUnit] = useState(units.length === 1 ? String(units[0].id) : "");
  const [person, setPerson] = useState<UserOption | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (!unit || !person) {
      setError(unit ? "Choose a person." : "Choose a unit.");
      return;
    }
    setBusy(true);
    try {
      onSaved(await addBackup(unit, Number(person.id)));
      toast.success("Backup added.");
      onClose();
    } catch (err) {
      setError(extractApiErrorMessage(err, "The backup was not added. Try again."));
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !busy && !open && onClose()}>
      <DialogContent>
        <form onSubmit={save} noValidate className="min-w-0 space-y-5">
          <DialogHeader>
            <DialogTitle>Add a backup</DialogTitle>
            <DialogDescription>
              They can do everything the supervisor does on service requests, at any time, except on their own requests.
            </DialogDescription>
          </DialogHeader>
          {units.length > 1 ? (
            <div className="space-y-1.5">
              <Label htmlFor="backup-unit">Unit</Label>
              <Select value={unit} onValueChange={setUnit}>
                <SelectTrigger id="backup-unit">
                  <SelectValue placeholder="Choose a unit" />
                </SelectTrigger>
                <SelectContent>
                  {units.map((option) => (
                    <SelectItem key={option.id} value={String(option.id)}>
                      {option.label}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>
          ) : null}
          <div className="space-y-1.5">
            <Label htmlFor="backup-person">Person</Label>
            <PersonPicker
              id="backup-person"
              person={person}
              onChange={(user) => {
                setPerson(user);
                setError("");
              }}
            />
          </div>
          {error ? (
            <p role="alert" className="text-sm text-destructive-text">
              {error}
            </p>
          ) : null}
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose} disabled={busy}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy} className="bg-[#0d47a1] hover:bg-[#0a3880] text-white">
              {busy ? <Loader2 className="mr-1.5 size-4 animate-spin" /> : null}
              Add
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
