# rrr — Redis Recorder and Replay

`rrr` is a pair of Python scripts that record all commands executed against a
Redis server to a log file and replay them later, with faithful timing
reproduction.

---

## Contents

- [Requirements](#requirements)
- [Installation](#installation)
- [Connection configuration](#connection-configuration)
- [How it works](#how-it-works)
  - [Recording mechanism](#recording-mechanism)
  - [Log file format](#log-file-format)
  - [Binary data handling](#binary-data-handling)
- [recorder.py](#recorderpy)
- [replay.py](#replaypy)
- [test_traffic.py](#test_trafficpy)
- [Limitations](#limitations)

---

## Requirements

- Python 3.7+
- A running Redis server (version 2.6 or later)
- The `redis-py` library

## Installation

```bash
pip install -r requirements.txt
```

---

## Connection configuration

All three scripts connect to Redis using a URL. The URL is taken from the
`REDIS_URL` environment variable, or overridden with the `--url` flag.

| URL scheme | Transport | Example |
|------------|-----------|---------|
| `redis://` | TCP | `redis://localhost:6379/0` |
| `redis://:password@host/db` | TCP with auth | `redis://:secret@10.0.0.5/1` |
| `rediss://` | TLS | `rediss://redis.example.com:6380` |
| `unix://` | Unix socket | `unix:///var/run/redis/redis.sock` |
| `unix://:password@/path` | Unix socket with auth | `unix://:secret@/run/redis.sock?db=2` |

### Examples

```bash
# TCP (default)
export REDIS_URL=redis://localhost:6379

# Unix socket
export REDIS_URL=unix:///var/run/redis/redis.sock

# Remote with password, database 2
export REDIS_URL=redis://:mypassword@redis.prod.example.com/2

# Override per-command without changing the environment
python recorder.py --url unix:///tmp/redis.sock session.log
```

---

## How it works

### Recording mechanism

`recorder.py` uses the Redis **MONITOR** command rather than keyspace
notifications (`notify-keyspace-events`).

Keyspace notifications tell you *which key* was affected and *what operation*
occurred (e.g. `SET` on `mykey`), but they do not include the values or
arguments. You cannot reconstruct `HSET user:1 name Alice age 30` from a
keyspace event — you only know that a hash at `user:1` was modified.

MONITOR causes Redis to send a copy of every command it processes — including
the full argument list — to the monitoring client. This makes it possible to
replay any command exactly as it was issued, including:

| Command | What MONITOR captures |
|---------|----------------------|
| `SET mykey hello` | key + value |
| `HSET user:1 name Alice age 30` | key + all field/value pairs |
| `LPUSH queue item1 item2` | key + all pushed elements |
| `ZADD ranking NX 1.5 player1` | key + flags + score + member |
| `EXPIRE mykey 300` | key + TTL |

### Log file format

Each line in the log file is a JSON object:

```json
{"ts": 1748000000.123456, "db": 0, "cmd": "SET", "args": ["greeting", "hello"]}
{"ts": 1748000000.200000, "db": 0, "cmd": "HSET", "args": ["user:1", "name", "Alice", "age", "30"]}
{"ts": 1748000000.350000, "db": 1, "cmd": "LPUSH", "args": ["queue", "job-a", "job-b"]}
```

| Field | Type | Description |
|-------|------|-------------|
| `ts` | float | Unix timestamp with microsecond precision |
| `db` | int | Redis database index at the time of the command |
| `cmd` | string | Redis command name (uppercase) |
| `args` | array | Command arguments (see binary data handling below) |

### Binary data handling

Arguments that are valid UTF-8 are stored as plain JSON strings, keeping the
log file human-readable for typical use cases.

Arguments containing arbitrary bytes that cannot be decoded as UTF-8 are stored
as a tagged object:

```json
{"__b64__": "<base64-encoded bytes>"}
```

For example, a value consisting of the bytes `0x80 0x81 0x82` is recorded as:

```json
{"ts": 1748000000.5, "db": 0, "cmd": "SET", "args": ["binkey", {"__b64__": "gIGC"}]}
```

`replay.py` detects the `__b64__` tag and decodes the bytes before sending
them to Redis, so the round-trip is lossless for any byte sequence.

---

## recorder.py

Records all commands on a Redis server to a log file. Runs until
`Ctrl+C` is pressed.

### Usage

```
usage: recorder.py [-h] [--url URL] [--ignore CMD,...] [--keymatch PATTERN] [-v LEVEL] logfile

positional arguments:
  logfile              Path to the output log file

options:
  -h, --help           show this help message and exit
  --url URL            Redis connection URL (overrides REDIS_URL env var)
  --ignore CMD,...     Comma-separated Redis commands to exclude from the log
                       (case-insensitive, e.g. GET,HGET,SCAN, default: none)
  --keymatch PATTERN   Glob pattern for keys to record (may be repeated;
                       records command if any pattern matches,
                       e.g. RRR:STORAGE:* or ID:[123]?:*)
  -v LEVEL, --verbose LEVEL
                       Verbosity level (1+ prints each recorded command
                       in real time, 2+ also prints ignored commands,
                       default: 0)
```

### Verbosity levels

| Flag | Behaviour |
|------|-----------|
| `-v 0` (default) | Silent — only startup and shutdown messages |
| `-v 1` | Print each recorded command as it is written to the log |
| `-v 2` | Also print commands matched by `--ignore` (suffixed `(IGNORED)`) and commands skipped by `--keymatch` (suffixed `(KEY-SKIPPED)`) |

Example `-v 1` output:

```
[db=0] SET rrr:test:greeting hello world
[db=0] HSET rrr:test:user:1 name Alice age 30 score 0
[db=0] SET rrr:test:binary <binary:256B>
```

### Examples

Record to a file:

```bash
REDIS_URL=redis://localhost:6379 python recorder.py session.log
```

Record and watch every command as it arrives:

```bash
REDIS_URL=redis://localhost:6379 python recorder.py -v 1 session.log
```

Record, excluding read commands from the log:

```bash
REDIS_URL=redis://localhost:6379 python recorder.py --ignore GET,HGET,LRANGE,SCAN session.log
```

Confirm what is being ignored (prints ignored commands with `(IGNORED)`):

```bash
REDIS_URL=redis://localhost:6379 python recorder.py --ignore GET -v 2 session.log
```

Record only keys matching a namespace:

```bash
REDIS_URL=redis://localhost:6379 python recorder.py --keymatch 'RRR:STORAGE:*' session.log
```

Record keys matching any of several patterns:

```bash
REDIS_URL=redis://localhost:6379 python recorder.py \
    --keymatch 'RRR:STORAGE:*' --keymatch 'ID:[123]?:*' session.log
```

See what is being key-skipped:

```bash
REDIS_URL=redis://localhost:6379 python recorder.py --keymatch 'RRR:*' -v 2 session.log
```

Record from a Unix socket:

```bash
REDIS_URL=unix:///var/run/redis/redis.sock python recorder.py session.log
```

Record from a remote server:

```bash
python recorder.py --url redis://:secret@redis.example.com session.log
```

### What gets recorded

All commands sent by all clients are captured, including reads (`GET`, `HGET`,
`LRANGE`, etc.) and writes, subject to two layers of filtering:

**Always-skipped commands (built-in)**

The following commands are unconditionally dropped regardless of any flags.
They are connection-lifecycle or introspective operations that carry no data
state and would break or be meaningless during replay:

| Skipped | Reason |
|---------|--------|
| `MONITOR` | The recorder's own connection command |
| `QUIT` | Client disconnect |
| `RESET` | Client state reset |
| `HELLO` | RESP3 protocol negotiation (redis-py internal) |
| `CLIENT` | Connection naming and configuration (redis-py internal) |
| `PING` | Keepalive; no data state |
| `COMMAND` | Server introspection |
| `DEBUG` | Debug introspection |
| `OBJECT` | Key encoding introspection |
| `WAIT` | Replica synchronisation barrier |

**User-ignored commands (`--ignore`)**

You can exclude additional commands from the log using the `--ignore` flag.
Unlike the always-skipped commands above, these are not inherently
unreplayable — they are simply commands you have chosen not to capture for a
given session. A common use case is omitting read-only commands that do not
affect Redis state and are not needed for replay:

```bash
python recorder.py --ignore GET,HGET,SCAN session.log
```

Command names are accepted case-insensitively. At `-v 2` each ignored command
is printed to stdout with `(IGNORED)` appended so you can confirm what is being
filtered, but it is never written to the log file.

**Key pattern filtering (`--keymatch`)**

You can limit recording to only commands whose first argument (the primary key)
matches a glob pattern. The syntax is the same as Redis's own `KEYS` and `SCAN`
pattern matching:

| Wildcard | Meaning |
|----------|---------|
| `*` | Any sequence of characters (including none) |
| `?` | Exactly one character |
| `[abc]` | One of the listed characters |

Pass `--keymatch` multiple times to supply several patterns; a command is
recorded if its key matches **any** of them:

```bash
python recorder.py \
    --keymatch 'RRR:STORAGE:*' \
    --keymatch 'REDIS:CHANNEL:??' \
    --keymatch 'ID:[123]?:*' \
    session.log
```

Matching is case-sensitive. Commands that have no key argument (e.g. `FLUSHDB`,
`DBSIZE`) are skipped when any `--keymatch` pattern is active. At `-v 2` each
skipped command is printed to stdout with `(KEY-SKIPPED)` appended.

---

## replay.py

Replays a log file produced by `recorder.py` back into a Redis server.
Exits normally at end-of-file, or runs until `Ctrl+C` when `--loop` is used.

### Usage

```
usage: replay.py [-h] [--url URL] [--loop] [--speed MULT] [--no-delay] [--ignore CMD,...] [-v LEVEL] logfile

positional arguments:
  logfile        Path to the input log file

options:
  -h, --help     show this help message and exit
  --url URL      Redis connection URL (overrides REDIS_URL env var)
  --loop         Loop indefinitely instead of exiting at end of log
  --speed MULT   Playback speed multiplier — 2.0 = twice as fast,
                 0.5 = half speed (default: 1.0)
  --no-delay     Replay as fast as possible, ignoring timestamps
  --ignore CMD,...
                 Comma-separated Redis commands to skip during replay
                 (case-insensitive, e.g. GET,HGET,SCAN, default: none)
  -v LEVEL, --verbose LEVEL
                 Verbosity level (1+ prints each replayed command
                 in real time, 2+ also prints ignored commands,
                 default: 0)
```

### Verbosity levels

| Flag | Behaviour |
|------|-----------|
| `-v 0` (default) | Silent — only startup, summary, and warning messages |
| `-v 1` | Print each command as it is sent to Redis |
| `-v 2` | Also print commands matched by `--ignore`, suffixed with `(IGNORED)` |

Example `-v 1` output:

```
[db=0] SET rrr:test:greeting hello world
[db=0] HSET rrr:test:user:1 name Alice age 30 score 0
[db=0] SET rrr:test:binary <binary:256B>
```

### Examples

Replay at the original speed:

```bash
python replay.py session.log
```

Replay 10× faster:

```bash
python replay.py --speed 10 session.log
```

Replay with no delays (stress-test / bulk load):

```bash
python replay.py --no-delay session.log
```

Loop the log indefinitely against a Unix socket:

```bash
python replay.py --loop --url unix:///var/run/redis/redis.sock session.log
```

Replay, skipping any GET commands present in the log:

```bash
python replay.py --ignore GET,HGET session.log
```

Confirm what is being ignored during replay:

```bash
python replay.py --ignore GET,HGET -v 2 session.log
```

### Database switching

If the recorded commands span multiple Redis databases, `replay.py` issues
`SELECT <db>` automatically whenever the database index changes between
consecutive log entries. The replayer connects to database 0 initially.

### Commands skipped during replay

**Always-skipped commands (built-in)**

The following commands are unconditionally dropped regardless of any flags.
They are connection-lifecycle or session-specific operations that would either
break the replay connection or are meaningless against the target server:

| Skipped | Reason |
|---------|--------|
| `MONITOR` | Would turn the replay connection into a monitor |
| `QUIT` | Would disconnect the replay client |
| `AUTH` | Credentials on the replay target may differ |
| `RESET` | Would reset the replay connection state |
| `HELLO` | Session negotiation — version/capability specific |
| `CLIENT` | Connection config (name, eviction policy) — session specific |
| `PING` | No-op; no data state |
| `COMMAND` | Server introspection; no data state |
| `DEBUG` | Debug introspection; no data state |
| `OBJECT` | Key encoding introspection; no data state |
| `WAIT` | Replica barrier; meaningless without original replica topology |

All other commands — including `FLUSHDB`, `FLUSHALL`, `DEL`, `EXPIRE`,
`CONFIG SET`, etc. — are replayed as-is. Take care when replaying a log
that contains destructive commands against a non-empty target.

**User-ignored commands (`--ignore`)**

You can skip additional commands present in the log using the `--ignore` flag.
Unlike the always-skipped commands above, these are not inherently harmful to
replay — they are simply commands you have chosen not to send for a given
session. The relative timing of surrounding commands is preserved regardless.

```bash
python replay.py --ignore GET,HGET session.log
```

Command names are accepted case-insensitively. At `-v 2` each ignored command
is printed to stdout with `(IGNORED)` appended but is not sent to Redis.

---

## test_traffic.py

Generates a representative mix of Redis commands with random microsecond
delays between each one. Useful for producing a realistic log file to test
`recorder.py` and `replay.py`.

All keys use the prefix `rrr:test:` and are cleaned up at the end of the run.
The script covers:

- **Strings** — `SET`, `GET`, `APPEND`, `INCR`/`INCRBY`/`DECRBY`, `SETEX`,
  `TTL`, `PERSIST`, `GETSET`, `MSET`/`MGET`, `EXISTS`
- **Hashes** — `HSET` (multi-field), `HGET`, `HMGET`, `HGETALL`, `HLEN`,
  `HINCRBY`, `HINCRBYFLOAT`, `HDEL`, `HKEYS`, `HVALS`, `HEXISTS`, `HSETNX`
- **Lists** — `RPUSH`, `LPUSH`, `LLEN`, `LRANGE`, `LINDEX`, `LSET`,
  `LINSERT`, `LPOP`, `RPOP`, `LREM`, `RPOPLPUSH`
- **Sets** — `SADD`, `SCARD`, `SISMEMBER`, `SMEMBERS`, `SREM`, `SINTER`,
  `SUNION`, `SDIFF`, `SMOVE`
- **Sorted sets** — `ZADD`, `ZCARD`, `ZSCORE`, `ZRANK`, `ZREVRANK`,
  `ZINCRBY`, `ZRANGE`, `ZREVRANGE`, `ZRANGEBYSCORE`, `ZCOUNT`, `ZREM`,
  `ZPOPMIN`
- **Binary data** — `SET`/`GET` with a 256-byte value containing all byte
  values (0x00–0xFF), and binary hash field names/values, to exercise the
  `__b64__` encoding path
- **Key operations** — `TYPE`, `RENAME`, `EXPIRE`, `TTL`, `PERSIST`,
  `EXPIREAT`, `DELETE`

### Usage

```
usage: test_traffic.py [-h] [--url URL]

options:
  -h, --help  show this help message and exit
  --url URL   Redis connection URL (overrides REDIS_URL env var)
```

### Typical workflow

```bash
# Terminal 1 — start recording
REDIS_URL=redis://localhost:6379 python recorder.py session.log

# Terminal 2 — generate traffic, then stop the recorder with Ctrl+C
REDIS_URL=redis://localhost:6379 python test_traffic.py
# (Ctrl+C in terminal 1)

# Inspect the log
head session.log

# Replay against the same or a different Redis instance
REDIS_URL=redis://localhost:6379 python replay.py session.log

# Replay at 5× speed, looping
REDIS_URL=redis://localhost:6379 python replay.py --speed 5 --loop session.log
```

---

## Limitations

- **MONITOR overhead.** The MONITOR command causes Redis to duplicate and
  forward every processed command to the recorder. On high-throughput servers
  this can add measurable CPU and network overhead. It is best suited for
  development, staging, or low-traffic production captures.

- **Read commands are recorded but are no-ops on replay.** Commands like `GET`,
  `HGET`, and `LRANGE` do not modify Redis state. They appear in the log and
  are replayed, but their return values are discarded.

- **AUTH is not replayed.** If your target server requires a password, encode
  it in the `--url` or `REDIS_URL`. The `AUTH` commands from the original
  session are skipped during replay.

- **Timestamps are wall-clock time.** Replay timing is based on the *delta*
  between consecutive entries, so absolute time differences between source and
  target do not matter.

- **No support for Redis Cluster.** The MONITOR command attaches to a single
  node. In a cluster setup you would need to run a recorder per node.
