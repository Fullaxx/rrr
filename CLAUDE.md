# CLAUDE.md — Project conventions for rrr

## Python code style

### Indentation
Use **tabs** for all indentation. Never use spaces.

### Strings
Use **single quotes** for all strings by default.

```python
# correct
msg = 'hello world'
key = 'rrr:test:greeting'

# only use double quotes when the string itself contains a single quote
msg = "it's working"
```

f-strings follow the same rule — outer quotes are single, inner expressions
use double quotes only when the value being embedded itself requires quoting
and conflicts would arise.

### print()
Every `print()` call must include `flush=True`.

```python
# correct
print('Recording started.', flush=True)
print(f'Connected to {url!r}...', flush=True)
print('Error: something went wrong.', file=sys.stderr, flush=True)

# wrong — missing flush
print('Recording started.')
```

This ensures output appears immediately when stdout is piped or redirected,
which matters for long-running processes like recorder.py and replay.py.
