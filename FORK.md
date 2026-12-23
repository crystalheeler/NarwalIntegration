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
| Expose raw dock evidence as vacuum attributes | `on_dock`, `dock_field11`, `dock_field47`, `task_sub_state`, `station_activity`, `dock_activity` attributes | [#207](https://github.com/sjmotew/NarwalIntegration/pull/207) |
| Default map rotation 90 degrees clockwise | House-specific preference | no |
| Trim empty margins around the rendered map | Fixed-fraction crop, calibration follows | no |
| Show the cleaning trail only during a task | Trail hidden on the live map after a run (3 min grace) | [#208](https://github.com/sjmotew/NarwalIntegration/pull/208) (as an opt-in switch) |
| Built-in schedules, cleaning history and Vacuum dashboard | See below | no |
| Read robot settings button (1.0.12-lp4) | See below | not yet |
| Robot settings sensor with decoded app settings (1.0.12-lp5) | See below | not yet |
| `narwal.send_raw_command` debug action (1.0.12-lp6) | Send one topic with a `{field: value}` or hex payload, get the decoded answer; `developer/get_robot_info` blocked | no |
| Editable robot settings, part reset buttons, room order on by default (1.0.12-lp7) | See below | not yet |
| Settings page controls in the dashboard template, readable option labels, redacted `developer/get_robot_info` (1.0.12-lp8) | See below | settings as [#209](https://github.com/sjmotew/NarwalIntegration/pull/209) |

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

## Read robot settings (1.0.12-lp4)

Files: `lp_settings.py`, `button.py`; service in `lp_runtime.py`.

The app's settings (carpet, dock, Freo Mind, voice, and so on) are not broadcast by the robot;
it only answers when asked. `button.<robot>_read_robot_settings` (also on the dashboard's
Settings page) and the `narwal.read_robot_settings` action (optional `label`, returns the
result) ask these read-only topics: `config/get`, `config/language/get_current_voice_info`,
`common/get_feature_list`, `common/upgrade/get_firmware_version`,
`consumable/get_consumable_info`, `schedule/clean_schedule/get`,
`clean/current_clean_task/get`, `map/get_all_reduced_maps`.

Each read is saved to `/config/narwal_settings/<timestamp>.json` (last 200 kept), every value
is logged at debug level, and a notification lists the values that changed since the
previous read. Press it, change one setting in the app, press it again.
`developer/get_robot_info` is never read: it returns the Wi-Fi password in clear text.

Also in lp4: dashboard cleans no longer fail when the water or scrub select is unavailable
(Vacuum mode); unavailable selects are left out of the `narwal.clean_rooms` call.

## Robot settings sensor (1.0.12-lp5)

`sensor.<robot>_robot_settings` decodes the `config/get` and voice answers into named
attributes (state = how many are known, plus `last_read`). It is refreshed 2 minutes after
start and every 30 minutes while the robot is docked or idle, and by the button. The Settings
page of the dashboard shows them as a table. The map was worked out on firmware
v01.02.16.01 by changing one app setting at a time and reading before and after
(`config/get` field 2.N):

| Attribute | Field | Values |
|---|---|---|
| voice_volume | 1 | 0-100 |
| do_not_disturb (+ _start, _end) | 4.1 (4.2, 4.3 seconds after midnight) | 1 on / absent off |
| child_lock | 7 | 1 on / absent off |
| no_stairs | 10 (also 44.1.2) | 1 on / absent off |
| mop_drying_intensity | 12 | 1 quiet, 2 strong, 3 smart |
| rewash_area | 13 (also 18.2) | 1 large (323 ft²), 2 medium (215 ft²), 3 small (161 ft²); before lp8 the attribute held the ft² text |
| new_carpet_mode | 15 (also 17; 8 = carpet gets cleaned) | 1 cross, 2 clean, 3 vacuum and mop, 4 avoid |
| rewash_strategy | 18.1 | 1 by area, 2 smart zone |
| dock_button_mode | 21 | 2 vacuum, 3 mop, 4 vacuum and mop, 5 vacuum then mop |
| pet_friendly_mode | 22 | 1 on / absent off |
| auto_empty | 27 | 1 on / absent off ("Close") |
| auto_empty_frequency | 28 | 1 smart / absent frequent |
| freo_remop_limit, _coverage, _suction, _mop_humidity | 29.1, 29.2, 29.4, 29.5 = {1: 1, 2: value} | absent = smart; coverage 2 intensive, suction 3 strong, humidity 3 high |
| auto_empty_level | 30 | 1 quiet / absent strong |
| dust_bin_bag_disinfection | 31 | 1 on / absent off |
| hot_water_mop_wash | 32 | 1 on / absent off |
| intensive_large_soiled_areas | 33 | 1 on / absent off |
| obstacle_avoidance | 34 | 1 smart, 2 safety |
| voice_assistant (Navo) | 36 | 1 on / absent off |
| auto_power_off | 37 | 1 on / absent off |
| intensive_corner_cleaning | 41 | 1 on, 3 off |
| prioritize_carpet | 46 | 2 on, 1 off |
| carpet_focus | 47 | 2 on, 1 off |
| time_zone | 3.1 | IANA name (3.3 and 3.4 hold the country and city; not exposed) |
| robot_language, voice, voice_package | voice info 2.1, 2.4, 2.2 | `en`, `de`, ...; CXX_0001 male, CXX_0000 female |

Area unit is app-only (nothing changes on the robot). Cleaning order and room names live in
the map, not in `config/get`.

Also in lp5: the reader no longer asks `schedule/clean_schedule/get`,
`clean/current_clean_task/get` and `map/get_all_reduced_maps`. They never answer on this
firmware, and because answers carry no topic and are matched to requests in order, each
unanswered one held a place for 15 s and swallowed the answer to the next command, so reads
made back to back failed completely. A topic that does not answer now keeps its last answer
instead of showing every value as removed, and the timed reads only save a file when
something changed.

## Syncing with a new upstream release

```
git fetch upstream --tags
git checkout -b local-patches-new vX.Y.Z
git cherry-pick <the local commits>
# bump manifest version to X.Y.Z-lp1, test, then replace local-patches and tag
```

## Editable settings and part resets (1.0.12-lp7)

The settings from the Robot settings sensor are now switches, selects, a
volume slider and DND times (Configuration section of the device). A change
is sent with `config/set`, then `config/get` is read back; if the robot did
not take it, the action fails with an error. The robot's own answer code is
not trusted (it is sometimes wrong). Map found on firmware v01.02.16.01:

| Setting | config/set payload | Shows in config/get |
|---|---|---|
| voice volume | {1: 0-100} | 1 |
| do not disturb | {5: {1: on, 2: start s, 3: end s}} | 4 |
| child lock | {8: 1/0} | 7 |
| no stairs | {11: 1/0} | 10 (and 44.1.2) |
| mop drying | {13: 1 quiet, 2 strong, 3 smart} | 12 |
| rewash area | {14: 1/2/3} | 13 and 18.2 |
| new carpet | {17: v} | 15 and 17 |
| rewash strategy | {18: {1: v}} | 18.1 |
| Freo Mind items | {29: {sub: {1: 1, 2: v}}}; {29: {sub: {1: 0}}} = smart | 29.sub |
| prioritize carpet | {45: 2 on / 1 off} | 46 |
| CarpetFocus | {46: 2 on / 1 off} | 47 |
| dock button, pet-friendly, auto-empty (on, frequency, level), disinfection, hot water, large soiled, obstacle, Navo, auto power-off, corners | same field number as config/get | same |

Not writable yet: language and voice (male/female).

Part resets: one button per part sends `consumable/reset_consumable_info`
with `{1: {1: [maintain id]}}` or `{1: {2: [replace id]}}` (the same shape
`get_consumable_info` answers with), then re-reads the attention flags. The
robot only stores those flags; the hours shown in the Narwal app are kept in
Narwal's cloud, so the app timer does not reset from here.

Cleaning order: the robot stores no order (`clean/update_clean_order` only
answers during a task). The upstream per-room "order" numbers are enabled by
default in the fork; HA sends rooms in that order.

Room rename (`map/operation`) is not decoded yet; every payload tried was
refused (result 2).

## Cleanup build (1.0.12-lp8)

- The Vacuum dashboard's Settings page now carries the setting controls
  (Robot, Do Not Disturb, Mopping, Carpet, Dock and auto-empty, Freo Mind,
  Parts) instead of the read-only table, so `narwal.rebuild_dashboard` keeps
  them.
- Setting dropdowns show readable labels (translation keys `lp_<setting>`).
  The rewash area options are now `large` / `medium` / `small`.
- `narwal.send_raw_command` accepts `developer/get_robot_info` again, but
  only ever returns it redacted: numbers are kept, every text or bytes value
  becomes `<text N>` / `<N bytes>` unless it is exactly a known label word
  (battery, health, cycles ...). The Wi-Fi name and password never leave the
  integration. Used to find the battery health and charge cycle fields.

