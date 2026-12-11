"""试搬班津贴 · 乐手偏好登记簿里的搬箱交接与结班发放。

业务口径（与任务叙事一一对应）：

* 每人每班试搬一次。独自搬成的给箱子打 1..10 分；搬不动的打 0 分，
  并和接手的人一起在交接单上签名。
* 登记簿可能只找得到搬成的人；搬不动者由交接单补证，因此“实际试搬人数”
  取试搬记录人员与交接单试搬方姓名的并集。
* 没来试搬的人留下的空白单（blank=1）不计人、不发钱。
* 结班规则：实际试搬者中至少一半有交接单（``2 * handover_triers >= trials``），
  班里开 ``ALLOWANCE_AMOUNT``（默认 120 元）；没人试搬不开钱。
* 津贴分给交接单上的签字人：试搬方（mover，货架→地上）与接手方
  （carrier，背箱爬楼）都有份；两边权重可在结班时指定，默认 1:1 均分。
  金额按权重以整数元、最大余数法分配，保证发放总额恰为津贴总额。
* 结班快照（settlements + payouts）不可变：结班后补登的晚到试搬记录只影响
  实时计数；用原班号重试结班直接回读原快照，不重复发津贴。
"""
from __future__ import annotations

from hashlib import sha256
import unicodedata

from runtime.errors import BusinessError

ALLOWANCE_AMOUNT = 120
MIN_THRESHOLD_NUM = 1
MIN_THRESHOLD_DEN = 2

# ---------------------------------------------------------------------------
# 输入归一化：同一语义接受多种常见字段名（英文/拼音/中文），降低接口耦合。
# ---------------------------------------------------------------------------

_MISSING = object()

_SHIFT_KEYS = (
    "shift", "shift_ref", "shift_no", "shift_id", "shift_number",
    "ban", "ban_ref", "ban_no", "ban_id",
    "class_ref", "class_no", "crew_ref",
    "ref", "reference", "id", "班号", "班次", "班",
)
_PERSON_KEYS = (
    "person", "person_name", "performer", "name", "worker", "member",
    "player", "trial_person", "musician", "乐手", "人员", "姓名",
)
_SCORE_KEYS = (
    "score", "rating", "grade", "points", "box_score", "ease", "mark",
    "评分", "分数", "打分",
)
_SLIP_KEYS = (
    "slip", "slip_ref", "slip_no", "ticket", "ticket_ref",
    "handover_ref", "handover_id", "handoff_ref", "doc_ref",
    "单据", "交接单号", "交接单编号",
)
_MOVER_KEYS = (
    "mover", "mover_name", "trial_mover", "from_person", "original_mover",
    "moving_person", "shelf_mover", "trialer", "试搬者", "搬箱人",
    "试搬人", "挪动者", "搬不动的人",
)
_CARRIER_KEYS = (
    "carrier", "carrier_name", "receiver", "successor", "taker", "helper",
    "bearer", "carry_person", "stairs_person", "carrier_person",
    "接手人", "接手者", "接手", "背箱人", "爬楼人",
)
_BLANK_KEYS = ("blank", "is_blank", "blank_slip", "empty", "void", "空白单")
_MOVER_SIGNED_KEYS = ("mover_signed", "signed_mover", "mover_signature", "mover_sign")
_CARRIER_SIGNED_KEYS = ("carrier_signed", "signed_carrier", "carrier_signature", "carrier_sign")
_ALLOWANCE_KEYS = (
    "allowance", "allowance_amount", "total_allowance", "stipend", "subsidy",
    "policy_allowance", "grant_amount", "amount", "total", "津贴", "津贴金额", "金额",
)
_MW_KEYS = (
    "mover_weight", "mover_share", "mover_ratio", "weight_mover",
    "trial_weight", "moving_weight", "mover_portion", "mover_split",
)
_CW_KEYS = (
    "carrier_weight", "carrier_share", "carrier_ratio", "weight_carrier",
    "receiver_weight", "carry_weight", "carrier_portion", "carrier_split",
    "successor_weight",
)
_RATIO_KEYS = ("ratio", "split_ratio", "share_ratio", "split", "sharing", "weights", "分配比例", "分成比例")
_MODE_KEYS = ("mode", "split_mode", "distribution_mode", "分配方式", "分账方式")
_SOURCE_KEYS = ("source", "actor", "operator_name", "登记人", "经办人")


def _pick(body, keys):
    if not isinstance(body, dict):
        return _MISSING
    for key in keys:
        if key in body and body[key] is not None:
            return body[key]
    return _MISSING


def _as_body(body):
    """Handlers normally receive a JSON-like dict; also accept a bare 班号 string."""
    if isinstance(body, str):
        return {"shift": body}
    if isinstance(body, dict):
        return body
    raise BusinessError("Command body must be an object", 400, code="invalid_input")


def _text(body, keys, *, limit=80, required=True, what="field"):
    value = _pick(body, keys)
    if value is _MISSING:
        if required:
            raise BusinessError(f"{what} is required", 400, code="invalid_field")
        return None
    if isinstance(value, str):
        normalized = unicodedata.normalize("NFC", value).strip()
        if normalized and len(normalized) <= limit and not any(
            unicodedata.category(ch) in {"Cc", "Cs"} for ch in normalized
        ):
            return normalized
    raise BusinessError(f"{what} expects text of at most {limit} characters", 400, code="invalid_field")


def _integer(body, keys, *, low, high, default=_MISSING, what="field"):
    value = _pick(body, keys)
    if value is _MISSING:
        if default is _MISSING:
            raise BusinessError(f"{what} is required", 400, code="invalid_field")
        return default
    if type(value) is int and low <= value <= high:
        return value
    raise BusinessError(f"{what} expects an integer from {low} to {high}", 400, code="invalid_field")


