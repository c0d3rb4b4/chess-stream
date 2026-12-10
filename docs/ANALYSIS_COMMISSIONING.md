# Native analysis commissioning

Commission the compute worker in shadow first. Collect evidence in a private
directory on each Mac and retain the matching director and streamer revisions.
None of these steps grants permission for live changes. Use a separately
authorized off-air window for installation, disconnects, load and node restarts.

## Provision approved artifacts

1. Build the worker bundles from the reviewed director revision with
   `npm ci && npm run build:analysis-worker`. Obtain the pinned thin ARM64
   Stockfish and ARM64 Node binaries. Record their origins, exact versions,
   SHA-256 digests and embedded NNUE identity. Run the bounded probe shown below.
2. Provision `~/Library/Application Support/chess-stream/analysis` owned by the
   worker account with mode 0700. Place the two bundles and `stockfish` under
   `artifacts/RELEASE-ID`. Maintain a private `approved-releases.json` with
   `version: 1` and a `releases` map keyed by release ID. Each entry supplies
   `protocol: 1`, `maintenance: 1`, `architecture: "arm64"`,
   `journalSchema: 4` (or 5 for an already repaired journal),
   `minimumNode: "22.13.0"` (or `"24.0.0"`), and a `sha256` map for
   `analysis-worker.mjs`, `journal-writer.mjs` and `stockfish`. A release must
   match the worker's provisioned engine digest and journal schema. A different
   Stockfish profile or schema needs an explicit configuration and recovery
   procedure. For a local MultiPV profile, review the probe transcript before
   copying its digest as `multiPvTranscriptSha256` into both the approved
   release and the worker's `node` profile. The probe's `observedSets` count is
   rehearsal evidence. The approved digest becomes part of the MultiPV profile.
3. Save the version-one `worker-config.json` with the director worker configuration
   (role, worker ID, fixed listener IPs, certs, journal and allowlisted principals).
   Supply the absolute `nodeRuntime` path and an optional `serviceMode` of
   `agent` or `daemon`. Add `maintenanceProbe` with an explicitly provisioned
   HTTPS origin and absolute `cert`, `key`, `ca` paths. This probe uses a dedicated
   diagnostic principal and verifies the boot, journal, role and profile without
   claiming a lease. The director's coordinator credentials stay in the director.
4. Start with a LaunchAgent during logged-in rehearsal. For headless service,
   run `./chessctl analysis daemon-plist` as the unprivileged worker account.
   An administrator installs the exact definition at
   `/Library/LaunchDaemons/app.chess-stream.analysis-worker.plist`, owned by
   root and protected from service-account writes. Provision narrowly scoped
   administrative access for the exact launchctl service operations. Check
   FileVault and pre-login startup requirements separately. Keep capture on
   the logged-in broadcast Mac.
5. For typed SSH maintenance, provision private `remote.json` with `version: 1`,
   `routes: {"bridge": "USER@ADDRESS", "lan": "USER@ADDRESS"}`, a pinned
   `hostKeyAlias` shared by the two routes, and the fixed absolute remote
   `chessctl` path. Verify each actual host key independently. The dashboard
   exposes local-only maintenance via explicit `CHESS_ANALYSIS_WEB_MAINTENANCE=1`.
   Remote operations use SSH or the node-local CLI.

## Rehearse maintenance and recovery

Use `./chessctl analysis maintenance inventory`, then `stage RELEASE-ID`.
For the broadcast node, first inspect `./chessctl analysis owner` and transfer
native ownership to `none` with its current expected revision. Confirm release
of the engine allocation before stopping or updating the managed worker.
On the compute node, keep publication in shadow and check the alternate provider.

```sh
./chessctl analysis maintenance apply RELEASE-ID
./chessctl analysis maintenance inventory
./chessctl analysis maintenance pause
./chessctl analysis maintenance resume
./chessctl analysis maintenance stop
./chessctl analysis maintenance reconcile
./chessctl analysis maintenance start
./chessctl analysis maintenance rollback
```

Pause retains an allocated engine while it is eligible to remain in memory. Stop
drains and releases the service allocation. The pause preference survives restart.

An interrupted update leaves a pending release in inventory. Re-run the same
approved apply or use rollback. A stopped or failed verification keeps the
node's inhibit flag durable. An owned engine that is still using an installed
executable blocks restart. Inspect the configured launchd job and executable
ownership before reconciling. Individual PIDs are never used as a kill target.
To rehearse a remote operation, add `--route bridge` or `--route lan` to the
maintenance command. An ambiguous result requires rereading inventory on that
node before deciding the next action. After management, use the director to
confirm the worker and restore the intended owner with the current revision.

## Collect evidence in order

| Gate | Evidence to retain |
| --- | --- |
| Host identity | On both nodes record `uname -m`, `sw_vers`, `df -h`, `vm_stat`, launchd mode/account, pinned versions and digests. Confirm the Docker runtime on the broadcast Mac and actual bridge/LAN addresses. |
| ARM64 qualification | Run `node analysis-worker.mjs probe ABSOLUTE_ENGINE SHA256 "Stockfish VERSION" --transcript ABSOLUTE_UCI_LOG` with the installed runtime and bundle off air. Keep JSON and the bounded transcript. Confirm expected native architecture, legal PVs, coherent-set qualification, fixed history and the exact engine identity on both nodes. |
| Both network paths | In the actual production director runtime, configure both authenticated compute routes and the local worker. Run `./chessctl analysis commission` from the configured control host and save the JSON. It checks both compute routes and the local route through the director's real mTLS clients. Confirm the two compute responses share one boot. The command also includes available inventory and capture samples. |
| Disconnect and reconnect | Under load, remove only the bridge during the authorized rehearsal. Confirm LAN reattaches the same compute boot/search and cursor. Restore the bridge and check for flapping. Rehearse the missing-bridge-at-boot path and reject untrusted/SAN-mismatched credentials using separately provisioned test material. |
| launchd ownership | Record the service label, user, worker and engine identities. Exercise logout and reboot for each selected service mode. Verify one engine, durable intentional stop, bounded restart, and orphan-proof recovery. Reconcile director ownership only after checking the new boot. |
| Simultaneous load | Record a baseline dual-output capture, then repeat with the local queue and the remote deep search. Include static and animated boards, music, rapid moves and a long think. Capture `./chessctl analysis telemetry`, `./chessctl analysis status`, memory/swap observations, output timestamps, audio continuity, queue wait, cached/current depths and timestamps for the first and improved results. |
| Release and rollback | Verify wide, portrait and preview with delay, HOLD, a correction and provider loss. Rehearse restoring the former setting/owner and previous worker release. Preserve journals and evidence. |

Broadcast Control distinguishes sampled writer/pipe metrics from unavailable
metrics. Video cadence at 30 fps may be variable on idle boards. Audio silence
is expected during quiet periods and is separate from backpressure and skipped
clock blocks. Automatic resource protection is disabled pending physical qualification.
