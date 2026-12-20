# Windows application recovery

## Scope and safety model

The Windows Processes workspace can now register a selected executable for **confirmation-based** recovery. It does not automatically restart every process. A user must explicitly register/authorize an executable and confirm each restart prompt.

The launch configuration is stored in `data/windows_launch_configs.json` and contains the executable path, optional argument list, working directory, authorization flag, and registration timestamp. `subprocess.Popen(..., shell=False)` is used; command strings are not passed through a shell.

Executables located inside the Windows installation directory are blocked from registration/recovery. Access-denied processes may not be inspectable or restartable without suitable permissions.

## User workflow

1. Open **3. Windows Processes**.
2. Refresh the process list and select a user application (for example, Notepad).
3. Click **Monitor selected**.
4. Click **Register for recovery…** and confirm authorization.
5. Supply optional launch arguments if needed. The executable's folder is used as the default working directory.
6. For a manual restart, select the process and click **Restart selected…**. Confirm the warning that unsaved work may be lost.
7. For a monitored process that exits, AutoRecover offers a relaunch only when an authorized launch configuration exists. Exit code zero is treated as a normal exit and is not offered as a crash recovery.
8. If the selected GUI process is reported hung, AutoRecover asks before terminating that exact process instance and launching a replacement.

## Identity protection

A process is identified by PID plus creation time. Before termination, AutoRecover rechecks the creation time. If the process ended or the PID was reused, termination is refused. This is a best-effort protection; Windows permissions and process races still apply.

## Important limitations

- An external process disappearing does not always prove a crash. If an exit code is unavailable, the UI explicitly says the cause is uncertain and asks the user.
- `IsHungAppWindow` is a heuristic for visible GUI windows, not a universal deadlock detector. It may return no result for console/background processes.
- Restarting an application does not restore unsaved documents, browser tabs, or arbitrary in-memory state. Only applications with their own checkpoint/session recovery can restore that state.
- The process catalog is Windows-oriented. Validate behavior on the target Windows 10/11 machine.
- This environment can run cross-platform unit tests and compile checks but cannot certify Windows GUI runtime behavior. Complete the Windows acceptance checklist before submission.

## Graceful restart of GUI applications (updated)

For GUI applications, AutoRecover now enumerates visible top-level windows owned by the selected PID and sends `WM_CLOSE` before launching the replacement. This lets the application close normally and show its own unsaved-work prompt. AutoRecover waits for the selected windows to disappear; if they remain open, it cancels the relaunch instead of opening a duplicate instance.

Some Microsoft Store/packaged applications use broker or helper processes. Their process list can contain several entries with the same executable name. If the selected process owns no visible window, AutoRecover refuses to pretend that it restarted the visible application and asks the user to select the Notepad/application process that owns the actual window. The GUI responsiveness field helps distinguish these entries. No process is terminated in this case.

For console/background executables with no GUI window, restart remains a process-level terminate-and-relaunch operation, guarded by PID plus creation-time verification.

Windows-specific behavior must be verified on the target Windows machine. Unit tests on non-Windows platforms validate safe fallback behavior, not native `WM_CLOSE` behavior.
