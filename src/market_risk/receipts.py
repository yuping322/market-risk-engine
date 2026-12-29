"""Immutable daily receipts and audit of historical revisions."""

import numpy as np
import pandas as pd

KEYS = ["date", "symbol"]


def receipt_times(frame):
    times = []
    for name in ["published_at", "observed_at"]:
        if name not in frame:
            raise ValueError("two dated receipts required")
        if not frame[name].astype(str).str.contains(r"(?:Z|[+-]\d\d:?\d\d)$").all():
            raise ValueError("missing receipt timezone")
        times.append(pd.to_datetime(frame[name], utc=True, format="mixed"))
    return pd.concat(times, axis=1).max(axis=1)


def choose(rows):
    visible = rows.drop_duplicates()
    if visible.duplicated(KEYS + ["known_at"]).any():
        raise ValueError("contradictory simultaneous revisions")
    return visible.sort_values("known_at").drop_duplicates(KEYS, keep="last")


def resolve_rows(raw, base_count, latest, verify_full, horizon):
    if not isinstance(horizon, int) or horizon < 1:
        raise ValueError("invalid dependency window")
    raw["date"] = pd.to_datetime(raw.date)
    if (
        raw[KEYS].isna().any().any()
        or raw.date.dt.tz is not None
        or (raw.date.dt.normalize() != raw.date).any()
    ):
        raise ValueError("invalid keys")
    if "security_id" in raw:
        if raw.security_id.isna().any() or raw.security_id.astype(str).str.strip().eq("").any():
            raise ValueError("missing permanent security identifier")
        if "listing_symbol" in raw:
            raw["symbol"] = raw.listing_symbol.fillna(raw.symbol)
        if raw.groupby(KEYS).security_id.nunique().gt(1).any():
            raise ValueError("conflicting permanent security identifier")
        raw["listing_symbol"] = raw.symbol
        raw["symbol"] = raw.security_id.astype(str)
        if raw.groupby(KEYS).listing_symbol.nunique().gt(1).any():
            raise ValueError("multiple symbols for one security")
    raw["known_at"] = receipt_times(raw)
    cutoff = raw.date.dt.tz_localize("Asia/Shanghai") + pd.Timedelta(hours=20)
    late = raw.known_at > cutoff
    visible = raw if latest else raw.loc[~late]
    base = visible[visible.index < base_count]
    updates = visible[visible.index >= base_count]
    # An already assembled base has a unique revision per key. Only resolve
    # changed sessions in this case, including all peers of any changed stock.
    if base.duplicated(KEYS).any():
        base = choose(base)
    touched = base.date.isin(updates.date.unique())
    previous = base[touched]
    changed = choose(pd.concat([previous, updates]))
    final = pd.concat([base[~touched], changed]).sort_values(KEYS).reset_index(drop=True)
    if len(final) != len(raw[KEYS].drop_duplicates()):
        raise ValueError("no timely revision for a required row")
    if verify_full:
        reference = choose(visible).sort_values(KEYS).reset_index(drop=True)
        pd.testing.assert_frame_equal(final, reference, check_exact=True)
    if base_count == len(raw):
        change_dates = final.date.unique()
    else:
        change_dates = pd.concat([previous, changed]).drop_duplicates(keep=False).date.unique()
    sessions = pd.DatetimeIndex(final.date.unique())
    starts = sessions.get_indexer(change_dates)
    affected = np.zeros(len(sessions) + 1, dtype=int)
    np.add.at(affected, starts, 1)
    np.add.at(affected, np.minimum(starts + horizon, len(sessions)), -1)
    if latest:
        # This historical view cannot be passed off as a sealed scheduling receipt.
        final = final.rename(columns={"known_at": "replay_known_at"})
        final["latest_revision_replay"] = True
    return final, {
        "rejected_late": 0 if latest else int(late.sum()),
        "observed_after_cutoff": int(late.sum()),
        "clock": "latest_revision_replay" if latest else "supplied_dual_timestamps",
        "changed_sessions": sorted(pd.DatetimeIndex(change_dates).strftime("%Y-%m-%d")),
        "affected_sessions": sessions[affected.cumsum()[:-1] > 0].strftime("%Y-%m-%d").tolist(),
        "dependency_sessions": horizon,
        "full_comparison": bool(verify_full),
    }


def corporate_returns(events):
    """Ex-date total return for cash and stock distributions only, per original share."""
    fields = ["previous_raw_close", "close", "cash_per_share", "shares_after_per_before"]
    x = events[fields].astype(float)
    if (
        not np.isfinite(x).all().all()
        or x.cash_per_share.lt(0).any()
        or x.drop(columns="cash_per_share").le(0).any().any()
    ):
        raise ValueError("invalid corporate action")
    return (x.close * x.shares_after_per_before + x.cash_per_share) / x.previous_raw_close - 1
