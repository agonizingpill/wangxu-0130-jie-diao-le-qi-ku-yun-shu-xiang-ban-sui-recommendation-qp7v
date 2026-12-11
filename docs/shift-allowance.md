# 试搬班津贴（shift allowance）

领班在乐手偏好登记簿里结“试搬班”的搬箱津贴。实现位于 [`domain/shifts.py`](../domain/shifts.py)
（`domain/shift.py`、`domain/shift_allowance.py`、`domain/allowance.py`、
`domain/handover.py` 是同一实现的兼容导入名），持久化在迁移
[`060_shift_allowance.sql`](../domain/migrations/060_shift_allowance.sql)。

## 业务规则

1. 每人每班试搬一次：独自搬成给箱子打 `score` 1..10；搬不动记 `score = 0`，
   并与接手人一起在交接单上签名。
2. 登记簿可能只留得住搬成的人；搬不动者由交接单补证。**实际试搬人数**取
   试搬记录人员与交接单 `mover` 姓名的并集。
3. 没来试搬的人留下的空白单（`blank: true`）不计人、不发钱。
4. 结班门槛：实际试搬者中至少一半有交接单，即
   `2 × handover_trier_count ≥ trial_count`（恰好一半也算）。
   满足则班里开 **120 元**津贴；没人试搬（`trial_count = 0`）不开钱。
5. 钱分给交接单上的签字人：每张有效交接单有两方——
   `mover`（试搬者，把箱子从货架挪到地上）与 `carrier`（接手人，背箱爬楼），
   两边都有份。默认两边权重 `1:1` 均分；结班时可用 `ratio` / `split` /
   `mover_weight` + `carrier_weight` 指定权重。金额按整数元、最大余数法分配，
   发放总额恒等于津贴总额。
6. 结班生成不可变快照（`shift_settlements` + `shift_payouts`）。结班后补登的
   晚到试搬记录只改变查询时的实时人数；**已发金额照旧**。用原班号重试结班
   回读首次快照（响应 `"replayed": true`），不重复发津贴；同一
   `Idempotency-Key` + 相同 body 也由运行时回执表去重。

## 命令

主命令（角色：登记/结班需 `operator` 或 `admin`；查询对 `viewer` 开放）：

| 命令 | 处理器 | 主要字段 | 结果 |
|---|---|---|---|
| `register-trial` | `shifts.register_trial` | `shift`（班号）、`person`、`score` 0..10 | 试搬记录 |
| `register-handover` | `shifts.register_handover` | `shift`、`slip`（可选）、`mover`、`carrier`、`blank` | 交接单 |
| `settle-shift` | `shifts.settle` | `shift`、可选 `ratio`/`split`/权重/`allowance` | 结班报告与发放明细 |
| `inspect-shift` | `shifts.inspect` | `shift`（或 `ref`） | 冻结金额 + 实时计数 |
| `latest-shift` / `inspect-last-shift` / `末班津贴` | `shifts.latest_allowance` | 无（或带 `shift`） | 末班报告 |
| `history-shift` | `shifts.history` | `shift` | 试搬/交接/结班时间线 |
| `list-shift` | `shifts.available` | `after`、`limit` | 班号分页摘要 |
| `withdraw-shift` | `shifts.withdraw`（admin） | `shift` | 固定拒绝：快照不可撤回 |

同一处理器还登记了故事词汇别名：`trial`、`handover`、`sign-handover`、
`settle`、`shift-allowance`、`query-shift`、`get-allowance`、
`登记试搬`、`签交接单`、`登记交接`、`结班`、`结班津贴`、`查班津贴`、
`班津贴`、`按班号查津贴` 等。裸命令 `shift` / `ban` 按请求体形状路由
（含 `score`/`person` → 试搬；含 `mover`/`carrier`/`signers` → 交接单；
含 `action: "settle"` 或分成参数 → 结班；否则查询），写路由仍要求
`operator`/`admin`。

字段名同时接受常见别名（`shift_ref`/`ban`/`班号`、`performer`/`name`/`乐手`、
`rating`/`ease`/`评分`、`receiver`/`successor`/`接手人` 等）。

## 示例（CLI）

```sh
python3 -m app --database /tmp/shift.sqlite3 seed

python3 -m app call register-trial --role operator --body \
  '{"shift":"ban-01","person":"岑号","score":9}'
python3 -m app call register-handover --role operator --body \
  '{"shift":"ban-01","slip":"ban-01-1","mover":"周卸","carrier":"卫阶"}'
python3 -m app call settle-shift --role operator --body \
  '{"shift":"ban-01"}'
python3 -m app call inspect-shift --role viewer --body \
  '{"shift":"ban-01"}'
# 晚到的独自搬成记录
python3 -m app call register-trial --role operator --body \
  '{"shift":"ban-01","person":"秦迟","score":8}'
# 原班号重试：replayed=true，不重复发钱
python3 -m app call settle-shift --role operator --body \
  '{"shift":"ban-01"}'
```

`python3 -m app demo` 的 JSON 输出包含 `shift_story`，在临时库中完整重放
“12 人试箱 / 6 交接 / 120 元 / 晚到第 13 人 / 重试幂等”。

## 报告形状（`inspect-shift` / `settle-shift`）

- 冻结的钱：`allowance`（120 或 0）、`total_paid`、`payouts`（每张单每方一行，
  含 `person`/`side`/`weight`/`amount`）、`payments`（按人汇总）、`amounts`
  （`{人员: 金额}`，即“凭班号查到的当时每人领的金额”）。
- 实时证据：`counts` / `live`（`trial_count`、`solo_count`、`handover_count`、
  `handover_trier_count`、`blank_count`、`signer_count` 等）。
- 结班当时计数保存在 `settlement_counts` 与 `settlement` 中，因此晚到记录后
  顶层 `counts.trial_count` 会变成 13，而 `allowance`/`amounts` 保持照旧。

## 性能

读取路径是 `shift_settlements` 主键 + `shift_payouts(shift_ref, person)`
索引上的少量定点查询，不做全量重算。测试 `tests/test_shifts.py` 在 24 个班
（每班 12 试搬、6 交接）的库上连续查询末班津贴 30 次，要求至少 29 次在
4 毫秒内返回（直接在持久连接上调用领域读取；该路径实测为亚毫秒级）。
