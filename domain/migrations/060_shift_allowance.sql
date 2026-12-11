-- 试搬班津贴：班号、试搬记录、交接单、结班冻结快照与每人发放明细。
-- 规则来源：每班实际试搬者中至少一半签了交接单，班里开 120 元津贴；
-- 钱发给交接单上的签字人（试搬方与接手方都有份）。结班快照不可变，
-- 晚到的试搬记录只改变后续查询看到的实时人数，不改变已发金额。

CREATE TABLE shift_shifts (
    shift_ref TEXT PRIMARY KEY CHECK(length(shift_ref) BETWEEN 1 AND 80),
    status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','settled')),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    settled_at TEXT
);

-- 试搬登记：每人每班至多一次。score 1..10 为独自搬成后的箱子评分，
-- score = 0 表示搬不动（其证据通常同时落在交接单上）。
CREATE TABLE shift_trials (
    shift_ref TEXT NOT NULL REFERENCES shift_shifts(shift_ref),
    person TEXT NOT NULL CHECK(length(person) BETWEEN 1 AND 80),
    score INTEGER NOT NULL CHECK(score BETWEEN 0 AND 10),
    solo INTEGER NOT NULL CHECK(solo IN (0,1)),
    source TEXT NOT NULL DEFAULT 'register' CHECK(length(source) BETWEEN 1 AND 80),
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (shift_ref, person)
);
CREATE INDEX shift_trials_shift_score ON shift_trials(shift_ref, score);

-- 交接单：mover 是把箱子从货架挪到地上的试搬者，carrier 是背箱爬楼的接手人。
-- blank=1 表示没来试搬的人留下的空白单，不计人、不发钱。
CREATE TABLE shift_handovers (
    slip_ref TEXT PRIMARY KEY CHECK(length(slip_ref) BETWEEN 1 AND 120),
    shift_ref TEXT NOT NULL REFERENCES shift_shifts(shift_ref),
    mover TEXT CHECK(mover IS NULL OR length(mover) BETWEEN 1 AND 80),
    carrier TEXT CHECK(carrier IS NULL OR length(carrier) BETWEEN 1 AND 80),
    blank INTEGER NOT NULL DEFAULT 0 CHECK(blank IN (0,1)),
    mover_signed INTEGER NOT NULL DEFAULT 1 CHECK(mover_signed IN (0,1)),
    carrier_signed INTEGER NOT NULL DEFAULT 1 CHECK(carrier_signed IN (0,1)),
    source TEXT NOT NULL DEFAULT 'register' CHECK(length(source) BETWEEN 1 AND 80),
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (shift_ref, mover)
);
CREATE INDEX shift_handovers_shift ON shift_handovers(shift_ref);

-- 结班快照：同一班号只有一行，重试结班直接回读，绝不重复发津贴。
CREATE TABLE shift_settlements (
    shift_ref TEXT PRIMARY KEY REFERENCES shift_shifts(shift_ref),
    outcome TEXT NOT NULL CHECK(outcome IN ('granted','withheld')),
    allowance INTEGER NOT NULL CHECK(allowance BETWEEN 0 AND 1000000),
    eligible INTEGER NOT NULL CHECK(eligible IN (0,1)),
    reason TEXT NOT NULL DEFAULT 'threshold_met' CHECK(length(reason) BETWEEN 1 AND 80),
    trial_count INTEGER NOT NULL CHECK(trial_count >= 0),
    solo_count INTEGER NOT NULL CHECK(solo_count >= 0),
    failed_count INTEGER NOT NULL CHECK(failed_count >= 0),
    handover_count INTEGER NOT NULL CHECK(handover_count >= 0),
    blank_count INTEGER NOT NULL CHECK(blank_count >= 0),
    handover_trier_count INTEGER NOT NULL CHECK(handover_trier_count >= 0),
    signer_count INTEGER NOT NULL CHECK(signer_count >= 0),
    mover_weight INTEGER NOT NULL CHECK(mover_weight BETWEEN 1 AND 1000),
    carrier_weight INTEGER NOT NULL CHECK(carrier_weight BETWEEN 1 AND 1000),
    split_mode TEXT NOT NULL DEFAULT 'equal' CHECK(split_mode IN ('equal','weighted')),
    policy_allowance INTEGER NOT NULL CHECK(policy_allowance BETWEEN 0 AND 1000000),
    threshold_num INTEGER NOT NULL DEFAULT 1 CHECK(threshold_num > 0),
    threshold_den INTEGER NOT NULL DEFAULT 2 CHECK(threshold_den > 0),
    total_paid INTEGER NOT NULL CHECK(total_paid >= 0),
    request_key TEXT,
    settled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- 发放明细：每张交接单的每个签字方一行，金额在结班时冻结。
CREATE TABLE shift_payouts (
    shift_ref TEXT NOT NULL REFERENCES shift_settlements(shift_ref),
    slip_ref TEXT NOT NULL,
    side TEXT NOT NULL CHECK(side IN ('mover','carrier')),
    person TEXT NOT NULL CHECK(length(person) BETWEEN 1 AND 80),
    weight INTEGER NOT NULL CHECK(weight > 0),
    amount INTEGER NOT NULL CHECK(amount >= 0),
    PRIMARY KEY (shift_ref, slip_ref, side, person)
);
CREATE INDEX shift_payouts_person ON shift_payouts(shift_ref, person);

-- 按人汇总的当时领取金额（凭班号查询）。
CREATE VIEW shift_payments_current AS
SELECT shift_ref, person, SUM(amount) AS amount, COUNT(*) AS item_count
FROM shift_payouts
GROUP BY shift_ref, person;
