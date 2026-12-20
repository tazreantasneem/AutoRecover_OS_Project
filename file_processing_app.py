"""Chunked file processor with durable checkpoints and restart/resume support."""
import argparse
import hashlib
import os
import time
import tkinter as tk
from tkinter import ttk, filedialog, messagebox
from pathlib import Path

from autorecover.scenarios.common import Heartbeat, atomic_json, read_json
from autorecover.scenarios.file_checkpoint import commit_chunk, validate_source, source_fingerprint

CHUNK_SIZE = 1024 * 1024


def initial_state():
    return {"version": 1, "source": None, "source_size": 0, "source_mtime": 0, "source_fingerprint": None, "offset": 0, "chunks_completed": 0, "chunk_hashes": [], "status": "IDLE"}


class FileProcessingApp:
    def __init__(self, root, heartbeat_path, state_path):
        self.root = root
        self.root.title("AutoRecover | Resumable File Processing")
        self.root.geometry("850x570")
        self.state_path = Path(state_path)
        self.state = read_json(self.state_path, initial_state())
        self.heartbeat = Heartbeat(heartbeat_path)
        self.running = False
        self._build()
        self.heartbeat.start()
        self._restore_display()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        # If AutoRecover relaunched this application after a failure, continue
        # the previously checkpointed job automatically after the UI is ready.
        if self.state.get("status") == "PROCESSING" and self.state.get("source"):
            self.root.after(1200, self.start)

    def _build(self):
        outer = ttk.Frame(self.root, padding=16); outer.pack(fill="both", expand=True)
        ttk.Label(outer, text="Resumable File Processing", font=("Segoe UI", 19, "bold")).pack(anchor="w")
        ttk.Label(outer, text="Processes a file in 1 MiB chunks and persists each completed chunk so interrupted work can resume after AutoRecover restarts this application.", wraplength=800).pack(anchor="w", pady=(4, 14))
        choose = ttk.Frame(outer); choose.pack(fill="x")
        ttk.Button(choose, text="Choose input file", command=self.choose_file).pack(side="left")
        ttk.Button(choose, text="Create 32 MB demo file", command=self.create_demo_file).pack(side="left", padx=8)
        self.path_var = tk.StringVar(value=self.state.get("source") or "No file selected")
        ttk.Label(choose, textvariable=self.path_var, wraplength=650).pack(side="left", padx=10)
        actions = ttk.Frame(outer); actions.pack(anchor="w", pady=12)
        ttk.Button(actions, text="Start / Resume processing", command=self.start).pack(side="left", padx=(0, 8))
        ttk.Button(actions, text="Simulate application crash", command=self.inject_crash).pack(side="left", padx=4)
        ttk.Button(actions, text="Simulate application hang", command=self.inject_hang).pack(side="left", padx=4)
        self.status = tk.StringVar(value="Choose a file to begin.")
        ttk.Label(outer, textvariable=self.status, wraplength=800).pack(anchor="w", pady=8)
        self.progress = ttk.Progressbar(outer, maximum=100, length=650)
        self.progress.pack(fill="x", pady=5)
        self.metrics = tk.StringVar(value="Completed chunks: 0 | Checkpoint offset: 0 bytes")
        ttk.Label(outer, textvariable=self.metrics).pack(anchor="w", pady=5)
        box = ttk.LabelFrame(outer, text="How recovery works", padding=10); box.pack(fill="both", expand=True, pady=12)
        ttk.Label(box, text="• The application reads the source file in bounded 1 MiB chunks.\n• Each chunk is hashed and the progress checkpoint is atomically saved.\n• After a crash, the same job resumes from the last committed offset.\n• The source file's size, modification time and sampled content fingerprint are checked before resuming.\n• The output is a SHA-256 manifest, not a compressed or modified copy of the source file.", justify="left").pack(anchor="w")

    def _save(self):
        atomic_json(self.state_path, self.state)

    def create_demo_file(self):
        """Create a harmless local test file so the demo needs no external data."""
        sample_dir = self.state_path.parent / "scenario_samples"
        sample_dir.mkdir(parents=True, exist_ok=True)
        sample_path = sample_dir / "autorecover_demo_32mb.bin"
        block = bytes((index % 251 for index in range(1024 * 1024)))
        try:
            with sample_path.open("wb") as handle:
                for _ in range(32):
                    handle.write(block)
                handle.flush()
                os.fsync(handle.fileno())
            stat = sample_path.stat()
            self.state = initial_state()
            self.state.update({
                "source": str(sample_path),
                "source_size": stat.st_size,
                "source_mtime": stat.st_mtime,
                "source_fingerprint": source_fingerprint(sample_path),
                "status": "READY",
            })
            self._save()
            self.path_var.set(str(sample_path))
            self.status.set("32 MB demo file created. Click Start / Resume processing.")
            self._update_metrics()
        except OSError as error:
            messagebox.showerror("Could not create demo file", str(error))

    def choose_file(self):
        path = filedialog.askopenfilename(title="Choose a file to process")
        if not path:
            return
        p = Path(path)
        try:
            stat = p.stat()
            fingerprint = source_fingerprint(p)
            self.state = initial_state()
            self.state.update({"source": str(p), "source_size": stat.st_size,
                               "source_mtime": stat.st_mtime,
                               "source_fingerprint": fingerprint, "status": "READY"})
            self._save()
        except (OSError, ValueError) as error:
            messagebox.showerror("Could not select file", str(error))
            return
        self.path_var.set(str(p))
        self.status.set("File selected. Start processing when ready.")
        self._update_metrics()

    def _restore_display(self):
        source = self.state.get("source")
        if source:
            self.path_var.set(source)
            if self.state.get("status") == "PROCESSING":
                self.status.set("An interrupted job was found. Click Start / Resume processing to continue from its last checkpoint.")
            else:
                self.status.set(f"Restored job status: {self.state.get('status', 'READY')}")
        self._update_metrics()

    def _update_metrics(self):
        size = max(1, int(self.state.get("source_size", 0)))
        offset = int(self.state.get("offset", 0))
        self.progress.configure(value=min(100, offset * 100 / size))
        self.metrics.set(f"Completed chunks: {self.state.get('chunks_completed', 0)} | Checkpoint offset: {offset:,} bytes / {size:,} bytes")

    def start(self):
        if self.running:
            return
        source = self.state.get("source")
        if not source or not Path(source).is_file():
            messagebox.showwarning("Choose a file", "Select an existing input file first.")
            return
        p = Path(source)
        try:
            stat = p.stat()
            fingerprint = source_fingerprint(p)
        except OSError as error:
            messagebox.showerror("Cannot read source", str(error))
            return
        if not validate_source(self.state, stat.st_size, stat.st_mtime, fingerprint):
            messagebox.showerror("Source changed", "The selected file changed since its checkpoint was created. Choose it again to start a new job.")
            return
        if self.state.get("status") == "COMPLETED":
            messagebox.showinfo("Already complete", "This file has already been processed. Choose the file again to start a new job.")
            return
        self.running = True
        self.state["status"] = "PROCESSING"
        self._save()
        self.status.set("Processing in bounded chunks. You can inject a crash or hang while the job is active.")
        self._process_next_chunk()

    def _process_next_chunk(self):
        if not self.running:
            return
        source = Path(self.state["source"])
        offset = int(self.state.get("offset", 0))
        try:
            current_stat = source.stat()
            if current_stat.st_size != int(self.state.get("source_size", -1)) or abs(current_stat.st_mtime - float(self.state.get("source_mtime", -1))) > 1e-6:
                raise OSError("The source file changed while processing. The job was paused to protect checkpoint integrity.")
            with source.open("rb") as handle:
                handle.seek(offset)
                data = handle.read(CHUNK_SIZE)
        except OSError as error:
            self.running = False
            self.state["status"] = "PAUSED_SOURCE_ERROR"
            self._save()
            self.status.set(f"Processing paused: {error}")
            messagebox.showerror("File processing paused", str(error))
            return
        if not data:
            self.state["status"] = "COMPLETED"
            self._save()
            self.running = False
            self.status.set("Processing completed. All chunk hashes are checkpointed.")
            self._update_metrics()
            return
        try:
            digest = hashlib.sha256(data).hexdigest()
            commit_chunk(self.state, offset, len(data), digest)
            self._save()  # commit checkpoint only after this chunk is fully processed
        except (OSError, ValueError) as error:
            self.running = False
            self.state["status"] = "PAUSED_CHECKPOINT_ERROR"
            try:
                self._save()
            except OSError:
                pass
            self.status.set(f"Processing paused because checkpoint storage failed: {error}")
            messagebox.showerror("Checkpoint error", str(error))
            return
        self._update_metrics()
        self.status.set(f"Processed chunk {self.state['chunks_completed']} ({len(data):,} bytes). Checkpoint saved.")
        self.root.after(120, self._process_next_chunk)

    def inject_crash(self):
        if not self.running:
            messagebox.showinfo("Start processing first", "Start or resume a file-processing job, then inject the crash.")
            return
        self.status.set("Controlled crash injected. The last committed chunk checkpoint is preserved.")
        self.root.update_idletasks()
        os._exit(24)

    def inject_hang(self):
        if not self.running:
            messagebox.showinfo("Start processing first", "Start or resume a file-processing job, then inject the hang.")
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
    FileProcessingApp(root, args.heartbeat, args.state)
    root.mainloop()

if __name__ == "__main__":
    main()
