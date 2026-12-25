# GoGuardian Chrome Extension 4.1.249 — Complete API Reference

A consolidated reference reconstructed from the deobfuscated extension bundles
(webcrack-unpacked). Covers the auth model, token, every HTTP endpoint,
realtime channels, data collection, and the access-control model.

> Scope note: this documents the **protocol** for research/transparency. It is
> not a replay toolkit — every data route requires a valid, server-signed bearer
> token that is only minted for the enrolled device + signed-in Google account.

---

## 1. Networking architecture

- **Core fetch wrapper:** `zl(path, init)` in `background/96651.js` → `fetch(pathPrefix + path)`, throws on non-2xx, decodes gRPC-style errors.
- **Query serializer:** `oX(obj)` — flattens an object to `URLSearchParams` (used by every GET).
- **Requester class** (`D` in `background/7793.js`): binds each route to a service host via `wrapRoute(service, routeFn, opts)`, which:
  - sets `pathPrefix` = the service's host,
  - adds `Extension-Version: 4.1.249` and `Authorization: Bearer <token>`,
  - sets `credentials: "include"`,
  - gzip-compresses the body when the service enables it,
  - retries with exponential backoff (min 1s, max 10s, jitter 0.5, factor 2),
  - on `401`/`Unauthenticated`, forces one re-sign-in then retries.
- **sessionType per route:** `"any"` (anonymous device session allowed) or `"identified"` (signed-in student/teacher required).

### Service hosts (`background/42435.js`, production)

| Service | Host | Compression |
|---|---|---|
| ExtensionGateway | `https://prod-ext-gateway.goguardian.com` | gzip |
| Zephyr | `https://prod-zephyr.goguardian.com` | gzip |
| Panther | `https://panther.goguardian.com` | — |
| ExtScreenshots | `https://screenshots.goguardian.com` | — |
| BeaconGoFullpagePredictor | `https://beacon-fullpage-predictor.goguardian.com` | gzip |
| Inquisition | `https://inquisition.goguardian.com` | — |
| Whiteboard | `https://whiteboard.goguardian.com` | — |
| GoX3Predictor | `https://prod-go-x3-predictor.goguardian.com` | gzip |
| CountVonCount | `https://countvoncount.goguardian.com` | gzip |
| AIEventsIntakeService | `https://ai-events-intake.goguardian.com` | gzip |
| Checkup (external-msg host) | `checkup.goguardian.com` | — |
| Pusher (realtime) | `ws-goguardian.pusher.com` (app key `4e83de4fd19694be0821`, cluster `goguardian`) | — |

---

## 2. Authentication

No password. The extension gathers device + identity proofs and exchanges them
for a bearer token at the gateway. The gateway verifies them server-side.

### 2.1 Inputs collected (client side)
| Input | Source | File |
|---|---|---|
| `oauth.googleAccessToken` | `chrome.identity.getAuthToken({interactive:false})` | `19847.js` |
| `licenseTag` | `chrome.management.getAll()` filtered to "GoGuardian License"/"Chromium License" extension IDs | `96997.js` |
| `deviceId` / `deviceIdType` | `chrome.enterprise.deviceAttributes.getDirectoryDeviceId()` (ChromeEnterprise) → Windows native host → self-gen UUID | `96997.js`, `12320.js` |
| `identity` | `accounts.google.com/ListAccounts` + `chrome.identity` (ChromeOS) or Windows native host (AD/AzureAD) | `96997.js` |

### 2.2 Sign-in request body (`SignInV2`, `11614.js`)
```jsonc
{
  "licenseTag": "<license-ext-id>",
  "deviceId": "<device id value>",
  "deviceIdType": "ChromeEnterprise | WindowsNativeHost | SelfGenerated",
  "identity": {                         // omitted if none resolved
    "source": "ChromeIdentity | WindowsNativeHost | VirtualStudent | SourceUnknown",
    "email": "...",
    "name": "...",
    "profileId": "<googleProfileId>",   // ChromeOS
    "windowsDirectory": "ActiveDirectory | AzureActiveDirectory | undefined"  // Windows only
  },
  "oauth": {                            // omitted unless token or error present
    "googleAccessToken": "ya29....",
    "googleAccessTokenError": "..."
  }
}
```
Request: `POST /v2/auth/sign-in` → `prod-ext-gateway.goguardian.com`, headers
`Extension-Version`, body gzipped, `credentials:"include"`, **no** Authorization.

