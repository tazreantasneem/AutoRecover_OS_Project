"""Durable mock-transaction reconciliation helpers.

Only transactions that reached payment_authorized (or later) may be committed
after restart. Earlier stages are rolled back because this demo has no external
processor whose side effects could safely be assumed.
"""
import time

COMMIT_ELIGIBLE_STAGES = {"payment_authorized", "ready_to_commit", "commit_pending", "committed"}


def commit_once(state, transaction):
    tx_id = str(transaction["id"])
    stage = str(transaction.get("stage", "")).lower()
    if stage not in COMMIT_ELIGIBLE_STAGES:
        raise ValueError(
            f"Transaction {tx_id} cannot be committed before payment authorization (stage={stage or 'unknown'})"
        )
    amount = round(float(transaction["amount"]), 2)
    ledger = state.setdefault("ledger", [])
    existing = next((item for item in ledger if item.get("transaction_id") == tx_id), None)
    if existing is not None:
        if round(float(existing.get("amount", 0.0)), 2) != amount:
            raise ValueError(f"Transaction {tx_id} already exists with a different amount")
    else:
        ledger.append({
            "transaction_id": tx_id,
            "amount": amount,
            "committed_at": time.time(),
        })
    transaction["status"] = "COMPLETED"
    transaction["stage"] = "committed"
    transaction["reconciled_at"] = time.time()
    return transaction


def recover_pending(state):
    """Reconcile pending items conservatively and return IDs processed.

    Before payment authorization, no commit is made: the mock reservation is
    rolled back. At/after authorization, idempotent commit_once is safe.
    """
    reconciled = []
    recovery_log = state.setdefault("recovery_log", [])
    for transaction in state.setdefault("transactions", []):
        if transaction.get("status") != "PROCESSING":
            continue
        stage = str(transaction.get("stage", "accepted")).lower()
        if stage in COMMIT_ELIGIBLE_STAGES:
            commit_once(state, transaction)
            action = "COMMITTED_ON_RECOVERY"
        else:
            transaction["status"] = "ROLLED_BACK"
            transaction["stage"] = "reconciled_rollback"
            transaction["reconciled_at"] = time.time()
            transaction["recovery_note"] = (
                "Rolled back because payment authorization was not reached; "
                "no external payment side effect is assumed in this demo."
            )
            action = "ROLLED_BACK_BEFORE_AUTHORIZATION"
        recovery_log.append({
            "transaction_id": transaction["id"],
            "action": action,
            "original_stage": stage,
            "timestamp": time.time(),
        })
        reconciled.append(transaction["id"])
    return reconciled
