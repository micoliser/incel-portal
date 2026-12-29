# Technical Documentation

Developer reference for Incel Portal: how it is built, the API contract, the
rules the code enforces, and how it runs in production. Start with the root
[README](../README.md) for setup.

Last full review: 2026-11-17, after the security and consistency overhaul
(see section 15).

## Contents

1. [System overview](#1-system-overview)
2. [Repository structure](#2-repository-structure)
3. [Backend architecture](#3-backend-architecture)
4. [Authentication and sessions](#4-authentication-and-sessions)
5. [Access control](#5-access-control)
6. [API conventions](#6-api-conventions)
7. [API reference](#7-api-reference)
8. [Domain rules](#8-domain-rules)
9. [File uploads](#9-file-uploads)
10. [Background jobs, emails and notifications](#10-background-jobs-emails-and-notifications)
11. [Configuration reference](#11-configuration-reference)
12. [Frontend architecture](#12-frontend-architecture)
13. [Deployment and operations](#13-deployment-and-operations)
14. [Testing and quality gates](#14-testing-and-quality-gates)
15. [Change history of contract-breaking changes](#15-change-history-of-contract-breaking-changes)
16. [Common change scenarios](#16-common-change-scenarios)

---

## 1. System overview

| Component | Technology | Runs as |
|---|---|---|
| API | Django 6.0, DRF 3.16, SimpleJWT 5.5 | gunicorn, 3 workers |
| Background jobs | Celery 5 | one worker app and one beat app (same image as the API) |
| Web app | Next.js 16 App Router, React 19, TypeScript, Tailwind 4 | Next.js server |
| Database | PostgreSQL | shared Postgres container |
| Broker and cache | Redis | one Redis, separate database numbers for Celery and the cache |
| Files | Amazon S3 | browser uploads directly with presigned URLs |

Business time zone: Africa/Lagos (`TIME_ZONE`, from `APP_TIME_ZONE`). It
decides what "today" is and when beat jobs run. `USE_TZ = True`, so stored
timestamps are UTC.

## 2. Repository structure

```text
api/
├── portalapi/            settings.py, urls.py (health, admin, /api/v1), api_urls.py, celery.py
├── accounts/             sign-in, sessions, users, service API keys
│   ├── services.py       session revocation, password links, sign-in guard
│   └── tasks.py          token cleanup, audit-log pruning
├── organization/         Department, Unit, Team, Role; services.py (placement rules)
├── applications/         applications, access overrides, recent apps, the AuditLog model
├── audit/                audit logging code (no models; the table is applications.AuditLog)
│   ├── log.py            log_audit(), also importable as `audit.log_audit`
│   ├── actions.py        AuditAction constants (every action name)
│   └── messages.py       human-readable audit text
├── tasks/                tasks, recurring schedules, to-dos, goals, reports, summaries
│   ├── models/           one module per area: tasks, recurring, todos, goals, reports, summaries
│   ├── serializers/      the same areas
│   ├── services/         recurring, tasks, summaries, goals
│   ├── views_api/        tasks, recurring, todos, goals, reports, summaries
│   ├── permissions.py    task and schedule permissions, who-may-change rules
│   ├── hierarchy.py      manager and oversight helpers
│   └── tasks.py          Celery jobs
├── support/              support requests; services.py (routing, transitions)
├── inventory/            categories, items, assignments, maintenance logs
├── notifications/        Notification, PushSubscription, services.py, tasks.py
├── chat/                 encrypted chat: models, services.py, consumers.py (WebSocket), realtime.py
├── emails/               templates, BaseEmailService, EmailLog, signals
├── common/
│   ├── authentication.py cookie JWT auth with origin check, service-key auth
│   ├── permissions.py    has_admin_access, has_global_access, can_manage_user, classes
│   ├── access.py         application access and visibility
│   ├── pagination.py     StandardPagination, page_size(), paginate()
│   ├── params.py         query and body parameter parsing (400 on bad input)
│   ├── exceptions.py     error envelope and extra exception types
│   ├── routers.py        ApiRouter (no trailing slash)
│   ├── viewsets.py       GenericViewSet and the mixins resources use (PATCH-only update)
│   ├── models.py         TimeStampedModel, CreatedAtModel
│   ├── serializers.py    UserSummarySerializer, OptionalUUIDField, OptionalDateField
│   ├── storage.py        S3 helpers and upload verification
│   ├── uploads.py        checked_upload() for views
│   ├── cache.py          ResilientRedisCache
│   ├── network.py        client_ip()
│   ├── csv_export.py     streaming, formula-safe CSV
│   ├── converters.py     isodate path converter
│   └── middleware.py     last activity, admin IP allowlist, CSP
└── <app>/tests/          test_*.py

portal/
├── app/                  page.tsx (sign-in), forgot-password/, reset-password/, (portal)/ (signed-in area)
├── components/           shared UI and modals
├── lib/
│   ├── api-client.ts     axios instance, cookie credentials, refresh on 401
│   ├── api-errors.ts     extractApiErrorMessage()
│   ├── auth.ts           API base URL, sign-in path helpers
│   ├── file-utils.ts     image compression, 5 MB limit
│   └── api/              one module per API area; types.ts (Paginated, UserSummary)
├── public/sw.js          service worker (browser push)
└── e2e/                  Playwright suite (see portal/e2e/README.md)
```

## 3. Backend architecture

### 3.1 Request pipeline

Middleware, in order: CORS, Security, `AdminIPAllowlistMiddleware`
(`/admin/` only), WhiteNoise, sessions, common, CSRF (Django admin only),
auth, `LastActivityMiddleware` (updates `last_activity_at` at most once a
minute), `CSPMiddleware`, messages, clickjacking.

DRF defaults (`REST_FRAMEWORK` in settings):

| Setting | Value |
|---|---|
| Authentication | `common.authentication.CookieJWTAuthentication` |
| Permission | `IsAuthenticated` |
| Parsers | JSON only (form and multipart bodies get 415) |
| Pagination | `common.pagination.StandardPagination` |
| Exception handler | `common.exceptions.custom_exception_handler` |
| Throttles | anon 200/min, user 1000/min; scoped: login 25/min, refresh 200/min, admin 150/min, email 25/h, support 100/min, uploads 100/min, service 120/min |
| `NUM_PROXIES` | `TRUSTED_PROXY_COUNT` |

### 3.2 Client address

`common.network.client_ip()` reads `X-Forwarded-For` from the right, skipping
`TRUSTED_PROXY_COUNT` entries' worth of proxies; entries further left are
caller-supplied and ignored. Used by the admin allowlist, the audit log and
sign-in lockouts; throttles use the same count. Production: Cloudflare then
CapRover nginx, so `TRUSTED_PROXY_COUNT=2`.

### 3.3 Cache

`CACHE_URL` set: `common.cache.ResilientRedisCache` (Django's Redis cache that
treats an unreachable Redis as an empty cache, logs at most once a minute,
1-second socket timeouts). Unset: per-process memory (fine for development,
not for production with several processes). The cache holds sign-in failure
counters and lockouts, rate-limit windows, reset-email counts, summary
re-share limits and the end-of-day job lock. While Redis is down these are
not enforced; `/health/` reports `{"status": "degraded", "cache": "unreachable"}`.

### 3.4 Audit log

`audit.log_audit(action=AuditAction.X, request=..., target_type=..., target_id=..., metadata=...)`.
Every action name is a constant in `audit/actions.py`
(`UPPER_SNAKE`, for example `ADMIN_USER_CREATED`, `INVENTORY_ITEM_ASSIGNED`,
`ORG_MEMBERS_ADDED`). Readable text comes from `audit/messages.py`. The old
`applications.audit*` modules forward to these for one release; import from
`audit` in new code. Share
tokens and passwords are never logged. Failed sign-in and failed reset rows
are deleted after `AUDIT_AUTH_FAILURE_RETENTION_DAYS` (90); nothing else is
ever deleted. The log is read-only everywhere: the API only lists and reads
entries, and Django admin cannot add, change or delete one, superusers
included (`AuditLogAdmin`, 2026-12-10). Deactivate a user rather than delete
them: deleting a user empties `actor_user` on their entries.

### 3.5 Code conventions

- **Views.** A resource is a `GenericViewSet` (from `common.viewsets`) with
  only the mixins it needs, or actions written out. Changes are PATCH
  (`PartialUpdateModelMixin`); no resource accepts PUT (the only PUTs set a
  single value you own, see section 6), and there is no
  `ModelViewSet` or `http_method_names`. Permissions and rate limits that
  differ per action go in `get_permissions()` and `get_throttles()`, keyed on
  `self.action`. Viewsets go on `ApiRouter`, or, where route names or typed
  ids must stay as they are, on explicit paths with `as_view({...})`
  (notifications, applications, audit logs, reports, summaries). Sign-in,
  password, `/me` and `/external/users` stay as `APIView`s: they are not
  resources.
- **Route table.** `common/tests/route_methods.json` lists every route with
  its name and allowed methods; `test_route_methods` fails if one is added,
  removed, renamed or gains or loses a method. After a deliberate change:
  `UPDATE_ROUTE_TABLE=1 python manage.py test common.tests.test_route_methods`,
  and review the diff.
- **Input.** Request bodies are read through serializers, never
  `request.data.get(...)`. `OptionalUUIDField` and `OptionalDateField` treat
  a blank value as absent and give the same messages as `common.params`.
- **Users.** Model fields use `settings.AUTH_USER_MODEL`; other code uses
  `User = get_user_model()` at the top of the module. Never import `User`
  from `django.contrib.auth.models`.
- **Timestamps.** Models inherit `TimeStampedModel` (rows that change:
  `created_at`, `updated_at`) or `CreatedAtModel` (rows written once:
  history, logs, attachments, shares).
- **Choices.** `models.TextChoices` classes. The tuple names used before
  (`STATUS_CHOICES` and so on) remain as aliases of `.choices`. Stored values
  are lowercase, except the applications app and support categories, which
  have always been uppercase.

### 3.6 Data model notes

- Every model has a UUID primary key except Django's `User` (integer).
- Email is unique, case-insensitive (`auth_user_email_lower_uniq`); empty
  emails are allowed more than once.
- Tasks, recurring schedules, daily reports and support requests protect the
  users they reference (`on_delete=PROTECT`); users are deactivated, never
  deleted. Django admin has no delete for users.
- `Department` has responsibility flags: `manages_inventory`,
  `handles_it_support`, `handles_general_support`.
- Summary share tokens are stored as SHA-256 hashes.
- `ServiceApiKey` stores a SHA-256 of the key and a list of `scopes`.

## 4. Authentication and sessions

### 4.1 Sign-in

`POST /auth/login {email, password}`:

1. Locked? `LoginGuard` keys failures on email + client address. Ten
   failures (`LOGIN_MAX_ATTEMPTS`) lock that pair for 15 minutes
   (`LOGIN_LOCKOUT_SECONDS`); 50 failures an hour across all addresses
   (`LOGIN_ACCOUNT_MAX_ATTEMPTS_PER_HOUR`) lock the account. Locked returns
   403 `account_locked` with `Retry-After` and `error.metadata.retry_after`
   (seconds left, which the portal counts down live; `lib/lockout.ts`). The
   try that uses up the last attempt already returns the lockout.
   Signed-in password checks share the same counters
   (`check_signed_in_password`): the chat password step
   (`/chat/account/check-password`, audited as `AUTH_PASSWORD_CHECK_FAILED`)
   and changing the password (`AUTH_PASSWORD_CHANGE_FAILED`). Their wrong
   answers say how many tries are left, and a lock from any of the three
   applies to all of them.
2. Unknown email: a password hash is computed anyway (equal timing), 401
   "Invalid credentials." with `error.metadata.attempts_remaining`. Audit rows
   for unknown emails are limited to one per email and address every 10
   minutes.
3. Wrong password: 401 with `attempts_remaining`.
4. Right password, disabled account: 403 "This account has been disabled…".
   The disabled state is only revealed to someone with the password.
5. Success: tokens are set as cookies; the body is `{"user": {...}}`.

### 4.2 Tokens and cookies

| Cookie | Lifetime | Flags |
|---|---|---|
| `access_token` | 5 minutes | HttpOnly, SameSite=Lax, Secure outside debug |
| `refresh_token` | 12 hours | same |

Tokens are never returned in a response body. Refresh tokens rotate and the
old one is blacklisted. `POST /auth/refresh` also enforces one hour of
inactivity (`last_activity_at`), refuses inactive users, and returns
`{"detail": "Session refreshed."}`. `POST /auth/heartbeat` records activity.

`CookieJWTAuthentication` accepts `Authorization: Bearer` first, then the
cookie. For a cookie-authenticated request that changes something
(not GET/HEAD/OPTIONS), the `Origin` (or `Referer`) must be in
`CORS_ALLOWED_ORIGINS`, otherwise 403 "This request did not come from the
portal." Together with JSON-only bodies this replaces CSRF tokens.

### 4.3 Ending sessions

`accounts.services.revoke_user_sessions(user)` blacklists every outstanding
refresh token. Called on password change (then a new pair is issued for the
current browser), password reset, and deactivation. `POST /auth/logout` needs
no valid access token: it blacklists the refresh token from the body or
cookie, clears cookies and always returns 204. Expired token records are
deleted daily (`accounts.flush_expired_tokens`).

### 4.4 Passwords and links

- New users: created with an unusable password and emailed a set-password
  link (`AccountSetupTokenGenerator`, `ACCOUNT_SETUP_LINK_TIMEOUT`, 72 hours).
- Administrator reset: `PATCH /users/{id} {"send_reset_link": true}` emails a
  link with the same 72-hour lifetime. Administrators cannot set passwords.
- Forgot password: `POST /auth/password-reset {email}` always returns
  "If an account exists for this email, a password reset link has been
  sent." and sends at most `PASSWORD_RESET_EMAILS_PER_HOUR` (3) per account
  per hour. Link lifetime `PASSWORD_RESET_TIMEOUT` (1 hour).
- `GET /auth/password-reset/validate?uid=&token=` and
  `POST /auth/password-reset/confirm {uid, token, new_password}` accept either
  link type. Links are single-use (they stop working once the password
  changes). Django's password validators apply.
- Links use `PORTAL_BASE_URL/reset-password?uid=…&token=…`.

### 4.5 Service API keys

For other systems. `Authorization: Bearer <key>` on `GET /external/users`
only. Keys are created in Django admin or with
`manage.py create_service_api_key`, stored hashed, shown once. A key needs the
endpoint's scope (`users:read`). Custom keys must be at least 32 characters.
`last_used_at` is written at most once a minute. Throttle: 120 requests a
minute.

## 5. Access control

### 5.1 Roles and capabilities

| Capability | How it is decided (`common/permissions.py` and others) |
|---|---|
| Administrator | `has_admin_access`: superuser, or a profile role with code `ADMIN` (production uses superusers) |
| Global access (executive) | `has_global_access`: superuser, or an active role with `has_global_access=True` (ED, MD) |
| Manager | leads a department (`line_manager`), unit (`supervisor`) or team (`team_lead`); `tasks/hierarchy.py` |
| Asset management | member of a department with `manages_inventory=True` (`inventory.permissions.can_manage_inventory`) |
| Credit clients | `clients.permissions`: **manage** = superuser, a member of a unit with `credit_client_access=manage` (Tourism Accounts), or the supervisor of a unit with `supervisor_manages` (Tourism / Operations); **view** = anyone who manages, global access, members of a unit with any `credit_client_access` (Operations, Tourism Internal Control), or the line manager of a department with `manager_views_credit_clients` (Tourism), or the supervisor of a unit with `supervisor_views` (its members get nothing; TOURISM/sales, so the head of Sales views clients, migration `organization/0012`, 2026-12-10); **own clients only** = a salesperson (`people.relationship_managers()`) with no view right reads the clients naming them as relationship manager (2026-12-21; `CanOpenClients`, `CanOpenCashClients`, the viewsets' `get_queryset`; anything else is 404, imports stay closed). `/me` gives them `can_view_clients`, `can_view_cash_clients` and `own_clients_only`. Set in Django admin on the unit or department; migration `organization/0006` set them by the production codes |
| Cash clients | `clients.permissions`: **manage** = anyone who manages credit clients, a member of a unit with `cash_client_access=manage`, or the supervisor of a unit with `supervisor_manages`; **view** = anyone who views credit clients, anyone who manages cash clients, or a member of a unit with any `cash_client_access`; **search** (GET only, to pick one on a request) = viewers and anyone who can submit a service request. Migration `organization/0010` sets `manage` on TRADING/tourism-accounts and TOURISM/operations (every member) and prints "NOT FOUND" if a unit is missing. Migration `organization/0011` gives `credit_client_access` and `manager_views_credit_clients` a database default (audit 2026-12-09 L-4). `/me` returns `can_view_cash_clients` and `can_manage_cash_clients` |
| Service requests | `service_requests.access`: `Audience` rows per service (the portal's Approval setup page, or Django admin) name who **submits**, **views**, is **notified**, gives the **first approval** and the **final approval**, **reviews** the day's transactions, **views reviewed only**, is **Tourism Accounts** (`close_day`: pays out refunds) and **exports** the transactions (only `view_reviewed` is limited to reviewed requests, plus their own, unless another purpose shows more; `close_day` and `export` see every request since 2026-12-21), and (refunds) **recommends** them: members of a unit, a unit's supervisor, a department's line manager, a role, or one person (`kind=person`, migration `0034`, 2026-12-21). A salesperson also sees their own clients' requests (`access.own_clients_condition`: the request, its credit client, its cash client or its refund's cash client names them), with no audience row. A person sees the requests of the services whose audiences name them (`viewable_services`; any other request is 404 everywhere: list, detail, history, evidence, actions, suggestions), plus every request they submitted. Global access sees every service. `/me` returns `request_services` and `submit_services`. Migration `service_requests/0002` set the agreed ticket audiences by the production codes and prints any it could not find; `0029` (2026-12-10, the Sales-to-Operations workflow) adds `notify` for TRADING/tourism-accounts members and the TOURISM/sales supervisor (head of Sales) on every service, so both are told of every submission and see every request; `manage.py check_service_requests_setup` (run after every deploy and audience edit) fails if a service has nobody active to submit, first-approve, final-approve or review (and, for refunds, recommend or pay out), and warns when no unit is set to manage cash clients. `/me` also returns `can_see_review`, `can_review_requests`, `can_export_requests`, `reviewed_tab_only` (Tourism Accounts: the review page is their Reviewed tab, reviewed requests only) and `can_set_up_requests` (superusers) |
| Managing another user | `can_manage_user`: administrators may manage ordinary staff; superusers and executives can only be managed by a superuser |

A deactivated role confers nothing.

### 5.2 Role-gated endpoints

Verified by `api/common/tests/test_rbac_matrix.py` (signed-out requests get
401 everywhere; a service key reaches only `/external/users`).

| What | Staff | Line manager | Asset dept (IT) | Executive | Administrator |
|---|---|---|---|---|---|
| Staff directory, organization tree, list departments/units/teams | yes | yes | yes | yes | yes |
| One user's full record (`GET /users/{id}`), list roles | - | - | - | yes | superuser only |
| Create users, edit users, enable/disable, send reset link | - | - | - | - | yes |
| Create, edit, delete departments/units/teams; move members | - | - | - | - | yes |
| List and open applications (subject to access rules) | yes | yes | yes | yes | yes |
| Create and edit applications, logos, per-person exceptions | - | - | - | - | yes |
| Audit log | - | - | - | yes | yes |
| Organization weekly summary | - | - | - | yes | superuser only |
| Department support queue | - | own departments | if they lead it | - | - |
| View and export assets and maintenance logs | - | - | yes | yes | yes |
| Create, edit, assign, return assets; maintenance logs; categories | - | - | yes | - | yes |
| My assets | yes | yes | yes | yes | yes |

Further rules:
- Nobody changes their own role or disables their own account; the last
  active superuser cannot be disabled.
- Executives can read everything administrative but change nothing.

### 5.3 Record-level visibility

| Records | Who sees them |
|---|---|
| Tasks | Assigner and assignee; managers of either (read, comment, attach); executives (read, comment). Status changes are for the assigner and assignee only. |
| Recurring schedules | Creator (full control); assignee and managers (read). |
| Daily reports | Members of the same department (the All Reports list); a single report page: its author and executives. Entries and comments: the author (current day only) and executives. |
| Weekly summaries | The owner; a colleague it was shared with (personal link); any signed-in user with a valid public link. |
| Support requests | Requester; assigned handler; line manager of the department handling it; the requester's line manager at the time (read only). |
| To-dos, goals, notifications, push subscriptions | The owner only. |
| Applications | Everyone sees applications with `visibility_scope=VISIBLE_TO_ALL`; hidden ones (including deleted) only administrators. `app_url` is null for anyone who cannot open the app. |

Application access (`common/access.py`): global access → yes; an unexpired
per-person exception (allow or deny) wins next; `ALL_AUTHENTICATED` → yes;
otherwise the user's department must be one of the application's
departments. An inactive application cannot be opened.

## 6. API conventions

- Base path `/api/v1`. **No trailing slash** on any route
  (`APPEND_SLASH = False`; a trailing slash is a 404).
- **JSON only** in request bodies.
- **Methods**: `GET` read, `POST` create or action, `PATCH` partial update,
  `DELETE` remove. `PUT` only sets a single value that belongs to the caller,
  replacing it whole: `PUT /me/profile-photo` and
  `PUT /chat/messages/{id}/reaction`. A resource with several fields is
  changed with `PATCH`, never `PUT`.
- **Parameters**: free text is `search`; filters on related records are
  `<name>_id`; several values are comma-separated
  (`?status=pending,in_progress`); leave a filter out for "all" (no `all`
  sentinel). A malformed ID, date, number or choice is a 400 naming the
  parameter.
- **References in bodies** are `<name>_id` (`assigned_to_id`,
  `department_id`, `category_id`, `team_lead_id`, …). In responses, related
  users are nested objects in one shape (`UserSummarySerializer`):
  `{id, username, email, first_name, last_name, full_name, is_active}`.
- **Lists** are paginated:

```json
{"count": 57, "page": 2, "page_size": 20, "total_pages": 3, "results": [ ... ]}
```

  `page` and `page_size` (up to 100) are query parameters. Default sizes:
  20; applications 15; audit logs 30; to-dos 25; support 10;
  notifications 20 (max 50); `reports/all` one day per page (`count` is the
  number of days, plus `current_date` and `total_reports`).
  Not paginated on purpose: organization departments, units and teams,
  inventory categories, `/me/inventory`, task drafts, `/summaries/weeks`,
  `/external/users`.

- **Errors** always use one shape:

```json
{"error": {"type": "validation_error", "message": "Validation failed.", "details": {"field": ["message"]}}}
```

  `type` is one of `validation_error` (400), `authentication_error` (401),
  `authorization_error` (403), `account_locked` (403), `not_found` (404),
  `conflict` (409), `gone` (410), `rate_limited` (429),
  `bad_gateway` (502), `service_unavailable` (503). Extra data is in
  `error.metadata` (for example `attempts_remaining`).

- **Action results**: an action on one record returns that record; bulk
  actions return `{"count": n}`; deletes and revokes return 204;
  message-only actions return `{"detail": "..."}`.
- **Status codes worth knowing**: 409 for a conflict with current state
  (deleting a group that has members, an asset with history, a task changed
  by someone else meanwhile, a duplicate goal); 410 for an expired share link;
  403 when the user may not make a change, 400 when the change itself is
  invalid; an upsert returns 201 when it created and 200 when it updated.

## 7. API reference

All paths are under `/api/v1`. Generated from the URL configuration on
2026-11-17.

### Authentication and current user

| Methods | Path | Notes |
|---|---|---|
| POST | `/auth/login` | `{email, password}` → `{user}`; cookies set |
| POST | `/auth/logout` | always 204 |
| POST | `/auth/refresh` | cookie or `{refresh}` |
| POST | `/auth/heartbeat` | records activity, 204 |
| POST | `/auth/change-password` | `{old_password, new_password}` |
| POST | `/auth/password-reset` | `{email}` |
| GET | `/auth/password-reset/validate` | `?uid=&token=` → `{valid, email}` (masked) |
| POST | `/auth/password-reset/confirm` | `{uid, token, new_password}` |
| GET | `/me` | current user, including `has_global_access`, `is_manager`, `manager_scope`, `can_manage_inventory` |
| GET | `/me/permissions` | `{is_superuser, has_global_access, role_code, department_id}` |
| GET | `/me/recent-applications` | last four opened |
| GET | `/me/inventory` | assets assigned to me |
| POST | `/me/profile-photo/upload-url` | where to upload a new profile photo |
| PUT, DELETE | `/me/profile-photo` | set or replace your profile photo / remove it |

### Users

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/users` | list: `search`, `department_id`, `unit_id`, `team_id`, `unassigned=department\|unit\|team`, `include_inactive=true` (administrators and executives). Create: `{first_name, last_name, email, role_id?, department_id?, unit_id?, team_id?}`; emails a set-password link |
| GET, PATCH | `/users/{user_id}` | PATCH any of `first_name, last_name, email, role_id, department_id, unit_id, team_id, is_active, send_reset_link` |
| GET | `/external/users` | service key only; `?is_active=true\|false\|all`; plain array |

### Organization

| Methods | Path | Notes |
|---|---|---|
| GET | `/organization/hierarchy` | departments → units → teams with leaders and `members_count` |
| GET | `/organization/roles` | |
| GET, POST | `/organization/departments` | `search`; inactive ones only for administrators |
| GET, PATCH, DELETE | `/organization/departments/{pk}` | `line_manager_id` must be a member; DELETE with members → 409 |
| POST | `/organization/departments/{pk}/members` | `{action: "add", user_ids}` |
| GET, POST | `/organization/units` | `department_id` filter |
| GET, PATCH, DELETE | `/organization/units/{pk}` | `supervisor_id` |
| POST | `/organization/units/{pk}/members` | `{action: "add"\|"remove", user_ids}` |
| GET, POST | `/organization/teams` | `unit_id` filter |
| GET, PATCH, DELETE | `/organization/teams/{pk}` | `team_lead_id` |
| POST | `/organization/teams/{pk}/members` | `{action, user_ids}` |

### Applications and audit log

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/applications` | `search`, `department_id` (comma list, executives and administrators), `accessible=true` |
| GET, PATCH, DELETE | `/applications/{application_id}` | DELETE hides and deactivates |
| GET | `/applications/{application_id}/can-access` | |
| POST | `/applications/{application_id}/open` | records the visit, returns `{url}` |
| POST | `/applications/logo-upload-url` | `{slug, file_name, content_type}` |
| GET, POST | `/applications/{application_id}/overrides` | `{user_id, effect: ALLOW\|DENY, reason?, expires_at?}` |
| DELETE | `/applications/{application_id}/overrides/{override_id}` | |
| GET | `/audit-logs` | `action`, `target_type`, `actor_user_id`, `created_from`, `created_to` |
| GET | `/audit-logs/{log_id}` | |

### Tasks, recurring schedules, drafts

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/tasks` | list: `view=assigned\|created\|team`, `status`, `priority` (comma lists). Create: `{title, description?, priority, deadline, assigned_to_id}` or `assigned_to_ids` (up to 50) → `{count, results}` |
| GET | `/tasks/dashboard` | counts and recent tasks |
| GET, PATCH | `/tasks/{pk}` | assignee cannot be changed |
| GET | `/tasks/{pk}/activities` | timeline |
| POST | `/tasks/{pk}/approve` | assigner, task under review |
| POST | `/tasks/{pk}/reject` | assigner; `{reason?, target_status?: in_progress\|pending}` |
| POST | `/tasks/{pk}/comments` | `{comment, attachments?, links?}` |
| POST | `/tasks/{pk}/attachment-upload-url` | `{file_name, content_type, size}` |
| GET, POST | `/recurring-schedules` | create returns `{count, results}` |
| GET, PATCH | `/recurring-schedules/{pk}` | creator only for PATCH |
| POST | `/recurring-schedules/{pk}/pause`, `/resume`, `/end` | creator only |
| GET, POST | `/task-drafts` | up to 50 per user |
| GET, PATCH, DELETE | `/task-drafts/{pk}` | |

### To-dos and goals

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/todos` | `view`, `priority`, `search` |
| GET, PATCH, DELETE | `/todos/{pk}` | |
| POST | `/todos/{pk}/toggle-complete` | |
| POST | `/todos/{pk}/snooze` | `{minutes}` (1 or more; capped at a year) |
| GET | `/todos/stats` | |
| POST | `/todos/clear-completed` | `{count}` |
| GET, POST | `/goals` | `week_start_date` |

### Daily reports

| Methods | Path | Notes |
|---|---|---|
| GET | `/reports/month` | calendar |
| GET, POST | `/reports/day` | the day's report; POST adds an entry (`report_date`, title, comment), creating the day's report on first use; current day only |
| GET | `/reports/all` | department reports, one day per page; `department_id` (executives), `date`, `date_from`, `date_to`, `search` |
| GET | `/reports/daily/{report_id}` | |
| POST | `/reports/daily/{report_id}/send-email` | `{recipients}` (registered active users) |
| POST | `/reports/daily/{report_id}/subreports` | today only |
| GET | `/reports/subreports/{subreport_id}` | |
| POST | `/reports/subreports/{subreport_id}/comments` | today only |

### Weekly summaries

`{week}` is the Monday the week starts on, `YYYY-MM-DD` (anything else is 404).

| Methods | Path | Notes |
|---|---|---|
| GET | `/summaries/weeks` | weeks with a summary |
| GET | `/summaries/weeks/{week}` | |
| GET | `/summaries/weeks/{week}/comparison` | |
| GET | `/summaries/weeks/{week}/history` | `weeks` (1–52, default 4) |
| GET, POST, DELETE | `/summaries/weeks/{week}/share` | status / create (returns `share_link` once, replaces any previous link, expires in 30 days) / revoke |
| GET, POST | `/summaries/weeks/{week}/user-shares` | `{user_id}`; recipient emailed and notified |
| DELETE | `/summaries/weeks/{week}/user-shares/{user_id}` | |
| POST | `/summaries/weeks/{week}/export` | PDF to S3 |
| GET | `/summaries/organization` | `week_start_date`; executives |
| GET | `/summaries/shared/{token}` | expired → 410 |
| GET | `/summaries/{summary_pk}/files` | `view=sent\|received`, `token` |

### Support

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/support/requests` | `status`; create `{title, category: IT_SUPPORT\|OTHER, priority, description}` |
| GET | `/support/requests/department` | queue of departments the caller leads |
| GET | `/support/requests/{pk}` | |
| POST | `/support/requests/{pk}/assign` | `{assigned_to_id}`; department line manager |
| POST | `/support/requests/{pk}/status` | `{status: open\|assigned\|in_progress\|resolved}` |
| POST | `/support/requests/{pk}/resolve` | handler or manager |
| POST | `/support/requests/{pk}/confirm` | requester; closes |
| POST | `/support/requests/{pk}/reopen` | requester |
| POST | `/support/requests/{pk}/comments` | `{body}` |
| POST | `/support/requests/{pk}/attachment-upload-url` | `{file_name, content_type, size}` → `{upload_url, object_key}` |
| POST | `/support/requests/{pk}/attachments` | `{object_key, file_name, content_type, size, comment_id?}` |

### Inventory

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/inventory/categories` | |
| GET, PATCH, DELETE | `/inventory/categories/{pk}` | |
| GET, POST | `/inventory/items` | `search`, `status`, `category_id`, `managing_department_id` |
| GET, PATCH, DELETE | `/inventory/items/{pk}` | DELETE with history → 409 |
| GET | `/inventory/items/stats` | |
| GET | `/inventory/items/export` | CSV |
| POST | `/inventory/items/photo-upload-url` | PNG, JPEG, WebP |
| POST | `/inventory/items/{pk}/assign` | `{assigned_to_id}` or `{assigned_to_department_id}`, `condition_notes?` |
| POST | `/inventory/items/{pk}/return` | `{condition_notes?}` |
| GET, POST | `/inventory/maintenance-logs` | `item_id`, `status`, `category_id`, `search` |
| GET, PATCH, DELETE | `/inventory/maintenance-logs/{pk}` | completed logs are read-only |
| POST | `/inventory/maintenance-logs/attachment-upload-url` | |
| GET | `/inventory/maintenance-logs/export` | CSV |

### Credit clients

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/clients` | `search` (name, TIN, contact, email), `status`, `currency`; POST managers only |
| GET, PATCH | `/clients/{pk}` | no DELETE: set `status` to `inactive`; write `relationship_manager_id`, `referrer_id` (user id or null) |
| GET | `/clients/people` | `kind` (`relationship_manager` or `referrer`), `search`: staff who can be picked; client viewers and anyone involved in a service |
| GET | `/clients/{pk}/history` | every change: who, when, created/edited/imported/request/repayment/reversal, `{field: [old, new]}` |
| GET | `/clients/{pk}/summary` | client viewers: the figures above |
| GET | `/clients/{pk}/transactions` | client viewers: the client's requests they can see (`access.visible_condition`), newest first, paginated, list shape |
| GET, POST | `/clients/{pk}/repayments` | GET client viewers (paginated, newest paid first); POST Tourism Accounts: `amount`, `paid_on`, `note`, `proof` (`{object_key, file_name, content_type, size}`), `check_only` (checks the figures without the proof, returns `{ok: true}`) |
| POST | `/clients/{pk}/repayments/{id}/reverse` | Tourism Accounts: `reason` |
| GET | `/clients/{pk}/repayments/{id}/proof` | client viewers: `{url}`, a short-lived download link |
| GET | `/clients/imports` | confirmed imports with counts |
| GET | `/clients/imports/template` | .xlsx with the expected headers (managers) |
| POST | `/clients/imports/preview` | multipart `file`; checks only, saves nothing (managers) |
| POST | `/clients/imports/confirm` | multipart `file`, `confirmed=true`, `decisions` JSON `{group id: "reject" or row number}`; 409 when errors or decisions are missing |

### Cash clients

The same shapes as credit clients, without the credit fields.

| Methods | Path | Notes |
|---|---|---|
| GET, POST | `/cash-clients` | `search` (name, TIN, contact, email, phone), `status`; GET for anyone who can search, POST managers only |
| GET, PATCH | `/cash-clients/{pk}` | no DELETE: set `status` to `inactive`; write `relationship_manager_id`, `referrer_id` |
| GET | `/cash-clients/{pk}/history` | as for credit clients |
| GET | `/cash-clients/{pk}/summary` | cash client viewers: the cash figures |
| GET | `/cash-clients/{pk}/transactions` | as for credit clients |
| GET | `/cash-clients/imports` | confirmed imports (managers) |
| GET | `/cash-clients/imports/template` | `cash-clients-template.xlsx` (managers) |
| POST | `/cash-clients/imports/preview` | as for credit clients (managers) |
| POST | `/cash-clients/imports/confirm` | as for credit clients (managers) |

### Service requests

| Methods | Path | Notes |
|---|---|---|
| GET | `/service-requests` | `search` (reference, client, title, PNR, any passenger, applicant or guest), `service`, `status`, `payment_type`, `mine`, `awaiting_me`, `to_confirm` (a payment for this user to confirm, 2026-12-21), `relationship_manager_id`, `referrer_id`, `review_status` (awaiting, reviewed, changes_requested), `review_day` (YYYY-MM-DD; the day's transactions, without cancelled, rejected or voided ones). `edit_status` (requested, granted), `payment_status` (not_paid, partially_paid, paid, or unpaid for the first two; `overdue` and `due_today`: unpaid and went through, `pay_by` before or on today, 2026-12-18), `refund_status` (partly_refunded, refunded). Each row has `excess_received` (`{amount, currency}` or null), `edit_status`, `edited_after_review`, `payment_status`, `balance_due` (`{amount, currency}`, negative is the excess) and `pay_by` (YYYY-MM-DD or null) |
| POST | `/service-requests/tickets` | the ticket form; 400 lists every field problem at once; `confirm_zero_revenue` when revenue is 0; `check_only` checks without saving |
| POST | `/service-requests/visas`, `/hotels`, `/other-services` | the same as tickets, with each service's own fields; no discount, always a client |
| POST | `/service-requests/travel-packages` | travellers, travel dates, package name, primary vendor, `components` (each a `kind` with that service's fields and its prices); errors on a component come back under `components.<n>` |
| GET | `/service-requests/{pk}` | includes `allowed` (approve, reject, cancel, void, copy, review, request_change, resubmit, request_edit, decide_edit, request_payment, add_payment, refund, recommend, send_back, pay_out), `refund` (a refund's details and its original) and `refunds` (a transaction's refunds), `edit_reason`, `edit_kind`, `part_payment_reason` and `payments` for the signed-in user, the review mark, note and day |
| POST | `/service-requests/{pk}/approve` | at stage `review` the head of Operations (or their backup) sends it on for approval; at `first`/`final` the approvers; never the submitter. Optional `{comment}` (up to 1,000 characters; 2026-12-18) |
| POST | `/service-requests/{pk}/reject` | `{reason}`; not at stage `review` (409) |
| POST | `/service-requests/{pk}/cancel` | submitter only, `{reason}`, any open status, never once it has been reviewed (`reviewed_at` set, edits included) |
| POST | `/service-requests/{pk}/void` | submitter only, `{reason}`: submitted or approved, on the Lagos day it was submitted, reviewed or not, with no payment confirmed; 409 otherwise |
| POST | `/service-requests/{pk}/request-edit` | submitter, `{reason}`: a transaction awaiting review or reviewed (2026-12-18), with no edit asked for or granted, no changes asked for and no change held for approval |
| POST | `/service-requests/{pk}/request-payment` | always 409 since 2026-12-21: a payment is added without asking |
| POST | `/service-requests/{pk}/confirm-payment` | Tourism Accounts, once reviewed: `{payment, amount}`; `payment` is a later payment's id, null for the one made at submission; `amount` in Naira as shown (409 if it changed) |
| POST | `/service-requests/{pk}/payment-not-received` | the same with a `reason`: the payment no longer counts |
| POST | `/service-requests/{pk}/payments` | submitter, on a reviewed cash transaction that still owes money, with no payment waiting to be confirmed: `{amount, currency, rate, evidence, pay_by}` (`check_only` checks without saving); the amount in Naira or the currency with its own rate; `pay_by` (today or later) is required when something is still owed after it |
| POST | `/service-requests/{pk}/grant-edit` | reviewer, while an edit is asked for |
| POST | `/service-requests/{pk}/decline-edit` | reviewer, `{reason}`, while an edit or a payment is asked for |
| POST | `/service-requests/{pk}/comments` | anyone who can see it, `{text, urgent?}` (1 to 2,000 characters, trimmed; `urgent` optional, default false: also emailed), any status; 201 with the `commented` event (events carry `urgent`) |
| POST | `/service-requests/{pk}/review` | reviewer: marks it reviewed (awaiting review) |
| POST | `/service-requests/{pk}/request-change` | reviewer, `{reason}`: awaiting review only (a reviewed one changes through an edit after review) |
| POST | `/service-requests/{pk}/resubmit` | submitter, after changes were asked for, it was sent back, or an edit was granted: the whole service form again (`check_only` checks); service, cash or credit and the credit client cannot change |
| POST | `/service-requests/refunds` | Operations: the refund form (`original_id`, `payee_name`, `payment_purpose`, `vendor_refund` and `service_charge` (required), `amount` (optional, must equal vendor refund - service charge), `reason`, `client_approval` (must be true), `client_approval_files` (1 to 5, required), `method`, `bank_name`, `account_number`, `account_name`, `evidence`/`evidence_files` (payment evidence, required for cash only), `client_token`; `cancellation_charge` is accepted and ignored); `check_only` checks without saving |
| GET | `/service-requests/{pk}/refund-info` | Operations: what a refund of the transaction starts from (paid, refunded, refundable, `refusal`, the client's balance); `editing` (a refund's id) leaves that refund's own amount out |
| POST | `/service-requests/{pk}/recommend` | Internal Control, `{note}` (required): recommends the refund to the ED |
| POST | `/service-requests/{pk}/send-back` | `{reason}`: back to the submitter for changes. Internal Control at a refund's `recommend` stage; since 2026-12-18 also the head of Operations at `review` and the approvers at `first`/`final` (a held change is dropped instead) |
| POST | `/service-requests/{pk}/pay-out` | Tourism Accounts, `{evidence}` (`check_only` checks): an approved refund transfer is paid out |
| GET | `/service-requests/review-days` | days with transactions, newest first, with counts and `can_review_all`; `day` for one |
| POST | `/service-requests/review-days/{day}/review` | `{count}`: marks the day's awaiting transactions (of the reviewer's services) reviewed; 409 if the count has changed |
| GET | `/service-requests/export` | exporters: `start`, optional `end` (YYYY-MM-DD, at most a year (366 days), not after today), or `all_time=true` (from `export.all_time_start()`, the first day with data, to today; no limit; 2026-12-18); an .xlsx of the reviewed transactions of their export services; `scope=all` (2026-12-21): every request submitted in the days, any status; audit-logged |
| GET | `/service-requests/export/choices` | the sheets and fields; `scope=all` adds "Waiting for". `POST /service-requests/export/custom` takes `scope` too |
| GET | `/service-requests/setup` | superusers: `services` (each with `stages`: `purpose`, `label`, `required`, `can_add`, `groups` with their `people`), `backups` and `options` (units, departments, roles, backup units) |
| POST | `/service-requests/setup/groups` | superusers: `services` (list), `purpose`, `kind` and its `unit_id`, `department_id`, `role_id` or `person_id`; 201 with the whole setup, 409 when already there |
| DELETE | `/service-requests/setup/groups/{id}` | superusers: `every_service=true` removes the same group from the stage of every service; 409 if a required stage would have nobody |
| PATCH | `/service-requests/setup/groups/{id}` | superusers (2026-12-22): `is_main` (bool, required), `every_service` (bool); ticks the group as a main one of its stage (review, first approval, recommend, final approval only, else 409); audit `SERVICE_REQUESTS_STAGE_GROUP_MAIN_SET`. The setup's groups carry `is_main`, its stages `can_mark_main` |
| POST, DELETE | `/service-requests/setup/backups`, `/setup/backups/{id}` | superusers: `unit_id` (its supervisor must review requests), `person_id` |
| PATCH | `/service-requests/setup/units/{id}`, `/setup/departments/{id}`, `/setup/roles/{id}` | superusers: units take `credit_client_access`, `cash_client_access` and `provides_relationship_managers`, departments `manager_views_credit_clients`, roles `has_global_access`; answers with the whole setup; 409 if nobody would be left to manage credit clients |
| POST, PATCH, DELETE | `/service-requests/setup/email-groups`, `/setup/email-groups/{id}` | superusers: `name`, `address`, `unit_id`, `every_request` (accepted, no longer used since 2026-12-22); one active address per unit; DELETE switches it off, and adding the address again reuses the record |
| GET | `/service-requests/{pk}/history` | paginated events |
| GET | `/service-requests/{pk}/evidence` | `{url}`: short-lived link to the payment evidence; `payment` (id) for a later payment's, `payout=true` for a refund's proof of payout, `approval=true` for a refund's client approval document; `file` (1 to 5, default 1) for one of several files |
| GET | `/service-requests/awaiting-count` | `count`: requests waiting for the user's approval; `payments`: transactions with a payment they confirm |
| POST | `/service-requests/evidence-upload-url` | submitters; `{file_name, content_type, size}`; images and PDF, 5 MB |

| GET | `/service-requests/suggestions` | `service`, `field` (airline, vendor, country, visa_type, hotel_name, location, service_type, provider), `search`; earlier values, most used first |

### Notifications

| Methods | Path | Notes |
|---|---|---|
| GET | `/notifications` | paginated |
| GET | `/notifications/unread-count` | |
| POST | `/notifications/{notification_id}/read` | |
| DELETE | `/notifications/{notification_id}` | |
| POST | `/notifications/read-all` | `{count}` |
| DELETE | `/notifications/clear-all` | `{count}` |
| GET | `/notifications/push-public-key` | |
| GET, POST | `/notifications/subscriptions` | POST upsert: 201 new, 200 existing |
| DELETE | `/notifications/subscriptions/{subscription_id}` | |

### Chat

End-to-end encrypted; every encrypted value is base64 text the server cannot
open. Full design: `docs/CHAT_SPEC.md`.

| Methods | Path | Notes |
|---|---|---|
| GET, POST, PATCH | `/chat/account` | own key: status; first setup (409 if set up); replace the PIN and/or recovery copy |
| POST | `/chat/account/check-password` | 204 if it is the user's portal password, else 400 with tries left; shares the sign-in lockout (403 `account_locked`) |
| POST | `/chat/account/reset/code` | email an 8-character reset code (15 minutes, one per minute, five tries) |
| POST | `/chat/account/reset/code/check` | check the reset code before the new PIN is chosen |
| POST | `/chat/account/reset` | start over with a new key pair (needs the emailed `code`); adds a "reset" system message to each conversation |
| POST | `/chat/session-secrets` | `{id, secret}` that seals this browser's copy of the unlocked key (12 h) |
| GET, DELETE | `/chat/session-secrets/{id}` | 404 when gone (unlock again) |
| POST | `/chat/ws-ticket` | single-use WebSocket ticket, 30 s |
| GET | `/chat/people?search=` | active users with `chat_ready`, public key, online |
| POST | `/chat/people/{user_id}/invite` | invite someone without chat: opens the waiting conversation (returned) with an "invitation sent" note, notifies and emails them; again = a reminder, once per pair per 24 h |
| GET | `/chat/unread-count` | sidebar badge |
| POST | `/chat/link-preview` | title, description and thumbnail for a link being written (public addresses only; nothing stored) |
| POST | `/chat/groups` | create a group (browser-made id, encrypted details, keys for members with chat; others pending) |
| PATCH | `/chat/conversations/{id}/info` | admins change the encrypted group name, description or photo |
| GET, POST | `/chat/conversations/{id}/photo` | group photo download link / upload link |
| POST | `/chat/conversations/{id}/members` | admins add people with a new key version |
| PATCH, DELETE | `/chat/conversations/{id}/members/{user_id}` | make admin (admins) or not (owner); remove members (admins) or admins (owner); the owner cannot be removed; leave (yourself) |
| POST | `/chat/conversations/{id}/owner` | the owner hands the group over |
| GET, POST | `/chat/conversations` | list one page (`limit`, default 30; `before` cursor; returns `has_more`, `next`, `unread_total`); start a direct chat with wrapped keys (200 if it exists) |
| GET, PATCH | `/chat/conversations/{id}` | one conversation; `muted_until`, `archived` |
| GET, POST | `/chat/conversations/{id}/keys` | own wrapped keys; add the next key version (409 if not next) |
| GET, POST | `/chat/conversations/{id}/messages` | `before_seq`, `after_seq`, `limit` (≤100); send (idempotent on the client's message id) |
| POST | `/chat/conversations/{id}/read` | `{seq}`, only moves forward |
| POST | `/chat/conversations/{id}/attachments` | reserve an encrypted upload, returns presigned PUT URLs |
| PATCH, DELETE | `/chat/messages/{id}` | edit (sender, 30 min, `revision` = current + 1); `?scope=everyone` (sender, 30 min) or `?scope=me` |
| POST | `/chat/conversations/{id}/attachments/forward` | copy an encrypted file from another of your chats into this one, for forwarding |
| PUT, DELETE | `/chat/messages/{id}/reaction` | set or replace your reaction (encrypted emoji, newest key version) / remove it |
| GET | `/chat/attachments/{id}/download?part=file\|thumb` | presigned GET for the encrypted bytes |

Errors with their own type: `key_outdated` (409: refresh keys, make a new
version, resend) and `chat_not_set_up` (403). Non-participants get 404.

WebSocket (realtime app): `wss://<realtime host>/ws/chat/?ticket=…`. Origin
must be in `CORS_ALLOWED_ORIGINS`; close codes 4001 (ticket or account) and
4003 (origin). Events are listed in `docs/CHAT_SPEC.md` 4.3.

Outside `/api/v1`: `GET /health/` (200 `ok`, 200 `degraded` when the cache is
unreachable, 503 when the database is) and `/admin/` (Django admin, IP
allowlist).

## 8. Domain rules

### 8.1 Users and organization

- `PATCH /users/{id}` is a true partial update. Team must sit in the unit,
  unit in the department (`StaffProfile.clean`).
- Someone who leaves a team, unit or department stops leading it
  (`organization.services`). Removing members only affects actual members.
- A leader must be a member of the group they lead.
- Organization changes are audited (`ORG_GROUP_*`, `ORG_MEMBERS_*`,
  `ORG_LEADER_CHANGED`).

### 8.2 Tasks

- Status flow: `pending → in_progress → under_review → completed`. The
  assignee moves work forward (cannot go back to pending once started, cannot
  complete). The assigner edits details and approves (`completed`) or rejects
  (back to `in_progress` or `pending`) work under review. Completed tasks are
  locked.
- Who may make a change is checked first (403,
  `tasks.permissions.require_may_change_task`); then whether the transition is
  valid (400, serializer).
- Updates lock the task row; a status changed by someone else meanwhile is a
  409.
- The assignee cannot be changed after creation. A deadline is required and
  cannot be in the past. Tasks cannot be deleted.
- Comments: 1–500 characters, up to 10 attachments (keys must belong to the
  task) and 10 links.
- Only active users can be assigned. Up to 50 assignees per request; one task
  each.

### 8.3 Recurring schedules

- Daily or weekly, interval 1–365, up to 24 run times a day, deadline offset
  up to a year, own time zone per schedule.
- The creator edits, pauses, resumes and ends; the assignee cannot be changed;
  the start cannot change once started; ending is permanent.
- The generator (every minute) skips paused schedules (re-checked under the
  row lock) and, after downtime, creates only the latest missed run
  (`RECURRING_MAX_CATCH_UP_RUNS`).

### 8.4 Daily reports and summaries

- One report per person per day, created on the first entry; entries and
  comments only on the current day (Lagos time).
- Emails: the first entry of the day emails the author's direct manager (team
  lead, then supervisor, then line manager). At 17:05 Lagos time on weekdays,
  `send_eod_daily_reports` emails each of today's reports to its author and to
  that manager. Only reports with at least one entry, by active accounts, are
  sent; no manager means only the author's copy. One template
  (`emails/reports/daily_report_forward.html`) serves the forward, manager and
  author versions through `email_kind`.
- Weekly summaries are generated Mondays at 00:00 for the week just ended,
  compared at 00:15, cached for the organization view at 00:30 and emailed at
  08:00 (active users only). Calculation: `calculate_user_weekly_summary` in
  `tasks/services/summaries.py`.
  - Own work: tasks assigned to the person (self-assigned included). The
    completion rate is tasks completed that week divided by tasks on their
    list that week (`tasks_open_during_week`: created by Sunday and not
    completed before Monday), so it never exceeds 100%.
  - Delegated work (`calculate_delegated_work`, `delegated_*` fields): tasks
    the person assigned to someone else. Reviews come from task history
    (`status_change` from `under_review`, by the person); review time is from
    the latest submission to that decision. "Waiting for review" and
    "overdue" are as at Sunday night, rebuilt from history, so past weeks can
    be recalculated.
  - `lead_section` is `delegated` when delegated volume (tasks open plus
    reviews) exceeds the person's own open tasks; the email and the summary
    page show that section first. `has_own_work` and `has_delegated_work`
    hide empty sections.
  - Comparisons add `delta_delegated_*` only when both weeks have the
    figures; the trend follows the leading section.
  - After changing the calculation, run
    `manage.py recalculate_weekly_summaries --weeks 4` (no emails).
- Public share links: one per summary at a time, 30 days
  (`SUMMARY_SHARE_LINK_DAYS`), only the hash stored. Sharing with a
  colleague: active users only, not yourself; re-sharing within 10 minutes
  sends nothing new.

### 8.5 Support

- Routing: `IT_SUPPORT` to the department with `handles_it_support`, others to
  the one with `handles_general_support`.
- The requester's line manager is recorded on the request at creation.
- Handlers and managers can set `open`, `assigned`, `in_progress`,
  `resolved`; only the requester's confirmation (or the daily job, seven days
  after resolution, `SUPPORT_AUTO_CLOSE_DAYS`) closes a request. Reopening
  clears the assignment.
- Requests cannot be edited or deleted directly.

### 8.6 Inventory

- Status: `available`, `assigned`, `maintenance`, `retired`, `unaccounted`
  (reason required).
- Assign to a person or a department, not both; assigning or returning locks
  the item row. Only active people can receive assets.
- Opening a maintenance log moves the item to maintenance (not allowed for
  retired or unaccounted items); completing the last open log returns it to
  `assigned` (person or department) or `available`. Completed logs are
  read-only. At most five attachments per log.
- An item with assignment or maintenance history cannot be deleted (409).
- Exports stream and are formula-safe.

### 8.6a Credit clients

- The portal shows them under Service Requests (`/service-requests/clients`),
  the one sidebar section for the whole service request feature; requests and
  approvals will be further tabs there.
- Fields: name (unique, ignoring case), TIN (optional since 2026-12-07; when
  given, unique and 8 to 15 digits, optional `-` and 4 digits; spaces
  removed; stored as `''` when blank), relationship manager and referrer
  (optional, see below), contact person, phone (7 to 15 digits) and
  email (all three required), address (required since 2026-12-18: the form
  and the import refuse a credit client without one, and an edit of an older
  client without one is refused until it is added; cash clients keep it
  optional), credit limit (> 0, 2 decimals), credit days (whole, 0 to
  3650), credit utilization (>= 0), currency (NGN, USD, AED, GBP, EUR), status
  (active/inactive), notes. The rules live in `clients/validation.py` and are
  shared by the form and the import.
- Relationship manager and referrer (`clients/people.py`), both optional user
  links. A relationship manager is an active member or the supervisor of a
  unit with "Provides relationship managers" ticked in Django admin
  (`Unit.provides_relationship_managers`; migration `organization/0008` ticks
  TOURISM/sales and prints "NOT FOUND" if it is missing). A referrer is any
  active member of staff. The history records them by email.
- Available balance is never stored: credit limit minus credit utilization. It
  may be negative (utilization above the limit), which later makes requests
  need approval. Repayments lower it (see Repayments below).
- Import (`clients/importer.py`): .xlsx (first sheet) or UTF-8 .csv, at most
  5 MB, 5000 rows. An .xlsx is refused before it is read if it unpacks to
  more than 50 MB or 500 entries; only the first 101 columns are read. Headers match ignoring case, extra spaces, underscores and
  hyphens. In order: (1) a missing required column (Name, Contact
  Person, Phone, Email, Credit Limit, Credit Days) or a repeated column rejects the file
  (TIN, Relationship Manager and Referrer are optional; the two people are
  given by email and must be allowed for that role); (2) any field error
  rejects it, listed by row and column; (3) only then the review: unrecognised
  columns (not imported), missing Status/Currency/Credit Utilization (new
  clients get Active/NGN/0, updated clients keep theirs), an Available Balance
  column (ignored), clients over their limit, and duplicates. Rows sharing a
  name or TIN with each other or with an existing client form one group (a
  blank TIN matches nothing, so clients without one match by name only); the
  uploader picks one row to import (or update the existing client with), or
  rejects the group. A row matching two different existing clients is an
  error. Confirming re-checks the same file and saves everything or nothing.
  The review also lists existing clients whose credit utilization the file
  replaces (current and new figure, open requests). The preview returns a
  `fingerprint` of its duplicate groups and matched clients (with their
  `updated_at`); confirm must send it back and is refused (409) if a matched
  client changed or a client was added since. Matched clients are locked
  while the import saves.
- Editing (`PATCH /clients/<id>`) locks the client and saves only the fields
  sent. The form sends the `updated_at` it loaded: a change to the credit
  utilization, limit or currency from a form older than the client's last
  change is refused (409); `updated_at` is required when the utilization is
  set.
- The currency cannot change (form or import) while the client has open
  requests, and a change must restate the credit utilization unless it is 0
  (`CreditClient.currency_change_problem`).
- Every create, edit and import is in the client's history and the audit log
  (`CREDIT_CLIENT_CREATED`, `CREDIT_CLIENT_UPDATED`, `CREDIT_CLIENTS_IMPORTED`).
- Notices (2026-12-18, `clients/notify.py`): creating, editing or importing a
  credit or cash client tells `notify.told()` (Internal Control: the refund
  `recommend` audience; Tourism Accounts: `review.accounts()`; active users
  whose role has global access: the ED and MD; since 2026-12-22 also the head
  of Operations: `review.main_reviewers()`, not their backup; the head of Sales:
  supervisors of `provides_relationship_managers` units; and the line manager
  of the head of Operations' department) in the portal, by push and by
  email, after the commit, never the actor. Adding or editing one client also
  tells its relationship manager and referrer (`told(client)`; an edit that
  changes them tells the old ones too, `previous`); an import does not. Email goes through
  `service_requests.mailing`, so group members get the group address. An
  edit lists `Field: old → new` (labels from `importer.HEADER_LABELS`); an
  edit that changes nothing tells nobody; an import sends one summary
  (added and updated names). Utilization moved by requests or repayments is
  not an edit. Notification types `client_created`, `client_updated`,
  `clients_imported`, `client_repayment` (migration `notifications/0013`).
- Repayments (2026-12-18, `CreditClientRepayment`, `clients/repayments.py`,
  migration `clients/0005`): Tourism Accounts (`access.can_pay_out`; `/me`
  `can_record_repayments`; whoever is named there can also view credit and
  cash clients) records an amount (> 0, at most the current
  utilization, in the client's currency), `paid_on` (not in the future), a
  required proof (uploaded with `POST /service-requests/evidence-upload-url`,
  checked by `check_new_proof`; a file is proof of one repayment or request
  only, unique `proof_key`) and an optional note. Saving locks the client,
  lowers the utilization, stores the utilization before and after, adds a
  `repayment` history entry and `CREDIT_CLIENT_REPAYMENT_RECORDED`, and
  notifies `told(client)`: the group above plus the client's relationship
  manager and referrer.
  Repayments are never edited or deleted: `reverse` (with a reason) adds the
  amount back, marks it reversed (`reversed_at/by`, `reversal_reason`), adds
  a `reversal` history entry and `CREDIT_CLIENT_REPAYMENT_REVERSED`, and
  notifies the same people. A repayment cannot be reversed twice (409) or
  after the client's currency changed.
- Figures (`repayments.summary`): all time, transactions that went through
  (`THROUGH_STATUSES`), sold, revenue, waiting for approval, cancelled /
  voided / rejected, last transaction; credit adds currency, charged
  (`requested_amount`), repayments count and total (not reversed) and credit
  notes (refunds with `credit_restored`); cash adds received, owed and unpaid
  transactions (`service_requests.payments`).

### 8.6c Cash clients

- Added 2026-12-09 (`CashClient`, `CashClientChange`, `CashClientImport`;
  migration `clients/0004_cash_clients`; `Unit.cash_client_access`,
  migrations `organization/0009` and `0010`). The portal shows them at
  `/service-requests/clients/cash`, with a Credit/Cash switch for whoever
  sees both lists.
- Fields: the credit client's without credit limit, credit days, credit
  utilization and currency. Only the name is required. Name is unique among
  cash clients ignoring case (`cash_client_name_unique_ci`); TIN, when given,
  is unique among cash clients (`cash_client_tin_unique`). The same company
  can be both a credit and a cash client. Contact person, phone and email are
  optional but checked by the credit client rules when given
  (`validation.CASH_CLEANERS`).
- Import: the same importer with `importer.CASH` (`importer.Kind`): only
  Name is a required column; there are no currency, utilization or
  over-limit notices; duplicates match cash clients only.
- History and audit as for credit clients (`CASH_CLIENT_CREATED`,
  `CASH_CLIENT_UPDATED`, `CASH_CLIENTS_IMPORTED`).
- On a request: `ServiceRequest.cash_client` (nullable, PROTECT; migration
  `service_requests/0025_cash_client`). The form takes an optional
  `cash_client_id` on a cash request for a client (not an affiliate; ignored
  on credit). It must exist and be active; its name becomes the request's
  `client_name`. Without it the typed name is used, as before. The
  relationship manager and referrer are what the form sends (the portal
  fills them from the client, and they can be changed). The detail returns
  `cash_client` (`{id, name, status}` or null); the audit metadata has
  `cash_client_id`. The export's request sheets and Transactions have a
  "Cash client on file" column (Yes/No on cash requests, blank on credit),
  and Client TIN falls back to the cash client's TIN.

### 8.6b Service requests

- Replaces the emailed approval templates. Built: ticket and affiliate ticket
  (one form, `party_type`), visa (`VSA-`), hotel booking (`HTL-`) and other
  service (`SVC-`). Each has exactly the fields of its Excel template
  (`VisaDetails`, `HotelDetails`, `OtherServiceDetails`); the last three have
  no discount section and no affiliate version, and work like tickets in every
  other way. Hotels also have an optional room type. Refunds (`RFD-`) and
  part payments are described below.
- Travel package (`PKG-`): its own fields (travellers, travel dates, package
  name, primary vendor; `PackageDetails`) and any number of components
  (`PackageComponent`: a flight, hotel, visa or other service), each checked
  by the same field rules as the standalone service (`*Fields` classes in
  `validation.py`) with its own selling and cost price. The package's prices
  are the components' sums; the revenue rules apply to the total only. One
  pricing currency for the whole package (set once, with its rate): every
  component's prices are typed in it, and a credit client billed in it is
  charged the total. Each flight's discount may be in its own currency.
  In the portal, components are filled in from the package (travellers,
  dates, primary vendor) until those fields are changed by hand.
- Per-person prices (2026-12-09; migration `service_requests/0021`). Every
  service is priced per person: passengers, applicants, guests, and for other
  services the new optional `beneficiaries` list ("People" in the portal;
  `OtherServiceDetails.beneficiaries`). The form sends `participant_prices`,
  one object per name in order, with the fields a whole booking had
  (`selling_price`, `cost_price`, or for a ticket's discount `published_fare`,
  `net_commission`, `commission_given`), each checked by the same rules
  (`check_people_prices` in `validation.py`). The request's `selling_price`,
  `cost_price`, `revenue`, discount amounts and their `foreign_*` amounts are
  the sums, so credit, payments, review, refunds and exports are unchanged.
  The saved `participant_prices` JSON (on `ServiceRequest` and
  `PackageComponent`) holds each person's Naira and typed amounts as text.
  Each person's Naira amount is rounded to the kobo and the Naira total is
  their sum, so it can differ by a few kobo from (foreign total × rate); the
  credit charge uses the typed foreign total, so balances are unaffected.
  Negative revenue is refused per person; zero is confirmed once
  (`confirm_zero_revenue`), the message naming the people. Package
  components send their own `participant_prices`. Since 2026-12-21 no component,
  nor person in one, is priced at a loss (error on its `selling_price`); zero is
  confirmed on the package total. Backward compatible: a form without
  `participant_prices` is priced as a whole as before, and its
  `participant_prices` is null (also on every request made before). The
  portal always sends it. Errors come back as
  `participant_prices: {"<n>": {"<field>": [...]}}` (nested under the
  component for packages). The export has a People sheet (one row per
  person), and the change history and emails list each person's prices.
- PNRs are held in `PnrClaim` (one row per PNR, for a ticket or a package
  flight), so no two live requests share one; cancelling or rejecting frees it.
- After `migrate` on a deploy, run `python manage.py check_service_requests_setup`
  (`--people` lists names). It exits with an error if any service has nobody
  active who can submit, give the first approval, give the final approval,
  review the day's transactions, or (refunds) recommend or pay them out,
  or no unit can manage credit clients, and warns about audiences naming an
  inactive unit, department or role, or a unit or department with nobody in
  charge. Fix gaps on the Approval setup page or in Django admin; no redeploy is needed.
- Each service has its own `Audience` rows; migration `service_requests/0004`
  copied the ticket audiences to the three new services.
- A request starts with **cash or credit**. Cash: a cash client picked from the
  list or a name typed, the amount paid and payment evidence (image or PDF,
  5 MB). Less than the selling price is a part payment (below), which needs a
  reason and both approvals. Credit: an active credit client is chosen; no
  evidence.
- Pricing (`service_requests/validation.py`): revenue = selling − cost, never
  typed; negative is refused, zero must be confirmed. The optional discount
  section (required for affiliates) sets cost = published fare − net
  commission and balance commission = net commission − commission given
  (`ticket_costs`; changed from "− commission given" after the team review of
  2026-12-07, for new requests only; the portal's `costFromDiscount` in
  `wizard/model.ts` must match). It applies to tickets, affiliate tickets and
  package flights. Errors when commission given
  > net commission or net commission > published fare.
- Relationship manager and referrer (`ServiceRequest.relationship_manager`,
  `.referrer`, both optional): a cash request takes the ones picked on the
  form (`relationship_manager_id`, `referrer_id`, the same rules as on
  clients); a credit request copies its client's when it is saved, under the
  client lock, ignoring anything the form sent. The copy does not follow
  later changes to the client. Both are on the request page, in the audit
  metadata, and filter the requests list.
- Currencies (team review of 2026-12-07; `validation.py`, migration
  `service_requests/0014`). Three sections each have a currency ("" for
  Naira) and a rate typed on the transaction: the ticket discount
  (`discount_currency`, `discount_rate`), the pricing (`pricing_currency`,
  `pricing_rate`) and the cash payment (`payment_currency`, `payment_rate`).
  The form sends each section's amounts in its currency; the API saves the
  Naira amounts (amount × rate, rounded half to even) in the usual fields and
  the typed ones in `foreign_*` fields, so review, totals and exports stay in
  Naira. Rules:
  - one currency has one rate on a transaction (a second section in the same
    currency must use the same rate; the portal locks it);
  - the discount's cost becomes the cost price in the pricing currency: the
    same amount in the same currency, otherwise cost × discount rate ÷
    pricing rate (`between`; the portal's `between` in `wizard/model.ts`
    must match);
  - revenue is checked in the pricing currency and in Naira (negative in
    either is refused, zero in either must be confirmed);
  - a credit client is always priced in its own currency (Naira clients in
    Naira), and its balance is charged the selling price as typed;
  - amount received ≥ selling price: as typed when the payment and the pricing
    share a currency, otherwise in Naira.
  In the portal the pricing currency follows the discount's until it is set
  by hand. In the database the old `foreign_currency`, `exchange_rate` and
  `foreign_amount` columns hold the pricing currency, rate and selling price
  (renamed in the model only). Currencies: NGN, USD, AED, GBP, EUR.
- Payment evidence is uploaded only when the request is submitted: the portal
  first sends the form with `check_only` (the file described, no key), then
  uploads the file to `SERVICE_REQUEST_EVIDENCE_S3_PREFIX/<user id>/`
  (`development/service-request-evidence` locally), then saves the request.
  A form with mistakes or one that is abandoned leaves nothing in storage.
  One evidence file belongs to at most one live request (a database
  constraint; cancelled, rejected and voided requests give it up). A copy of the
  user's own closed request reuses its file with the size and type recorded
  then.
- Several proof files (2026-12-09; migration `service_requests/0022`). Every
  upload (a request's payment evidence, a refund's client approval document, a
  later payment's proof, a refund's payout proof) takes up to 5 images or
  PDFs of 5 MB each. Forms may send `evidence_files` (1 to 5 `Evidence`
  objects) instead of `evidence`; the first is kept in the owner's own
  columns (`evidence_*`, `payout_*`, so `evidence` and `payout_name` stay the
  first file), the others in `EvidenceFile` (kind, position 2 to 5). A form
  sending only `evidence` works as before; on a change it leaves the other
  files as they are. Responses add `evidence_files` (request, later payment)
  and `payout_files` (refund). Each file is checked as before; a problem
  names its file, and the same file twice is refused. A file is proof in one
  place only (checked in code for files 2 to 5). History, emails and exports
  list every file name. In the portal: `EvidenceDrop` and the `ProofFile`
  helpers in `lib/api/service-requests.ts` (upload on submit, one by one,
  each kept so a retry does not upload it again).
- PNR: 5 to 8 letters and digits, unique among requests that are not cancelled,
  rejected or voided (`TicketDetails.active_pnr`). Route: `LOS-ABV` style codes.
- Several flights (2026-12-21, migration `0037`, `service_requests/flights.py`):
  a ticket, or a package's flight, may send `flights` (2 to 10 `{route, date}`
  in date order) instead of `route`, `departure_date` and `return_date`.
  Problems come back per flight (`flights: {"1": {"date": [...]}}`).
  `TicketDetails.flights` (or the component's details) keeps them, null
  otherwise. The other three are worked out from them: connecting flights are
  joined into one route, a gap starts again after a comma
  (`LOS-DXB-LHR, CDG-LOS`), and the return date is the last flight's only
  when it lands where the first left. The export has a "Flights" column,
  empty for other tickets. In the portal: `lib/flights.ts` and
  `wizard/trip-fields.tsx`. The form's Return needs a return date; the API
  still accepts a ticket without one, as before.
- Credit: the client row is locked; within the balance the request is
  **Submitted** and the utilization rises at once. Over it, **Pending
  approval**: first stage (any first-stage approver), then the final stage
  (ED); the utilization rises on the final approval. Nobody approves their own
  request. A rejection (with reason) closes it and frees the PNR; the balance
  does not change. Credit only moves in the currency the request was made in
  (`requested_currency`); if the client's currency differs, approving or
  cancelling is refused (409). Submitting re-checks under the lock that the
  client is still active and in the same currency. A give-back larger than the
  utilization stops at 0 and the client's history notes the shortfall.
- Audit entries for submit, approve, reject, cancel and resubmit record the
  service, payment type, client, prices, the requested amount and currency
  (credit) and, when the action moved it, the client's utilization before and
  after.
- Foreign prices are typed in their currency with a rate; the Naira figures are
  worked out from the rate. The wizard and the payment dialog warn (do not
  block) when a rate is more than 25% from the last rate used for that
  currency (`rateWarning`, `RATE_WARNING_SPREAD` in
  `portal/lib/api/service-requests.ts`). `GET /service-requests/last-rates`
  (anyone who submits) returns `{"rates": {currency: {rate, at}}}`: the
  latest pricing or payment rate on a transaction not cancelled, rejected or
  voided, or on a later payment (`services.last_rates`; audit 2026-12-09 I-2).
- The form sends a `client_token` (one UUID per form, the same on every
  attempt). If this user already has a request with that token, the endpoint
  returns it (200) instead of checking or creating another, so a retry after
  a lost response never charges twice. Unique per (submitter, token).
  A change (`resubmit`, ticket and refund forms) and a later payment
  (`payments`) take the same optional `client_token`: a retry with the token
  of the last change saved (`ServiceRequest.change_token`) or of a payment
  already added (`RequestPayment.client_token`) returns the request as it is
  (`{"ok": true}` for `check_only`), unless a new change or payment is open,
  which the same form may then make (migration `0028`; audit 2026-12-09 L-7).
- Approve and reject answer 409 when the request moved on (decided already, or
  past the stage this user decides: a double click, or another approver was
  first) and 403 only for who the user is (their own request, or not an
  approver at this stage) (audit 2026-12-09 L-6).
- A change keeps the request's own credit or cash client even if it was made
  inactive since; a new request on an inactive client is refused (audit
  2026-12-09 L-9).
- Statuses: Submitted, Pending approval, Approved, Rejected, Cancelled, Voided
  (`ServiceRequest.CLOSED_STATUSES` are the last three).
  Submitting is the end of the request: there is no completion step (removed
  at the team review of 2026-12-07; migration `0011` made completed requests
  submitted). Only the submitter cancels (reason required, any open status,
  never once it has been reviewed, even after an edit; a credit request's amount goes
  back). A cancelled, rejected or voided request can be copied into a new one
  (`created_from`), evidence included.
- **Void** (team review of 2026-12-07; separate from Cancel): the submitter
  undoes a transaction that went through (submitted or approved), any service,
  only on the Lagos day it was **submitted** (`created_at`, not the approval
  day), reviewed or not, but not once Tourism Accounts confirmed a payment on
  it (`services.can_void`, 2026-12-21; use a refund). A
  reason is required. It frees the PNR and evidence, gives a credit amount
  back (client history note "… voided"), leaves the day's review and its
  totals, records a `voided` event and `SERVICE_REQUEST_VOIDED` audit entry,
  and tells the stakeholders, the approvers (and final approvers) if it went
  through approval, and the reviewers if it had a review day. After that day,
  the way back is a refund. A transaction with a live refund cannot be voided.
- **Edit after review** (team review of 2026-12-07, stage E): once a
  transaction is reviewed, the submitter may ask to
  edit it with a reason (`edit_status` requested; reviewers told). The
  reviewer (head of Operations) grants or declines (reason required; the
  submitter is told either way). Nobody decides their own request
  (2026-12-09, audit M-3): when the submitter is a reviewer, the line
  manager of their department (the Tourism manager) decides, or the final
  approvers if it has none (`services.edit_deciders`; the same for a later
  payment). A grant (`edit_status` granted) allows one round of changes
  through `resubmit`, with every resubmission rule (checks, credit given back
  and charged again, a held change when it needs approval, below). The change is an `edited` event with its field changes and a
  `SERVICE_REQUEST_EDITED` audit entry; `edit_status` clears and it awaits
  review again. Each step is an event and an audit entry. The reviewers are
  told (`edited`), and Tourism Accounts plus everyone told when it went
  through (`edited_after_review` notice); Accounts' "day reviewed" notice is
  reset so it comes again. `edited_after_review` is set (the column is
  still named `edited_after_close`; the export shows it as "Edited after review").
  `ServiceRequest.still_open()` counts it as open while it can move.
- **Part payments** (team review of 2026-12-07, stage F; `payments.py`),
  cash only:
  - At submission the amount received may be below the selling price, 0
    included ("Not paid": no evidence then). A reason
    (`part_payment_reason`) is required, and it goes for approval like an
    over-limit credit request: a first-stage approver, then the ED. A change
    (resubmit or edit) that leaves more owed, in Naira, than before needs
    both approvals again.
  - `payment_status` (Not paid, Partially paid, Paid) and `balance_due` /
    `balance_currency` are kept by `payments.refresh_balance` on submit,
    change and payment. Received = `amount_paid` plus the `RequestPayment`
    rows. The balance is in the pricing currency when every payment was in
    it (compared as typed), otherwise in Naira. A balance below 0 is the
    excess received (`excess_received`, the overpayment label). Migration
    `0017` filled these for existing cash requests (new columns only).
  - Later payments: once reviewed and with no payment waiting to be confirmed,
    the submitter adds one (`payments`; no longer asked for since 2026-12-21) with its amount, currency and that day's rate
    (a later payment may have its own rate) and proof (uploaded after the
    check, used by nothing else). Each is a `RequestPayment`; the original
    is never changed. It then awaits review again, and Accounts' "day
    reviewed" notice is reset (it is not an edit). The reviewers are
    told. Event and audit entry `payment_added`; `payment_requested`,
    `payment_granted` and `payment_declined` are only in older histories.
  - Confirming payments (2026-12-21, migrations `0035`, `0036`): the abstract
    `PaymentCheck` adds `payment_confirmation` ('' not yet, `confirmed`,
    `not_received`), `payment_checked_at`, `payment_checked_by` and
    `payment_refusal` to `ServiceRequest` (the payment made at submission) and
    `RequestPayment`. Once reviewed, `Purpose.ACCOUNTS` of the service (now
    required on every service in the setup) answers with `confirm-payment` or
    `payment-not-received`, never on their own request. `payments.received`
    leaves out what was not received, so the balance, reminders, client
    figures and exports do too. `refunds.paid` counts confirmed money only. An
    edit that changes the submission's payment (amount, currency, rate or first
    proof) clears its confirmation. `review.tell_accounts_to_pay` tells
    Accounts after any review (one notice for a whole day reviewed at once).
    `0036` marks payments on transactions that are reviewed as confirmed, with
    no name or date (not one edited since and awaiting review again), and
    clears open requests to add a payment. `refunds.pay_out` refuses (409) while
    the original's approved refunds are more than its confirmed money.
  - `ServiceRequest.pay_by` (2026-12-18, migration `0032`): the day the
    client will pay the rest, required on a part-paid or unpaid cash request
    (today or later; an edit may keep the date it had) and on a later
    payment that still leaves something owed (`services.check_pay_by`).
    `pay_by_reminded_on` records the due-day reminder; it is cleared when
    `pay_by` changes. Marking a payment not received sets it to that day when
    the request had none, and an edit keeps it while money is still owed. A
    held change is checked against the day it was made.
  - Reminders (`services._send_payment_list`, one list per person in-app and
    one email per address; each submitter their own, the reviewers, Tourism
    Accounts and Internal Control all of them): daily at 9am
    `remind_payments_due` lists those with `pay_by` today, once each
    (notification `service_request_payment_due`); Mondays at 9am
    `remind_unpaid_balances` lists only the overdue ones (`pay_by` before
    today). Requests with no `pay_by` (part paid before 2026-12-18) are in neither.
- **Refunds** (team review of 2026-12-07, stage G; `refunds.py`): a refund
  is its own request (service `refund`, `RFD-`, details in `RefundDetails`)
  linked to one transaction that went through (`RefundDetails.original`).
  - Partial refunds are allowed. The one money check: all live refunds of a
    transaction (not cancelled or rejected) together never exceed what the
    client paid (cash: everything received; credit: what was charged),
    compared as for the balance (in the pricing currency when the payments
    were in it, otherwise in Naira; `refunds.standing`). Since 2026-12-21 the
    booker types the vendor refund and service charge (both required) and
    the amount is worked out from them (see Stage 4 below).
  - The refund is in the original's pricing currency at its rate:
    `foreign_selling_price` is the amount as typed, `selling_price` and
    `cost_price` its Naira value; revenue is 0. `evidence_*` holds the
    payment evidence (the supporting document before 2026-12-21).
  - Form: payee, payment purpose, reason, client approval (must be yes,
    with its document), the vendor refund and service charge (the amount is
    worked out), method and bank details, payment evidence. A cash client
    is always refunded by transfer; a credit client chooses a credit note or
    a transfer. A transfer needs the bank, a 10-digit account number and the
    account name. A credit note cannot be more than the client owes now
    (checked at submission and again at the ED's approval, 409 then).
  - Approval: one first-stage approver (can reject), then Internal Control
    (audience purpose `recommend`, stage `recommend`) recommends it to the ED
    with a required comment or sends it back (`sent_back`, reason required),
    then the ED (can reject). A refund sent back is changed by its submitter
    through `resubmit` and starts again at the first approval. The ED and
    others outside the refund roles see it, and are told of it, only once
    Internal Control has recommended it (404 before).
  - On the ED's approval: a credit note is taken off the client's
    utilization at once (`credit_restored`). Either way it joins the day's
    review like any transaction. A transfer is paid out only once the head
    of Operations has reviewed it: Tourism Accounts (audience `close_day`, i.e.
    `Purpose.ACCOUNTS`, for refunds) is told then (`refund_to_pay`, from `review.tell_accounts_to_pay`,
    for one review or a whole day) and marks it **Paid out** with the proof
    (`pay-out`, refused before the review; `payout_*` fields). An approved
    refund cannot be cancelled, voided or sent back by the reviewer.
  - Since 2026-12-09 (audit H-1, M-1): a transaction with a live refund
    cannot be cancelled (as it cannot be voided). The ED's approval checks
    again that the original still went through and that the refund still
    fits in what was paid (409 otherwise). A change to the original
    (`resubmit`) is refused (400 on `selling_price`) if it leaves less paid
    than its live refunds.
  - The original's `refund_status` is Partly refunded or Refunded (approved
    refunds against what was paid), and its page lists its refunds.
  - The export leaves refunds out of the Transactions sheet and its totals;
    they have their own Refunds sheet, a Refunds section by method in the
    summary, and Transactions has a "Refund status" column.
  - Events `refund_requested` and `refund_approved` (on the original),
    `recommended`, `sent_back`, `paid_out`; audit
    `SERVICE_REQUEST_REFUND_RECOMMENDED`, `_SENT_BACK`, `_PAID_OUT`.
    Notices `service_request_refund_to_check` (Internal Control),
    `_refund_sent_back`, `_refund_to_pay` (Tourism Accounts),
    `_refund_paid_out`.
  - Migration `0019` copied the ticket audiences to refunds and added
    `recommend` for the Tourism Internal Control unit
    (`INTERNAL_CONTROL/tourism-internal-control`); `check_service_requests_setup`
    requires `recommend` for refunds only.
- **Comments**: anyone who can see a request adds one (`commented` event, the
  text in `note`; audit `SERVICE_REQUEST_COMMENTED`), at any status. Everyone
  involved (`services.involved`: everyone told of the request, its reviewers,
  Tourism Accounts once reviewed, the submitter) and earlier commenters are
  told in-app and by push, never the author, and only while they can still
  open the request (audit 2026-12-09 I-5). `urgent: true` (optional, API
  default false; 2026-12-18; `RequestEvent.urgent`, shown as "Urgent") also
  emails those of them who acted on it (`services.acted`; 2026-12-22), through
  `mailing.addresses`. The portal's comment box has Urgent ticked by default.
- **Amount fields** (2026-12-22): every typed amount in the portal's service
  requests and clients (`components/service-requests/money-input.tsx`, rules
  in `lib/money-input.ts`) shows commas in thousands as it is typed and keeps
  the caret in place; the value held and sent has no commas, so the API is
  unchanged. Only digits and one point are kept; backspace on a comma deletes
  the digit before it.
- **Emails** (`service_requests/mailing.py`, decided 2026-12-18): in-app and
  push notices go to each person; emails go per address. `EmailGroup` rows
  (Django admin: name, address, unit, `every_request`, active) replace the
  address of anyone in the unit (member with an active profile, or its
  supervisor) with the group's, once per group. Migration `0031` added
  Internal Control (`INTERNAL_CONTROL/tourism-internal-control` →
  internalcontrol@), Finance (`TRADING/tourism-accounts` → finance@) and
  Reservations (`TOURISM/operations` → reservations@, `every_request`), and
  prints NOT FOUND for a missing unit. The actor's own address is never
  emailed; their group still is. Who is emailed of what (2026-12-22, the
  ED; `services.emailed_for`; everyone in `recipients` is still told in-app
  and by push):
  - `TURN_STAGE` events (approval_needed, resubmitted, edited,
    change_approval_needed, payment_added, refund_submitted and
    refund_resubmitted: review; review_passed: first approval;
    first_approved and refund_recommended: final; refund_first_approved:
    recommend) go to `turn()`: the stage's main people (`Audience.is_main`,
    migration `0038`; `access.main_users`, a unit's supervisor without
    backups) among those who can act (`can_act`: not the submitter, not who
    reviewed it for the first approval), or everyone who can act when none
    of them is. edit_requested: the main ones among `edit_deciders`.
  - `SUBMITTER_EVENTS` (sent back, changes requested, edit granted or
    declined, refund sent back) go to the submitter.
  - payment_to_confirm and refund_to_pay go to Tourism Accounts.
  - `EVERYONE_EVENTS` (submitted, approved, cancelled, voided,
    edited_after_review, payment_confirmed, payment_not_received,
    refund_paid_out) go to `everyone_involved`: those listed, the service's
    `notify` audience, everyone who acted (`acted`: the submitter and the
    actors of every non-comment event and decision) and the relationship
    manager and referrer.
  - rejected, change_rejected and a cancelled refund go to `acted`.
  - change_approved goes to those listed.
  `EmailGroup.every_request` is no longer used. The Operations group
  (reservations@) is to be switched off, so the submitter and the head of
  Operations are emailed at their own address. The payment lists and the
  5pm review reminder email the main reviewers only (`review.main_reviewers`;
  `tell(emailed=...)`); in-app they still go to every reviewer. Since 2026-12-21 the salesperson is told in-app too
  (`access.salespeople_of`: the request's and its client's current
  relationship manager, while in Sales), as they can open it; also of
  comments. The referrer stays email only. The Monday
  unpaid list and the review notices (`tell`) are grouped the same way.
  `check_service_requests_setup` lists the groups and warns when there are none.
- **MD backs up the ED** (2026-12-18): migration `0031` gives the MD role
  every audience row the ED role has (notify, final approval), so the MD can
  give final approvals.
- **Head of Operations' review before the approvals** (2026-12-18, stage 3;
  migration `0032`): everything that needs approval (over-limit credit,
  part payments, refunds, held changes) starts at `approval_stage='review'`.
  `services.approve` there records an `ApprovalDecision` (stage review, the
  comment as `reason`), event `review_passed`, audit
  `SERVICE_REQUEST_REVIEW_PASSED`, notice `review_passed` (emailed to the
  first approvers) and moves to `first`. Whoever did that review cannot
  decide the first approval of the same request (2026-12-21:
  `review.reviewed_before_approval` in `can_decide`, 409;
  `sent_to_first_approval_by` keeps it out of `awaiting_me`). The setup page
  (409) and `check_service_requests_setup` (error) refuse a reviewer as the
  only first approver (`setup.only_reviewer_approves`). It cannot be rejected there
  (`can_reject`). On the final approval (or a held change's),
  `review.count_early_review` marks it reviewed by that reviewer if the
  review decision came after the latest `sent_for_approval` event; on commit
  `review.after_early_review` tells Accounts to pay a refund transfer and
  whether the day is now reviewed.
  - `services.send_back` (review, first and final stages): status
    `sent_back`, `closed_reason`, `ApprovalDecision` `sent_back`, event
    `sent_back`, audit `SERVICE_REQUEST_SENT_BACK`, notice `sent_back` to the
    submitter. A held change is dropped instead (`change_sent_back`).
    `resubmit` of a sent-back non-refund recomputes the credit figures
    (nothing was charged) and either starts again at `review` or, if it no
    longer needs approval, goes through like a new submission.
  - Approvals take an optional `comment`: the decision's `reason`, the
    event's note, appended to the notice.
  - `SupervisorBackup` (unit, person, `is_active`; Approval setup page or Django admin, audit
    `SERVICE_REQUESTS_BACKUP_SET`): an active backup of an active unit, with
    an active staff profile, counts as that unit's supervisor in every
    `unit_supervisor` audience (`access._condition` and `_involvement`).
    `check_service_requests_setup` lists them.
  - Nobody reviews their own transaction after it went through either
    (2026-12-21): `review.can_review` and `can_request_change` exclude the
    submitter, `mark_reviewed` and `request_change` answer 403, and
    `review_day` and `can_review_all` leave the user's own out. With no
    backup, the head of Operations' own requests wait (agreed 2026-12-21).
  - An edit or payment the backup asks for goes to the head of Operations
    (`edit_deciders`: the reviewers who are not backups), not the Tourism
    manager; the head of Operations' own still goes to the Tourism manager.
  - Asking to edit is allowed before the review too (`_may_ask` with
    `before_review`); `edited_after_review`, the `edited_after_review`
    notice and the ReviewDay notice reset apply only when `reviewed_at` is
    set.
- **Approval setup page** (2026-12-21, stage 5; `service_requests/setup.py`,
  portal `/service-requests/setup`, superusers only): edits `Audience` and
  `SupervisorBackup` rows. Stages (`STAGES`) are fixed in the code. Removing
  a group sets its row inactive; adding it again reactivates the same row.
  A removal that leaves a required stage (`is_required`: submit, review,
  first and final approval; for refunds also recommend and `close_day`) with
  nobody active is rolled back with 409. Changes lock the audience rows
  (`_lock`), so two people cannot each remove one of the last two. `view` and
  `view_reviewed` are for people who only look. Audit: `SERVICE_REQUESTS_STAGE_GROUP_ADDED`/`_REMOVED` (Django
  admin edits of audiences too) and `SERVICE_REQUESTS_BACKUP_SET`.
  `review.accounts()` is now the `close_day` people only, so a group removed
  from Tourism Accounts is no longer told.
- **The page's other settings** (2026-12-21; `service_requests/setup_access.py`,
  portal `components/service-requests/setup-access.tsx`): client access and
  Sales units (`Unit`), line managers who view clients (`Department`), roles
  with global access (`Role`) and shared addresses (`EmailGroup`). They are
  the same columns Django admin edits; there is no second copy and no
  migration. `GET setup` lists them beside `services` and `backups`. Each
  setting changed, here or in Django admin (`AuditedSettingsAdmin`), is
  audited as `SERVICE_REQUESTS_SETTING_CHANGED` with its value before and
  after. A new setting goes in `SETTINGS`. Superusers are listed, not edited.
- **Activity on the request page** (2026-12-21): the history and comment box
  are a full-width panel under the status banners; the latest 4 entries show,
  "Show all" lists the rest.
- **Refunds restructured** (2026-12-21, stage 4; migration `0033`, choices only):
  - `RefundSerializer`: `vendor_refund` and `service_charge` are required
    (0 or more); amount = vendor refund - service charge, more than 0
    (`work_out_amount`). An `amount` sent must match it. `cancellation_charge`
    is accepted and dropped; a refund saved now stores it as null (older
    refunds keep theirs; the detail and export still show it).
  - `client_approval` must be true ("A refund needs the client's
    approval..."), and `client_approval_files` (1 to 5 `Evidence`) is
    required. They are `EvidenceFile` rows of kind `approval`, positions 1
    to 5 (no columns of their own), checked like payment evidence
    (`check_approval_files`, `_in_use` treats them like the request's own
    evidence) and never the same file as the payment evidence.
    `refund.client_approval_files` lists them; `evidence?approval=true&file=N`
    opens one.
  - Payment evidence (`evidence`) is required for a cash client only. A
    credit refund may have none; a resubmit without it clears it.
  - Export: "Client approval document file" added; "Supporting document file"
    renamed "Payment evidence file" (same key as on the service sheets).
    `export.RENAMED_FIELDS` maps the old key, so saved presets and requests
    using it keep working (`current_keys`).
  - History (`snapshot`): "Client approval document" and "Payment evidence".
- **Overpayment label**: `ServiceRequest.excess_received` is the cash received
  above the selling price, in the pricing currency when paid in that same
  foreign currency, otherwise in Naira; null for credit or when nothing
  extra was paid. It is a label only (list, detail and export).
- **Daily review** (`service_requests/review.py`), a mark kept apart from the
  status (`review_status`: awaiting, reviewed, changes_requested):
  - A request that goes through (submitted, or given its final approval)
    becomes **Awaiting review** in that Lagos day (`review_day`). It keeps
    its day through changes and re-approval; a rejected re-approval leaves it.
  - The reviewer (audience `review`; the head of Operations) marks one
    reviewed, or the whole day at once (`{count}` confirmed), never their own
    (2026-12-21). Reviewed requests cannot be cancelled by the submitter.
  - **Ask for changes** (reason required) sends it back to the submitter
    (in-app, push, email), only while it awaits review. A reviewed request
    is locked: it changes only through an edit after review (above). The
    reviewer's "Reopen for changes" was removed on 2026-12-08.
  - The submitter changes it with the same form (`resubmit`), checked by every
    rule again (the PNR may stay its own). Service, cash or credit and the
    credit client cannot change; a credit request keeps the people it copied.
    A changed credit amount gives the old one back and charges the new one.
    A `resubmitted` event records each changed field as `[label, old, new]`,
    then it is awaiting review again.
  - **Held changes** (2026-12-09, audit H-2; `HeldChange`, migration
    `0026_held_changes`): a change (after changes were asked for, or an edit
    after review) that takes a credit client over its limit, or leaves more
    owed on a part payment, is not applied. It is rolled back and kept as a
    `HeldChange` (the form as sent, its `[label, old, new]` changes, the
    reason). The transaction stays as it was (status, charge, PNRs, review,
    exports); its `approval_stage` is set to first, which puts it in the
    approvers' queue (`awaiting_me`), and a `sent_for_approval` event and
    `change_approval_needed` notice go out. The detail returns
    `held_change` (or null). The first approval moves it to final. The
    final approval checks the form again by the same rules (409 if it no
    longer passes) and applies it, charging even over the limit; it then
    awaits review again (`change_approved`, and `edited_after_review` for
    an edit). A rejection drops it and the transaction stays as it was; an
    edit granted after review stays granted (`change_rejected`). Voiding or
    cancelling drops a held change. Only one change is held at a time.
  - Payment evidence, later payment proof and payout proof files are locked
    by key and checked again inside the saving transaction, so two saves at
    the same moment cannot use the same file; a payout key is also unique in
    the database (`refund_unique_payout_key`, migration `0027`; audit
    2026-12-09 L-2).
  - The export's approval columns show the latest approval at each stage
    (a change held for approval, or a refund sent back, is approved again;
    audit 2026-12-09 L-5).
  - When a refund's approval changes the original's `refund_status`, the
    original gets an event and a `SERVICE_REQUEST_REFUND_STATUS_CHANGED` audit
    entry (audit 2026-12-09 I-5).
  - Tests use the MD5 password hasher (test runs only) to keep the suite
    fast. `ConcurrencyTests` (PostgreSQL only) runs two approvals, and two
    submissions with the same file, at the same moment. `UploadCheckTests`
    turns `VERIFY_UPLOADS` on against a mocked storage (audit 2026-12-09 I-4).
  - A detail's allowed actions work out each person's audiences once
    (`access.remembered()`); the list selects each refund's original, and the
    detail and the Refunds sheet prefetch the original's payments (audit
    2026-12-09 L-10).
  - Typed text loses control characters (other than tab and line breaks)
    on every request, payment, refund, reason and comment form, and the
    export leaves out any a spreadsheet cannot hold (2026-12-09, audit M-2).
  - **No closing days** (removed 2026-12-08): the review is the lock.
    Closing existed to stop changes after a day was done, but edits after
    review made it redundant. The close endpoint, `can_close_days` and the
    "Day closed" export columns are gone; `ReviewDay.closed_at`/`closed_by`
    stay in the table for history only, and old `SERVICE_REQUESTS_DAY_CLOSED`
    audit entries still read. The `close_day` audience value is kept and now
    means Tourism Accounts (`Purpose.ACCOUNTS`: pays out refunds, told of
    reviewed days and edits); migration `0020` is state only. A credit
    client's currency can change once none of its requests can still move
    (`ServiceRequest.still_open()`: open status and not reviewed, being
    edited, or submitted today).
  - Notices: the reviewers get each resubmission; Accounts gets one notice per
    past day once it is fully reviewed (on the last review action, or the
    nightly task), again after an edit or a later payment.
  - **Export** (`service_requests/export.py`, audience `export`; migration
    `0013` gave it to TRADING/tourism-accounts and
    INTERNAL_CONTROL/tourism-internal-control members for every service,
    `0019` copied the ticket audiences (export included) to refunds, `0023` added TOURISM/operations members for every
    service and refunds; exporters also see the daily review page and every
    request of those services):
    one day or up to a year (366 days; 31 until 2026-12-10), reviewed transactions only (a request sent back or
    being edited leaves the file until it is reviewed again). Sheets:
    **Tickets**, **Visas**, **Hotels**, **Other services** and **Travel
    packages** (`service_columns(service)`, `service_lines`: one sheet per
    exported service with only its own detail columns, discount columns on
    Tickets only; `service_sections` labels the column groups): identity,
    review and status, party (with client TIN and currency) and people,
    every price, currency and rate, amount received, evidence file names,
    the excess received with its currency, the payment status, why it was
    part paid, later payments and the balance due, credit at submission and
    amount charged, approvals, submitter and the times it was sent back; a
    package's components are rows of their service's sheet
    (`Line(request, component)`) under the package's (PKG-) reference, with
    a "Package component" column ("Flight 1") and their own details and
    prices, the request-only columns left empty), **People**, **Later
    payments** (payments added in the days, on reviewed transactions, with
    the status and balance now), **Voided**
    (transactions voided in the range, with who voided them, when and why;
    not in the totals; still every service's columns) and **Summary** (the
    days, totals by service and by cash or credit, cash received, credit
    charged per client, and how many transactions were left out as not
    reviewed), and (2026-12-18) **Credit clients** and **Cash clients**
    (`credit_client_rows`, `cash_client_rows`: clients with anything in the
    days, `repayments.in_range`: added, changed, a transaction reviewed, or a
    repayment paid; "in period" figures from the days' reviewed transactions
    of the exporter's services, "now" figures as they stand) and
    **Repayments** (`client_repayments`: paid in the days, reversed ones
    marked). Client headers start "Client …" where a transaction column
    could be confused with them; the headers they share (Client TIN, Client
    currency, Relationship manager, Referrer, Recorded at/by) mean the same
    thing, so one field choice covers both. **All time** (`all_time`): the GET and the
    custom POST take it instead of `start`/`end`; the file is
    `service-requests-all-time-to-<today>.xlsx` and the audit metadata has
    `all_time: true`. Typed text is always written as text, never a formula.
    Formatting (`_table`, `GROUPS`): header cells filled by column group
    (the first column of each group is listed per sheet), wrapped and
    frozen with the first column, widths fitted to the values (at most 45),
    a filter on every column, money `#,##0.00` with negatives in red, rates
    to as many decimals as they have (up to 6), dates `dd mmm yyyy`,
    coloured tabs, A4 landscape one page wide with the header row repeated
    (Summary portrait, no gridlines, Total lines bold). Row 1 is always the
    header and row 2 the first item: nothing is added above or below. Each
    export is audit-logged (`SERVICE_REQUESTS_EXPORTED`: range, count,
    services, and the chosen sheets and fields). No payment method or bank
    fields: requests do not record them.
  - **All requests** (2026-12-21, `scope=all`, `export.ALL`): from the
    Requests page, the same sheets for every request submitted in the days
    (`created_at`, Lagos dates), any status, with a "Waiting for" column after
    "Status" on the service and Refunds sheets (`waiting_for`). The Summary
    adds the counts by status, and its totals and the clients' "in period"
    figures count only what went through (`THROUGH_STATUSES`). Files are named
    `all-service-requests-…`; the audit metadata has `scope: all`. Presets are
    shared by both exports: a field one of them lacks is left out of it. The
    reviewed export is unchanged.
  - **Sales** (2026-12-21): a salesperson with no `export` audience exports the
    requests of their own clients only (`export.rights` gives `own`, applied to
    every query as `_of(own)` and `_clients_of(own)`: requests, voided, refunds,
    later payments, clients and repayments). Whatever `scope` they send, they
    get `all`. Files are named `my-clients-requests-…`; the audit metadata has
    `own_clients: true`; `/me` has `can_export_own_clients`, and
    `can_export_requests` stays false. Any new sheet must take `own` too. They
    share the presets.
  - **Choosing sheets and fields** (2026-12-09): `GET
    service-requests/export/choices` lists the exporter's sheets (keys such
    as `tickets`, `summary`) and every field once (`field_key(header)`, e.g.
    `pnr`, `selling_price_ngn`), in labelled groups, each with the sheets
    that have it. `POST service-requests/export/custom` (`start`, `end`,
    `sheets`, `fields`) returns the workbook with only those sheets, and on
    each only those columns: a field is kept or left out on every sheet that
    has it, Reference is always kept, kept columns keep their group's
    colour. A POST because a long list of fields does not fit in a link. The
    plain `GET service-requests/export` is unchanged (everything).
  - **Presets** (`ExportPreset`, migration `0024`): a named choice of sheets
    and fields, shared by every exporter. `GET/POST
    service-requests/export/presets`, `PATCH/DELETE
    service-requests/export/presets/<id>` (only whoever saved it: 403 for
    anyone else). Names are unique whatever the case. Keys the exporter
    cannot choose are refused when saving; the portal drops keys a preset
    has that no longer exist (`presetChoice`). Saving, changing and deleting
    one is audit-logged (`SERVICE_REQUESTS_EXPORT_PRESET_SAVED/CHANGED/DELETED`);
    two saves of the same name at once give the name's 400, not a 500 (audit
    2026-12-09 L-10).
  - Migration `0011` marked the existing requests reviewed in their day and
    added the `review` (TOURISM/operations supervisor) and `close_day`
    (TRADING/tourism-accounts members) audiences for every service, turning
    Tourism Accounts' `view` into `view_reviewed`; it prints NOT FOUND for any
    unit it could not find.
- References per service and year (`TKT-2026-00042`, `ReferenceCounter`).
  Title: `[TICKET] Client: [CLIENT_PASSENGER +N | Amount: ₦X]`.
- Every event notifies (in-app, push and email) the people agreed: submitted →
  notify audience; needs approval → also first-stage approvers; first approval
  → submitter and final approvers; approved or rejected → all of them;
  cancelled → everyone told before; voided → as above; edit asked → the
  reviewers; edit granted or declined → the submitter; edited → the reviewers,
  and Accounts and everyone told before; payment added →
  the reviewers; reviewed with a payment to confirm → Accounts; payment confirmed →
  the submitter; payment not received → the submitter and the reviewers; changes asked → the submitter; resubmitted → the reviewers. The actor is never notified.
  Balance changes appear in the client's history (`CreditClientChange` source
  `request`).

### 8.7 Applications

- Deleting hides and deactivates. Logo URLs must point at our bucket.
- Changing an application's departments emails the departments that gained
  access and the people who lost it.

### 8.8 Chat

- Anyone active can message anyone active who has set up chat. One direct
  conversation per pair (`Conversation.direct_key`).
- The server never receives plaintext. Keys: one X25519 pair per user; the
  private key is stored only encrypted: once with a 6-digit chat PIN inside a
  second layer made from the portal password (both Argon2id, derived in the
  browser), and once with a recovery code. The sign-in form derives the
  password layer's secret and keeps it sealed for the session; the portal's
  change-password dialog moves that layer to the new password. After a reset
  by link or admin, the recovery code is needed once. Each conversation has versioned symmetric keys, each
  wrapped for every participant. Messages: XChaCha20-Poly1305 with associated
  data `conversation|message|sender|key version|revision`. Files: libsodium
  secretstream, 64 KiB chunks, the file key inside the message.
- A message must use the newest key version, and that version must have been
  made for every participant's current key; otherwise `key_outdated`.
- Edit and delete for everyone: sender only, 30 minutes from sending. Delete
  for everyone clears the ciphertext and removes the files from storage;
  everyone sees "This message was deleted". Delete for me: any time, per user
  (`HiddenMessage`).
- A deactivated user's conversations stay readable; nobody can send to them.
- Invitations: inviting someone without chat creates the direct conversation
  with no key and an `invite_sent` system message; sending is refused (403)
  until every member has set up chat. Setting up chat adds `invite_accepted`
  to each conversation the user was invited to and tells the members
  (`key.changed`); the first sender then makes key version 1.
- Push for a message goes only to recipients with no open socket and not
  muted, says "New message", and creates no bell entry.
- The audit log records chat setup, backup changes and resets, never message
  activity.

## 9. File uploads

Flow: the browser asks the API for a presigned PUT URL (`*-upload-url`),
uploads directly to S3, then sends the returned `object_key` (or public URL)
back to the API with the record.

Before a file is recorded, `common.storage.verify_upload` asks S3
(`head_object`) for its real size and type, refuses (and deletes) a file that
is missing, too large or of the wrong type, and records what S3 reports.
Keys must sit under the record's own folder. Switched off by
`VERIFY_UPLOADS=False` (tests and the e2e stack).

| Upload | Folder setting | Allowed types | Served by |
|---|---|---|---|
| Task attachments | `TASK_ATTACHMENT_S3_PREFIX/<task id>/` | attachment list | short-lived signed links |
| Support attachments | `SUPPORT_ATTACHMENT_S3_PREFIX/<request id>/` | attachment list | short-lived signed links |
| Maintenance attachments | `AWS_MAINTENANCE_ATTACHMENT_S3_PREFIX/` | attachment list | short-lived signed links |
| Asset photos | `AWS_INVENTORY_PHOTO_S3_PREFIX/` | PNG, JPEG, WebP | public URL |
| Application logos | `AWS_APPLICATION_LOGO_S3_PREFIX/` | PNG, JPEG, WebP | public URL |
| Summary PDFs (server) | `SUMMARY_PDF_EXPORT_S3_PREFIX/` | PDF | signed link |

Attachment list (`TASK_ATTACHMENT_ALLOWED_CONTENT_TYPES`): PNG, JPEG, WebP,
PDF, plain text, ZIP, Word, Excel. API maximum `TASK_ATTACHMENT_MAX_SIZE`
(10 MB); the portal stops files over 5 MB and compresses images before upload.

The AWS key needs `s3:PutObject`, `s3:GetObject` and `s3:DeleteObject` on
every folder above. Each folder setting must point inside what the key may
write (in development every folder is under `development/`).

## 10. Background jobs, emails and notifications

### 10.1 Beat schedule (Africa/Lagos time)

| Job | When |
|---|---|
| `tasks.generate_recurring_task_occurrences` | every minute |
| `tasks.check_due_todo_reminders` | every minute |
| `tasks.send_eod_daily_reports` | 17:05 Monday–Friday |
| `service_requests.remind_reviewers` | 17:00 daily (only when something is awaiting review) |
| `service_requests.tell_accounts_of_reviewed_days` | 00:10 daily (past days fully reviewed and not yet announced) |
| `service_requests.remind_unpaid_balances` | Mondays 09:00 (one list per person of the overdue cash payments, past `pay_by` (2026-12-18), in-app and email: each submitter their own; the service's reviewers (head of Operations), Tourism Accounts and Internal Control all of them; decided 2026-12-10) |
| `service_requests.remind_payments_due` | Daily 09:00 (the same people: the cash payments due today, `pay_by` today, once each; 2026-12-18) |
| `support.auto_close_resolved_requests` | 01:00 daily |
| `chat.remove_unsent_attachments` | 03:00 daily (files reserved over a day ago and never sent) |
| `accounts.flush_expired_tokens` | 02:00 daily |
| `accounts.prune_auth_failure_audit_logs` | 02:30 daily |
| `tasks.generate_weekly_summaries` | 00:00 Monday |
| `tasks.calculate_weekly_comparisons` | 00:15 Monday |
| `tasks.cache_organization_summaries` | 00:30 Monday |
| `tasks.send_weekly_summary_emails` | 08:00 Monday |

Jobs have a soft time limit of 540 s and a hard limit of 600 s. Results are not
stored (`CELERY_TASK_IGNORE_RESULT`).

### 10.2 Emails

`emails/services/*` build emails from templates in `emails/templates/`.
`BaseEmailService.send_email`:
- inside a database transaction, waits for the commit
  (`EMAIL_SEND_ON_COMMIT`), so rolled-back work sends nothing;
- queues `emails.tasks.send_email_task` (3 retries, a minute apart) when
  `SEND_EMAILS_CELERY` is on, otherwise sends in-process;
- with `EMAIL_DEBUG`, logs instead of sending (account emails, which carry
  password links, are only printed in debug mode);
- records every attempt in `EmailLog` (Django admin → Email logs).

Account emails never contain a password.

Templates are Django templates. Each one extends `emails/_base.html` (layout,
styles, footer) and uses `emails/_button.html` for its button with a plain
link underneath; layout is table-based so Outlook and Gmail render it. Every
template receives `portal_url` (`PORTAL_BASE_URL`), so links are absolute.
`render_email()` in `base_email_service.py` renders the HTML and a plain-text
part (no CSS, links written out).

A tag such as `{% endif %}` must stay on one line. Do not run an HTML
formatter on the templates (`.prettierignore` excludes them).
`emails/tests/test_templates.py` compiles and renders every template and
checks that every email service points at a template that exists.

### 10.3 Notifications and push

`notifications.services.create_notification(...)` stores a `Notification`
and, after commit, sends browser push through `notifications.send_push`
(Celery when `SEND_PUSH_CELERY`, otherwise in-process). Push needs the VAPID
settings. Subscription endpoints must be https on a known push service
(`WEB_PUSH_ALLOWED_HOSTS`); others are refused, and stored ones that fail the
check are switched off. Gone subscriptions (404/410) are deactivated. Timeout
`WEB_PUSH_TIMEOUT_SECONDS` (10).

In the portal, `components/notification-center.tsx` subscribes on load when
permission is already granted, and asks for permission on load at most once a
day. Browsers often ignore or quietly block a request that does not follow a
click, so the bell panel shows "Browser notifications are off on this
browser" with a "Turn on" button (asks after a click), or, when the browser
has blocked the site, the steps to allow it in the site settings (a page
cannot ask again once blocked). While either applies, the bell shows a
crossed-out bell (`BellOff`, amber). A `navigator.permissions` change
listener follows a change made in the site settings without a reload and
subscribes once allowed (2026-12-18).

Types: `task_assigned`, `task_status_changed`, `task_comment`,
`support_request_submitted`, `support_request_assigned`,
`support_status_updated`, `support_comment_added`, `support_request_resolved`,
`support_request_closed`, `todo_reminder`, `inventory_assigned`,
`summary_shared`, `chat_nudge` (chat invitation; also emailed with
`emails/chat/chat_invitation.html`).

Chat messages are pushed with `notifications.services.push_to_user` (no
`Notification` row); the payload has a per-conversation `tag`, so a new one
replaces the last on the device.

## 11. Configuration reference

All read in `api/portalapi/settings.py` from the environment or `api/.env`.
Every variable, grouped by area with its default, is listed in
`api/.env.example` (API) and `portal/.env.example` (web app); copy them to
`api/.env` and `portal/.env` to start.

### Core

| Variable | Default | Notes |
|---|---|---|
| `DJANGO_SECRET_KEY` | placeholder | required outside debug |
| `DJANGO_DEBUG` | `False` | |
| `DJANGO_ALLOWED_HOSTS` | `127.0.0.1,localhost` | |
| `CORS_ALLOWED_ORIGINS` | local origins | must contain the web app's origin (also used for the cookie origin check) |
| `CSRF_TRUSTED_ORIGINS` | production origins | Django admin |
| `ADMIN_ALLOWED_IPS` | `127.0.0.1` | client addresses allowed into `/admin/` outside debug |
| `TRUSTED_PROXY_COUNT` | `1` | production `2` |
| `PORTAL_BASE_URL` | local or production | emailed links |
| `APP_TIME_ZONE` | `Africa/Lagos` | |
| `LOG_LEVEL` | `INFO` | project loggers |

### Database, Redis, Celery

| Variable | Default | Notes |
|---|---|---|
| `DB_NAME`, `DB_USER`, `DB_HOST`, `DB_PORT` | `incel_portal_db`, `incel_portal_user`, `127.0.0.1`, `5432` | |
| `DB_PASSWORD` | placeholder | required outside debug |
| `CACHE_URL` | empty (memory) | Redis URL, a different database number from Celery |
| `CELERY_BROKER_URL` | `redis://127.0.0.1:6379/0` | |
| `CHANNEL_LAYER_URL` | empty (in-process) | Redis URL for chat WebSocket delivery, its own database number; required in production |
| `CELERY_RESULT_BACKEND` | broker URL | |
| `CELERY_TASK_SOFT_TIME_LIMIT`, `CELERY_TASK_TIME_LIMIT` | `540`, `600` | seconds |
| `RECURRING_MAX_CATCH_UP_RUNS` | `1` | |
| `TEST_USE_SQLITE`, `TEST_DB_NAME` | `true`, empty | test runs only |

### Sign-in and accounts

| Variable | Default |
|---|---|
| `LOGIN_MAX_ATTEMPTS` | `10` |
| `LOGIN_LOCKOUT_SECONDS` | `900` |
| `LOGIN_ACCOUNT_MAX_ATTEMPTS_PER_HOUR` | `50` |
| `LOGIN_THROTTLE_RATE` | `25/minute` (per client address; the e2e server raises it) |
| `PASSWORD_RESET_TIMEOUT` | `3600` |
| `ACCOUNT_SETUP_LINK_TIMEOUT` | `259200` (72 h) |
| `PASSWORD_RESET_EMAILS_PER_HOUR` | `3` |
| `AUDIT_AUTH_FAILURE_RETENTION_DAYS` | `90` |

### Email

| Variable | Default |
|---|---|
| `EMAIL_ENABLED` | `True` |
| `EMAIL_DEBUG` | `False` (log instead of send) |
| `SEND_EMAILS_CELERY` | `True` |
| `EMAIL_BACKEND` | SMTP |
| `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_USE_TLS` | `smtp.gmail.com`, `587`, `True` |
| `EMAIL_HOST_USER`, `EMAIL_HOST_PASSWORD` | empty |
| `DEFAULT_FROM_EMAIL`, `EMAIL_SENDER_NAME` | `noreply@localhost`, `Incel Portal` |
| `EMAIL_TIMEOUT` | `15` |
| `EMAIL_FILE_PATH` | `api/sent-mail` (file backend only) |

### Storage

| Variable | Default |
|---|---|
| `AWS_S3_BUCKET_NAME`, `AWS_S3_REGION_NAME` | empty |
| `AWS_S3_CUSTOM_DOMAIN`, `AWS_S3_ENDPOINT_URL` | empty |
| `AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY` | (read by boto3) |
| `AWS_S3_OBJECT_ACL` | `private` |
| `VERIFY_UPLOADS` | `True` |
| `TASK_ATTACHMENT_S3_PREFIX` | `task-attachments` |
| `SUPPORT_ATTACHMENT_S3_PREFIX` | `support-attachments` |
| `AWS_MAINTENANCE_ATTACHMENT_S3_PREFIX` | `maintenance-attachments` |
| `AWS_INVENTORY_PHOTO_S3_PREFIX` | `inventory/photos` |
| `AWS_APPLICATION_LOGO_S3_PREFIX` | `application-logos` |
| `AWS_PROFILE_PHOTO_S3_PREFIX` | `profile-photos` |
| `SUMMARY_PDF_EXPORT_S3_PREFIX` | `pdf-exports` |
| `TASK_ATTACHMENT_MAX_SIZE` | 10 MB |
| `TASK_ATTACHMENT_MAX_FILES` | `10` |
| `TASK_ATTACHMENT_ALLOWED_CONTENT_TYPES` | see section 9 |
| `*_UPLOAD_URL_EXPIRES_IN` | `900` |
| `TASK_ATTACHMENT_DOWNLOAD_URL_EXPIRES_IN`, `SUPPORT_ATTACHMENT_DOWNLOAD_URL_EXPIRES_IN` | `60` |
| `MAINTENANCE_ATTACHMENT_DOWNLOAD_URL_EXPIRES_IN` | `300` |

### Other features

| Variable | Default |
|---|---|
| `WEB_PUSH_VAPID_PUBLIC_KEY`, `WEB_PUSH_VAPID_PRIVATE_KEY`, `WEB_PUSH_VAPID_SUBJECT` | empty (push off) |
| `SEND_PUSH_CELERY` | `True` |
| `WEB_PUSH_ALLOWED_HOSTS` | FCM, Mozilla, Apple, Windows push hosts |
| `WEB_PUSH_TIMEOUT_SECONDS` | `10` |
| `SUMMARY_SHARE_LINK_DAYS` | `30` |
| `SUPPORT_AUTO_CLOSE_DAYS` | `7` |
| `CHAT_ATTACHMENT_S3_PREFIX` | `chat-attachments` |
| `CHAT_STORAGE_COPY` | `true` (forwarding copies encrypted files with S3 CopyObject; the AWS key needs read and write on the chat prefix) |
| `CHAT_ATTACHMENT_MAX_SIZE` | 25 MB (original file) |
| `CHAT_UPLOAD_URL_EXPIRES_IN`, `CHAT_DOWNLOAD_URL_EXPIRES_IN` | `900`, `300` seconds |

Web app (build time): `NEXT_PUBLIC_API_BASE_URL`, `NEXT_PUBLIC_CHAT_WS_URL`
(the realtime app's origin, e.g. `wss://workspacews.incelgroup.com`; defaults
to the API origin). `portal/next.config.ts` also reads `AWS_S3_BUCKET_NAME`,
`AWS_S3_REGION_NAME`, `AWS_S3_CUSTOM_DOMAIN` and `AWS_S3_ENDPOINT_URL` when the
server starts, to allow those hosts for `next/image`. The end-to-end variables
(`E2E_*`) are in `portal/e2e/README.md` and `portal/.env.example`.

## 12. Frontend architecture

- **Routes** (`portal/app`): `/` sign-in, `/forgot-password`,
  `/reset-password` (also used to set a first password), and under
  `app/(portal)/`: `/dashboard`, `/tasks`, `/tasks/[id]`,
  `/tasks/recurring/[id]`, `/todos`, `/goals`, `/reports`,
  `/reports/[date]`, `/reports/daily/[reportId]`,
  `/reports/subreports/[subreportId]`, `/reports/all`, `/summaries`,
  `/summaries/[id]/files`, `/organization-summary`, `/applications`,
  `/support`, `/support/[id]`, `/inventory`, `/inventory/[id]`,
  `/inventory/maintenance`, `/my-assets`, `/users`, `/departments`, `/logs`,
  `/chat`, `/chat/[conversationId]`.
- **Layout** (`app/(portal)/layout.tsx`) loads `/me` and `/me/permissions`,
  guards admin-only routes, and builds the sidebar from the same flags.
- **API client** (`lib/api-client.ts`): `withCredentials` (cookies); on a 401
  it calls `/auth/refresh` once (shared across concurrent requests) and
  retries, otherwise sends the user to sign-in with `?next=`. The browser
  never sees a token.
- **API modules** in `lib/api/`; shared types in `lib/api/types.ts`:
  `Paginated<T>`, `hasNextPage()`, `UserSummary`.
- **Errors**: `extractApiErrorMessage(error, fallback)` reads the error
  envelope; an HTML error page or a 5xx without a message becomes "Something
  went wrong on our side. Please try again in a moment."
- **Lists** use a request counter so only the newest response updates the
  list (no stale results when filters change quickly).
- **Uploads** go straight to S3 (`lib/file-utils.ts` compresses images and
  enforces 5 MB). Support replies queue files until the reply is sent.
- **Push**: `public/sw.js` and `components/notification-center.tsx`.
  The unread count is polled every 30 seconds only while the tab is visible;
  the Goals page refreshes when the tab comes back into view.
- **Charts** (`recharts`) load on demand (`next/dynamic`) on the summary page.
- **Chat**: `components/chat/chat-provider.tsx` sits in the portal layout and
  owns the unlocked key, decrypted messages (memory only), the WebSocket
  (`lib/chat/socket.ts`: ticket, 25 s ping, back-off reconnect, catch-up with
  `after_seq`) and the drawer. The full page and the slide-up drawer
  (`chat-drawer.tsx`, hidden on `/chat`) share its components. Encryption is
  in `lib/chat/crypto.ts` (`libsodium-wrappers-sumo`); the unlocked key is kept
  in IndexedDB sealed with a server session secret (`lib/chat/keystore.ts`)
  and forgotten on sign-out before `/auth/logout` is called. The PIN screen
  is `components/chat/pin-input.tsx` (six circles over one numeric input). Thumbnails are
  made in the browser (`lib/chat/media.ts`). The S3 bucket's CORS must allow
  `GET` and `PUT` from the portal origin.

### 12.1 Accessibility and visual rules

The target is WCAG 2.2 AA (see `PRODUCT.md`). Checked with axe on every page
in light and dark mode, desktop and phone.

- **One `<h1>` per page.** A page that renders its own `<h1>` (a task, an
  asset, the users list) owns it; otherwise the header title is the `<h1>`
  (the layout detects this). Headings below go in order (`h2`, then `h3`).
- **Skip link** "Skip to main content" is the first focusable element; the
  content area is `#main-content`.
- **Every control has a name**: visible text, a `<Label htmlFor>`, or
  `aria-label` (icon-only buttons, filter dropdowns). Focus stays visible
  (`focus-visible:ring-ring`); never `focus:outline-none` alone.
- **Status text colours** must read at 4.5:1 on white, on a 10% tint of
  their colour and in dark mode: use `text-success-text` and
  `text-destructive-text` (theme tokens in `app/globals.css`) or a Tailwind
  `-700` shade with its `dark:` `-400`. The `-600` shades and `#16a34a` /
  `#dc2626` are for fills, borders and dots, not text. Brand-blue text
  (`#0d47a1`) needs `dark:text-[#38bdf8]` unless it sits on a white surface.
- **No faded text**: `text-muted-foreground` at full strength (opacity
  variants fall below 4.5:1).
- **Sizes**: labels and badges at least 11px; sentences at least 12px
  (`text-xs`).
- **Copy**: plain descriptions of what things are and do; no invented
  figures or claims (the sign-in page lists what the portal does).

## 13. Deployment and operations

### 13.1 Production layout

CapRover on one server, behind Cloudflare (`TRUSTED_PROXY_COUNT=2`).

| CapRover app | Image | Command |
|---|---|---|
| `incel-portal-api` | `ghcr.io/<owner>/incel-portal-backend:<sha>` | `python manage.py migrate --noinput && python manage.py collectstatic --noinput && gunicorn portalapi.wsgi:application --bind 0.0.0.0:8000 --workers 3 --timeout 120` |
| `incel-portal-celery-worker` | same backend image | `celery -A portalapi worker --loglevel=info` |
| `incel-portal-celery-beat` | same backend image | `celery -A portalapi beat --loglevel=info` |
| `incel-portal-realtime` | same backend image | `uvicorn portalapi.asgi:application --host 0.0.0.0 --port 8000 --workers 2 --proxy-headers` (WebSocket support on; domain `workspacews.incelgroup.com`) |
| `incel-portal-frontend` | `ghcr.io/<owner>/incel-portal-frontend:<sha>` | image default |

Postgres and Redis run as their own CapRover apps; look up their service
names with `docker service ls` (use the names that work in
`CELERY_BROKER_URL`). The backend image runs as an unprivileged user.

Set the backend variables of section 11 on all four backend apps. Required
in production beyond the defaults: `DJANGO_SECRET_KEY`, `DJANGO_DEBUG=False`,
`DJANGO_ALLOWED_HOSTS`, `CORS_ALLOWED_ORIGINS=https://workspace.incelgroup.com`,
`CSRF_TRUSTED_ORIGINS`, `PORTAL_BASE_URL`, `DB_*`, `CELERY_BROKER_URL`,
`CACHE_URL`, `CHANNEL_LAYER_URL`, `TRUSTED_PROXY_COUNT=2`, `ADMIN_ALLOWED_IPS`, AWS settings and
every `*_S3_PREFIX`, email settings, VAPID keys.

### 13.2 Releasing

Merging to `main` runs CI and, if everything passes, deploys the commit's
images to the four apps in order (API, worker, beat, web). Migrations run when
the API starts; a failing migration stops the API from starting. Before a
release with migrations, back up the database.

To roll back code, deploy an earlier commit's image in CapRover. Migrations
that add columns or rewrite data are not undone by that; restore the database
backup if the old code cannot run against the new schema.

### 13.3 After a release

1. `GET /health/` returns `{"status": "ok"}` (not `degraded`).
2. Sign in; the audit log shows your real IP.
3. `/admin/` opens from an allowed address; Email logs show new emails.
4. One upload of each kind works.

### 13.4 Backups

The database server runs a nightly backup script that keeps 30 backups per
database. It can also copy each backup to a private S3 bucket, separate from
the uploads bucket, with its own upload-only AWS key (set up on the server).
Its location, commands and restore steps are kept with the
deployment notes outside this repository.

### 13.5 Troubleshooting

| Symptom | Likely cause |
|---|---|
| Every API request returns 500, `/health/` was ok | Before 2026-11-17: wrong `CACHE_URL`. Now the API keeps working and `/health/` shows `degraded`; fix `CACHE_URL`. |
| Every change in the portal fails with "This request did not come from the portal." | `CORS_ALLOWED_ORIGINS` does not contain the web app's exact origin. |
| Staff are rate limited at busy times; `/admin/` refused from the office | `TRUSTED_PROXY_COUNT` too low (everyone looks like Cloudflare). |
| Uploads fail with "Could not verify the uploaded file" (503) | The AWS key cannot read that folder, or the folder setting is outside what the key may write. |
| Uploads fail before reaching the API | S3 refused the PUT: the folder setting is outside the key's permissions, or the bucket's CORS does not allow the web app's origin. |
| New users do not receive their set-password email | Email settings, or `PORTAL_BASE_URL`. Check Django admin → Email logs. |
| API container restarts repeatedly after a release | A migration failed (for example duplicate emails for the unique-email migration). Read the API log. |

## 14. Testing and quality gates

| Check | Command (from `api/` or `portal/`) |
|---|---|
| API tests (SQLite) | `python manage.py test` |
| API tests (Postgres) | `TEST_USE_SQLITE=false python manage.py test` |
| Lint | `uvx ruff check .` (pinned `ruff==0.17.5` in CI) |
| Missing migrations | `python manage.py makemigrations --check --dry-run` |
| Web lint and build | `npm run lint`, `npm run build` |
| End to end | `npm run test:e2e` (see `portal/e2e/README.md`) |

Expectations:
- Every new rule or fixed bug gets a test.
- Access-control changes update `common/tests/test_rbac_matrix.py`.
- Malformed input should be a 400 (`common/tests/test_bad_input.py` shows the
  pattern).
- Tests that touch storage mock `common.storage.s3_client` and switch on
  `VERIFY_UPLOADS` explicitly.
- The end-to-end API runs under uvicorn (`e2e/scripts/api-server.sh`) so the
  chat WebSocket works; `19-chat.spec.ts` stands in for S3 inside the browser.

CI (`.github/workflows/ci-cd.yml`) runs backend (Postgres), frontend and end
to end on every pull request into `main` and every push to `main`; images are
built and deployed only from `main` and only when all three pass.

## 15. Change history of contract-breaking changes

The November 2026 overhaul (security audit and API consistency work) changed
the API contract; the web app was updated at the same time. Anything written
against the old API must be updated:

- Routes: no trailing slashes; `admin/` prefix removed (`/admin/users` →
  `/users`, `/admin/applications` → `/applications`, `/admin/audit-logs` →
  `/audit-logs`, `/admin/organization/*` → `/organization/*`); summary routes
  are under `/summaries/weeks/{week}`; actions renamed (`add-comment` →
  `comments`, `update-status` → `status`, `upload-url` →
  `attachment-upload-url`, `confirm-upload` → `attachments`, `return_item` →
  `return`, `upload_photo_url` → `photo-upload-url`, `bulk_members` →
  `members`); `/me/applications`, `/goals/current` and `/tasks/drafts`
  removed; `/users/{id}/role`, `/department` and `/status` folded into
  `PATCH /users/{id}`.
- One pagination shape, one error shape, `_id` write fields, `search`
  parameter, JSON-only bodies, `PUT` only for a single value you own.
- Tokens only in cookies; cookie writes need a portal origin.
- Creating tasks or schedules returns `{count, results}`.
- Status codes: lockout 403, expired share 410, conflicts 409.

`GET /external/users` did not change.

The internal restructure that followed (view style, module split, model
conventions, input validation) changed no route, method, route name or
response, and needed no migration; the route table (section 3.5) guards it.

## 16. Common change scenarios

**New endpoint:** serializer for input → view with explicit permissions (a
`GenericViewSet` from `common.viewsets` with only the mixins needed; see
section 3.5) → route in the app's `api_urls.py` (`ApiRouter`, or an explicit
path) → tests for success, bad input and every role → add to the role test if
role-gated → update the route table (`UPDATE_ROUTE_TABLE=1`, section 3.5) →
`portal/lib/api/` function → this document (sections 5 and 7).

**New model:** inherit `TimeStampedModel` or `CreatedAtModel`, use
`settings.AUTH_USER_MODEL` for user fields and `TextChoices` for choices; put
a tasks-app model in the matching `tasks/models/<area>.py` and export it from
`tasks/models/__init__.py`.

**New list:** rely on the default pagination; parse filters with
`common/params.py`; return `Paginated<T>` in the portal and use
`hasNextPage()`.

**New upload:** presigned URL under a per-record folder, then
`checked_upload()` when recording it; allowlist the types; serve private
files with `presigned_download_url()`.

**New setting:** define it once in `settings.py` with a default, read it as
`settings.X`, add it to section 11, and to CapRover if production needs it.

**Changing access rules:** update `common/permissions.py` or the app's
permission classes, the role test, and section 5.

Documentation rule: see [DOCUMENTATION_POLICY.md](DOCUMENTATION_POLICY.md).
