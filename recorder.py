#!/usr/bin/env python3
'''
recorder.py — Redis Recorder

Connects to a Redis server and records all commands to a log file using the
MONITOR command. Each log entry is a JSON line containing a high-precision
timestamp, database index, command name, and encoded arguments.

Binary arguments that are not valid UTF-8 are stored as {"__b64__": "<base64>"}
so the log is human-readable for typical string data while still being
lossless for arbitrary byte values.

Connection is configured via the REDIS_URL environment variable or the --url
flag. Both TCP and Unix socket URLs are supported:

    redis://[:password@]host[:port][/db]
    rediss://[:password@]host[:port][/db]        (TLS)
    unix://[:password@]/path/to/socket[?db=N]

Use --ignore to exclude specific commands from the log (e.g. read-only
commands that are not needed for replay).

Use --keymatch to record only commands whose key matches a glob pattern
(e.g. 'RRR:STORAGE:*'). The flag may be repeated; a command is recorded if
its key matches any of the supplied patterns.

The resulting log file can be replayed with replay.py.
'''

import argparse
import base64
import fnmatch
import json
import os
import re
import sys

import redis
import redis.client


# Commands that carry no data state and should not be logged.
# HELLO/CLIENT are redis-py connection-setup commands that appear in the MONITOR
# stream but are specific to each client session and meaningless for replay.
# PING/COMMAND/DEBUG/OBJECT are introspective no-ops.
SKIP_COMMANDS = {
	'MONITOR', 'QUIT', 'RESET',   # own connection lifecycle
	'HELLO', 'CLIENT',             # session negotiation (redis-py internal)
	'PING', 'COMMAND', 'DEBUG', 'OBJECT', 'WAIT',  # introspective / no-ops
}


class _Monitor(redis.client.Monitor):
	'''Replaces redis-py's Monitor to properly separate command name from args.

	redis-py's built-in next_command() joins all tokens (command + args) with
	spaces into a single string, making it impossible to tell which spaces are
	argument boundaries vs. spaces inside a value.  This subclass keeps them as
	a list.

	It also unescapes Redis MONITOR hex sequences (\\xNN, \\n, \\t, etc.) so
	that binary values survive the round-trip through the log file.
	'''

	_MONITOR_RE = re.compile(r'\[(\d+) (.*?)\] (.*)')
	_ARG_RE = re.compile(r'"(.*?)(?<!\\)"')

	@staticmethod
	def _unescape(s):
		'''Decode Redis MONITOR escape sequences to bytes.

		Redis represents non-printable bytes using C-style escapes:
		\\n \\r \\t \\a \\b \\\\ \\" and \\xNN for arbitrary hex bytes.
		Printable ASCII chars are left as-is.
		'''
		out = bytearray()
		i = 0
		while i < len(s):
			if s[i] != '\\' or i + 1 >= len(s):
				out.extend(s[i].encode('utf-8', errors='surrogateescape'))
				i += 1
				continue
			c = s[i + 1]
			if c == 'n':
				out.append(0x0a); i += 2
			elif c == 'r':
				out.append(0x0d); i += 2
			elif c == 't':
				out.append(0x09); i += 2
			elif c == 'a':
				out.append(0x07); i += 2
			elif c == 'b':
				out.append(0x08); i += 2
			elif c == '\\':
				out.append(0x5c); i += 2
			elif c == '"':
				out.append(0x22); i += 2
			elif c == 'x' and i + 3 < len(s):
				try:
					out.append(int(s[i + 2:i + 4], 16))
					i += 4
				except ValueError:
					out.append(0x5c); i += 1
			else:
				out.append(0x5c); i += 1
		return bytes(out)

	def next_command(self):
		'''Parse one MONITOR response line into a command dict.

		Returns a dict with 'time', 'db', 'command' (the command name,
		uppercased), and 'args' (list of bytes, one item per argument).
		'''
		response = self.connection.read_response()
		if response is None:
			return None
		if isinstance(response, bytes):
			response = self.connection.encoder.decode(response, force=True)

		ts, rest = response.split(' ', 1)
		m = self._MONITOR_RE.match(rest)
		db_id, client_info, cmd_str = m.groups()

		# Extract each "quoted token" as a separate arg, preserving spaces within values.
		tokens = [self._unescape(t) for t in self._ARG_RE.findall(cmd_str)]

		cmd = tokens[0].decode('ascii', errors='replace').upper() if tokens else ''
		args = tokens[1:]

		if client_info.startswith('unix'):
			client_type = 'unix'
		elif client_info == 'lua':
			client_type = 'lua'
		else:
			client_type = 'tcp'

		return {
			'time': float(ts),
			'db': int(db_id),
			'client_type': client_type,
			'command': cmd,
			'args': args,  # list of bytes
		}


def encode_arg(arg):
	'''Encode one command argument for storage in the log file.

	Returns a plain string for valid UTF-8 data, or a {"__b64__": ...} dict
	for raw bytes that cannot be represented as UTF-8.
	'''
	if isinstance(arg, bytes):
		try:
			return arg.decode('utf-8')
		except UnicodeDecodeError:
			return {'__b64__': base64.b64encode(arg).decode('ascii')}
	return str(arg)


