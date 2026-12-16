# State diagram alignment

Source: user-provided `State Diagram.pdf`, page 1. Implemented as the opt-in `adr-obsstate` profile.

| Command / event | Accepted from | Transitional state | Successful state |
|---|---|---|---|
| AssignResources | EMPTY | RESOURCING | IDLE |
| Configure | IDLE, READY | CONFIGURING | READY |
| Scan | READY | — | SCANNING |
| EndScan | SCANNING | — | READY |
| End | READY | — | IDLE |
| ReleaseAllResources | IDLE | RESOURCING | EMPTY |
| Abort | RESOURCING, IDLE, CONFIGURING, READY, SCANNING | ABORTING | ABORTED |
| Restart | ABORTED, FAULT | RESTARTING | EMPTY |
| ObsReset | Disabled | — | — |

## Scope notes

- The diagram greys out `RESETTING` / `ObsReset` and states that this command will not be implemented in AA0.5 and AA1. The ADR profile therefore rejects ObsReset recovery.
- The outer `state=INIT/OFF/ON/FAULT` transitions are not implemented from this diagram because its note says these transitions are not definitive and should be checked against the current implementation.
- The ADR profile disables automatic Scan completion so `EndScan` remains an explicit command as drawn.
- The diagram is an obsState reference, not a component-specific TMC/CSP/SDP/MCCS interface contract.
- The existing `simplified` and `ska-low-32.5.0` profiles remain separate and unchanged. In particular, the pinned profile retains its release-mapped differences (including End from IDLE and ReleaseAllResources from EMPTY).

This is a diagram-aligned simulation profile, not a claim of release-exact behaviour.
