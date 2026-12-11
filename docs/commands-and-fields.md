# 请求字段和参照关系

- `tour` 读取 city, days，关联 无外部记录。示例请求 `{"ref": "tour-winter", "city": "海州", "days": 14}`。
- `instrument` 读取 tour_key, family, weight，关联 tours。示例请求 `{"ref": "horn-7", "tour_key": "tour-winter", "family": "horn", "weight": 18, "tours": "tour-winter"}`。
- `case` 读取 instrument_key, shell, capacity，关联 instruments。示例请求 `{"ref": "case-7", "instrument_key": "horn-7", "shell": "foam", "capacity": 32, "instruments": "horn-7"}`。
- `preference` 读取 case_key, performer, ease，关联 cases。示例请求 `{"ref": "pref-7", "case_key": "case-7", "performer": "岑号", "ease": 8, "cases": "case-7"}`。
- `recommendation` 读取 preference_key, case_key, approved，关联 preferences, cases。示例请求 `{"ref": "rec-7", "preference_key": "pref-7", "case_key": "case-7", "approved": true, "preferences": "pref-7", "cases": "case-7"}`。

## 试搬班津贴（`domain/shifts.py`，详见 [shift-allowance.md](shift-allowance.md)）

- `register-trial` 读取 `shift`（班号，别名 `shift_ref`/`ban`/`班号`/`ref`）、`person`（别名 `performer`/`name`/`乐手`）、`score`（0..10，别名 `rating`/`ease`/`评分`）；每人每班一次，重复同人同分幂等，不同分数报 `trial_exists`。
- `register-handover` 读取 `shift`、`slip`（可选单号，缺省按内容确定性生成）、`mover`（试搬方，别名 `trial_person`/`试搬人`）、`carrier`（接手方，别名 `receiver`/`successor`/`接手人`），或 `signers`/`signatures` 列表；`blank: true`（或双方姓名皆空）记为空白单。
- `settle-shift` 读取 `shift` 与可选分成 `ratio`（`"2:1"`）/`split`（`{"mover":2,"carrier":1}`）/`mover_weight`+`carrier_weight`/`allowance`（默认 120）。满足 `2×交接人数 ≥ 实际试搬人数` 发 120；否则 `allowance=0` 且无发放行。同一班号重复结班返回 `replayed: true` 的首次快照。
- `inspect-shift`（别名 `shift-allowance`、`查班津贴`）按班号返回冻结的 `allowance`/`payouts`/`payments`/`amounts`（当时每人金额）与实时 `counts`；`latest-shift`（别名 `末班津贴`）查最近一班。
- 种子场景见 `fixtures/desk.json` 的 `shifts`/`shift` 键：`shift-7`，6 名独自搬成者（岑号等，评分 5..10）、6 张交接单（周卸↔卫阶等）、2 张空白单，结班 12 名签字人各 10 元；`late_trial` 为晚到的秦迟（8 分）。
