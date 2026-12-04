# Native Apps Plan

Instructions for every agent (and person) working on Incel Portal while the
native apps are being built. Read this file in full before changing anything
in this repository, on any branch. When this file and an older habit disagree,
this file wins; when this file and the user disagree, the user wins and this
file gets updated.

Started 2026-12-04.

## Contents

1. [Goal](#1-goal)
2. [Decisions already made](#2-decisions-already-made)
3. [Open decisions](#3-open-decisions)
4. [Target repository layout](#4-target-repository-layout)
5. [Branches and how the work is shared](#5-branches-and-how-the-work-is-shared)
6. [Rules for every agent](#6-rules-for-every-agent)
7. [Rules for feature work on `development`](#7-rules-for-feature-work-on-development)
8. [Phases](#8-phases)
9. [Mobile scope](#9-mobile-scope)
10. [Progress log](#10-progress-log)

---

## 1. Goal

Add native clients to the existing Django API, without breaking the web
portal at any point. In this order:

1. **Desktop (Windows and macOS):** an Electron shell around the deployed web
   portal. Built first: it reuses the whole web portal and needs only one
   small backend change (sessions that do not sign out, Phase 1.4).
2. **iOS and Android:** one React Native app (Expo).
3. **Web:** stays the main experience throughout. Before mobile chat and the
   larger mobile screens, it is moved to `apps/web/` and its data and chat
   logic are pulled out into shared packages used by web and mobile.

Voice and video calls are built in the native apps only (never in the web
portal), as the last phase.

## 2. Decisions already made

Do not reopen these unless the user does.

| Topic | Decision |
|---|---|
| Order | **Desktop first**, then mobile (2026-12-04). |
| Desktop | **Electron**, for **Windows and macOS** (2026-12-04), loading the production web portal URL. Not React Native for Windows/macOS, not Tauri. Unsigned test builds until the signing accounts exist (open decision 5). |
| Desktop identity | App id **`com.incelworkspace.desktop`**, name **Incel Workspace** (2026-12-04). Used for the macOS bundle id, the Windows app id (notifications), installers and the window title. |
| Native sessions | **A native app (desktop or mobile) never signs out by itself** (2026-12-04): no inactivity sign-out and no fixed session length. The session ends only when the person signs out, changes or resets their password, or is disabled, or the app is not opened for **30 days**. **Chat stays unlocked while the app is in use and locks after 1 day without activity** (then the PIN is needed). The web portal in a browser keeps its current rules (1-hour inactivity sign-out, chat as today). How it works: Phase 1.4 (desktop), Phase 2.1 and Phase 7 (mobile). |
| Mobile app lock | An **optional biometric lock** (Face ID, fingerprint, falling back to the phone's own passcode) that each person can turn on in the app's settings; off by default (2026-12-04). It guards opening the app, not chat: chat keeps its own PIN rule. Phase 4. |
| Mobile | React Native with **Expo** (development builds, not Expo Go), **expo-router**, **TypeScript**. |
| Repository | One monorepo. **npm workspaces** (the project already uses npm). `api/` stays at the root. |
| Web location | `portal/` moves to `apps/web/`, as its own careful change (Phase 5), when the user announces a pause in web work. |
| Sharing | Data access, types, business rules, chat crypto and chat state are shared between web and mobile. **UI is not shared.** Web keeps Tailwind/Radix; mobile uses NativeWind. No Tamagui, no react-native-web. Desktop shares everything with web because it *is* the web portal. |
| Server state | TanStack Query in `@incel/queries`, used by web and mobile. |
| API types | Generated from an OpenAPI schema (`drf-spectacular`). |
| Push | Mobile: native device tokens (FCM for Android, APNs through FCM for iOS), sent by our own backend. **Not** the Expo push service. Web push stays as it is. Desktop: no push service; the running app shows notifications itself (Phase 1.3). |
| Chat crypto | Same design as web (`docs/CHAT_SPEC.md`): one key pair per user, PIN + portal password double lock (PIN-only was rejected), recovery code. Mobile uses `react-native-libsodium`; desktop uses the web's own code unchanged. |
| Chat keys on device | Mobile: Keychain (iOS) / Keystore (Android), not the web's IndexedDB + server session secret. Desktop: same as web (IndexedDB + session secret). |
| Calls | Native only. WebRTC (`react-native-webrtc` on mobile, Electron's own WebRTC on desktop), signalling over the chat WebSocket, a TURN relay off CapRover, CallKit / ConnectionService, VoIP push. SFU only for group calls, later. |
| Environments | There is **no staging**. Everything merged to `main` goes straight to production. Mobile and desktop are developed against a **local** API and local web portal, never production. Only release builds of the desktop app point at the production portal. |

## 3. Open decisions

Ask the user before implementing anything that depends on these. When one is
decided, move it to section 2 with the date.

1. **Session policy for desktop and mobile.** Decided 2026-12-04 (section 2):
   no automatic sign-out, 30 days unused ends the session, chat locks after
   1 day without activity, and the mobile app has an optional biometric lock.
2. **Voice note and video formats.** Chrome (and so the desktop app) records
   `audio/webm;codecs=opus`, which iOS cannot play. Options: every client
   records AAC in MP4; or the mobile app includes a player for WebM/Opus. The
   same question for videos. Needed before mobile chat (Phase 7).
3. **App identifiers and accounts.** The desktop id and name are decided
   (section 2). Still open: mobile bundle id / package name (for example
   `com.incelworkspace.mobile`); whether the Apple Developer account is
   personal or the company's (as a company it needs a D-U-N-S number, which
   can take a week or two, and the account name is what staff see as the
   app's publisher); Google Play account; Firebase project. Needed before
   Phase 4 can produce installable mobile builds, and the Apple account before
   the macOS app can be signed.
4. **Store distribution for mobile.** Public stores, or private (Apple Business
   Manager / managed Google Play).
5. **Desktop signing and updates.** Windows code-signing certificate (check
   whether Incel Group qualifies for Microsoft Trusted Signing before relying
   on it), Apple Developer ID certificate and notarization, and where updates
   are published. Building and testing do not wait for this; releasing to
   staff does.
6. **Chat push previews on mobile.** First release shows plain "New message"
   pushes (decided default). Whether and when to add decrypted previews (iOS
   Notification Service Extension, Android data-message handler). Desktop
   shows previews from the start, because the page has already decrypted the
   message.
7. **API schema access.** Whether `GET /api/v1/schema` is open to signed-in
   users or available in debug only (Phase 2.4).

## 4. Target repository layout

This is the end state. Folders appear as their phase is reached.

```text
incel-portal/
├── package.json                  npm workspaces: apps/*, packages/* (Phase 3)
├── package-lock.json             one lockfile for all JavaScript
├── tsconfig.base.json
├── .github/workflows/
│   ├── ci-cd.yml                 api + web (as today) + schema drift check
│   ├── desktop.yml               Electron builds for Windows and macOS (Phase 1)
│   └── mobile.yml                lint, typecheck, EAS builds
├── api/                          Django (location unchanged)
├── apps/
│   ├── desktop/                  Electron shell (Phase 1)
│   │   ├── src/main.ts           window, tray, navigation and permission rules, notifications, updates
│   │   ├── src/preload.ts        window.incelDesktop bridge
│   │   ├── build/                icons, macOS entitlements
│   │   ├── electron-builder.yml
│   │   └── package.json          own package until Phase 3 adds the workspace
│   ├── web/                      today's portal/ (Phase 5)
│   │   └── lib/platform/         web adapters (libsodium-wrappers, IndexedDB, web push, Blob uploads, MediaRecorder)
│   └── mobile/                   Expo app (Phase 4)
│       ├── app/                  expo-router; paths mirror web paths
│       ├── components/
│       ├── lib/platform/         native adapters (react-native-libsodium, Keychain, FCM/APNs, file URIs, audio)
│       ├── plugins/              Expo config plugins (notification extension, CallKit later)
│       ├── app.config.ts
│       └── eas.json
├── packages/                     (Phase 3)
│   ├── api-client/               @incel/api-client: HTTP, generated types, one module per API area, upload helper
│   ├── queries/                  @incel/queries: TanStack Query hooks
│   ├── chat-core/                @incel/chat-core: crypto, payloads, chat API, socket, chat state, platform interfaces
│   ├── domain/                   @incel/domain: pure rules (roles, status flow, Lagos dates, formatting, error parsing)
│   ├── tokens/                   @incel/tokens: brand colours, spacing, type scale
│   └── config/                   shared eslint and tsconfig presets
└── docs/
    ├── NATIVE_APPS_PLAN.md       this file (tracked)
    ├── DESKTOP.md                (Phase 1)
    └── MOBILE.md                 (Phase 4)
```

Where today's code goes:

| Today | Destination |
|---|---|
| `portal/` | `apps/web/` |
| `portal/lib/api/*` and the `apiClient` calls inside pages | `packages/api-client` |
| The S3 presigned upload step (copied into about 9 places, not counting chat) | `packages/api-client/src/upload.ts` |
| Data loading inside pages | `packages/queries` |
| `portal/lib/chat/crypto.ts`, `payload.ts`, `api.ts`, `socket.ts` | `packages/chat-core` |
| State logic in `components/chat/chat-provider.tsx` | `packages/chat-core/src/store` (a thin provider stays per app) |
| `portal/lib/chat/keystore.ts`, `voice.ts`, `public/sw.js`, `chat-push.js` | `apps/web/lib/platform` / `apps/web/public` (web only) |
| `getUserRoleLabel`, date helpers, `api-errors.ts`, `lockout.ts` | `packages/domain` |

## 5. Branches and how the work is shared

Only one branch is worked on at a time. The user switches between branches;
there is no second checkout and no second local database.

| Branch | Holds | Who |
|---|---|---|
| `main` | Production. Deployed automatically on push. | Merged into from `development` only. |
| `development` | Day-to-day work and features (for example service requests). | The feature agent. |
| `feature/native-apps` | All native work: the desktop app, backend support for native clients, the workspace scaffold, `packages/*`, `apps/mobile`, and later the move and extraction. | The native agent. |
| `native/<topic>` | Only when needed: a short branch from `development` for a backend change found after Phase 3 has started (see rule 4). | The native agent. |

Rules:

1. **Before a branch switch, the working tree must be clean.** The agent lists
   what is uncommitted and the user commits or stashes it. Agents never commit,
   stash or switch branches themselves. If you find uncommitted changes at the
   start of a session, stop and ask the user whose they are.
2. **Check the branch first.** Run `git branch --show-current` at the start of
   every session and confirm it is the branch your task belongs to.
3. **Keep `feature/native-apps` current.** At the start of each native session,
   and after every feature ships, ask the user to merge `development` into it
   (merge, not rebase: the branch is long-lived). Resolve any conflicts the
   merge leaves, then the user commits.
4. **When `feature/native-apps` is merged into `development`.** A merge takes
   everything on the branch, so it is merged only at points where everything
   on it is ready for production:
   - At the end of Phase 1: the branch holds only the desktop app and its small
     web change. The web change must be in production before desktop release
     builds are given to staff.
   - After each Phase 2 item: the branch then holds only desktop and finished
     backend changes, so each backend change ships on its own, small.
   - Phase 3 starts only after the last Phase 2 merge. From then on the branch
     holds unfinished mobile code and is **not** merged into `development`
     until the user says so. Its pieces reach `development` through planned
     PRs (Phase 5 onwards).
   - A backend change needed after Phase 3 has started (a fix found while
     building mobile, or the iOS half of 2.3) goes on a short `native/<topic>`
     branch from `development`, merged back into `development`, and reaches
     `feature/native-apps` through rule 3.
   - The user does every merge, when the agent says the branch is at one of
     these points.
5. Commits and pushes happen only when the user asks.
6. This plan is `docs/NATIVE_APPS_PLAN.md`, tracked in git. Sections 1–9 are
   changed on `development` only, in their own commits; `feature/native-apps`
   gets them through rule 3. Section 10 is changed on `feature/native-apps`
   only, by adding rows at the bottom (work on a `native/<topic>` branch is
   logged there after the next rule 3 merge). If a rule needs to change while
   you are on `feature/native-apps`, tell the user instead of editing it there.
7. **Never run two agents at the same time in this checkout.** There is one
   working tree and one local database. Two sessions at once can put changes
   on the wrong branch or break each other's test database. Finish or stop one
   session before starting the other.

## 6. Rules for every agent

### Compatibility (no staging)

- **The web portal must keep working after every change on every branch that
  can reach `main`.** No change to an existing endpoint's path, request or
  response shape. New behaviour is opt-in (a new endpoint, a new optional
  field, or a native-only mode). Web changes made for the desktop app change
  nothing in a normal browser.
- **Migrations are additive only:** new tables, or new columns that are
  nullable or use `db_default` (not only `default=`: Django fills `default` in
  Python and leaves the database column without one, so code on another
  branch that doesn't know the column can't insert rows into the shared local
  database). No renames, no drops, no new required columns
  on existing tables, no data rewrites, unless the user approves a specific
  plan. This also keeps one local database usable on every branch.
- If two branches add a migration to the same Django app, whoever merges
  second adds a merge migration (`makemigrations --merge`) and checks
  `makemigrations --check --dry-run`. Native backend work stays in
  `accounts`, `notifications`, `chat` and new apps, away from
  `service_requests` and `clients`.

### Existing project rules (unchanged)

- API conventions: no trailing slashes, `search` for text search, `<name>_id`
  for references, shared pagination and error shapes, `PATCH` for partial
  updates (no `PUT` for new endpoints).
- A backend test for every new rule or fixed bug; update
  `api/common/tests/test_rbac_matrix.py` when access rules change.
- `docs/DOCUMENTATION_POLICY.md` applies: a change is not finished until the
  README and `docs/TECHNICAL_DOCUMENTATION.md` describe it. Desktop and mobile
  get `docs/DESKTOP.md` and `docs/MOBILE.md`.
- Uploads go to S3 only when the user submits, never when a file is picked.
  Local environments use the dev S3 prefix.
- User ids are integers.
- Business time zone is Africa/Lagos.
- Plain, direct English in UI text and docs.

### Shared packages

- Nothing in `packages/*` imports `react-dom`, `next`, `react-native`, `expo-*`,
  `electron`, or uses browser globals (`window`, `document`, `localStorage`,
  `indexedDB`, `navigator`). React itself is allowed in `@incel/queries` and
  the chat store.
- Anything that differs by platform is an **interface in the package** and an
  **implementation in each app's `lib/platform/`** (for example `Sodium`,
  `KeyStore`, `TokenStore`, `AppVisibility`, `FileSource`, `AudioRecorder`).
- The HTTP client takes its auth strategy from the app: cookies on web, Bearer
  token on native. Packages never read tokens themselves.
- Generated API types are never edited by hand. Regenerate them.

### Security

- Tokens on mobile are stored only in Keychain/Keystore (`expo-secure-store`),
  never in AsyncStorage, files or logs.
- Chat private keys and the password secret on mobile are stored the same way,
  and wiped on sign-out.
- Decrypted chat files written to disk for viewing are temporary and deleted
  after use.
- Electron:
  - `contextIsolation: true`, `nodeIntegration: false`, `sandbox: true`,
    `webSecurity` left on; no remote module.
  - The window may only navigate within the portal origin. Links to anything
    else (internal applications, shared summary links, other sites) open in
    the system browser with `shell.openExternal`, http(s) only.
  - `blob:` URLs created by the portal (decrypted chat files) open in an app
    window or go through the save dialog; they never go to the system browser
    (it cannot open them) and are never allowed from any other origin.
  - Permissions are granted only to the portal origin, and only microphone
    (voice notes) and notifications. Everything else is refused.
  - The preload script exposes only the small `window.incelDesktop` API
    described in Phase 1.3. Every message from it is checked in the main
    process (types, lengths, and links must be portal paths starting with `/`).
  - Developer tools only in development builds.
- Never add the native client header (Phase 2.1) to `CORS_ALLOW_HEADERS`: that
  is what stops a web page from asking for tokens in a response body.

### Definition of done (every change)

- Backend: ruff clean, `manage.py check`, missing-migration check, tests pass.
- Web: `npm run lint` and `npm run build` pass; e2e for anything touched.
- Desktop: typecheck and lint pass; Windows and macOS builds succeed in CI.
- Shared packages and mobile: typecheck and lint pass.
- Docs updated per the documentation policy, and section 10 of this file.

## 7. Rules for feature work on `development`

The feature agent does not build native code, but these keep the later
extraction cheap:

1. **New API calls go in `portal/lib/api/<area>.ts`**, never directly in a page
   or component. Pages call those functions.
2. **New types for API data go next to those functions** (or in
   `portal/lib/api/types.ts`), not inline in the page.
3. **Business rules** (who can do what, status changes, date and time rules)
   go in a plain function in `portal/lib/` that takes data and returns data,
   not inside JSX or a component's state handling.
4. **No new copies of the S3 upload step.** About 9 places have their own copy
   today (not counting chat); `uploadEvidence` in
   `portal/lib/api/service-requests.ts` is tied to evidence and can't be
   reused as it is. The next time an upload is needed, add one general helper
   in `portal/lib/` and use it.
5. **New backend endpoints** follow the API conventions and are documented as
   usual; that is all the native apps need from them.
6. **Do not move, rename or restructure `portal/`**, and do not add a root
   `package.json`. That is Phase 3's and Phase 5's job.
7. Keep migrations additive (section 6) so the local database works on both
   branches.
8. Phase 1 adds a small desktop hook to `portal/components/notification-center.tsx`,
   `portal/components/chat/chat-provider.tsx`, the idle timer in
   `portal/app/(portal)/layout.tsx` and a new `portal/lib/desktop.ts`, and
   changes `LoginView` and `RefreshTokenView` in `api/accounts/views_api.py`.
   Expect them in the next rule 3 merge; keep them working if you change
   those files.

## 8. Phases

Each phase lists where it happens. Do them in order unless the user says
otherwise. Mark progress in section 10.

### Phase 0: Set-up

Where: `development`, then create `feature/native-apps` from it.

- [x] This file in `docs/`, tracked.
- [ ] Root `CLAUDE.md` / `AGENTS.md` pointing every agent to this file.
- [ ] `feature/native-apps` created from `development`.

### Phase 1: Desktop app (Windows and macOS)

Where: `feature/native-apps`, merged into `development` when the phase is done
(section 5, rule 4). The only backend change is the desktop session (1.4).

Before releasing to staff: open decision 5 (signing and updates).

Needed by the user: a Windows machine (the WSL host is fine) and **a real Mac**
for testing. Builds run in GitHub Actions; macOS builds can only be made on
macOS, and macOS runner minutes cost more on a private repository.

**1.1 Shell**

- `apps/desktop` with its own `package.json` (it joins the workspace in
  Phase 3), TypeScript, current stable Electron and `electron-builder`.
- `appId: com.incelworkspace.desktop`, `productName: Incel Workspace`; the
  same id is set as the Windows app user model id so notifications show the
  right name and icon. Icons from the existing logo (`portal/app/icon.png`).
- Loads the portal URL: production for release builds (set at build time),
  `http://localhost:3000` (or an env variable) in development. Same origin as
  the web portal, so cookies, the Origin check and the chat WebSocket work
  unchanged.
- One instance only (a second launch focuses the first). Remembers window size
  and position.
- Tray icon on Windows, menu-bar icon and dock on macOS. Closing the window
  hides it and the app keeps running; Quit is in the tray menu (and the app
  menu on macOS). Option to start at login.
- An offline page when the portal cannot be reached, with a retry.
- After sleep or a network change, the page reconnects (the chat socket already
  reconnects with back-off; confirm it, and reload if it does not).

**1.2 Navigation, permissions, files**

- Navigation, `blob:` and permission rules exactly as section 6 (Security).
- Downloads (CSV exports, summary PDFs, chat file Save) go through a save
  dialog. Check that chat's `showSaveFilePicker` path and the plain-download
  fallback both work.
- Chat file "Open" for passive types (`canOpenInBrowser` in
  `portal/lib/chat/media.ts`) opens in an app window; everything else is
  saved, as in the browser.
- macOS: `NSMicrophoneUsageDescription` and the audio-input entitlement, so
  voice notes can record.

**1.3 Notifications and badge (needs a small web change)**

- Preload exposes `window.incelDesktop`: `version`, `notify({title, body, link})`,
  `setBadge(count)`. Clicking a notification shows and focuses the window and
  opens `link` (portal paths only).
- Web change, in `portal/` on this branch:
  - `portal/lib/desktop.ts`: detects `window.incelDesktop`; does nothing in a
    normal browser.
  - Notification centre: on each poll, notify for unread notifications that
    were not there before (never for what is already there when the app
    opens).
  - Chat: notify for new messages from others in conversations that are not
    muted, unless that conversation is open and the window is focused. The
    preview uses the decrypted text only when "Show message previews in
    notifications" is on, as with web push.
  - Badge: unread notifications plus unread chats that are not muted.
  - Don't offer browser push inside the desktop app (Electron has no push
    service; the subscription would fail).
- Browser behaviour must not change at all; e2e passes.
- README and `docs/TECHNICAL_DOCUMENTATION.md` describe the web change.

**1.4 Session: never signs out by itself (backend and web change)**

Today three things end a session: the web page's own 1-hour idle timer
(`portal/app/(portal)/layout.tsx`), the server refusing a refresh after an
hour without activity (`RefreshTokenView`), and the refresh token's 12-hour
lifetime. None of them may end a desktop session.

- **Recognising the desktop app.** The shell adds `IncelWorkspace/<version>`
  to its User-Agent (`app.userAgentFallback`); page scripts cannot change the
  User-Agent. At sign-in, `LoginView` sees it and puts a `client: "desktop"`
  claim in the refresh token. From then on the claim decides, not the
  User-Agent. (Someone could fake the User-Agent in a normal browser; that
  only makes their own session last longer, it gives no access they don't
  already have. Recorded here as accepted.)
- **Server, for refresh tokens with `client: "desktop"` only:**
  - `RefreshTokenView` skips the 1-hour inactivity check.
  - Rotated refresh tokens keep the claim and get a long lifetime that
    restarts on every refresh (sliding): `NATIVE_REFRESH_TOKEN_LIFETIME`,
    default 30 days. The app refreshes every few minutes while running, so in
    practice it only expires if the app is not opened for 30 days. Cookie
    `max_age` matches.
  - Unchanged: access tokens last 5 minutes; signing out, a password change or
    reset (which signs out everywhere) and disabling the user still end the
    session at once; every refresh still checks the user is active.
  - Tests: desktop tokens survive more than an hour idle and more than 12
    hours; browser tokens behave exactly as today; the claim survives
    rotation; disabled users and blacklisted tokens are refused.
- **Web, only when `window.incelDesktop` exists:** the 1-hour idle timer and
  its "signed out for inactivity" redirect are switched off. In a browser
  nothing changes.
- **Chat: unlocked while in use, locks after 1 day without activity.** Today
  (web) the chat key is kept in IndexedDB sealed with a server secret that
  lasts 12 hours from unlocking, whatever the person does; an open page keeps
  the key in memory until it reloads; every sign-in forgets the key. For
  desktop only:
  - Session secrets made by a desktop session (the `client` claim, which the
    access token carries too) last 24 hours and **slide**: each read or touch
    restarts the 24 hours. New `POST chat/session-secrets/<id>/touch`;
    browser secrets keep their fixed 12 hours.
  - While the person is active in the app (the same activity signals the web
    idle timer uses), the page touches its secrets at most every 15 minutes.
  - After 24 hours without activity the page clears the key from memory and
    shows the PIN screen, even if it was never reloaded.
  - The password secret is the other half of the lock, not the lock itself,
    so on desktop its server secret slides with the sign-in instead (30 days).
    After a day away chat asks only for the PIN, not the password too.
  - Tests: desktop secrets slide, browser secrets don't; touch refused for
    another user's secret.
- `docs/TECHNICAL_DOCUMENTATION.md` (sessions and access control),
  README and `docs/DESKTOP.md` describe the rule.

**1.5 Builds**

- `.github/workflows/desktop.yml`: lint and typecheck on every pull request
  that touches `apps/desktop`; installers on tags `desktop-v*`:
  - Windows: NSIS installer, x64, on `windows-latest`.
  - macOS: DMG and ZIP, universal (Apple Silicon and Intel), on `macos-latest`.
  - Installers uploaded as workflow artifacts.
- Unsigned until open decision 5. macOS builds get the automatic ad-hoc
  signature (Apple Silicon needs it). Testers open them with: Windows
  "More info → Run anyway"; macOS System Settings → Privacy & Security →
  "Open Anyway".
- When the Apple account exists: Developer ID Application certificate,
  hardened runtime, notarization; certificate and App Store Connect API key as
  GitHub secrets. Only build settings change, no code.
- When a Windows certificate exists: sign the installer the same way.

**1.6 Updates**

- `electron-updater`, publishing to the place chosen in open decision 5. The
  portal's content updates itself on every web deploy, so only the shell
  needs updating, rarely.
- macOS automatic updates only work for signed apps, so on macOS they start
  after signing; until then, a new version is a reinstall.

**1.7 Testing (on real Windows and a real Mac)**

- Sign in, sign out, inactivity sign-out, password reset link (opens in the
  browser).
- Tasks, reports, support, uploads, CSV export and PDF download.
- Chat: unlock, send and receive, photos, files (Open and Save), voice note
  record and play, reactions, typing and presence.
- Notifications for portal items and chat, clicking them, badge, muted chats.
- Tray or menu bar, close to tray, Quit, start at login, single instance.
- External links open in the browser; internal applications open in the browser.
- Sleep and wake, network loss and return.

**1.8 Docs and release**

- `docs/DESKTOP.md`: running locally against the local portal, building,
  installing unsigned test builds, signing, releasing.
- End of phase: the user merges `feature/native-apps` into `development`
  (section 5, rule 4). The web change goes to production with the next
  release (the session change must be live before staff use the app);
  desktop installers for staff come after that, once open decision 5 allows.

### Phase 2: Backend support for native clients

Where: `feature/native-apps`, merged into `development` after each item
(section 5, rule 4). Every item is additive; the web portal's behaviour does
not change. The desktop app does not need any of this; mobile does.

**2.1 Native token mode**

- A request carrying `X-Client: native` to `auth/login`, `auth/refresh`,
  `auth/change-password` and `auth/password-reset/confirm` (wherever tokens
  are issued today) gets `{access, refresh}` in the response body and **no
  cookies**. Without the header, behaviour is exactly as today.
- Refuse native mode when the request has an `Origin` header (a browser).
- `auth/refresh` and `auth/logout` already read the refresh token from the
  body (`_refresh_token_from`); keep that.
- Sessions follow the native rule (section 2): tokens issued in native mode
  carry a `client: "mobile"` claim and are treated like desktop tokens in
  Phase 1.4 (no inactivity check, sliding `NATIVE_REFRESH_TOKEN_LIFETIME`).
  Reuse the Phase 1.4 code; don't write a second version.
- Tests: tokens in body only with the header; no header means cookies only;
  Origin plus header refused; refresh rotation and blacklisting work by body.

**2.2 Chat WebSocket for native clients**

- `ChatConsumer.connect` closes with 4003 unless `Origin` is in
  `CORS_ALLOWED_ORIGINS`, which native clients cannot satisfy.
- `POST chat/ws-ticket` records whether the request was authenticated by the
  `Authorization` header (native) or by cookie (web), stored with the ticket in
  the cache.
- The consumer skips the Origin check only for native tickets. Web tickets keep
  the check.
- Tests for both kinds of ticket, reuse refused, expired ticket refused.

**2.3 Device push**

- New `DeviceToken` model (in `notifications`): user, platform
  (`ios`/`android`), token (unique), app version, created/updated, last used.
- Endpoints: `POST notifications/devices` (register or refresh; same token moves
  to the current user), `DELETE notifications/devices/<id>`. Signing out from
  the app deletes its token.
- Sending through FCM HTTP v1 (`firebase-admin`, credentials from an env var).
  `push_to_user` sends to web subscriptions and devices; tokens FCM reports as
  unregistered are deleted. Runs in Celery like web push today.
- Payload: title, body, the notification's `link_url`, and for chat the same
  ids web push carries (still encrypted; no readable text from the server).
- Muted conversations and pending group members get no push, as on web.
- Config documented: env vars, how to create the Firebase service account.
- Android can be tested once there is a Firebase project; iOS also needs the
  Apple push key (open decision 3). Don't mark 2.3 done until both platforms
  are tested. If iOS is still waiting when the rest of Phase 2 is done, merge
  the Android-tested change, start Phase 3, and finish iOS later on a
  `native/<topic>` branch (section 5, rule 4).

**2.4 API schema**

- Add `drf-spectacular`; serve `GET /api/v1/schema` (who may read it is open
  decision 7) and a management command that writes
  `packages/api-client/openapi.json`.
- Fix serializers and views that produce a wrong or empty schema, without
  changing responses.
- CI fails if the committed schema differs from the generated one (added once
  `packages/api-client` exists).

**2.5 Deep links (needs open decision 3)**

- `apple-app-site-association` and `assetlinks.json` served by the web app at
  `/.well-known/`.
- One table, kept in `@incel/domain`, mapping web paths (`/tasks/:id`,
  `/support/:id`, `/chat/:conversationId`, `/reports/...`, set-password and
  reset links) to app screens.
- If open decision 3 is still waiting, this item can move to a
  `native/<topic>` branch later, like the iOS half of 2.3.

### Phase 3: Workspace scaffold

Where: `feature/native-apps`. Starts only after the last Phase 2 merge.

- Root `package.json` with workspaces `apps/*` and `packages/*` only
  (**not** `portal/`), root `tsconfig.base.json`, root `.gitignore` entry for
  `node_modules/`. `apps/desktop` joins the workspace; check its build and CI
  still work.
- `packages/config`, `packages/tokens` (brand blue and the existing palette
  taken from the web's CSS variables), `packages/domain`, `packages/api-client`
  (HTTP client with injected auth strategy, error parsing, upload helper,
  generated types), `packages/queries`.
- At this point the packages are new code copied from the web's logic; the web
  does not use them yet (that starts in Phase 6).
- Copy as little as possible: only what the mobile shell needs (sign-in, `/me`,
  notifications). Rules copied now drift from the web until Phase 6, because
  `development` keeps changing them.

### Phase 4: Mobile app shell

Where: `feature/native-apps`.

- Expo app in `apps/mobile`: expo-router, NativeWind, TanStack Query,
  development build (needed for native modules).
- Sign-in, forgot password, set/reset password from emailed links; tokens in
  `expo-secure-store`; refresh on 401 with one shared in-flight refresh;
  sign-out; the lockout messages the web shows.
- `/me` and `/me/permissions` drive which tabs and screens show.
- Optional biometric lock (section 2), with `expo-local-authentication`:
  - A switch in the app's settings, off by default, offered only when the
    phone has Face ID, a fingerprint or a passcode set up. Turning it on asks
    for the biometric once to confirm.
  - When on, the app asks for it when opened and when it comes back after
    more than 1 minute in the background. Until it succeeds, the screen is
    covered, so nothing shows behind it (also in the app switcher).
  - Falls back to the phone's passcode. If it is cancelled, the app stays
    covered with a "Unlock" button and a "Sign out" option.
  - The setting is per phone, stored on the phone; it is not sent to the
    server. It does not unlock chat: chat still asks for its PIN after a
    day without use.
  - iOS needs `NSFaceIDUsageDescription`.
- Push registration (`expo-notifications`, native device token, sent to 2.3).
  Tapping a notification opens the screen for its `link_url`.
- Tabs: Home, Tasks, Chat, Notifications, More.
- `docs/MOBILE.md`: setup, running against the local API, builds.

### Phase 5: Move `portal/` to `apps/web/`

Where: its own PR. **Only when the user announces a pause in web work:** no
open web changes on any branch, and no web feature planned for the next few
days. Service requests will keep changing after the team review, so check with
the user first.

1. One commit that is a pure move (`git mv portal apps/web`), no content
   changes, so git history follows the files.
2. A second commit that fixes every path:
   - `.github/workflows/ci-cd.yml`: `working-directory`, `cache-dependency-path`,
     Docker `context`/`file`, e2e report paths.
   - Workspaces: add `apps/web`; its lockfile becomes the root lockfile.
   - `apps/web/Dockerfile`: with workspaces the lockfile is at the root, so the
     build context becomes the repository root (or a pruned copy). Image names
     stay the same, so CapRover needs no change; confirm.
   - `scripts/copy-sodium.mjs`, `playwright.config.ts`, `e2e/scripts/*` paths.
   - `.prettierignore`, `.gitignore`, README, `docs/TECHNICAL_DOCUMENTATION.md`,
     `apps/web/e2e/README.md`.
3. Verify before merging: lint, build, full e2e, the Docker image builds and
   starts locally, chat push still loads libsodium from `/vendor`, the desktop
   app still loads the local portal.
4. After deploying: sign in, open a task, send a chat message, receive a push,
   and check the desktop app against production.
5. Then merge `development` into `feature/native-apps`.

### Phase 6: Shared code, one area at a time

Where: `feature/native-apps`, merged into `development` area by area through PRs
the user approves.

Order: tasks (including recurring and review), to-dos, notifications, daily
reports, weekly summaries, goals, support, my assets, applications (launch
list), service requests, profile.

Service requests goes late because it is still changing. Before extracting any
area, check with the user that no web changes for it are planned.

For each area:

1. Move its API calls from the web pages into `@incel/api-client`, its hooks
   into `@incel/queries`, its rules into `@incel/domain`.
2. Switch the web pages to them. **No visible change on the web** (and so none
   in the desktop app). e2e passes.
3. Build the mobile screens for that area on the same hooks.
4. Docs and section 10 updated.

### Phase 7: Chat on mobile

Where: `feature/native-apps`.

- Before starting: confirm `react-native-libsodium` provides every function
  `lib/chat/crypto.ts` uses: `crypto_pwhash` (Argon2id), `crypto_box_*`,
  `crypto_secretbox_*`, `crypto_aead_xchacha20poly1305_ietf_*`,
  `crypto_secretstream_xchacha20poly1305_*`, `crypto_generichash`, base64
  helpers. Report any gap to the user before working around it.
- Move crypto, payloads, chat API, socket and the state logic of
  `chat-provider.tsx` into `@incel/chat-core` behind platform interfaces; the
  web and the desktop app keep working unchanged (e2e and manual check of
  chat, including desktop chat notifications).
- Native sign-in derives the password secret exactly as web does
  (`derivePasswordSecret`) and keeps it in the Keychain.
- Chat locks after 1 day without using the app (section 2): the app records
  when it was last used; on opening or returning to it after more than 24
  hours, it removes the unlocked key from memory and the Keychain and asks
  for the PIN.
- Feature parity, in this order: unlock, setup, recovery; conversation list;
  messages (send, edit, delete, reply, reactions, read receipts, typing,
  presence); groups; photos and files; voice notes (after open decision 2);
  link previews; mute, archive, hide; forwarding.
- Encrypted message, reaction and file formats stay byte-for-byte compatible
  with web. Cross-test: web to mobile and mobile to web for each message kind.
- Pushes show "New message" until open decision 6 is settled.
- `docs/CHAT_SPEC.md` updated for native key storage and push.

### Phase 8: Calls

Where: `feature/native-apps` plus `native/<topic>` backend branches (section 5,
rule 4). Plan in detail with the user before starting.

- 1:1 voice and video over WebRTC; signalling events on the chat WebSocket;
  TURN (coturn on a separate server, or hosted) with short-lived credentials
  from an API endpoint; CallKit (iOS) and ConnectionService (Android); VoIP
  push (PushKit) for incoming calls; desktop through Electron's WebRTC (only
  while the desktop app is running, since it has no push).

### Phase 9: Mobile release

- Store listings or private distribution (open decision 4), privacy labels,
  release builds through EAS, a release checklist in `docs/MOBILE.md`.

## 9. Mobile scope

The phone app is for checking and acting on the move (`PRODUCT.md`). Admin
work stays on web and desktop. The desktop app is the full web portal, so it
has everything.

| In the mobile app | Web and desktop only |
|---|---|
| Sign-in, password reset, change password, profile photo | Users |
| Dashboard | Departments, units, teams |
| Tasks: view, create, update status, comment, approve or send back | Applications admin and access rules |
| Recurring schedules: view, pause, resume | Inventory management and maintenance |
| To-dos, goals | Audit logs |
| Daily reports: write and read | Credit client import |
| Weekly summaries: read | |
| Support: raise, reply, confirm | |
| My assets | |
| Applications: open | |
| Service requests: view, submit, approve | |
| Notifications | |
| Chat, and later calls | |

The organization summary for executives is read-only and can be added later if
the user asks.

## 10. Progress log

Update this table when a step starts or finishes (date, branch, short note).
Newest at the bottom.

| Date | Phase / item | Branch | Status | Note |
|---|---|---|---|---|
| 2026-12-04 | Plan written | `development` | Done | This file, in `docs/`, tracked. |