### 2.3 Sign-in response
```jsonc
{
  "authToken": "<JWT bearer>",
  "session": {
    "expiresAt": "<ISO>",
    "org":        { "id": "..." },
    "account":    { "id": "...", "email": "..." },   // identified only
    "subAccount": { "id": "..." }                     // identified only
  }
}
```
`D()` → `{type:"identified", token, expiration, orgId, accountId, subAccountId, email}`
or `{type:"anonymous", token, expiration, orgId}`.

Errors (gRPC `FailedPrecondition`, details carry `reason`):
`OrgInactive | AccountInDifferentOrg | ManualSigninRequired | ReasonUnknown`;
`ManualSigninRequired` includes `manualSignInSettings.{signInUrl, allowedUrlPatterns}`
→ extension enters restricted mode, opens the hosted login, then `SignInWithSessionToken`.

### 2.4 The token (JWT)
- `alg: HS512` — **symmetric server secret**; claims are readable but the token
  cannot be forged or modified (any altered claim breaks the signature).
- Claims: `iss:"gg:ext-gateway"`, `iat`, `nbf`, `exp` (~24h lifetime), `jti`
  (unique id, revocable), plus custom claims carrying org/account/subaccount IDs.
- Scoping is **server-side via signed claims** — requests carry no user ID; the
  server derives "who" from the token. This is why a student token can't be
  re-pointed at another student.
- Refreshed via `/v1/auth/refresh-session` before `exp`.

### 2.5 Auth routes (all ExtensionGateway)
| Method | Path | Route |
|---|---|---|
| POST | `/v1/auth/sign-in` | SignIn |
| POST | `/v2/auth/sign-in` | SignInV2 |
| POST | `/v1/auth/refresh-session` | RefreshSession |
| POST | `/v1/auth/sign-in-with-session-token` | SignInWithSessionToken |
| POST | `/v1/auth/sign-out` | SignOut |
| POST | `/v1/auth/dns-on-prem-token` | GetDNSOnPremToken |

---

## 3. All HTTP endpoints by service

### ExtensionGateway — `prod-ext-gateway.goguardian.com`
| Method | Path | Route | Session |
|---|---|---|---|
| GET | `/v1/ext-settings?<q>` | GetExtSettings | any |
| GET | `/v1/policy?<q>` | GetPolicy | any |
| GET | `/v1/pusher/auth?<q>` | GetPusherAuth | identified |
| GET | `/v1/videos/metadata?<q>` | GetVideoMetadata | any |
| POST | `/v1/admin/extensions/sync` | SyncInstalledExtensions | identified |
| GET | `/v1/admin/validate-bypass-password?<q>` | ValidateBypassPassword | identified |
| POST | `/v1/admin/smart-alerts/reports` | CreateSmartAlertsReport | identified |
| GET | `/v1/admin/smart-alerts/explicit-image-model?<q>` | GetSmartAlertsExplicitImageModel | any |
| POST | `/v1/beacon/reports` | BeaconCreateReport | identified |
| GET | `/v1/beacon/notifications?<q>` | GetPendingMLPNotifications | identified |
| POST | `/v1/beacon/notifications/acknowledge` | AcknowledgeMLPNotifications | identified |
| GET | `/v1/teacher/lesson-plans?<q>` | GetLessonPlan | identified |
| POST | `/v1/teacher/taskiness/predict` | TeacherPredictTaskiness | identified |
| GET | `/v1/teacher/chat?<q>` | GetTeacherChatMessages | identified |
| GET | `/v1/teacher/calls/participants?<q>` | GetTeacherCallParticipants | identified |
| PUT | `/v1/teacher/check-in/acknowledge` | AcknowledgeTeacherCheckIn | identified |
| PUT | `/v1/teacher/check-in/submit` | SubmitTeacherCheckInResponse | identified |
| GET | `/ping?<q>` | PingExtensionGateway | — |

