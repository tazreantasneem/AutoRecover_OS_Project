"""Mock transaction processor with journal-based, idempotent crash recovery."""
import argparse
import os
import sys
import time
import tkinter as tk
from tkinter import ttk, messagebox
from pathlib import Path

from autorecover.scenarios.common import Heartbeat, atomic_json, read_json
from autorecover.scenarios.transaction_store import commit_once, recover_pending


def initial_state():
    return {"version": 1, "transactions": [], "ledger": [], "next_number": 1}


class TransactionApp:
    def __init__(self, root, heartbeat_path, state_path):
        self.root = root
        self.root.title("AutoRecover | Transaction Processing Demo")
        self.root.geometry("850x590")
        self.state_path = Path(state_path)
        self.heartbeat = Heartbeat(heartbeat_path)
        self.state = read_json(self.state_path, initial_state())
        if not isinstance(self.state.get("transactions"), list):
            self.state["transactions"] = []
        if not isinstance(self.state.get("ledger"), list):
            self.state["ledger"] = []
        if not isinstance(self.state.get("next_number"), int) or self.state["next_number"] < 1:
            self.state["next_number"] = 1
        if not isinstance(self.state.get("recovery_log"), list):
            self.state["recovery_log"] = []
        self.processing_id = None
        self.stage = 0
        self._build()
        self.heartbeat.start()
        self._recover_incomplete_transactions()
        self._refresh()
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _build(self):
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Transaction Processing", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(outer, text="A local mock-payment workflow demonstrating durable journals, idempotency and recovery after interruption.", wraplength=800).pack(anchor="w", pady=(4, 14))
        form = ttk.LabelFrame(outer, text="Create a mock transaction", padding=10)
        form.pack(fill="x")
        ttk.Label(form, text="Amount (demo credits):").pack(side="left")
        self.amount = tk.StringVar(value="125.00")
        ttk.Entry(form, textvariable=self.amount, width=14).pack(side="left", padx=8)
        ttk.Button(form, text="Process transaction", command=self.process_transaction).pack(side="left")
        ttk.Label(outer, text="Failure injection (use only while a transaction is processing):", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(14, 5))
        actions = ttk.Frame(outer); actions.pack(anchor="w")
        ttk.Button(actions, text="Simulate application crash", command=self.inject_crash).pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Simulate application hang", command=self.inject_hang).pack(side="left")
        self.status = tk.StringVar(value="Ready. Create a mock transaction to begin.")
        ttk.Label(outer, textvariable=self.status, foreground="#14532d", wraplength=800).pack(anchor="w", pady=10)
        self.progress = ttk.Progressbar(outer, maximum=4, length=600)
        self.progress.pack(fill="x", pady=5)
        table = ttk.LabelFrame(outer, text="Transaction journal and ledger", padding=8); table.pack(fill="both", expand=True, pady=(10, 0))
        cols = ("id", "amount", "status", "stage")
        self.table = ttk.Treeview(table, columns=cols, show="headings", height=12)
        for col, title, width in [("id", "Transaction ID", 230), ("amount", "Amount", 110), ("status", "Journal status", 150), ("stage", "Last stage", 180)]:
            self.table.heading(col, text=title); self.table.column(col, width=width)
        self.table.pack(fill="both", expand=True)
        ttk.Label(outer, text="Recovery rule: pre-authorization transactions are rolled back; authorized transactions are committed idempotently. This is a local mock-credit demonstration, not a real payment service.", wraplength=800).pack(anchor="w", pady=(8, 0))

    def _save(self):
        atomic_json(self.state_path, self.state)

    def _refresh(self):
        self.table.delete(*self.table.get_children())
        for tx in self.state["transactions"][-100:]:
            self.table.insert("", "end", values=(tx["id"], f'{tx["amount"]:.2f}', tx["status"], tx.get("stage", "created")))

    def process_transaction(self):
        if self.processing_id:
            messagebox.showinfo("Transaction in progress", "Wait for the current transaction to finish.")
            return
        try:
            amount = round(float(self.amount.get()), 2)
            if amount <= 0 or amount > 1000000:
                raise ValueError
        except ValueError:
            messagebox.showerror("Invalid amount", "Enter a positive amount up to 1,000,000 demo credits.")
            return
        tx_id = f"TX-{int(time.time() * 1000)}-{self.state['next_number']:04d}"
        self.state["next_number"] += 1
        tx = {"id": tx_id, "amount": amount, "status": "PROCESSING", "stage": "accepted", "created_at": time.time()}
        self.state["transactions"].append(tx)
        self._save()  # durable intent before any simulated processing
        self.processing_id = tx_id
        self.stage = 0
        self.progress.configure(value=0)
        self.status.set(f"Processing {tx_id}. You may inject a crash or hang to test recovery.")
        self._refresh()
        self.root.after(900, self._advance_transaction)

    def _advance_transaction(self):
        if not self.processing_id:
            return
        tx = self._find_tx(self.processing_id)
        if not tx:
            self.processing_id = None; return
        stages = ["validated", "funds_reserved", "payment_authorized", "ready_to_commit"]
        if self.stage < len(stages):
            tx["stage"] = stages[self.stage]
            self.stage += 1
            self._save()
            self.progress.configure(value=self.stage)
            self.status.set(f'{tx["id"]}: {tx["stage"].replace("_", " ").title()}')
            self._refresh()
            self.root.after(1100, self._advance_transaction)
            return
        self._commit_once(tx)
        self.processing_id = None
        self.progress.configure(value=4)
        self.status.set(f'Transaction {tx["id"]} completed and committed exactly once.')
        self._refresh()

    def _find_tx(self, tx_id):
        return next((tx for tx in self.state["transactions"] if tx["id"] == tx_id), None)

    def _commit_once(self, tx):
        commit_once(self.state, tx)
        self._save()

    def _recover_incomplete_transactions(self):
        try:
            recovered_ids = recover_pending(self.state)
            if recovered_ids:
                self._save()
                actions = self.state.get("recovery_log", [])[-len(recovered_ids):]
                committed = sum(1 for item in actions if item.get("action") == "COMMITTED_ON_RECOVERY")
                rolled_back = sum(1 for item in actions if item.get("action") == "ROLLED_BACK_BEFORE_AUTHORIZATION")
                self.status.set(
                    f"Reconciled {len(recovered_ids)} interrupted transaction(s): "
                    f"{committed} committed after authorization, {rolled_back} rolled back before authorization."
                )
        except (OSError, ValueError, KeyError, TypeError) as error:
            self.status.set(f"RECOVERY REQUIRES REVIEW — transaction journal could not be reconciled: {error}")
            messagebox.showerror("Transaction recovery needs review", str(error))

    def inject_crash(self):
        if not self.processing_id:
            messagebox.showinfo("Start a transaction first", "Click Process transaction, then trigger the crash while it is processing.")
            return
        self.status.set("Controlled crash injected during transaction processing.")
        self.root.update_idletasks()
        os._exit(23)

    def inject_hang(self):
        if not self.processing_id:
            messagebox.showinfo("Start a transaction first", "Click Process transaction, then trigger the hang while it is processing.")
            return
        self.status.set("Controlled hang injected. AutoRecover should detect the missing heartbeat.")
        self.root.update_idletasks()
        self.heartbeat.stop()
        while True:
            time.sleep(1)

    def close(self):
        self.heartbeat.stop()
        self.root.destroy()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--heartbeat", required=True)
    parser.add_argument("--state", required=True)
    args = parser.parse_args()
    root = tk.Tk()
    TransactionApp(root, args.heartbeat, args.state)
    root.mainloop()

if __name__ == "__main__":
    main()
