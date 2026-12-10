# Native analysis management progress

Updated 9 December 2026. This repository owns host management and Broadcast Control. The [director progress record](https://github.com/c0d3rb4b4/championship-chess-director/blob/feat/native-analysis-worker/docs/ANALYSIS_CLUSTER_PROGRESS.md) tracks the overall system. The director remains the owner of demand admission and broadcast delay. There has been no deployment or host commissioning.

## Release and capture continuation, 9 December 2026

Continued [streamer draft #11](https://github.com/c0d3rb4b4/chess-stream/pull/11)
on `feat/analysis-shadow-diagnostics` from `48bc14a80bf8510232b9e633c3516539c7f4aa89`.
The paired [director draft #49](https://github.com/c0d3rb4b4/championship-chess-director/pull/49)
provides the version-one node-local maintenance, readiness and doctor extensions.
Merge director first. See [overall project progress](https://github.com/c0d3rb4b4/championship-chess-director/blob/feat/native-analysis-worker/docs/ANALYSIS_CLUSTER_PROGRESS.md).

| ID | Implementation | Verification |
| --- | --- | --- |
| E1.2 | Approved inventory, immutable staging, native Mach-O and Node checks, release and rollback transactions, authenticated readiness and deliberate stop, pause, resume, restart and orphan inspection. LaunchAgent and explicitly provisioned LaunchDaemon definitions use a fixed job identity. Remote CLI uses pinned SSH identity and typed arguments. | Linux launchd and mTLS-verification failure fixtures cover repeat staging, interrupted update, rollback, possible orphan and offline host. Real launchd, ARM64 and node-local mTLS still require the provisioned Macs. |
| F1.2 | Broadcast Control adds a separate local-only maintenance job lane and sanitized capture samples. Status and queue distinguish retained and current depth. Swift captures per-layout video, audio, clock and pipe counters. | Python and Chromium fixture exercise an urgent streamer stop during blocked maintenance. [Desktop](evidence/analysis-maintenance/desktop.webp) · [360 px](evidence/analysis-maintenance/mobile.webp). Linux only validates the consumer and fixtures. Hosted macOS compiles the Swift entry point and runs the audio fixture. |
| G1 | `chessctl analysis commission`, typed route maintenance and [commissioning runbook](ANALYSIS_COMMISSIONING.md). | Fixture preparation complete. Actual network and TLS, launchd lifecycle, ARM64 pinning and dual-output workload are pending. |

Exact local checks from this checkout:

```sh
python3 -m unittest discover -v
python3 -m py_compile *.py chessctl
bash -n test/mac-control.sh test/mac-audio/run.sh
node --test tests/programme-audio.test.cjs
NODE_PATH="$director/node_modules" PLAYWRIGHT_BROWSERS_PATH="$browsers" CHESS_CONTROL_EVIDENCE="$evidence" node --test tests/control-browser.test.cjs
git diff --check
```

Published implementation `9d6bf2ba979ac67ba7e84aa991cafa17147d5e0f`
(tree `b3635465705cf448d5ebab4492459f880bde3081`) pairs with director
`e6224b34903f289694df3625d1ab6111ef069a50`. Locally, all 31 Python tests,
four Node programme-audio tests, Python/shell syntax checks and the desktop
and 360-pixel Chromium regression passed. The director test suite exercised
the actual companion CLI through loopback mTLS, including transfer and reversal.
The Chromium fixture shows the emergency stream stop completing while an
analysis stage job is still running.

The first hosted run compiled the Swift worker and passed the AAC and dashboard
fixtures. The macOS control fixture failed because its isolated checkout copied
two of the four CLI modules. It now includes the maintenance and telemetry
modules. The macOS audio fixture also verifies a real version-one telemetry
sample from the WebKit-to-AAC path.

The dashboard controls are explicitly enabled for loopback. Remote administration
uses the provisioned SSH route or node console. Current-release records fail closed
on journal schema or engine-profile mismatch. Production approval materials, real
launchd ownership, and physical rehearsal remain pending. No automatic resource
adjustment is enabled. See [hosted checks](https://github.com/c0d3rb4b4/chess-stream/pull/11/checks).

| Date | Starting revision | Outcome |
| --- | --- | --- |
| 9 Dec 2026 | `48bc14a` | Added independently locked host maintenance, capture telemetry and the commissioning evidence path. Continued the existing draft. |
| 9 Dec 2026 | Streamer `9d6bf2b`, director `e6224b3` | Recorded the tested trees, local check results and the paired version-one deployment contract. |

| ID | Implementation | Verification |
| --- | --- | --- |
| E1.1 | Read-only CLI status and doctor use the version-one director interface. | 22 Python tests and a real CLI → director → idle native worker doctor check passed. |
| E1.3 | Revisioned local owner inspection and transfer via the director rehearsal API. | Actual CLI, TLS worker and native Linux engine verified, including ambiguous rollback and recovery. |
| F1.1 | Read-only shadow status and eligible cached deep scores in Broadcast Control. | Desktop and 360 px browser regression passed. A stalled probe did not block an emergency streamer stop. |
| E1.2 / F1.2 | Installation, release inventory, rollback, service controls, queue inspection and streaming telemetry are pending. | Require stable worker service/inhibit contracts and independent maintenance locks. |
| G1 | Pending authorization for physical work. | Verify both network paths, actual container TLS access, launchd ownership and dual-output performance on the two Macs. |

Branch `feat/analysis-shadow-diagnostics` starts from streamer `9624f53`. The compatible director implementation is [PR #49](https://github.com/c0d3rb4b4/championship-chess-director/pull/49). Continue [draft PR #11](https://github.com/c0d3rb4b4/chess-stream/pull/11). Current tested implementation `7ac7460f1decd239badac5617b04c5e6e8244fb4` paired with director `87148c93c2d87f2a92dcbe76f64710e340dce8b0`. The dashboard remains read-only. Transfers use the separate CLI and require a rehearsal-configured director. Neither PR has merged. Merge the director diagnostics API first. Older directors remain usable and report diagnostics unavailable. No changes to stream start, stop, restart, update, preview or capture settings are required.

## Completed work and evidence

- `analysis_control.py` implements fixed, version-gated status and doctor requests. `chessctl` runs them independently of all streaming locks. The CLI does not follow redirects or print unknown response fields, raw errors, credentials or private URLs. Doctor checks only provisioned routes and compares authenticated worker boot identity.
- `chess_control_web.py` uses a separate status sampler. `dashboard/` presents read-only analysis diagnostics without adding a worker to existing lifecycle commands. [Desktop](evidence/analysis-shadow/analysis-desktop.png) and [360 px](evidence/analysis-shadow/analysis-mobile.png) captures show fixture data.
- `python3 -m unittest discover -v` passed 22 tests. `node --test tests/programme-audio.test.cjs` passed four. `bash -n test/mac-control.sh` and `python3 -m py_compile analysis_control.py chessctl chess_control_web.py` passed.
- `NODE_PATH="$(realpath ../championship-chess-director/node_modules)" PLAYWRIGHT_BROWSERS_PATH="$(realpath ../test-browsers)" CHESS_CONTROL_EVIDENCE="$(realpath ..)/stream-evidence" node --test tests/control-browser.test.cjs` passed the dashboard regression using Chrome Headless Shell 159.0.8154.6.
- In the director checkout, `ANALYSIS_TEST_CHESSCTL="$(realpath ../chess-stream/chessctl)" ANALYSIS_TEST_STOCKFISH="$(realpath ../engine/root/usr/games/stockfish)" ANALYSIS_TEST_ENGINE_NAME='Stockfish 15.1' node --import tsx --test tests/native-worker-service.test.ts` passed all four, including the actual host CLI → director runtime → TLS worker diagnostic. Doctor left the engine idle and acquired no lease.
- Hosted [macOS programme audio and dashboard](https://github.com/c0d3rb4b4/chess-stream/actions/runs/48248223118) and [ARM container preview](https://github.com/c0d3rb4b4/chess-stream/actions/runs/48248223089) passed on `9f1623a`. These runners do not validate the user's Macs. [Latest PR checks](https://github.com/c0d3rb4b4/chess-stream/pull/11/checks).
- No design change or unresolved review thread was found. Runtime capabilities are diagnostic only. Actual network interfaces, private identities, accounts, installation paths, host performance and real streaming telemetry remain unverified.

## Latest continuation

Resumed `e53dbd2`. `analysis_control.py` and `chessctl` now support `analysis owner` and `analysis transfer legacy|native|none --expected-revision N`. Ambiguous responses return nonzero without retrying. Re-read durable intent and revision. The director serializes transitions independently of the streaming command queue. Its separately enabled native demand coordinator can feed the worker during rehearsal. Native scores remain off air. Merge director #49 before streamer #11. No unresolved reviews were found.

On `f2bff36`, `python3 -m unittest discover -v` passed 24 tests. `node --test tests/programme-audio.test.cjs` passed four. `NODE_PATH=$PWD/../director/node_modules PLAYWRIGHT_BROWSERS_PATH=/workspace/scratch/e11566ce96ef/test-browsers node --test tests/control-browser.test.cjs` passed the dashboard regression. `python3 -m py_compile analysis_control.py chessctl chess_control_web.py` and `bash -n test/mac-control.sh` passed. Director's 154-test suite exercised this CLI against both a deep doctor and a local TLS worker with native Linux Stockfish. Hosted macOS programme audio/dashboard and container preview passed on the implementation. No release installation, physical host benchmarks or live stream checks were run.

## Next actions

1. Director ownership and shadow demand submission are implemented. Director `5684fd2` now ingests local and deep journals centrally and acknowledges committed local events under the existing demand lease. Director `87148c93c2d87f2a92dcbe76f64710e340dce8b0` adds the deep shadow outbox, broadcaster deduplication and immediate eligible deep-score reads. Director #49 now implements local scalar/coherent delivery and immediate released-result inspection in shadow, including bounded two-way projection-receipt reconciliation after restoring director databases. Audience source selection and explicit evidence/journal-generation repair remain. Keep physical cutover and audience publication disabled pending rehearsal.
2. For E1, start with an approved release manifest and a node-local inhibit/orphan contract. Add fixed setup, install, release and rollback operations in `analysis_control.py` and `chessctl`. Test idempotent start, lost-host failure and that update/rollback never reloads or interrupts the streamer.
3. For F1, use authenticated, independently locked maintenance jobs. Add structured encode/backpressure/audio telemetry and rehearse offline before considering automatic resource reduction.
4. Software work is available without physical access. Commissioning needs separate authorization, real macOS service modes and credentials, verified container/network routes and an off-air window. No deployment, host benchmark or service restart occurred.

## Run log

| Date | Revision | Result |
| --- | --- | --- |
| 9 Dec 2026 | `9624f53` | Inspected actual CLI, server, workflows and open PRs. No competing cluster change or progress file. |
| 9 Dec 2026 | `9f1623a` | Added read-only status, runtime doctor, independently polled dashboard, failure tests and browser evidence. Opened #11 depending on director #49. |
| 9 Dec 2026 | `e53dbd2` → `f2bff36` | Added typed rehearsal ownership commands. Verified safe failure and reversal through the actual director and native engine. |
| 9 Dec 2026 | Streamer `d754f29`, director `5684fd2` | Existing CLI exercised in the director’s 48 passing focused tests with Linux Stockfish. Documentation sync only. No streamer runtime change. |
| 9 Dec 2026 | Streamer `7ac7460f1decd239badac5617b04c5e6e8244fb4`, director `87148c93c2d87f2a92dcbe76f64710e340dce8b0` | Verified read-only released-board score in the actual CLI and desktop/mobile dashboard. |

## Released-board diagnostics, 9 December 2026

`analysis_control.py` reads the director’s optional version-one `releasedSample`. The CLI and dashboard expose only exact White-relative scores and retained depth. The active segment depth remains separate. Older directors omit the optional field. A missing, disabled, malformed or bounded sample cannot be reported as an exact cached score. No credentials, search history or arbitrary response fields pass through the host CLI. No new service action, lock or process was introduced.

On Linux, with streamer `7ac7460f1decd239badac5617b04c5e6e8244fb4` and director `87148c93c2d87f2a92dcbe76f64710e340dce8b0`:

```sh
python3 -m unittest discover -v
python3 -m py_compile analysis_control.py chessctl chess_control_web.py
bash -n test/mac-control.sh
node --test tests/programme-audio.test.cjs
NODE_PATH="$PWD/../championship-chess-director/node_modules" PLAYWRIGHT_BROWSERS_PATH=/workspace/scratch/e11566ce96ef/test-browsers CHESS_CONTROL_EVIDENCE="$PWD/../stream-evidence" node --test tests/control-browser.test.cjs
```

25 Python tests, four audio tests and the dashboard browser regression passed. Syntax checks passed. The director’s paired Node suite executed the real CLI against its released-board HTTP endpoint. [Desktop](evidence/analysis-shadow/analysis-desktop.png) and [mobile](evidence/analysis-shadow/analysis-mobile.png) images use fixture data. No macOS service installation, performance measurement or broadcast intervention occurred. Next E1 work remains the independent installation/maintenance and orphan-reconciliation contract. No unresolved review threads were found on either existing draft.


## Director restore reconciliation continuation, 9 December 2026

Director [#49](https://github.com/c0d3rb4b4/championship-chess-director/pull/49) now retains immutable delivery envelopes and audits broadcaster/archive receipts in bounded startup pages. Restored deliveries preserve first receipt and delay and re-enter the ordinary authority, ownership, HOLD and scene gates. Missing or conflicting evidence produces an explicit recovery gap. The implementation is published through `cd9bfae9a330c2e79c2a210d57d11c40b8ec8f4a`; the overall handover is at `69b7f422329fbaec88f89e4b7d05bfdbda14e976`. See the [canonical director progress](https://github.com/c0d3rb4b4/championship-chess-director/blob/feat/native-analysis-worker/docs/ANALYSIS_CLUSTER_PROGRESS.md) for precise commands, tests, limits and next actions.

This streamer continuation is documentation-only from `0eaa2c055068527d44f97fd41e5c25244ee198d5`. The actual `analysis_control.py` and `chessctl` implementation was inspected; its version-one diagnostic/owner/doctor contract and runtime files are unchanged. Previous companion runtime verification remains historical; Python, dashboard, CLI and Mac tests were not rerun for this documentation change. Director Windows verification passed typecheck, both builds, 153 applicable Node tests and two matching accelerated eight-hour simulations. Hosted Linux Node/TLS/crash checks passed on its initial recovery commit; exact-head/browser checks should be rechecked on #49.

Continue existing draft #11, `feat/analysis-shadow-diagnostics`; merge director first. No new cross-repository API dependency or stream-lifecycle change. Native audience publication, release manifests, inhibit/orphan/service management, retention/repair, structured streaming telemetry and separately authorized physical commissioning remain. For the next independent streamer implementation, start with the approved release manifest and node-local inhibit/orphan contract described above; keep analysis maintenance independent of streaming locks and emergency controls. Neither draft is merged or deployed.
