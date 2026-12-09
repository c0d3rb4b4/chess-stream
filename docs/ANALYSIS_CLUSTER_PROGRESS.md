# Native analysis management progress

Updated 9 December 2026. This repository owns host management and Broadcast Control. The [director progress record](https://github.com/c0d3rb4b4/championship-chess-director/blob/feat/native-analysis-worker/docs/ANALYSIS_CLUSTER_PROGRESS.md) tracks the overall system. The director remains the owner of demand admission and broadcast delay. There has been no deployment or host commissioning.

| ID | Implementation | Verification |
| --- | --- | --- |
| E1.1 | Read-only CLI status and doctor use the version-one director interface. | Verification underway. |
| F1.1 | Read-only shadow status in Broadcast Control. | Verification underway. |
| E1.2 / F1.2 | Installation, release inventory, rollback, service controls, queue inspection and streaming telemetry are pending. | Require stable worker service/inhibit contracts and independent maintenance locks. |
| G1 | Pending authorization for physical work. | Verify both network paths, actual container TLS access, launchd ownership and dual-output performance on the two Macs. |

Branch `feat/analysis-shadow-diagnostics` starts from streamer `9624f53`. The compatible director implementation is [PR #49](https://github.com/c0d3rb4b4/championship-chess-director/pull/49). Merge the director diagnostics API first. Older directors remain usable and report diagnostics unavailable. No changes to stream start, stop, restart, update, preview or capture settings are required.
