from google.cloud import firestore

from .enums import CallStatus

_NEXT = {
    "scheduled": {"ringing", "cancelled"},
    "ringing": {"in_progress", "scheduled", "no_answer", "cancelled"},  # scheduled = retry
    "in_progress": {"completed", "failed", "escalated"},
}


@firestore.transactional
def _move(txn, ref, new):
    snap = ref.get(transaction=txn)
    if not snap.exists:
        raise ValueError(f"unknown call {ref.id}")
    old = snap.get("status")
    if new not in _NEXT.get(old, ()):
        raise ValueError(f"call {ref.id}: {old} -> {new} is not allowed")
    txn.update(ref, {"status": new.value, "updatedAt": firestore.SERVER_TIMESTAMP})


def set_call_status(db, call_id: str, new: CallStatus) -> None:
    # A transaction, so two writers cannot both move a call out of the same state.
    _move(db.transaction(), db.collection("calls").document(call_id), CallStatus(new))
