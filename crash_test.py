import os
import time

print("Crash Test Application started!")
print("PID:", os.getpid(), flush=True)

time.sleep(30)

print("Simulating crash...", flush=True)
os._exit(1)