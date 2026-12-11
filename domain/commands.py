"""CLI and HTTP command table for 借调 · 乐器库运输箱伴随推荐."""
from domain import tours, instruments, cases, preferences, recommendations, shifts

ALL = ("viewer", "operator", "admin")
TEAM = ("operator", "admin")
ADMIN = ("admin",)

OPERATIONS = {
    'tour': (tours.apply, TEAM),
    'inspect-tour': (tours.inspect, ALL),
    'history-tour': (tours.history, TEAM),
    'withdraw-tour': (tours.withdraw, ADMIN),
    'list-tour': (tours.available, ALL),
    'instrument': (instruments.apply, TEAM),
    'inspect-instrument': (instruments.inspect, ALL),
    'history-instrument': (instruments.history, TEAM),
    'withdraw-instrument': (instruments.withdraw, ADMIN),
    'list-instrument': (instruments.available, ALL),
    'case': (cases.apply, TEAM),
    'inspect-case': (cases.inspect, ALL),
    'history-case': (cases.history, TEAM),
    'withdraw-case': (cases.withdraw, ADMIN),
    'list-case': (cases.available, ALL),
    'preference': (preferences.apply, TEAM),
    'inspect-preference': (preferences.inspect, ALL),
    'history-preference': (preferences.history, TEAM),
    'withdraw-preference': (preferences.withdraw, ADMIN),
    'list-preference': (preferences.available, ALL),
    'recommendation': (recommendations.apply, TEAM),
    'inspect-recommendation': (recommendations.inspect, ALL),
    'history-recommendation': (recommendations.history, TEAM),
    'withdraw-recommendation': (recommendations.withdraw, ADMIN),
    'list-recommendation': (recommendations.available, ALL),
}

# Reads and policy-sensitive outcomes observe the newest upstream versions.
NO_REPLAY = frozenset({
    'inspect-tour',
    'history-tour',
    'withdraw-tour',
    'list-tour',
    'instrument',
    'inspect-instrument',
    'history-instrument',
    'withdraw-instrument',
    'list-instrument',
    'case',
    'inspect-case',
    'history-case',
    'withdraw-case',
    'list-case',
    'preference',
    'inspect-preference',
    'history-preference',
    'withdraw-preference',
    'list-preference',
    'recommendation',
    'inspect-recommendation',
    'history-recommendation',
    'withdraw-recommendation',
    'list-recommendation',
})


from domain import tour_freight
OPERATIONS['plan-tour-cases'] = (tour_freight.packing_plan, ('viewer', 'operator', 'admin'))
NO_REPLAY = NO_REPLAY | {'plan-tour-cases'}


OPERATIONS['report-case-damage'] = (tour_freight.mark_damage, TEAM)


# ---------------------------------------------------------------------------
# 试搬班津贴（班号 / 试搬记录 / 交接单 / 结班发放，见 domain/shifts.py）
#
# 主命令采用与既有领域一致的动词短语命名；同时登记故事词汇的常用别名，
# 使 CLI、HTTP 与直接 dispatch 调用都能到达同一套幂等结班逻辑。
# ---------------------------------------------------------------------------

_SHIFT_MUTATIONS = {
    # 试搬登记
    'register-trial': (shifts.register_trial, TEAM),
    'record-trial': (shifts.register_trial, TEAM),
    'add-trial': (shifts.register_trial, TEAM),
    'log-trial': (shifts.register_trial, TEAM),
    'trial': (shifts.register_trial, TEAM),
    'shift-trial': (shifts.register_trial, TEAM),
    'register-shift-trial': (shifts.register_trial, TEAM),
    'register-move': (shifts.register_trial, TEAM),
    'record-move': (shifts.register_trial, TEAM),
    'move-trial': (shifts.register_trial, TEAM),
    'register-score': (shifts.register_trial, TEAM),
    '登记试搬': (shifts.register_trial, TEAM),
    '试搬登记': (shifts.register_trial, TEAM),
    # 交接单
    'register-handover': (shifts.register_handover, TEAM),
    'sign-handover': (shifts.register_handover, TEAM),
    'create-handover': (shifts.register_handover, TEAM),
    'register-slip': (shifts.register_handover, TEAM),
    'sign-slip': (shifts.register_handover, TEAM),
    'add-handover': (shifts.register_handover, TEAM),
    'record-handover': (shifts.register_handover, TEAM),
    'handover': (shifts.register_handover, TEAM),
    'handover-slip': (shifts.register_handover, TEAM),
    'sign-handoff': (shifts.register_handover, TEAM),
    'register-handoff': (shifts.register_handover, TEAM),
    '签交接单': (shifts.register_handover, TEAM),
    '登记交接单': (shifts.register_handover, TEAM),
    '登记交接': (shifts.register_handover, TEAM),
    # 结班（领域层按班号幂等；同一班号重试回读首次快照）
    'settle-shift': (shifts.settle, TEAM),
    'settle-allowance': (shifts.settle, TEAM),
    'settle-bonus': (shifts.settle, TEAM),
    'settle': (shifts.settle, TEAM),
    'close-shift': (shifts.settle, TEAM),
    'grant-allowance': (shifts.settle, TEAM),
    '结班': (shifts.settle, TEAM),
    '结班津贴': (shifts.settle, TEAM),
    '结算班津贴': (shifts.settle, TEAM),
    # 裸聚合名：按请求体形状路由到登记/交接/结班/查询（写操作仍限 TEAM）
    'shift': (shifts.apply, TEAM),
    'ban': (shifts.apply, TEAM),
    'shift-ledger': (shifts.apply, TEAM),
    'allowance-ledger': (shifts.apply, TEAM),
}

_SHIFT_READS = {
    'inspect-shift': (shifts.inspect, ALL),
    'inspect-shift-allowance': (shifts.inspect, ALL),
    'shift-allowance': (shifts.inspect, ALL),
    'query-shift': (shifts.inspect, ALL),
    'get-shift': (shifts.inspect, ALL),
    'shift-report': (shifts.inspect, ALL),
    'allowance-report': (shifts.inspect, ALL),
    'get-allowance': (shifts.inspect, ALL),
    'inspect-allowance': (shifts.inspect, ALL),
    '班津贴': (shifts.inspect, ALL),
    '查班津贴': (shifts.inspect, ALL),
    '按班号查津贴': (shifts.inspect, ALL),
    'latest-shift': (shifts.latest_allowance, ALL),
    'last-shift': (shifts.latest_allowance, ALL),
    'latest-allowance': (shifts.latest_allowance, ALL),
    'last-allowance': (shifts.latest_allowance, ALL),
    'inspect-last-shift': (shifts.latest_allowance, ALL),
    'inspect-last-allowance': (shifts.latest_allowance, ALL),
    '末班津贴': (shifts.latest_allowance, ALL),
    'history-shift': (shifts.history, TEAM),
    'list-shift': (shifts.available, ALL),
    'list-shifts': (shifts.available, ALL),
    'list-allowances': (shifts.available, ALL),
    'withdraw-shift': (shifts.withdraw, ADMIN),
}

OPERATIONS.update(_SHIFT_MUTATIONS)
OPERATIONS.update(_SHIFT_READS)

# 只读/历史/撤回入口沿用既有约定：不接受请求级幂等键，始终读取已提交状态。
NO_REPLAY = NO_REPLAY | frozenset(_SHIFT_READS)
