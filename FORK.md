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
| Built-in schedules, cleaning history and Vacuum dashboard | See below | no |

## Built-in schedules, history and Vacuum dashboard (1.0.12-lp2)

Files: `lp_runtime.py`, `lp_entities.py`, `lp_dashboard.py`, `lp_dashboard_template.json`,
`lp_rooms.py`, `text.py`, `time.py`, `www/` (bundled map card). Hooks in `__init__.py`,
`switch.py`, `select.py`, `sensor.py` and `const.py` are marked `fork addition`.

- **Schedules** (2): `switch.<robot>_schedule_N`, `time.<robot>_schedule_N_time`,
  `select.<robot>_schedule_N_days` / `_mode`, `text.<robot>_schedule_N_rooms`
  (room ids in order, or `all`). Checked every minute; suction, water, scrub, route
  and passes come from the Clean page selects.
- **History**: `sensor.<robot>_history_1..8` (newest first), each
  `start|end|rooms|mode|result|ft2|seconds|snapshot.png`. The map is saved to
  `/config/www/narwal_history/` 20 s after the robot docks.
- **Services**: `narwal.clean_rooms_dashboard` (rooms with the Clean page settings) and
  `narwal.rebuild_dashboard` (rebuild the dashboard from the template; overwrites edits).
- **Vacuum dashboard** (`/narwal-vacuum`): created on first start when missing, with
  room outlines and names from the robot map. If it already exists, only the ids of the
  old hand-made helpers (`input_text.narwal_*`, `input_select.narwal_*`,
  `input_datetime.narwal_*`, `automation.narwal_schedule_N`, `script.narwal_clean_rooms`)
  are switched to the entities above; nothing else changes.
- **First start migration**: schedule and history values are copied once from those old
  helpers when they exist. Turn the old schedule and recorder automations off afterwards,
  or the schedules run twice.
- **Map card**: Xiaomi Vacuum Map Card v2.4.1 (MIT) with a one-bar control patch is served
  at `/narwal_lp/xiaomi-vacuum-map-card.js` and added as a resource only when no copy of
  that card is installed.

## Syncing with a new upstream release

```
git fetch upstream --tags
git checkout -b local-patches-new vX.Y.Z
git cherry-pick <the local commits>
# bump manifest version to X.Y.Z-lp1, test, then replace local-patches and tag
```
