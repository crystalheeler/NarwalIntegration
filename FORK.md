# crystalheeler fork of NarwalIntegration

This fork carries a few local changes on top of
[sjmotew/NarwalIntegration](https://github.com/sjmotew/NarwalIntegration) releases.
All credit for the integration goes to the upstream project.

## Branches and releases

- `master` mirrors upstream `master`.
- `local-patches` is the latest upstream release plus the commits below.
  Releases are tagged `v<upstream version>-lp<n>`, e.g. `v1.0.12-lp1`.

## Local changes

| Commit | Change | Offered upstream |
|---|---|---|
| Expose raw dock evidence as vacuum attributes | `on_dock`, `dock_field11`, `dock_field47`, `task_sub_state`, `station_activity`, `dock_activity` attributes | planned |
| Default map rotation 90 degrees clockwise | House-specific preference | no |
| Trim empty margins around the rendered map | Fixed-fraction crop, calibration follows | no |
| Show the cleaning trail only during a task | Trail hidden on the live map after a run (3 min grace) | planned |

## Syncing with a new upstream release

```
git fetch upstream --tags
git checkout -b local-patches-new vX.Y.Z
git cherry-pick <the local commits>
# bump manifest version to X.Y.Z-lp1, test, then replace local-patches and tag
```
