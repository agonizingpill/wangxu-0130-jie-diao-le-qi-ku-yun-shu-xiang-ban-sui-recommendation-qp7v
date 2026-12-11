"""试搬班津贴的业务契约：结班门槛、120 元分配、晚到记录与幂等重试、4ms 查询。

这些用例把任务叙事中的每一条可核验规则固定下来，并沿用仓库既有的
``BusinessCase``（每个用例一个临时 SQLite 库 + 已播种的五个示例领域）。
"""
import time

from domain import shifts
from domain.shift import settle as singular_module_settle
from runtime.errors import BusinessError
from tests.support import BusinessCase


class ShiftAllowanceTests(BusinessCase):
    kind = "shifts"

    # -- 种子场景：今天 12 人试箱，6 人独自搬成，6 人签交接单，另有空白单 --

    def test_seeded_desk_scenario_settles_to_120_and_pays_each_signer_10(self):
        ref = self.payload["ref"]
        report = shifts.inspect(self.conn, {"shift": ref}, "viewer")
        self.assertEqual(report["status"], "settled")
        self.assertTrue(report["settled"])
        self.assertEqual(report["allowance"], 120)
        self.assertEqual(report["reason"], "threshold_met")

        counts = report["counts"]
        self.assertEqual(counts["trial_count"], 12)          # 6 登记簿搬成者 + 6 交接单试搬者
        self.assertEqual(counts["solo_count"], 6)
        self.assertEqual(counts["handover_count"], 6)
        self.assertEqual(counts["handover_trier_count"], 6)
        self.assertEqual(counts["blank_count"], 2)          # 空白单不算人
        self.assertEqual(counts["signer_count"], 12)        # 每张单 mover+carrier

        self.assertEqual(len(report["payouts"]), 12)
        self.assertEqual(report["total_paid"], 120)
        self.assertEqual(set(report["amounts"].values()), {10})

        for handover in self.payload["handovers"]:
            self.assertEqual(report["amounts"][handover["mover"]], 10, "试搬方有份")
            self.assertEqual(report["amounts"][handover["carrier"]], 10, "接手方有份")

    def test_each_person_tries_at_most_once(self):
        shifts.register_trial(self.conn, {"shift": "dup", "person": "甲", "score": 9})
        with self.assertRaises(BusinessError) as failure:
            shifts.register_trial(self.conn, {"shift": "dup", "person": "甲", "score": 8})
        self.assertEqual(failure.exception.code, "trial_exists")
        # 同一人同一分数的重复登记按幂等重放处理
        again = shifts.register_trial(self.conn, {"shift": "dup", "person": "甲", "score": 9})
        self.assertTrue(again["replayed"])

    def test_score_must_be_0_to_10(self):
        with self.assertRaises(BusinessError) as failure:
            shifts.register_trial(self.conn, {"shift": "bad-score", "person": "乙", "score": 11})
        self.assertEqual(failure.exception.status, 400)
        self.assertEqual(failure.exception.code, "invalid_field")

    def test_blank_slips_are_ignored_in_counts_and_payouts(self):
        report = shifts.install_canonical(self.conn, "ban-blank")
        self.assertEqual(report["counts"]["blank_count"], 2)
        before = report["amounts"]
        shifts.register_handover(self.conn, {
            "shift": "ban-blank", "slip": "ban-blank-extra-blank", "blank": True,
        })
        viewed = shifts.inspect(self.conn, {"shift": "ban-blank"}, "viewer")
        self.assertEqual(viewed["counts"]["blank_count"], 3)
        self.assertEqual(viewed["counts"]["trial_count"], 12)
        self.assertEqual(viewed["allowance"], 120)
        self.assertEqual(viewed["amounts"], before)

    # -- 结班门槛 --

    def test_no_trial_shift_opens_no_allowance(self):
        report = shifts.settle(self.conn, {"shift": "ban-empty"}, "operator")
        self.assertFalse(report["eligible"])
        self.assertEqual(report["reason"], "no_trials")
        self.assertEqual(report["allowance"], 0)
        self.assertEqual(report["payouts"], [])
        self.assertEqual(report["amounts"], {})
        self.assertEqual(report["total_paid"], 0)

    def test_below_half_withholds_and_exact_half_pays(self):
        low = "ban-low"
        for person, score in (("s1", 9), ("s2", 8), ("s3", 7)):
            shifts.register_trial(self.conn, {"shift": low, "person": person, "score": score})
        shifts.register_handover(self.conn, {
            "shift": low, "slip": f"{low}-slip-1", "mover": "fail-1", "carrier": "take-1",
        })
        withheld = shifts.settle(self.conn, {"shift": low}, "operator")
        self.assertFalse(withheld["eligible"])
        self.assertEqual(withheld["reason"], "below_half")
        self.assertEqual(withheld["allowance"], 0)
        self.assertEqual(withheld["payouts"], [])

        half = "ban-half"
        for person, score in (("s1", 9), ("s2", 8)):
            shifts.register_trial(self.conn, {"shift": half, "person": person, "score": score})
        for index in range(1, 3):
            shifts.register_handover(self.conn, {
                "shift": half, "slip": f"{half}-slip-{index}",
                "mover": f"fail-{index}", "carrier": f"take-{index}",
            })
        granted = shifts.settle(self.conn, {"shift": half}, "operator")
        self.assertTrue(granted["eligible"])
        self.assertEqual(granted["allowance"], 120)
        self.assertEqual(granted["counts"]["trial_count"], 4)
        self.assertEqual(granted["counts"]["handover_trier_count"], 2)
        # 恰好一半（2/4）满足“至少一半”；4 个签字方均分，每人 30
        for person in ("fail-1", "take-1", "fail-2", "take-2"):
            self.assertEqual(granted["amounts"][person], 30)
        self.assertEqual(sum(granted["amounts"].values()), 120)

    # -- 分配比例“哪边多拿还没定”：默认均分，可按权重整数分配且总额守恒 --

    def test_weighted_split_uses_largest_remainder_and_keeps_total(self):
        ref = "ban-weighted"
        spec = shifts.CANONICAL_SPEC
        for trial in spec["solo_trials"]:
            shifts.register_trial(self.conn, {"shift": ref, **trial})
        for index, handover in enumerate(spec["handovers"], 1):
            shifts.register_handover(self.conn, {**handover, "shift": ref, "slip": f"{ref}-{index}"})
        report = shifts.settle(self.conn, {"shift": ref, "ratio": "2:1"}, "operator")
        movers = [h["mover"] for h in spec["handovers"]]
        carriers = [h["carrier"] for h in spec["handovers"]]
        self.assertEqual(report["split"]["mode"], "weighted")
        self.assertEqual({report["amounts"][m] for m in movers}, {13})
        self.assertEqual({report["amounts"][c] for c in carriers}, {7})
        self.assertEqual(sum(report["amounts"].values()), 120)

    def test_split_weights_accept_dict_form(self):
        ref = "ban-weighted2"
        shifts.register_trial(self.conn, {"shift": ref, "person": "a", "score": 9})
        shifts.register_handover(self.conn, {
            "shift": ref, "slip": f"{ref}-1", "mover": "m", "carrier": "c",
        })
        report = shifts.settle(self.conn, {"shift": ref, "split": {"mover": 3, "carrier": 1}})
        # 一张单 20 元池（120/6 张? 此处只有 1 张单：全部 120 分给该单两方）
        self.assertEqual(report["amounts"]["m"], 90)
        self.assertEqual(report["amounts"]["c"], 30)
        self.assertEqual(sum(report["amounts"].values()), 120)

    # -- 晚到记录与幂等重试 --

    def test_late_solo_record_updates_live_counts_but_not_issued_money(self):
        shifts.install_canonical(self.conn, "ban-late")
        before = shifts.inspect(self.conn, {"shift": "ban-late"}, "viewer")
        before_amounts = dict(before["amounts"])
        before_payouts = [dict(item) for item in before["payouts"]]

        late = shifts.register_trial(self.conn, {"shift": "ban-late", "person": "秦迟", "score": 8})
        self.assertFalse(late["replayed"])
        self.assertTrue(late["solo"])

        after = shifts.inspect(self.conn, {"shift": "ban-late"}, "viewer")
        self.assertEqual(after["counts"]["trial_count"], 13)
        self.assertEqual(after["counts"]["solo_count"], 7)
        self.assertEqual(after["counts"]["handover_trier_count"], 6)
        # 结班时冻结的快照仍是 12 人 / 6 交接
        self.assertEqual(after["settlement_counts"]["trial_count"], 12)
        self.assertEqual(after["settlement_counts"]["handover_trier_count"], 6)
        # 已发的钱照旧
        self.assertEqual(after["allowance"], 120)
        self.assertEqual(after["amounts"], before_amounts)
        self.assertEqual([(p["person"], p["amount"]) for p in after["payouts"]],
                         [(p["person"], p["amount"]) for p in before_payouts])
        self.assertEqual(len(after["payouts"]), 12)
        self.assertEqual(after["total_paid"], 120)

    def test_retry_settle_with_original_shift_number_does_not_reissue(self):
        first = shifts.install_canonical(self.conn, "ban-retry")
        self.assertFalse(first["replayed"])

        retry = shifts.settle(self.conn, {"shift": "ban-retry"}, "operator")
        self.assertTrue(retry["replayed"])
        # 即使重试时携带不同分成参数，也回读已冻结的首次结果
        retry_changed = shifts.settle(
            self.conn, {"shift": "ban-retry", "ratio": "3:1"}, "operator"
        )
        self.assertTrue(retry_changed["replayed"])
        self.assertEqual(retry_changed["amounts"], first["amounts"])

        settlement_rows = self.conn.execute(
            "SELECT COUNT(*) AS c FROM shift_settlements WHERE shift_ref=?", ("ban-retry",)
        ).fetchone()["c"]
        payout_rows = self.conn.execute(
            "SELECT COUNT(*) AS c, COALESCE(SUM(amount), 0) AS total "
            "FROM shift_payouts WHERE shift_ref=?", ("ban-retry",)
        ).fetchone()
        self.assertEqual(settlement_rows, 1)
        self.assertEqual(payout_rows["c"], 12)
        self.assertEqual(payout_rows["total"], 120)

    def test_slip_ref_collision_across_shifts_is_rejected(self):
        shifts.register_handover(self.conn, {
            "shift": "ban-a", "slip": "shared-slip", "mover": "m1", "carrier": "c1",
        })
        with self.assertRaises(BusinessError) as failure:
            shifts.register_handover(self.conn, {
                "shift": "ban-b", "slip": "shared-slip", "mover": "m2", "carrier": "c2",
            })
        self.assertEqual(failure.exception.code, "handover_conflict")

    def test_unknown_shift_is_404(self):
        with self.assertRaises(BusinessError) as failure:
            shifts.inspect(self.conn, {"shift": "ban-missing"}, "viewer")
        self.assertEqual(failure.exception.status, 404)
        self.assertEqual(failure.exception.code, "not_found")

    def test_alternative_module_entrypoints_share_implementation(self):
        self.assertIs(singular_module_settle, shifts.settle)
        from domain import shift_allowance, allowance, handover
        self.assertIs(shift_allowance.settle, shifts.settle)
        self.assertIs(allowance.inspect, shifts.inspect)
        self.assertIs(handover.register_handover, shifts.register_handover)

    # -- 性能：24 个班，每班 12 试搬 / 6 交接；末班津贴连查 30 次 --

    def test_last_shift_allowance_queries_meet_4ms_threshold(self):
        refs = shifts.build_performance_dataset(self.conn, 24)
        self.assertEqual(len(refs), 24)
        last = refs[-1]
        report = shifts.inspect(self.conn, {"shift": last}, "viewer")
        self.assertEqual(report["allowance"], 120)
        self.assertEqual(report["counts"]["trial_count"], 12)
        self.assertEqual(report["counts"]["handover_count"], 6)
        self.assertEqual(len(report["payouts"]), 12)

        timings_ms = []
        for _ in range(30):
            started = time.perf_counter()
            shifts.inspect(self.conn, {"shift": last}, "viewer")
            timings_ms.append((time.perf_counter() - started) * 1000.0)
        fast = sum(elapsed < 4.0 for elapsed in timings_ms)
        self.assertGreaterEqual(fast, 29, f"timings(ms)={[round(t, 3) for t in timings_ms]}")

        latest_timings_ms = []
        for _ in range(30):
            started = time.perf_counter()
            shifts.latest_allowance(self.conn, {}, "viewer")
            latest_timings_ms.append((time.perf_counter() - started) * 1000.0)
        self.assertGreaterEqual(
            sum(elapsed < 4.0 for elapsed in latest_timings_ms), 29,
            f"latest timings(ms)={[round(t, 3) for t in latest_timings_ms]}",
        )


class ShiftStoryDemoTests(BusinessCase):
    kind = "shifts"

    def test_demo_replay_encodes_full_story(self):
        import app
        outcome = app.demo()
        story = outcome["shift_story"]
        self.assertEqual(story["settled"]["allowance"], 120)
        self.assertEqual(story["settled"]["live_counts"]["trial_count"], 12)
        self.assertEqual(story["after_late"]["live_counts"]["trial_count"], 13)
        self.assertEqual(story["after_late"]["live_counts"]["handover_trier_count"], 6)
        self.assertEqual(story["after_late"]["allowance"], 120)
        self.assertTrue(story["retry_settle"]["replayed"])
        self.assertEqual(story["settlement_rows"], 1)
        self.assertEqual(story["payout_rows"], 12)
        self.assertEqual(story["payout_total"], 120)
