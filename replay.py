#!/usr/bin/env python3
'''
replay.py — Redis Replay

Reads a log file produced by recorder.py and replays all recorded commands
back into a Redis server, preserving the original relative timing between
commands.

Timing behaviour:
  - Default: sleep between commands to match recorded intervals.
  - --speed MULT: scale all delays by 1/MULT (2.0 = twice as fast).
  - --no-delay: send commands as fast as possible, ignoring timestamps.

Loop behaviour:
  - Default: exit normally when the end of the log is reached.
  - --loop: restart from the beginning and repeat indefinitely.

Connection is configured via the REDIS_URL environment variable or the --url
flag. Both TCP and Unix socket URLs are supported:

    redis://[:password@]host[:port][/db]
    rediss://[:password@]host[:port][/db]        (TLS)
    unix://[:password@]/path/to/socket[?db=N]

Commands that are meaningless or potentially harmful to replay (MONITOR, QUIT,
AUTH) are skipped automatically.  Use --ignore to exclude additional commands
at runtime.  All other commands — including FLUSHDB, EXPIRE, DEL, HSET,
LPUSH, ZADD, etc. — are replayed exactly as recorded.
'''

import argparse
import base64
import json
import os
import sys
import time

import redis


# Commands that are skipped during replay.
# Connection-lifecycle and session commands are client-specific and meaningless
# to replay.  HELLO/CLIENT in particular are emitted by redis-py during
# connection setup and can cause ResponseError on servers with different
# capabilities.  Introspective commands (COMMAND, DEBUG, OBJECT) have no effect
# on data state.
SKIP_COMMANDS = {
	'MONITOR', 'QUIT', 'AUTH', 'RESET',  # connection lifecycle
	'HELLO', 'CLIENT',                    # session negotiation / config
	'PING', 'COMMAND', 'DEBUG', 'OBJECT', 'WAIT',  # introspective / no-ops
}


def decode_arg(arg):
	'''Decode one log argument back into the value to send to Redis.

	Plain strings are returned as-is; redis-py will encode them as UTF-8 on
	the wire.  {"__b64__": ...} tagged objects are base64-decoded back to raw
	bytes, preserving the original binary content.
	'''
	if isinstance(arg, dict) and '__b64__' in arg:
		return base64.b64decode(arg['__b64__'])
	return arg


def format_command(db, cmd, args):
	'''Format a command as a compact human-readable string for verbose output.

	Binary args are shown as <binary:NB>.  String args longer than 64
	characters are truncated.
	'''
	parts = [cmd]
	for arg in args:
		if isinstance(arg, bytes):
			parts.append(f'<binary:{len(arg)}B>')
		elif len(str(arg)) > 64:
			parts.append(f'{str(arg)[:61]}...')
		else:
			parts.append(str(arg))
	return f'[db={db}] {" ".join(parts)}'


def replay_once(client, logfile, speed, no_delay, verbose, ignore_commands):
	'''Replay every command in logfile against client.

	Returns a (succeeded, failed) tuple.  Handles database switching
	automatically by issuing SELECT when the recorded db index changes.
	When verbose > 0, prints each command to stdout as it is sent.
	Commands in ignore_commands are not sent to Redis; at verbose >= 2
	they are printed with "(IGNORED)" appended.
	'''
	succeeded = 0
	failed = 0
	prev_ts = None
	current_db = 0

	with open(logfile, 'r') as f:
		for line in f:
			line = line.strip()
			if not line:
				continue

			entry = json.loads(line)
			ts = entry['ts']
			db = entry['db']
			cmd = entry['cmd']
			args = [decode_arg(a) for a in entry['args']]

			# Preserve relative timing between commands.
			if prev_ts is not None and not no_delay:
				delay = (ts - prev_ts) / speed
				if delay > 0:
					time.sleep(delay)
			prev_ts = ts

			if cmd in SKIP_COMMANDS:
				continue

			if cmd in ignore_commands:
				if verbose >= 2:
					print(format_command(db, cmd, args) + ' (IGNORED)', flush=True)
				continue

			# Switch to the correct database if the recorded db changed.
			if db != current_db:
				client.execute_command('SELECT', db)
				current_db = db

			if verbose > 0:
				print(format_command(db, cmd, args), flush=True)

			try:
				client.execute_command(cmd, *args)
				succeeded += 1
			except redis.exceptions.ResponseError as exc:
				# Show the failing command so it can be added to SKIP_COMMANDS
				# if it is a connection/introspection command, or investigated
				# if it is unexpected.
				display_args = ' '.join(
					f'<binary:{len(a)}B>' if isinstance(a, bytes) else str(a)[:64]
					for a in args
				)
				print(f'Warning: skipped [db={db}] {cmd} {display_args} — {exc}', file=sys.stderr, flush=True)
				failed += 1

	return succeeded, failed


