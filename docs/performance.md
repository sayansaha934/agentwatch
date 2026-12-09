# Hook performance

Claude Code starts `agentwatch-hook` as a new process before every checked tool call, so the time a developer waits is a cold Python start plus one decision. Budget: p99 under 50 ms.

## How it was measured

A short Python script started `.venv/bin/agentwatch-hook claude-code` as a new process, piped one recorded PreToolUse payload to it, and waited for it to exit. It did 10 warm-up runs, then 1,000 timed runs per case. Each run loads the compiled policy, decides, and appends to the event log.

`hyperfine` was not installed on the test machine. The script measures the same thing: time from start to exit of a cold process.

Policy: two rules (a deny on a home subfolder, an allow on `${PROJECT}/**`).

## Results

macOS 27.2, Apple M4, Python 3.12.3, 2026-12-10, load average about 2.8 while measuring.

| Tool call | Runs | p50 | p95 | p99 | max |
| --- | --- | --- | --- | --- | --- |
| Read, allowed project file | 1,000 | 29.4 ms | 31.9 ms | 35.1 ms | 67.5 ms |
| Read, allowed project file (repeat) | 1,000 | 29.1 ms | 32.1 ms | 39.0 ms | 101.0 ms |
| Grep on the home folder, denied | 1,000 | 29.3 ms | 31.7 ms | 32.9 ms | 54.1 ms |
| Grep on the home folder, denied (repeat) | 1,000 | 29.7 ms | 32.5 ms | 42.7 ms | 70.5 ms |

Where the time goes: about 10 ms to start the interpreter, about 11 ms to import the hook path (`python -X importtime`), and the rest for reading the payload, deciding and writing the log line.

Earlier 300-run passes also covered a denied Read (p99 33.1 ms) and a Bash command with three paths (p99 39.4 ms). One 300-run Grep pass had a p99 of 54.3 ms, so the margin under 50 ms is thin on a busy laptop. The slowest single calls (up to 101 ms) come from the machine, not the hook: they appear in every case at random.

## Not measured yet

- Linux. Needs a run on a Linux machine before v0.1.0.
- A large policy (hundreds of rules). Each pattern is compiled once per process, so cost grows with the rule count.
- The installed layout under `/opt/agentwatch` (M4), which may start faster without the development `src` path.
