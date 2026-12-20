# OS concepts used

## Direct
- Process creation and termination
- Parent-child process relationship and PID
- Process status and resource accounting
- Watchdog / heartbeat timeout
- Fault tolerance and restart recovery
- Cooperative checkpointing
- File I/O and inter-thread coordination

## Indirect/background
- CPU scheduling (FCFS, SJF, Round Robin, Priority)
- Paging, segmentation and virtual memory
- Page replacement (FIFO, LRU, Optimal)
- Memory allocation (First Fit, Best Fit, Worst Fit)
- Deadlocks, semaphores and mutexes

The project does not implement a CPU scheduler or kernel memory manager. These topics provide OS context but are not algorithms in the current implementation.