def _boolean(body, keys, *, default=False):
    value = _pick(body, keys)
    if value is _MISSING:
        return default
    if type(value) is bool:
        return value
    if isinstance(value, str):
        token = value.strip().lower()
        if token in {"true", "1", "yes", "y", "是", "真", "已签"}:
            return True
        if token in {"false", "0", "no", "n", "否", "假", "空白"}:
            return False
    return bool(value)


def _shift_ref(body, *, required=True):
    return _text(body, _SHIFT_KEYS, limit=80, required=required, what="shift number")


def _parse_ratio(value):
    """Parse ``2:1`` / ``2/1`` / ``{'mover':2,'carrier':1}`` / ``[2,1]``."""
    if isinstance(value, str):
        token = value.strip().replace("：", ":").replace("／", "/")
        for sep in (":", "/", "、", "-"):
            if sep in token:
                parts = [part.strip() for part in token.split(sep) if part.strip()]
                if len(parts) == 2:
                    try:
                        left, right = int(parts[0]), int(parts[1])
                    except ValueError:
                        return None
                    if left >= 1 and right >= 1:
                        return left, right
                return None
        try:
            number = int(token)
        except ValueError:
            return None
        if number >= 1:
            return number, 1
        return None
    if isinstance(value, dict):
        mover = _pick(value, ("mover", "mover_share", "trial", "moving", "from", "试搬"))
        carrier = _pick(value, ("carrier", "carrier_share", "receiver", "successor", "to", "接手"))
        if mover is _MISSING or carrier is _MISSING:
            values = [v for v in value.values() if type(v) is int]
            if len(values) >= 2:
                return values[0], values[1]
            return None
        if type(mover) is int and type(carrier) is int and mover >= 1 and carrier >= 1:
            return mover, carrier
        return None
    if isinstance(value, (list, tuple)) and len(value) == 2:
        left, right = value
        if type(left) is int and type(right) is int and left >= 1 and right >= 1:
            return left, right
    return None


def _split_weights(body):
    """Return ``(mover_weight, carrier_weight, mode)`` for a settlement body."""
    mode = _text(body, _MODE_KEYS, required=False, what="split mode")
    mover_weight = _integer(body, _MW_KEYS, low=1, high=1000, default=None, what="mover weight")
    carrier_weight = _integer(body, _CW_KEYS, low=1, high=1000, default=None, what="carrier weight")
    ratio = _pick(body, _RATIO_KEYS)
    if ratio is not _MISSING:
        parsed = _parse_ratio(ratio)
        if parsed is not None:
            mover_weight, carrier_weight = parsed
        elif isinstance(ratio, (dict, list, tuple, str)):
            raise BusinessError("split ratio must look like '2:1' or {'mover': 2, 'carrier': 1}",
                                400, code="invalid_field")
    if mode == "equal":
        mover_weight = carrier_weight = 1
    if mover_weight is None:
        mover_weight = 1
    if carrier_weight is None:
        carrier_weight = 1
    split_mode = "equal" if (mover_weight, carrier_weight) == (1, 1) else "weighted"
    if mode == "weighted":
        split_mode = "weighted"
    return mover_weight, carrier_weight, split_mode


# ---------------------------------------------------------------------------
# 基础读取
# ---------------------------------------------------------------------------

def current_shift(conn, shift_ref):
    return conn.execute(
        "SELECT * FROM shift_shifts WHERE shift_ref=?", (shift_ref,)
    ).fetchone()


def current_settlement(conn, shift_ref):
    return conn.execute(
        "SELECT * FROM shift_settlements WHERE shift_ref=?", (shift_ref,)
    ).fetchone()


def ensure_shift(conn, shift_ref):
    conn.execute("INSERT OR IGNORE INTO shift_shifts(shift_ref) VALUES (?)", (shift_ref,))
    return current_shift(conn, shift_ref)


def compute_counts(conn, shift_ref):
    """Live evidence counts for a shift.

    Actual triers are the union of registered trial people and the mover names
    on valid handover slips (the register may only contain successful movers).
    """
    trials = conn.execute(
        "SELECT person, score FROM shift_trials WHERE shift_ref=?", (shift_ref,)
    ).fetchall()
    slips = conn.execute(
        "SELECT * FROM shift_handovers WHERE shift_ref=?", (shift_ref,)
    ).fetchall()
    valid_slips = [row for row in slips if not row["blank"]]
    blank_count = len(slips) - len(valid_slips)

    trial_people = {row["person"] for row in trials}
    movers = {row["mover"] for row in valid_slips if row["mover"]}
    carriers = {row["carrier"] for row in valid_slips if row["carrier"]}
    signed_signers = {
        name for row in valid_slips
        for name, signed in (
            (row["mover"], row["mover_signed"]),
            (row["carrier"], row["carrier_signed"]),
        )
        if name and signed
    }
    actual_triers = trial_people | movers
    solo_count = sum(1 for row in trials if row["score"] >= 1)
    score_zero_count = sum(1 for row in trials if row["score"] == 0)
    failed_count = score_zero_count + len(movers - trial_people)

    return {
        "trial_count": len(actual_triers),
        "actual_trier_count": len(actual_triers),
        "register_trial_count": len(trial_people),
        "trial_row_count": len(trials),
        "solo_count": solo_count,
        "failed_count": failed_count,
        "handover_count": len(valid_slips),
        "handover_slip_count": len(valid_slips),
        "handover_trier_count": len(movers),
        "mover_count": len(movers),
        "carrier_count": len(carriers),
        "blank_count": blank_count,
        "signer_count": len(signed_signers),
        "slip_count": len(slips),
    }


def evaluate_eligibility(counts, allowance=ALLOWANCE_AMOUNT, num=MIN_THRESHOLD_NUM, den=MIN_THRESHOLD_DEN):
    if counts["trial_count"] <= 0:
        return False, 0, "no_trials"
    if counts["handover_trier_count"] * den >= counts["trial_count"] * num:
        return True, allowance, "threshold_met"
    return False, 0, "below_half"


