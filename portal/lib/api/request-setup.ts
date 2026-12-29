import { apiClient } from "@/lib/api-client";
import type { ServiceKind } from "@/lib/api/service-requests";
import type { UserSummary } from "@/lib/api/types";

// The Approval setup page (2026-12-21, superusers): who is in each stage of each service.

export type GroupKind = "person" | "unit_members" | "unit_supervisor" | "department_manager" | "role";

export const GROUP_KIND_LABELS: Record<GroupKind, string> = {
  person: "One person",
  unit_members: "Everyone in a unit",
  unit_supervisor: "A unit's supervisor",
  department_manager: "A department's line manager",
  role: "Everyone with a role",
};

/** `is_main`: emailed when it is the stage's turn (2026-12-22). */
export type StageGroup = { id: string; kind: GroupKind; label: string; is_main: boolean; people: UserSummary[] };

export type SetupStage = {
  purpose: string;
  label: string;
  description: string;
  /** Requests need someone here: the last person cannot be removed. */
  required: boolean;
  can_add: boolean;
  /** A stage where someone acts: its groups can be ticked as the main ones. */
  can_mark_main: boolean;
  groups: StageGroup[];
  people_count: number;
};

export type SetupService = { service: ServiceKind; label: string; stages: SetupStage[] };

/** Units, departments and roles have text ids (UUIDs), people have numbers. */
export type SetupOption = { id: string; label: string; supervisor?: string; manager?: string };

export type SetupBackup = {
  id: string;
  unit: { id: string; label: string };
  supervisor: string;
  person: UserSummary;
};

/** What a unit's people may do with clients; "" is nothing. */
export type ClientAccess = "" | "view" | "supervisor_views" | "supervisor_manages" | "manage";

/** A unit, department or role with a setting on, and the people it covers now. */
export type AccessRow = { id: string; label: string; people: UserSummary[] };
export type ClientAccessRow = AccessRow & { access: ClientAccess; access_label: string; supervisor: string };

export type EmailGroup = {
  id: string;
  name: string;
  address: string;
  unit: { id: string; label: string };
  unit_active: boolean;
  every_request: boolean;
  people: UserSummary[];
};

export type RequestSetup = {
  credit_client_units: ClientAccessRow[];
  cash_client_units: ClientAccessRow[];
  client_departments: AccessRow[];
  sales_units: AccessRow[];
  email_groups: EmailGroup[];
  global_roles: AccessRow[];
  superusers: UserSummary[];
  services: SetupService[];
  backups: SetupBackup[];
  options: { units: SetupOption[]; departments: SetupOption[]; roles: SetupOption[]; backup_units: SetupOption[]; access_levels: { value: ClientAccess; label: string }[] };
};

export type NewGroup = { services: ServiceKind[]; purpose: string; kind: GroupKind; targetId: string | number };

const TARGET_FIELD: Record<GroupKind, "person_id" | "unit_id" | "department_id" | "role_id"> = {
  person: "person_id",
  unit_members: "unit_id",
  unit_supervisor: "unit_id",
  department_manager: "department_id",
  role: "role_id",
};

export async function fetchRequestSetup() {
  const response = await apiClient.get<RequestSetup>("/service-requests/setup");
  return response.data;
}

/** Every change answers with the whole setup as it now stands. */
export async function addStageGroup({ services, purpose, kind, targetId }: NewGroup) {
  const response = await apiClient.post<RequestSetup>("/service-requests/setup/groups", {
    services,
    purpose,
    kind,
    [TARGET_FIELD[kind]]: targetId,
  });
  return response.data;
}

export async function removeStageGroup(id: string, everyService: boolean) {
  const response = await apiClient.delete<RequestSetup>(`/service-requests/setup/groups/${id}`, {
    params: everyService ? { every_service: "true" } : {},
  });
  return response.data;
}

/** Ticks a group as a main one of its stage, in every service that has it there. */
export async function setGroupMain(id: string, isMain: boolean) {
  const response = await apiClient.patch<RequestSetup>(`/service-requests/setup/groups/${id}`, {
    is_main: isMain,
    every_service: true,
  });
  return response.data;
}

export async function addBackup(unitId: string, personId: number) {
  const response = await apiClient.post<RequestSetup>("/service-requests/setup/backups", {
    unit_id: unitId,
    person_id: personId,
  });
  return response.data;
}

export async function removeBackup(id: string) {
  const response = await apiClient.delete<RequestSetup>(`/service-requests/setup/backups/${id}`);
  return response.data;
}

/** The settings of a unit, a department or a role; only the ones sent change. */
export type SettingChange =
  | { on: "units"; id: string; set: { credit_client_access?: ClientAccess; cash_client_access?: ClientAccess; provides_relationship_managers?: boolean } }
  | { on: "departments"; id: string; set: { manager_views_credit_clients: boolean } }
  | { on: "roles"; id: string; set: { has_global_access: boolean } };

export async function changeSetting({ on, id, set }: SettingChange) {
  const response = await apiClient.patch<RequestSetup>(`/service-requests/setup/${on}/${id}`, set);
  return response.data;
}

export type EmailGroupInput = { name: string; address: string; unit_id: string };

/** Adds a shared address, or changes one (`id`). */
export async function saveEmailGroup(input: EmailGroupInput, id?: string) {
  const base = "/service-requests/setup/email-groups";
  const response = id
    ? await apiClient.patch<RequestSetup>(`${base}/${id}`, input)
    : await apiClient.post<RequestSetup>(base, input);
  return response.data;
}

export async function removeEmailGroup(id: string) {
  const response = await apiClient.delete<RequestSetup>(`/service-requests/setup/email-groups/${id}`);
  return response.data;
}

/** The other services with the same group in the same stage. */
export function otherServicesWith(setup: RequestSetup, service: ServiceKind, purpose: string, group: StageGroup) {
  return setup.services.filter(
    (item) =>
      item.service !== service &&
      item.stages.some(
        (stage) =>
          stage.purpose === purpose && stage.groups.some((other) => other.kind === group.kind && other.label === group.label),
      ),
  );
}