### Zephyr — `prod-zephyr.goguardian.com`
| POST | `/v1/entities` | WriteEntitySet | identified |  — activity entities (tabs/windows)
| GET | `/ping?<q>` | PingZephyr | — |

### Panther — `panther.goguardian.com` (URL categorization)
| GET | `/api/v1/ext/fullurl/categories?<q>` | GetCategoriesForURL (v1) | any |
| POST | `/api/v1/urls-categories` | GetCategoriesForURLs | any |
| POST | `/api/v2/categories` | GetCategoriesForURLV2 (wired) | any |
| GET | `/ping?<q>` | PingPanther | — |

### ExtScreenshots — `screenshots.goguardian.com`
| POST | `/v2/activity-snapshots` | UploadEntitySnapshot | any |
| POST | `/v2/snapshots` | UploadTeacherScreenshot | any |
| PUT | `/v2/snapshots/<id>` | UpdateTeacherScreenshotTTL | any |
| GET | `/ping` | PingExtScreenshots | — |

### BeaconGoFullpagePredictor — `beacon-fullpage-predictor.goguardian.com`
| POST | `/v1/beacon/fullpage` | Predict | — |
| POST | `/v2/beacon/fullpage` | PredictV2 (wired as BeaconPredict) | identified |
| POST | `/beacongofullpagepredictor.BeaconGoFullpagePredictor/PredictInternal` | PredictInternal | — |
| GET | `/ping?<q>` | PingBeaconGoFullpagePredictor | — |

### GoX3Predictor — `prod-go-x3-predictor.goguardian.com`
| POST | `/v1/predict` | SmartAlertsPredict | any |
| GET | `/ping?<q>` | PingGoX3Predictor | — |

### Inquisition — `inquisition.goguardian.com` (live classroom mode)
| GET | `/v1/ext/livemode?<q>` | LiveModeV1 | — |
| GET | `/v2/ext/livemode?<q>` | LiveModeV2 | — |
| GET | `/v3/ext/livemode?<q>` | LiveModeV3 (wired as GetLiveClassroomSessions) | identified |
| GET | `/ping?<q>` | PingInquisition | — |

`GetLiveClassroomSessions` is called with **no params** (`{}`); the server scopes
to the token. Response: `{ "liveSessions": [...] }`.

### CountVonCount — `countvoncount.goguardian.com` (telemetry)
| POST | `/v2/logs` | WriteLogs | any |
| POST | `/v2/statsd` | WriteMetrics | any |
| GET | `/ping` | PingCountVonCount | — |

### AIEventsIntakeService — `ai-events-intake.goguardian.com`
| POST | `/v1/submit` | SubmitAIEvent | identified |
| GET | `/ping?<q>` | PingAIEventsIntakeService | — |

### Whiteboard — `whiteboard.goguardian.com`
Not via Requester; Bearer injected by `chrome.webRequest.onBeforeSendHeaders`
(`65564.js`), scoped to:
- `GET/POST /v1/enroll`
- `/v1/download-recording/*`
Request is **cancelled** if no session token present.

---

## 4. Realtime

### Pusher — `ws-goguardian.pusher.com`
- App key `4e83de4fd19694be0821`, cluster `goguardian`. Channel auth via gateway
  `GET /v1/pusher/auth` (lib endpoints `/pusher/auth`, `/pusher/user-auth`).
- Pusher infra: `sockjs.pusher.com`, `stats.pusher.com`, `js.pusher.com`.

**Channels the extension subscribes to (keyed to the student):**
| Channel | Inbound event | Meaning | File |
|---|---|---|---|
| `private-subaccount.<subAccountId>` | `client-shadow` | Teacher started live-view of screen | `6639.js` |
| `private-subaccount.<subAccountId>` | `client-force-live-state` | Push current state now | `91733.js` |
| `private-subaccount.<subAccountId>` | `client-request-screenshot-resolution-increase` | Teacher zoomed in | `60563.js` |
| `private-subaccount.<subAccountId>` | `client-annotate-screen-request` | Teacher annotates screen | `95650.js` |
| `private-subaccount.<subAccountId>` | `client-force-initial-payload` | Full refresh on shadow start | `6639.js` |
| `private-account.<accountId>` | `admin-policies-updated` | Re-fetch policy | `10260.js` |
| `private-session-instrumentation.student.<id>` | — | Session instrumentation | `91733.js` |

