# Validation record — 2026-10-26

> Historique, antérieur à la CI locale du 2026-12-03 (les liens vers GitHub Actions et les PR de CI ne sont plus le chemin actuel).

## Proven historical baseline, not candidate results

Revision `daf39f76b5349f65b98a5a288ff06ae35b2eac59` (v0.2.2) is deployed on the user's Linux host. Earlier short-cycle fix: detected off at 19:00:17 CET, return at 19:00:32, focused popup accepted 19:01:04, bt_soundbar at 19:01:09 on first Luna attempt. Later socket-cleanup revision restarted 19:10:04 and observed the existing BT route without reconnecting. Read-only final check at 19:19:06: bt_soundbar, no popup, active service, zero automatic restarts. User explicitly confirmed sound heard on Sonos while projector content played.

Hardware: HU710QKE / Sonos Arc Ultra. Firmware family previously reported webOS 24; exact build was not recorded. Sonos version/build not recorded. This is one recorded working off/on scenario, not 30 consecutive candidate successes.

## Candidate 0.3.0-rc.1

Deployed as a candidate on 2026-10-28; the hardware campaign below is running and no
stable release is claimed. The user's actual setup uses Bluetooth only; HDMI/manual-output
protections are tested in simulation for the public project. No blind or repeated physical
cycles were scheduled.