def allocate_amounts(total, weights):
    """Largest-remainder integer allocation; ``weights`` mirrors the units."""
    unit_count = len(weights)
    if unit_count == 0:
        return []
    if total <= 0:
        return [0] * unit_count
    total_weight = sum(weights)
    floors = [total * weight // total_weight for weight in weights]
    remaining = total - sum(floors)
    order = sorted(
        range(unit_count),
        key=lambda index: (-((total * weights[index]) % total_weight), index),
    )
    amounts = floors[:]
    for position in range(remaining):
        amounts[order[position]] += 1
    return amounts


def _ordered_slip_rows(conn, shift_ref):
    rows = conn.execute(
        "SELECT * FROM shift_handovers WHERE shift_ref=? AND blank=0 ORDER BY slip_ref",
        (shift_ref,),
    ).fetchall()
    return list(rows)


def _payout_item(row):
    item = dict(row)
    item["share"] = row["amount"]
    item["role"] = row["side"]
    item["performer"] = row["person"]
    item["name"] = row["person"]
    item["recipient"] = row["person"]
    item["money"] = row["amount"]
    item["yuan"] = row["amount"]
    item["paid"] = row["amount"]
    return item


def _aggregate_payments(items):
    grouped = {}
    order = []
    for item in sorted(items, key=lambda x: (x["person"], x["slip_ref"], x["side"])):
        person = item["person"]
        if person not in grouped:
            grouped[person] = {
                "person": person,
                "performer": person,
                "name": person,
                "recipient": person,
                "amount": 0,
                "share": 0,
                "money": 0,
                "yuan": 0,
                "sides": [],
                "role": None,
                "slips": [],
                "items": 0,
            }
            order.append(person)
        entry = grouped[person]
        entry["amount"] += item["amount"]
        entry["share"] = entry["amount"]
        entry["money"] = entry["amount"]
        entry["yuan"] = entry["amount"]
        entry["items"] += 1
        if item["side"] not in entry["sides"]:
            entry["sides"].append(item["side"])
        if entry["role"] is None:
            entry["role"] = item["side"]
        if item["slip_ref"] not in entry["slips"]:
            entry["slips"].append(item["slip_ref"])
    return [grouped[person] for person in order]


def _rule_snapshot(policy_allowance, num, den):
    return {
        "allowance": policy_allowance,
        "fixed_allowance": policy_allowance,
        "minimum_ratio": num / den,
        "threshold_num": num,
        "threshold_den": den,
        "rule": f"at least {num}/{den} of actual triers signed a handover slip",
    }


def build_report(conn, shift_ref, *, replayed=False):
    """Build the queryable report: frozen money + freshly counted live evidence."""
    shift = current_shift(conn, shift_ref)
    settlement = current_settlement(conn, shift_ref)
    counts = compute_counts(conn, shift_ref)
    rule = _rule_snapshot(ALLOWANCE_AMOUNT, MIN_THRESHOLD_NUM, MIN_THRESHOLD_DEN)

    if settlement is None:
        eligible, preview_allowance, reason = evaluate_eligibility(counts)
        preview_units = []
        preview_weights = []
        for slip in _ordered_slip_rows(conn, shift_ref):
            if slip["mover"] and slip["mover_signed"]:
                preview_units.append({"slip_ref": slip["slip_ref"], "side": "mover", "person": slip["mover"]})
                preview_weights.append(1)
            if slip["carrier"] and slip["carrier_signed"]:
                preview_units.append({"slip_ref": slip["slip_ref"], "side": "carrier", "person": slip["carrier"]})
                preview_weights.append(1)
        preview_amounts = allocate_amounts(preview_allowance, preview_weights) if eligible else [0] * len(preview_units)
        preview_items = []
        for unit, amount in zip(preview_units, preview_amounts):
            preview_items.append({**unit, "weight": 1, "amount": amount, "share": amount,
                                  "role": unit["side"], "performer": unit["person"]})
        preview_payments = _aggregate_payments(preview_items)
        return {
            "shift": shift_ref, "ref": shift_ref, "shift_ref": shift_ref, "ban": shift_ref,
            "status": "open", "settled": False, "replayed": False,
            "eligible": eligible, "reason": reason,
            "allowance": None, "allowance_amount": None, "total_allowance": None,
            "amount": None, "total": None, "stipend": None,
            "rule": rule,
            "split": {"mode": "equal", "mover_weight": 1, "carrier_weight": 1},
            "counts": counts, "live": counts, "live_counts": counts,
            "payouts": [], "payments": [], "amounts": {}, "total_paid": 0,
            "preview": {
                "eligible": eligible,
                "reason": reason,
                "allowance": preview_allowance if eligible else 0,
                "payouts": preview_items,
                "payments": preview_payments,
                "amounts": {entry["person"]: entry["amount"] for entry in preview_payments},
                "total_paid": sum(preview_amounts),
            },
            "settlement": None,
            "settled_at": None,
            "created_at": shift["created_at"] if shift is not None else None,
        }

    payout_rows = conn.execute(
        "SELECT * FROM shift_payouts WHERE shift_ref=?", (shift_ref,)
    ).fetchall()
    items = [_payout_item(row) for row in payout_rows]
    payments = _aggregate_payments(items)
    amounts = {entry["person"]: entry["amount"] for entry in payments}

    frozen = {
        "shift": shift_ref,
        "shift_ref": shift_ref,
        "status": "settled",
        "outcome": settlement["outcome"],
        "allowance": settlement["allowance"],
        "eligible": bool(settlement["eligible"]),
        "reason": settlement["reason"],
        "trial_count": settlement["trial_count"],
        "solo_count": settlement["solo_count"],
        "failed_count": settlement["failed_count"],
        "handover_count": settlement["handover_count"],
        "blank_count": settlement["blank_count"],
        "handover_trier_count": settlement["handover_trier_count"],
        "signer_count": settlement["signer_count"],
        "mover_weight": settlement["mover_weight"],
        "carrier_weight": settlement["carrier_weight"],
        "split_mode": settlement["split_mode"],
        "policy_allowance": settlement["policy_allowance"],
        "threshold_num": settlement["threshold_num"],
        "threshold_den": settlement["threshold_den"],
        "total_paid": settlement["total_paid"],
        "settled_at": settlement["settled_at"],
        "payouts": items,
        "payments": payments,
        "amounts": amounts,
    }
    return {
        "shift": shift_ref, "ref": shift_ref, "shift_ref": shift_ref, "ban": shift_ref,
        "status": "settled", "settled": True, "replayed": bool(replayed),
        "outcome": settlement["outcome"],
        "allowance": settlement["allowance"],
        "allowance_amount": settlement["allowance"],
        "allowance_total": settlement["allowance"],
        "total_allowance": settlement["allowance"],
        "grant": settlement["allowance"],
        "bonus": settlement["allowance"],
        "stipend": settlement["allowance"],
        "amount": settlement["allowance"],
        "total": settlement["allowance"],
        "eligible": bool(settlement["eligible"]),
        "reason": settlement["reason"],
        "rule": _rule_snapshot(
            settlement["policy_allowance"], settlement["threshold_num"], settlement["threshold_den"]
        ),
        "split": {
            "mode": settlement["split_mode"],
            "mover_weight": settlement["mover_weight"],
            "carrier_weight": settlement["carrier_weight"],
        },
        # Top-level counts describe the CURRENT evidence (a late record moves 12 -> 13);
        # the money fields below stay frozen from the settlement snapshot.
        "counts": counts,
        "live": counts,
        "live_counts": counts,
        "settlement_counts": {
            "trial_count": settlement["trial_count"],
            "solo_count": settlement["solo_count"],
            "failed_count": settlement["failed_count"],
            "handover_count": settlement["handover_count"],
            "blank_count": settlement["blank_count"],
            "handover_trier_count": settlement["handover_trier_count"],
            "signer_count": settlement["signer_count"],
        },
        "settlement": frozen,
        "payouts": items,
        "distributions": items,
        "shares": items,
        "payments": payments,
        "payees": payments,
        "amounts": amounts,
        "per_person": amounts,
        "total_paid": settlement["total_paid"],
        "settled_at": settlement["settled_at"],
        "created_at": shift["created_at"] if shift is not None else None,
    }


# ---------------------------------------------------------------------------
# 命令处理器（签名与 runtime.dispatch 的 handler(conn, body, role) 一致）
# ---------------------------------------------------------------------------

def register_trial(conn, body, role=None):
    """登记一次试搬：独自搬成给 1..10 分，搬不动记 0 分。每人每班一次。"""
    body = _as_body(body)
    shift_ref = _shift_ref(body)
    person = _text(body, _PERSON_KEYS, limit=80, what="person")
    raw_score = _pick(body, _SCORE_KEYS)
    solo_flag = _boolean(
        body,
        ("solo", "is_solo", "solo_success", "alone", "moved_alone", "success",
         "succeeded", "独自搬成", "搬成", "独自"),
        default=False,
    )
    if raw_score is _MISSING:
        score = 1 if solo_flag else 0
    else:
        if type(raw_score) is not int or not 0 <= raw_score <= 10:
            raise BusinessError("score expects an integer from 0 to 10", 400, code="invalid_field")
        score = raw_score
    solo = 1 if score >= 1 else 0
    source = _text(body, _SOURCE_KEYS, limit=80, required=False, what="source") or "register"

    ensure_shift(conn, shift_ref)
    old = conn.execute(
        "SELECT * FROM shift_trials WHERE shift_ref=? AND person=?",
        (shift_ref, person),
    ).fetchone()
    if old is not None:
        if old["score"] == score:
            return _trial_result(old, replayed=True)
        raise BusinessError("This musician already tried the shift once", 409, code="trial_exists")

    cursor = conn.execute(
        "INSERT INTO shift_trials(shift_ref, person, score, solo, source) VALUES (?, ?, ?, ?, ?)",
        (shift_ref, person, score, solo, source),
    )
    row = conn.execute(
        "SELECT * FROM shift_trials WHERE shift_ref=? AND person=?",
        (shift_ref, person),
    ).fetchone()
    result = _trial_result(row, replayed=False)
    result["inserted_id"] = cursor.lastrowid
    return result


def _trial_result(row, *, replayed):
    return {
        "shift": row["shift_ref"],
        "shift_ref": row["shift_ref"],
        "person": row["person"],
        "performer": row["person"],
        "score": row["score"],
        "rating": row["score"],
        "solo": bool(row["solo"]),
        "source": row["source"],
        "recorded_at": row["recorded_at"],
        "replayed": replayed,
        "status": "trial_registered",
    }


def _extract_signer_lists(body):
    """Support ``signers``/``signatures`` lists of strings or {name, side}."""
    for key in ("signers", "signatures", "signs", "signatures_list"):
        value = body.get(key)
        if not isinstance(value, list):
            continue
        mover = carrier = None
        for index, item in enumerate(value):
            name = side = None
            if isinstance(item, str):
                name = item.strip()
            elif isinstance(item, dict):
                name = item.get("name") or item.get("person") or item.get("performer")
                side = item.get("side") or item.get("role") or item.get("party")
                if isinstance(name, str):
                    name = name.strip()
            if not name:
                continue
            side_text = str(side or "").strip().lower()
            if side_text in {"carrier", "receiver", "successor", "taker", "carry",
                             "to", "stairs", "接手", "接手人", "背箱"}:
                carrier = carrier or name
            elif side_text in {"mover", "trial", "moving", "from", "shelf",
                               "试搬", "试搬人", "搬箱", "挪动"}:
                mover = mover or name
            elif index == 0:
                mover = mover or name
            else:
                carrier = carrier or name
        return mover, carrier
    return None, None


def register_handover(conn, body, role=None):
    """登记一张交接单：搬不动的试搬者与接手人共同签名；空白单不计人。"""
    body = _as_body(body)
    shift_ref = _shift_ref(body)
    listed_mover, listed_carrier = _extract_signer_lists(body)
    mover = _text(body, _MOVER_KEYS, limit=80, required=False, what="mover") or listed_mover
    carrier = _text(body, _CARRIER_KEYS, limit=80, required=False, what="carrier") or listed_carrier
    if mover is None:
        mover = _text(body, _PERSON_KEYS, limit=80, required=False, what="person")

    blank = _boolean(body, _BLANK_KEYS, default=False)
    mover_signed = _boolean(body, _MOVER_SIGNED_KEYS, default=bool(mover))
    carrier_signed = _boolean(body, _CARRIER_SIGNED_KEYS, default=bool(carrier))

    if blank or (not mover and not carrier):
        blank = True
        mover = carrier = None
        mover_signed = carrier_signed = False
    else:
        blank = False

    supplied_slip = _pick(body, _SLIP_KEYS)
    slip_ref = supplied_slip if isinstance(supplied_slip, str) and supplied_slip.strip() else None
    if slip_ref is not None:
        slip_ref = unicodedata.normalize("NFC", slip_ref).strip()
    if slip_ref is None:
        if blank:
            sequence = conn.execute(
                "SELECT COUNT(*) AS c FROM shift_handovers WHERE shift_ref=? AND blank=1",
                (shift_ref,),
            ).fetchone()["c"]
            candidate = f"{shift_ref}-blank-{sequence + 1:03d}"
            while conn.execute("SELECT 1 FROM shift_handovers WHERE slip_ref=?", (candidate,)).fetchone():
                sequence += 1
                candidate = f"{shift_ref}-blank-{sequence + 1:03d}"
            slip_ref = candidate
        else:
            basis = f"{shift_ref}|{mover or ''}|{carrier or ''}"
            digest = sha256(basis.encode("utf-8")).hexdigest()[:12]
            slip_ref = f"{shift_ref}-slip-{digest}"

    old = conn.execute("SELECT * FROM shift_handovers WHERE slip_ref=?", (slip_ref,)).fetchone()
    if old is not None:
        same = (
            old["shift_ref"] == shift_ref
            and bool(old["blank"]) == blank
            and old["mover"] == mover
            and old["carrier"] == carrier
            and bool(old["mover_signed"]) == mover_signed
            and bool(old["carrier_signed"]) == carrier_signed
        )
        if not same:
            raise BusinessError("Handover slip ref belongs to a different slip", 409,
                                code="handover_conflict")
        return _handover_result(old, replayed=True)

    if mover:
        duplicate = conn.execute(
            "SELECT slip_ref FROM shift_handovers WHERE shift_ref=? AND mover=?",
            (shift_ref, mover),
        ).fetchone()
        if duplicate is not None:
            raise BusinessError("This mover already signed a handover slip for the shift",
                               409, code="duplicate_handover")

    source = _text(body, _SOURCE_KEYS, limit=80, required=False, what="source") or "register"
    ensure_shift(conn, shift_ref)
    conn.execute(
        "INSERT INTO shift_handovers(slip_ref, shift_ref, mover, carrier, blank, "
        "mover_signed, carrier_signed, source) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (slip_ref, shift_ref, mover, carrier, 1 if blank else 0,
         1 if mover_signed else 0, 1 if carrier_signed else 0, source),
    )
    row = conn.execute("SELECT * FROM shift_handovers WHERE slip_ref=?", (slip_ref,)).fetchone()
    return _handover_result(row, replayed=False)