Outbound acks: `client-shadow-applied`, `client-annotate-screen-response`, etc.
**Live monitoring = the `client-shadow` event → `teacher.shadow` state.** No
student-facing indicator is surfaced.

### Twilio (video calls / presentation — `video-call.js`, `presentation.js`)
- `wss://sdkgw.<region>.twilio.com`
- `wss://<region>.vss.twilio.com/signaling`
- `wss://<host>/signal`

---

## 5. Data collection summary

| Data | Endpoint | Trigger |
|---|---|---|
| Device + identity (extensions list, CPU/mem, account IDs) | sign-in; `checkup.goguardian.com` onMessageExternal | sign-in; checkup page |
| Browsing activity (tab url/title/favicon, focus, idle, running desktop apps) | `zephyr /v1/entities`; live-state | on change / interval (while `monitorEnabled`) |
| Screenshots | `screenshots.goguardian.com` | teacher live-view (`client-shadow`); ±15min contextual window around AI/beacon events; smart-alert reports |
| Page text / DOM content / search queries / form input values | `beacon /v2/beacon/fullpage`, `go-x3 /v1/predict`, `panther /api/v2/categories` | page analysis |
| Flagged content (explicit/self-harm/etc.) + screenshot + matched text | `/v1/admin/smart-alerts/reports` | classifier match (explicit-image model runs on-device, TF.js) |
| AI-feature events | `ai-events-intake /v1/submit` | AI activity |
| Telemetry / logs | `countvoncount /v2/logs`, `/v2/statsd` | continuous |
| YouTube / video metadata | `/v1/videos/metadata` | video playback |

**Not found:** raw keystroke logging (keydown/keyup refs are React's event
system); independent mic/cam capture (calls use Twilio + normal WebRTC prompts).

**Gating:** most of the above is behind policy flags (`monitorEnabled`,
`filterEnabled`, `beaconSettings.active`), `privacySettings.onlyMonitorManagedDevices`,
scheduling windows, and an identified session.

---

## 6. Access-control model (as implemented client-side)

- Student routes are scoped to the caller's own signed token; `livemode` and the
  pusher channel take **no** target ID — the server resolves identity from the token.
- Cross-student data (rosters, participants, other screens) lives behind
  **teacher-session** routes (`/v1/teacher/*`, teacher-side shadow/screenshot
  requests), gated on a token that resolves to a teacher role.
- The JWT is HS512-signed with org/account/subaccount claims baked in, so a
  student token cannot be re-pointed at another student without breaking the
  signature. Whether the **server** enforces every boundary is not determinable
  from the client; that's a question for responsible disclosure, not probing.

### Manifest permissions
`<all_urls>`, `activeTab, tabs, webNavigation, webRequest, webRequestBlocking,
scripting, management, storage, unlimitedStorage, idle, system.cpu, system.memory,
notifications, identity, identity.email, enterprise.deviceAttributes,
nativeMessaging, offscreen, alarms, background`. Content scripts run on all URLs
(all frames, about:blank) with narrow exclusions (aleks, erplinq, eschooldata).

---

## 7. Source map

| Concern | Module |
|---|---|
| fetch wrapper / query serializer | `background/96651.js` |
| Requester (all routes) | `background/7793.js` |
| hosts / constants | `background/42435.js` |
| sign-in / session | `background/11614.js` |
| credentials (device/license/identity) | `background/96997.js`, `12320.js`, `19847.js` |
| entities / activity | `background/16859.js`, `91733.js`, `54265.js` |
| screenshots | `background/72486.js`, `60563.js`, `54265.js` |
| smart alerts / explicit image (TF.js) | `background/59869.js` |
| beacon / off-task | `background/91007.js`, `79486.js` |
| live classroom | `background/34760.js` |
| pusher | `background/12827.js` |
| whiteboard auth injector | `background/65564.js` |
| checkup / external messaging | `background/60011.js` |

*Symbol names are minified; endpoint paths, route method names, field keys, and
log strings are originals preserved through the build.*
