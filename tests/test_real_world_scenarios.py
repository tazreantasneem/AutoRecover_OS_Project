import tempfile
import unittest
from pathlib import Path

from autorecover.scenarios.transaction_store import commit_once, recover_pending
from autorecover.scenarios.file_checkpoint import (
    commit_chunk, validate_source, source_fingerprint,
)


class TransactionRecoveryTests(unittest.TestCase):
    def test_pre_authorization_transaction_is_rolled_back_not_committed(self):
        state = {
            "transactions": [{"id": "TX-1", "amount": 25.0,
                              "status": "PROCESSING", "stage": "validated"}],
            "ledger": [],
        }
        recovered = recover_pending(state)
        self.assertEqual(recovered, ["TX-1"])
        self.assertEqual(state["ledger"], [])
        self.assertEqual(state["transactions"][0]["status"], "ROLLED_BACK")
        self.assertEqual(state["recovery_log"][0]["action"], "ROLLED_BACK_BEFORE_AUTHORIZATION")

    def test_authorized_transaction_reconciles_once(self):
        tx = {"id": "TX-2", "amount": 10.0, "status": "PROCESSING", "stage": "payment_authorized"}
        state = {"transactions": [tx], "ledger": []}
        recovered = recover_pending(state)
        self.assertEqual(recovered, ["TX-2"])
        self.assertEqual(len(state["ledger"]), 1)
        self.assertEqual(tx["status"], "COMPLETED")
        recover_pending(state)
        self.assertEqual(len(state["ledger"]), 1)

    def test_already_committed_transaction_is_not_duplicated(self):
        tx = {"id": "TX-3", "amount": 10.0, "status": "PROCESSING", "stage": "payment_authorized"}
        state = {"transactions": [tx], "ledger": [{"transaction_id": "TX-3", "amount": 10.0}]}
        recover_pending(state)
        self.assertEqual(len(state["ledger"]), 1)

    def test_commit_before_authorization_is_rejected(self):
        state = {"transactions": [], "ledger": []}
        tx = {"id": "TX-4", "amount": 2.0, "status": "PROCESSING", "stage": "accepted"}
        with self.assertRaises(ValueError):
            commit_once(state, tx)

    def test_duplicate_id_with_different_amount_is_rejected(self):
        state = {"transactions": [], "ledger": [{"transaction_id": "TX-5", "amount": 5.0}]}
        tx = {"id": "TX-5", "amount": 6.0, "status": "PROCESSING", "stage": "payment_authorized"}
        with self.assertRaises(ValueError):
            commit_once(state, tx)


class FileCheckpointTests(unittest.TestCase):
    def test_chunk_checkpoint_advances_after_commit(self):
        state = {"offset": 0, "chunks_completed": 0, "chunk_hashes": []}
        commit_chunk(state, 0, 1024, "abc")
        self.assertEqual(state["offset"], 1024)
        self.assertEqual(state["chunks_completed"], 1)
        self.assertEqual(state["chunk_hashes"][0]["sha256"], "abc")

    def test_out_of_order_chunk_is_rejected(self):
        state = {"offset": 1024, "chunks_completed": 1, "chunk_hashes": []}
        with self.assertRaises(ValueError):
            commit_chunk(state, 0, 1024, "abc")

    def test_non_positive_chunk_is_rejected(self):
        with self.assertRaises(ValueError):
            commit_chunk({"offset": 0}, 0, 0, "abc")

    def test_source_change_is_rejected(self):
        state = {"source_size": 100, "source_mtime": 123.0}
        self.assertTrue(validate_source(state, 100, 123.0))
        self.assertFalse(validate_source(state, 101, 123.0))

    def test_sampled_content_fingerprint_detects_same_size_change(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "sample.bin"
            path.write_bytes(b"A" * 200_000)
            stat = path.stat()
            fingerprint = source_fingerprint(path)
            state = {
                "source_size": stat.st_size,
                "source_mtime": stat.st_mtime,
                "source_fingerprint": fingerprint,
            }
            self.assertTrue(validate_source(state, stat.st_size, stat.st_mtime,
                                             source_fingerprint(path)))
            path.write_bytes(b"B" * 200_000)
            # Restore the timestamp so the content fingerprint is what detects it.
            import os
            os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns))
            changed_stat = path.stat()
            self.assertFalse(validate_source(state, changed_stat.st_size,
                                              changed_stat.st_mtime, source_fingerprint(path)))


if __name__ == "__main__":
    unittest.main()