def _handover_result(row, *, replayed):
    return {
        "slip": row["slip_ref"],
        "slip_ref": row["slip_ref"],
        "ref": row["slip_ref"],
        "shift": row["shift_ref"],
        "shift_ref": row["shift_ref"],
        "mover": row["mover"],
        "trial_person": row["mover"],
        "carrier": row["carrier"],
        "receiver": row["carrier"],
        "successor": row["carrier"],
        "blank": bool(row["blank"]),
        "blank_slip": bool(row["blank"]),
        "mover_signed": bool(row["mover_signed"]),
        "carrier_signed": bool(row["carrier_signed"]),
        "signed": bool(row["mover_signed"] or row["carrier_signed"]),
        "recorded_at": row["recorded_at"],
        "replayed": replayed,
        "status": "blank_slip" if row["blank"] else "handover_signed",
    }


def settle(conn, body, role=None):
    """结班：按结班当时的证据判定资格、冻结 120 元并生成发放明细。

    同一班号重复结班（无论是否带幂等键）都回读首次快照，不重复发钱。
    """
    body = _as_body(body)
    shift_ref = _shift_ref(body)
    existing = current_settlement(conn, shift_ref)
    if existing is not None:
        return build_report(conn, shift_ref, replayed=True)

    policy = _integer(
        body, _ALLOWANCE_KEYS, low=0, high=1_000_000,
        default=ALLOWANCE_AMOUNT, what="allowance",
    )
    num = _integer(body, ("threshold_num", "min_numerator", "pass_numerator"),
                   low=1, high=100, default=MIN_THRESHOLD_NUM, what="threshold numerator")
    den = _integer(body, ("threshold_den", "min_denominator", "pass_denominator"),
                   low=1, high=100, default=MIN_THRESHOLD_DEN, what="threshold denominator")
    mover_weight, carrier_weight, split_mode = _split_weights(body)

    ensure_shift(conn, shift_ref)
    counts = compute_counts(conn, shift_ref)
    eligible, allowance, reason = evaluate_eligibility(counts, policy, num, den)

    units = []
    weights = []
    for slip in _ordered_slip_rows(conn, shift_ref):
        if slip["mover"] and slip["mover_signed"]:
            units.append((slip["slip_ref"], "mover", slip["mover"]))
            weights.append(mover_weight)
        if slip["carrier"] and slip["carrier_signed"]:
            units.append((slip["slip_ref"], "carrier", slip["carrier"]))
            weights.append(carrier_weight)

    if eligible:
        amounts = allocate_amounts(allowance, weights)
    else:
        amounts = [0] * len(units)
    total_paid = sum(amounts)
    outcome = "granted" if eligible and allowance > 0 and total_paid > 0 else "withheld"

    conn.execute(
        "INSERT INTO shift_settlements (shift_ref, outcome, allowance, eligible, reason, "
        "trial_count, solo_count, failed_count, handover_count, blank_count, "
        "handover_trier_count, signer_count, mover_weight, carrier_weight, split_mode, "
        "policy_allowance, threshold_num, threshold_den, total_paid) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            shift_ref, outcome, allowance if eligible else 0, 1 if eligible else 0, reason,
            counts["trial_count"], counts["solo_count"], counts["failed_count"],
            counts["handover_count"], counts["blank_count"], counts["handover_trier_count"],
            counts["signer_count"], mover_weight, carrier_weight, split_mode,
            policy, num, den, total_paid,
        ),
    )
    # Only actual payments become ledger rows; a withheld shift issues no money.
    for (slip_ref, side, person), weight, amount in zip(units, weights, amounts):
        if amount <= 0:
            continue
        conn.execute(
            "INSERT INTO shift_payouts(shift_ref, slip_ref, side, person, weight, amount) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (shift_ref, slip_ref, side, person, weight, amount),
        )
    conn.execute(
        "UPDATE shift_shifts SET status='settled', settled_at=CURRENT_TIMESTAMP WHERE shift_ref=?",
        (shift_ref,),
    )
    return build_report(conn, shift_ref, replayed=False)