At source revision `df9a6b3070026569e5b52515342c0110d0d375de`, CI recorded **73 passed**
on each of Python 3.11, 3.12 and 3.13, including the loopback TLS/websocket integration.
[CI run](https://github.com/amartidandqdq/lg-cinebeam-sonos/actions/runs/40381770933)
and [Gitleaks](https://github.com/amartidandqdq/lg-cinebeam-sonos/actions/runs/40381771236)
are green. These are automated candidate results, not physical-device evidence.
Pending hardware acceptance is tracked separately in
[issue #11](https://github.com/amartidandqdq/lg-cinebeam-sonos/issues/11).

### Final software acceptance

Source revision `73c1731a859308d785a10271281f92f6bd487680` passes **81 tests on each of
Python 3.11, 3.12 and 3.13** with the pinned production dependencies, including the
OpenSSL/loopback TLS and POSIX-shell tests skipped on the local Windows environment.
[Final source CI](https://github.com/amartidandqdq/lg-cinebeam-sonos/actions/runs/40384523964)
and [Gitleaks](https://github.com/amartidandqdq/lg-cinebeam-sonos/actions/runs/40384523915)
passed. Ruff and strict OpenSpec validation passed as well.

Independent read-only review returned **ship** for this source revision: no remaining
blocker within the requested software scope. Earlier findings were reproduced and fixed:
output/pause changes during UI setup, final-read pause handling, end-to-end capture timeout,
stale diagnostic evidence and completion of connection-close HTTP bodies. The final review
also exercised 20 additional HTTP completion/size/deadline/cleanup checks. These supplementary
checks are reviewer evidence, not added to the 81-test repository count.

Software acceptance does not waive hardware acceptance. The five PRs remain a reviewable
chain; no merge, stable 0.3.0 tag or candidate deployment is asserted by this record.

### Candidate deployment and first observed cycle — 2026-10-28

The installer ran on the reference host at 2026-10-28 21:48:44 CET and left
`backup-20261028-214844` and `backup-manual-20261028-214841`. The deployed
`~/sonos-watcher/sonos-watcher.py` (VERSION `0.3.0-rc.1`) hashes
`a3cc3e26cba3531ba55b7c008fc025524b05aa7e402c1479ac8cfb047e2acf51`, identical to
repository `watcher/sonos-watcher.py` at `main` (`80bb3d8`). The existing client key
and private configuration were preserved, not replaced. The user service restarted at
21:48:44, immediately after installation; no rollback was exercised.

Immediately before installation, the candidate code was run manually on the host and
observed one real recovery, from `watcher.log` (times CET):

| Time | Event |
|---|---|
| 21:41:25 | Projector detected after an outage; 25 s warmup started |
| 21:41:52 | Current route read as `tv_speaker`; reconnect attempt begins |
| 21:41:59 | Focused connection popup recognized and accepted |
| 21:42:05 | `bt_soundbar` route active on the first Luna attempt |

Startup observation after service start at 21:48:45 read `TARGET` with BT identity
explicitly unverified, matching the no-claim design; the projector was detected off at
22:01:58 and monitoring continued. Service memory was about 18.4 MB thirteen minutes
after start. No human acoustic confirmation was recorded for the 21:42 recovery, so it
counts as an observed route recovery, not confirmed audible audio. The strict-TLS pin
endpoint remains unvalidated; the candidate still runs under the explicit insecure-LAN
policy.

The 48-hour endurance window opened at 2026-10-28 21:48:44 CET from service start
(PID 4143521); final PID, restart count, RSS and log sizes are to be recorded at closure.

**Window interrupted (recorded 2026-10-30).** `watcher.log` shows the watcher restarting
at 2026-10-29 23:02:37 and 23:04:06, and at 2026-10-30 19:15:15, 19:17:12 and 20:06:31.
The service running at 20:06:31 has PID 1192 and about 24 MB RSS; the low PID suggests a
host reboot, which was not verified. The continuous 48 h window is therefore not met and
no endurance hours are credited. A new uninterrupted window must be started and recorded
(start time, PID, restart count, RSS, log sizes) before this row can close.

#### Five-cycle campaign — 2026-10-28 22:13–22:23 CET

Five consecutive off/on cycles were driven remotely (SSAP `system/turnOff` plus
Wake-on-LAN) at roughly two-minute cadence, with a shortened dwell: each cycle waited for
the watcher's own `projecteur eteint` registration, so every outage was a full registered
transition, then woke the projector after 8 s. Result: **5/5 consecutive recoveries**,
each ending `BT_ROUTE_STABLE` on the first Luna attempt with the popup auto-accepted.
The user interrupted the campaign after five cycles, so the 30/30 goal remains open; no
per-cycle acoustic confirmation was recorded during the rapid cadence. Raw per-cycle
records: [data/2026-10-28-cycle-campaign.jsonl](data/2026-10-28-cycle-campaign.jsonl).

The same evening, the reference host woke the projector over Wake-on-LAN at 22:06:45 CET
and the installed 0.3.0-rc.1 service managed the complete cycle unattended: warmup,
`tv_speaker` read at 22:07:11, popup accepted at 22:07:17, `BT_ROUTE_STABLE` at 22:07:33
on the first Luna attempt. The user confirmed audible sound from the Sonos shortly
afterwards — the candidate's first human acoustic confirmation. BT identity and A2DP link
remain unverified by design, per the no-claim reporting.

| Scenario | Automated evidence | Candidate hardware status |
|---|---|---|
| Startup observation on tv_speaker / ARC / other BT | Simulated, zero mutation | Observed once on BT target, identity unverified; tv_speaker/ARC startups pending |
| Detected off/on, default route | Simulated reconnect allowed | 5/5 consecutive (2026-10-28, rapid cadence); acoustic confirmation only on the 22:07 recovery; 30/30 goal open |
| 1–3 failed probes and repeated short cycles | Conservative default and explicit recovery opt-in simulated | Pending |
| Sonos unavailable and later returns | Bounded retries simulated | Pending |
| Output changed during retry | ARC guard simulated; manual tv_speaker ambiguity documented | Pending |
| Route transient/stable/status timeout | Exact-route stability simulated | Pending |
| Popup yes focus / blank / wrong focus / unreadable | Synthetic images; no private captures | Real reference-capture validation pending |
| Registration refusal/invalid payload, pin mismatch | Mocks with no device commands | Pending |
| Strict screenshot/WSS certificate policy | Unit boundaries and ephemeral loopback TLS test | Endpoint certificate compatibility pending |
| Pair permissions | Existing manifest preserved; refusal preserves key | Minimal subset pending, no working-key replacement |
| Install, key/config preservation, backup | Temporary home-directory regression | Candidate upgrade performed 2026-10-28 with backups and preserved key/config; rollback not exercised |
| 48-hour resource/log endurance | Log size bounded; no inference from fake clock | Window opened 2026-10-28 21:48 CET, interrupted by restarts on 2026-10-29/30; 0 h credited, new window pending |

The proposed 30/30, 20/20 and 48 h thresholds are acceptance goals, not measurements. For the Bluetooth-only installation, irrelevant physical manual-output scenarios can be waived explicitly while their simulation guards remain. No release claim of 10/10 until applicable thresholds are accepted and measured.

### Wake campaign run — 2026-10-30

A later run in the sibling directory `lg-cinebeam-sonos-campaign` is recorded in `campaign_results.jsonl` and `campaign_state.json` (source files read 2026-10-30). It holds 25 records: cycles 1–5 are `ok` (2026-10-28, the five-cycle campaign above) and cycles 6–25 are `wake_failed` (2026-10-29, 09:10–10:43 CET). In every failed cycle the turn-off returned rc 1 and the watcher reported the extinction as `already_registered`. Reading `watcher.log` and the driver code (inferred, not reproduced), these 20 cycles are not full off/on cycles: the projector had been off since 2026-10-28 22:23:37 (about 10 h 47 min) when the campaign was relaunched, rc 1 most likely means no turn-off reached it, `already_registered` points to that stale 22:23:37 log line, and the failures are Wake-on-LAN attempts that got no answer. The cause of the missing WoL answer is not established (standby / Quick Start+ settings are undocumented). The state file records `streak` 0, `best_streak` 5, `successes` 5 and `attempts` 25. Cycle 26 reached its turn-off step at 10:51 (log time) with the extinction registered, but no result was recorded and `campaign.log` has no later entry or stop reason. The 30/30 goal is not met, and the acceptance criteria are therefore NOT met.

## Campaign entry template

Record date/time, script commit/VERSION, exact projector and speaker firmware builds, initial route/source, scenario, elapsed time, API evidence level, visible popup result, human acoustic confirmation, result and residual uncertainty. Never record secrets or private screen content. For endurance, record baseline/end service PID, restart count, RSS, log sizes and elapsed real time; do not equate a stable PID with no leak.

### Field use — 2026-10-28 to 2026-11-07

Read from `watcher.log` on the reference host on 2026-11-07. Over normal daily use the
candidate logged 15 route attempts: 13 ended `BT_ROUTE_STABLE`, one `output_rolled_back`
(recovered by the second Luna attempt 36 s later, 2026-11-07 01:32) and one
`command_failed detail=TimeoutError` right after the popup was accepted (2026-11-07 12:17;
recovered by the 2-minute retry, so Sonos sound arrived about 3 minutes after power-on).
Every power-on in the log ended on the target route. Repeated `WS indisponible` lines while
the projector stayed on were transient websocket drops with no effect on the route. These
two failures motivated the 0.3.0 changes (15 s first retry, tolerant popup press, no
redundant output write). Identity and audible audio remain unverified by the watcher.

## Release gate

Five reviewable PR slices, focused tests, Ruff, Gitleaks and Python 3.11/3.12/3.13 CI are required. Hardware-only rows were meant to close before tagging 0.3.0. On 2026-11-07 the owner chose to release 0.3.0 on the field-use evidence above instead; the 30/30 campaign, 48 h endurance and strict-TLS rows remain open and are tracked by the active OpenSpec change.