def build_entry(command):
	'''Build a log-entry dict from a parsed MONITOR command dict.'''
	return {
		'ts': command['time'],
		'db': command['db'],
		'cmd': command['command'],  # already uppercased by _Monitor
		'args': [encode_arg(a) for a in command.get('args', ())],
	}


def format_command(entry):
	'''Format a log entry as a compact human-readable string for verbose output.

	Binary args are shown as <binary:NB> rather than raw data.
	String args longer than 64 characters are truncated.
	'''
	parts = [entry['cmd']]
	for arg in entry['args']:
		if isinstance(arg, dict):
			byte_count = len(base64.b64decode(arg['__b64__']))
			parts.append(f'<binary:{byte_count}B>')
		elif len(arg) > 64:
			parts.append(f'{arg[:61]}...')
		else:
			parts.append(arg)
	return f'[db={entry["db"]}] {" ".join(parts)}'


def run_recorder(url, logfile, verbose, ignore_commands, keymatch_patterns):
	'''Connect to Redis and stream all commands to logfile until interrupted.

	Uses the Redis MONITOR command, which causes the server to forward a copy
	of every command it processes to this client. This captures the full
	argument list needed for faithful replay, unlike keyspace notifications
	which only report the operation type and key name.

	When verbose > 0, each recorded command is printed to stdout in real time.
	Commands in ignore_commands are not written to the log; at verbose >= 2
	they are printed with "(IGNORED)" appended.
	When keymatch_patterns is non-empty, only commands whose first argument
	matches at least one glob pattern are written; at verbose >= 2 skipped
	commands are printed with "(KEY-SKIPPED)" appended.
	'''
	client = redis.from_url(url, decode_responses=False)

	print(f'Connecting to {url!r}...', flush=True)
	client.ping()
	print(f'Recording to {logfile!r} — press Ctrl+C to stop.', flush=True)

	count = 0
	try:
		with open(logfile, 'w') as f:
			with _Monitor(client.connection_pool) as monitor:
				for command in monitor.listen():
					if command['command'] in SKIP_COMMANDS:
						continue
					entry = build_entry(command)
					if command['command'] in ignore_commands:
						if verbose >= 2:
							print(format_command(entry) + ' (IGNORED)', flush=True)
						continue
					if keymatch_patterns:
						if not command['args']:
							if verbose >= 2:
								print(format_command(entry) + ' (KEY-SKIPPED)', flush=True)
							continue
						key = command['args'][0]
						if isinstance(key, bytes):
							key = key.decode('utf-8', errors='replace')
						if not any(fnmatch.fnmatchcase(key, p) for p in keymatch_patterns):
							if verbose >= 2:
								print(format_command(entry) + ' (KEY-SKIPPED)', flush=True)
							continue
					f.write(json.dumps(entry) + '\n')
					f.flush()
					count += 1
					if verbose > 0:
						print(format_command(entry), flush=True)
	except KeyboardInterrupt:
		pass

	print(f'\nRecording stopped. {count} command(s) written to {logfile!r}.', flush=True)


def main():
	'''Parse CLI arguments and start the recorder.'''
	parser = argparse.ArgumentParser(
		description=(
			'Record all Redis commands to a log file for later replay. '
			'Uses the Redis MONITOR command to capture every write and read '
			'with its full argument list.'
		),
		formatter_class=argparse.ArgumentDefaultsHelpFormatter,
	)
	parser.add_argument('logfile', help='Path to the output log file')
	parser.add_argument(
		'--url',
		default=os.environ.get('REDIS_URL'),
		help='Redis connection URL (overrides REDIS_URL env var)',
	)
	parser.add_argument(
		'--ignore',
		default='',
		metavar='CMD,...',
		help='Comma-separated Redis commands to exclude from the log (case-insensitive, e.g. GET,HGET,SCAN)',
	)
	parser.add_argument(
		'--keymatch',
		action='append',
		default=[],
		metavar='PATTERN',
		help='Glob pattern for keys to record (may be repeated; records command if any pattern matches, e.g. RRR:STORAGE:* or ID:[123]?:*)',
	)
	parser.add_argument(
		'-v', '--verbose',
		type=int,
		default=0,
		metavar='LEVEL',
		help='Verbosity level (1+ prints each recorded command in real time, 2+ also prints ignored commands)',
	)
	args = parser.parse_args()
	ignore_commands = {cmd.strip().upper() for cmd in args.ignore.split(',') if cmd.strip()}

	if not args.url:
		print('Error: Redis URL required. Set the REDIS_URL environment variable or use --url.', file=sys.stderr, flush=True)
		sys.exit(1)

	try:
		run_recorder(args.url, args.logfile, args.verbose, ignore_commands, args.keymatch)
	except redis.exceptions.ConnectionError as exc:
		print(f'Error: Could not connect to Redis: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)
	except redis.exceptions.AuthenticationError as exc:
		print(f'Error: Authentication failed: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)
	except OSError as exc:
		print(f'Error: Cannot open log file: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)


if __name__ == '__main__':
	main()