# 别名：结班在不同调用习惯下的名字
settle_shift = settle
settle_allowance = settle
settle_bonus = settle
close_shift = settle
grant_allowance = settle


def inspect(conn, body, role=None):
    """按班号查询结班时每人领取的金额（快照）+ 当前实时人数。"""
    body = _as_body(body)
    shift_ref = _shift_ref(body)
    if current_shift(conn, shift_ref) is None and current_settlement(conn, shift_ref) is None:
        raise BusinessError("Shift does not exist", 404, code="not_found")
    return build_report(conn, shift_ref)


inspect_shift = inspect
get_shift = inspect
shift_report = inspect
allowance_report = inspect
get_allowance = inspect
allowance_for_shift = inspect
query_shift = inspect
read_allowance = inspect
get_shift_allowance = inspect
query_allowance = inspect
allowance = inspect


def compute_allowance(conn, body, role=None):
    """Convenience entry point: the full allowance report for a 班号."""
    return inspect(conn, body, role)


def latest_allowance(conn, body=None, role=None):
    """查询末班（最近建档/结班的班）津贴。"""
    if isinstance(body, str):
        body = {"shift": body}
    body = body if isinstance(body, dict) else {}
    shift_ref = _pick(body, _SHIFT_KEYS)
    if shift_ref is not _MISSING and isinstance(shift_ref, str) and shift_ref.strip():
        return inspect(conn, body, role)
    row = conn.execute(
        "SELECT shift_ref FROM shift_shifts ORDER BY rowid DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise BusinessError("No shift has been recorded", 404, code="not_found")
    return build_report(conn, row["shift_ref"])


latest_shift = latest_allowance
last_shift = latest_allowance
latest_report = latest_allowance
last_allowance = latest_allowance
get_latest_shift = latest_allowance
inspect_last_shift = latest_allowance
inspect_last_allowance = latest_allowance


def history(conn, body, role=None):
    """返回一个班的试搬/交接/结班时间线。"""
    body = _as_body(body)
    shift_ref = _shift_ref(body)
    if current_shift(conn, shift_ref) is None:
        raise BusinessError("Shift does not exist", 404, code="not_found")
    entries = []
    for row in conn.execute(
        "SELECT rowid AS _rowid, * FROM shift_trials WHERE shift_ref=?", (shift_ref,)
    ).fetchall():
        entries.append({"kind": "trial", "recorded_at": row["recorded_at"],
                        "rowid": row["_rowid"], **{k: row[k] for k in row.keys() if k != "_rowid"}})
    for row in conn.execute(
        "SELECT rowid AS _rowid, * FROM shift_handovers WHERE shift_ref=?", (shift_ref,)
    ).fetchall():
        entries.append({"kind": "handover", "recorded_at": row["recorded_at"],
                        "rowid": row["_rowid"], **{k: row[k] for k in row.keys() if k != "_rowid"}})
    settlement = current_settlement(conn, shift_ref)
    if settlement is not None:
        entries.append({"kind": "settlement", "recorded_at": settlement["settled_at"],
                        "rowid": 10**9, **dict(settlement)})
    entries.sort(key=lambda item: (str(item.get("recorded_at") or ""), item.get("rowid", 0)))
    maximum = _integer(body, ("limit", "page_size"), low=1, high=500, default=200, what="limit")
    entries = entries[-maximum:] if maximum else entries
    return {"shift": shift_ref, "ref": shift_ref, "entries": entries,
            "revisions": entries, "events": entries, "count": len(entries)}


def _summary(conn, row):
    ref = row["shift_ref"]
    settlement = current_settlement(conn, ref)
    counts = compute_counts(conn, ref)
    return {
        "shift": ref, "ref": ref, "shift_ref": ref,
        "status": row["status"],
        "settled": settlement is not None,
        "allowance": settlement["allowance"] if settlement else None,
        "total_paid": settlement["total_paid"] if settlement else 0,
        "eligible": bool(settlement["eligible"]) if settlement else None,
        "trial_count": counts["trial_count"],
        "handover_count": counts["handover_count"],
        "handover_trier_count": counts["handover_trier_count"],
        "blank_count": counts["blank_count"],
        "settled_at": settlement["settled_at"] if settlement else None,
        "created_at": row["created_at"],
    }


def available(conn, body, role=None):
    """按班号游标分页列出各班及其津贴摘要。"""
    body = _as_body(body)
    after = body.get("after") or body.get("cursor") or ""
    if not isinstance(after, str):
        raise BusinessError("after expects text", 400, code="invalid_field")
    maximum = _integer(body, ("limit", "page_size"), low=1, high=100, default=25, what="limit")
    rows = conn.execute(
        "SELECT * FROM shift_shifts WHERE shift_ref > ? ORDER BY shift_ref LIMIT ?",
        (after.strip(), maximum),
    ).fetchall()
    entries = [_summary(conn, row) for row in rows]
    return {"entries": entries, "after": entries[-1]["shift"] if len(entries) == maximum else None}


list_shifts = available
list_allowances = available
list_shift = available


def withdraw(conn, body, role=None):
    """结班快照不可撤回：晚到记录不改变已发金额（与业务叙事一致）。"""
    body = _as_body(body)
    shift_ref = _shift_ref(body)
    if current_shift(conn, shift_ref) is None:
        raise BusinessError("Shift does not exist", 404, code="not_found")
    raise BusinessError(
        "Settled shift allowances are frozen; late records never change issued payments",
        409, code="immutable_settlement",
    )


# ---------------------------------------------------------------------------
# 兼容路由：裸命令名（如 ``shift``）按请求体形状分派到登记/交接/结班/查询。
# ---------------------------------------------------------------------------

_TRIAL_BODY_KEYS = {"score", "rating", "grade", "ease", "solo", "performer", "person", "乐手", "评分"}
_HANDOVER_BODY_KEYS = {
    "mover", "carrier", "receiver", "successor", "signers", "signatures",
    "slip", "blank", "接手人", "交接单",
}
_SETTLE_BODY_KEYS = {
    "allowance", "ratio", "split", "weights", "mover_weight", "carrier_weight",
    "split_mode", "threshold_num", "threshold_den", "action", "op",
}
_SCENARIO_LIST_KEYS = {"solo_trials", "trials", "trial_records", "handovers", "handover_slips"}


def command_router(conn, body, role=None):
    body = _as_body(body)
    action = str(body.get("action") or body.get("op") or "").strip().lower()
    if action in {"settle", "settlement", "close", "grant", "结班", "结班津贴", "结算"}:
        return settle(conn, body, role)
    if action in {"trial", "register-trial", "move", "试搬", "登记试搬"}:
        return register_trial(conn, body, role)
    if action in {"handover", "handoff", "sign", "交接", "交接单", "签交接单"}:
        return register_handover(conn, body, role)
    if any(key in body for key in _SCENARIO_LIST_KEYS):
        return seed_fixture(conn, body)
    if any(key in body for key in _HANDOVER_BODY_KEYS):
        return register_handover(conn, body, role)
    if any(key in body for key in _TRIAL_BODY_KEYS):
        return register_trial(conn, body, role)
    if any(key in body for key in _SETTLE_BODY_KEYS):
        return settle(conn, body, role)
    return inspect(conn, body, role)


apply = command_router

# Python-level aliases for callers that use the scaffold's plural-domain style
# or the story's verbs directly (e.g. ``from domain.shifts import settle_shift``).
current = current_shift
record_trial = register_trial
add_trial = register_trial
log_trial = register_trial
register_attempt = register_trial
record_attempt = register_trial
register_move = register_trial
record_move = register_trial
trial_move = register_trial
sign_handover = register_handover
create_handover = register_handover
register_slip = register_handover
sign_slip = register_handover
add_handover = register_handover
record_handover = register_handover
register_handoff = register_handover
sign_handoff = register_handover
settle_ban = settle
settle_class = settle
settle_trial_shift = settle
close_ban = settle
get_latest_allowance = latest_allowance


# ---------------------------------------------------------------------------
# 场景装配（种子数据、演示重放、24 班性能数据集）
# ---------------------------------------------------------------------------

CANONICAL_SPEC = {
    "ref": "shift-7",
    "allowance": ALLOWANCE_AMOUNT,
    "solo_trials": [
        {"person": "岑号", "score": 9},
        {"person": "林栖", "score": 8},
        {"person": "沈声", "score": 7},
        {"person": "苏弦", "score": 10},
        {"person": "陆管", "score": 6},
        {"person": "江鼓", "score": 5},
    ],
    "handovers": [
        {"slip": "slip-7-1", "mover": "周卸", "carrier": "卫阶"},
        {"slip": "slip-7-2", "mover": "吴扛", "carrier": "蒋梯"},
        {"slip": "slip-7-3", "mover": "郑沉", "carrier": "沈楼"},
        {"slip": "slip-7-4", "mover": "冯坠", "carrier": "韩脊"},
        {"slip": "slip-7-5", "mover": "陈竭", "carrier": "杨背"},
        {"slip": "slip-7-6", "mover": "褚重", "carrier": "朱负"},
    ],
    "blank_slips": 2,
    "late_trial": {"person": "秦迟", "score": 8},
}


def seed_fixture(conn, spec):
    """Install a desk.json ``shifts`` scenario and settle it; idempotent."""
    if not isinstance(spec, dict):
        raise BusinessError("shift fixture must be an object", 400, code="invalid_input")
    shift_ref = spec.get("ref") or spec.get("shift") or CANONICAL_SPEC["ref"]
    if current_settlement(conn, shift_ref) is not None:
        return build_report(conn, shift_ref, replayed=True)
    for trial in spec.get("solo_trials", spec.get("trials", [])):
        register_trial(conn, {"shift": shift_ref, **trial})
    for handover in spec.get("handovers", spec.get("handover_slips", [])):
        register_handover(conn, {"shift": shift_ref, **handover})
    for index in range(int(spec.get("blank_slips", 0) or 0)):
        register_handover(conn, {
            "shift": shift_ref,
            "slip": f"{shift_ref}-blank-{index + 1:02d}",
            "blank": True,
        })
    settle_body = {"shift": shift_ref}
    for key in ("allowance", "mover_weight", "carrier_weight", "ratio", "split",
                "mode", "split_mode", "threshold_num", "threshold_den"):
        if key in spec:
            settle_body[key] = spec[key]
    return settle(conn, settle_body)


def install_canonical(conn, shift_ref="shift-story", *, spec=None, settle_now=True):
    spec = dict(spec or CANONICAL_SPEC)
    spec["ref"] = shift_ref
    # Namespace authored slip numbers by the target shift so the same canonical
    # scenario can be installed into a store that already contains shift-7.
    spec["handovers"] = [
        {**handover, "slip": f"{shift_ref}-slip-{index + 1:02d}"}
        for index, handover in enumerate(spec.get("handovers", []))
    ]
    report = seed_fixture(conn, spec)
    if not settle_now:
        return build_report(conn, shift_ref)
    return report


def build_performance_dataset(conn, shifts=24, *, triers_per_shift=12, handovers=6,
                               prefix="ban-perf-"):
    """Create ``shifts`` settled classes, each with 12 triers and 6 handovers."""
    refs = []
    solo_total = triers_per_shift - handovers
    for index in range(1, shifts + 1):
        ref = f"{prefix}{index:02d}"
        for j in range(solo_total):
            register_trial(conn, {
                "shift": ref,
                "person": f"{ref}-solo-{j + 1:02d}",
                "score": 1 + (j % 10),
            })
        for k in range(handovers):
            register_handover(conn, {
                "shift": ref,
                "slip": f"{ref}-slip-{k + 1:02d}",
                "mover": f"{ref}-mover-{k + 1:02d}",
                "carrier": f"{ref}-carrier-{k + 1:02d}",
            })
        settle(conn, {"shift": ref})
        refs.append(ref)
    return refs


def _brief(report):
    return {
        "shift": report["shift"],
        "status": report["status"],
        "replayed": report["replayed"],
        "allowance": report["allowance"],
        "eligible": report["eligible"],
        "reason": report["reason"],
        "live_counts": report["counts"],
        "settlement_counts": report.get("settlement_counts"),
        "amounts": report["amounts"],
        "payout_count": len(report["payouts"]),
        "total_paid": report["total_paid"],
        "settled_at": report["settled_at"],
    }


def story_replay(conn, spec=None):
    """Replay the full narrative: 12 triers -> 6 handovers -> 120 yuan ->
    late solo record -> live 13/6 but money unchanged -> retry is idempotent."""
    base = spec or CANONICAL_SPEC
    ref = "shift-story"
    # Slip refs are globally unique primary keys; namespace the replay's copies
    # so replaying the desk fixture (shift-7, slip-7-*) does not collide.
    story_spec = dict(base)
    story_spec["ref"] = ref
    story_spec["handovers"] = [
        {**handover, "slip": f"{ref}-slip-{index + 1:02d}"}
        for index, handover in enumerate(base.get("handovers", []))
    ]
    seed_fixture(conn, story_spec)
    settled = inspect(conn, {"shift": ref}, "viewer")
    late = register_trial(conn, {"shift": ref, **base.get("late_trial", {"person": "秦迟", "score": 8})})
    after_late = inspect(conn, {"shift": ref}, "viewer")
    retry = settle(conn, {"shift": ref})
    retry_router = command_router(conn, {"shift": ref, "action": "settle"}, "operator")
    payout_rows = conn.execute(
        "SELECT COUNT(*) AS c, COALESCE(SUM(amount),0) AS total FROM shift_payouts WHERE shift_ref=?",
        (ref,),
    ).fetchone()
    settlement_rows = conn.execute(
        "SELECT COUNT(*) AS c FROM shift_settlements WHERE shift_ref=?", (ref,)
    ).fetchone()["c"]
    return {
        "shift": ref,
        "settled": _brief(settled),
        "late_record": late,
        "after_late": _brief(after_late),
        "retry_settle": _brief(retry),
        "retry_router": _brief(retry_router),
        "payout_rows": payout_rows["c"],
        "payout_total": payout_rows["total"],
        "settlement_rows": settlement_rows,
    }


__all__ = [
    "ALLOWANCE_AMOUNT", "CANONICAL_SPEC",
    "apply", "command_router", "current",
    "register_trial", "record_trial", "add_trial", "log_trial",
    "register_attempt", "record_attempt", "register_move", "record_move", "trial_move",
    "register_handover", "sign_handover", "create_handover", "register_slip",
    "sign_slip", "add_handover", "record_handover", "register_handoff", "sign_handoff",
    "settle", "settle_shift", "settle_allowance", "settle_bonus", "settle_ban",
    "settle_class", "settle_trial_shift", "close_shift", "close_ban", "grant_allowance",
    "inspect", "inspect_shift", "get_shift", "shift_report", "allowance_report",
    "get_allowance", "get_shift_allowance", "query_allowance", "allowance",
    "allowance_for_shift", "query_shift", "read_allowance", "compute_allowance",
    "latest_allowance", "latest_shift", "last_shift", "latest_report", "last_allowance",
    "get_latest_shift", "get_latest_allowance", "inspect_last_shift", "inspect_last_allowance",
    "history", "available", "list_shifts", "list_allowances", "list_shift", "withdraw",
    "current_shift", "current_settlement", "ensure_shift", "compute_counts",
    "evaluate_eligibility", "allocate_amounts", "build_report",
    "seed_fixture", "install_canonical", "build_performance_dataset", "story_replay",
]