def run_replay(url, logfile, loop, speed, no_delay, verbose, ignore_commands):
	'''Connect to Redis and replay the log file, looping if requested.'''
	client = redis.from_url(url, decode_responses=False)

	print(f'Connecting to {url!r}...', flush=True)
	client.ping()

	speed_label = f'{speed}x speed' if not no_delay else 'no delay'
	loop_label = ', looping indefinitely' if loop else ''
	print(f'Replaying {logfile!r} ({speed_label}{loop_label}) — press Ctrl+C to stop.', flush=True)

	iteration = 0
	try:
		while True:
			iteration += 1
			succeeded, failed = replay_once(client, logfile, speed, no_delay, verbose, ignore_commands)
			attempted = succeeded + failed
			summary = f'{attempted} attempted, {succeeded} succeeded, {failed} failed'
			print(f'Pass {iteration} complete: {summary}.', flush=True)
			if not loop:
				break
			print('Restarting from beginning...', flush=True)
	except KeyboardInterrupt:
		print('\nReplay stopped.', flush=True)


def main():
	'''Parse CLI arguments and start the replayer.'''
	parser = argparse.ArgumentParser(
		description=(
			'Replay Redis commands from a log file produced by recorder.py. '
			'Timing between commands is preserved by default and can be scaled '
			'or disabled.'
		),
		formatter_class=argparse.ArgumentDefaultsHelpFormatter,
	)
	parser.add_argument('logfile', help='Path to the input log file')
	parser.add_argument(
		'--url',
		default=os.environ.get('REDIS_URL'),
		help='Redis connection URL (overrides REDIS_URL env var)',
	)
	parser.add_argument(
		'--loop',
		action='store_true',
		help='Loop indefinitely instead of exiting at end of log',
	)
	parser.add_argument(
		'--speed',
		type=float,
		default=1.0,
		metavar='MULT',
		help='Playback speed multiplier (2.0 = twice as fast, 0.5 = half speed)',
	)
	parser.add_argument(
		'--no-delay',
		action='store_true',
		help='Replay as fast as possible, ignoring recorded timestamps',
	)
	parser.add_argument(
		'--ignore',
		default='',
		metavar='CMD,...',
		help='Comma-separated Redis commands to skip during replay (case-insensitive, e.g. GET,HGET,SCAN)',
	)
	parser.add_argument(
		'-v', '--verbose',
		type=int,
		default=0,
		metavar='LEVEL',
		help='Verbosity level (1+ prints each replayed command in real time, 2+ also prints ignored commands)',
	)
	args = parser.parse_args()
	ignore_commands = {cmd.strip().upper() for cmd in args.ignore.split(',') if cmd.strip()}

	if not args.url:
		print('Error: Redis URL required. Set the REDIS_URL environment variable or use --url.', file=sys.stderr, flush=True)
		sys.exit(1)

	if args.speed <= 0:
		print('Error: --speed must be a positive number.', file=sys.stderr, flush=True)
		sys.exit(1)

	try:
		run_replay(args.url, args.logfile, args.loop, args.speed, args.no_delay, args.verbose, ignore_commands)
	except redis.exceptions.ConnectionError as exc:
		print(f'Error: Could not connect to Redis: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)
	except redis.exceptions.AuthenticationError as exc:
		print(f'Error: Authentication failed: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)
	except FileNotFoundError:
		print(f'Error: Log file not found: {args.logfile!r}', file=sys.stderr, flush=True)
		sys.exit(1)
	except json.JSONDecodeError as exc:
		print(f'Error: Malformed log file: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)


if __name__ == '__main__':
	main()
