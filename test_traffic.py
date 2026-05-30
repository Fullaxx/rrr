#!/usr/bin/env python3
'''
test_traffic.py — Generate test Redis traffic for rrr

Sends a representative mix of Redis commands covering strings, hashes, lists,
sets, sorted sets, and key-level operations, with random microsecond sleeps
between each command to produce realistic timing variance in the log file.
Binary data is included to exercise the __b64__ encoding path.

All keys use the prefix 'rrr:test:' and are cleaned up at the end of the run.

Usage:
    python test_traffic.py [--url URL]

Environment:
    REDIS_URL   Redis connection URL (required if --url is not provided)
'''

import argparse
import os
import random
import sys
import time

import redis


PREFIX = 'rrr:test:'


def jitter():
	'''Sleep a random number of microseconds between 500 µs and 75 ms.'''
	us = random.randint(500, 75_000)
	time.sleep(us / 1_000_000)


def k(name):
	'''Return a prefixed key name.'''
	return f'{PREFIX}{name}'


def run(r):
	'''Execute a broad mix of Redis commands with random delays between each.'''

	# --- String commands ---
	r.set(k('greeting'), 'hello world')
	jitter()
	r.get(k('greeting'))
	jitter()
	r.append(k('greeting'), '!')
	jitter()
	r.strlen(k('greeting'))
	jitter()
	r.set(k('counter'), 0)
	jitter()
	r.incr(k('counter'))
	jitter()
	r.incrby(k('counter'), 10)
	jitter()
	r.decrby(k('counter'), 3)
	jitter()
	r.setex(k('temp'), 3600, 'ephemeral value')
	jitter()
	r.ttl(k('temp'))
	jitter()
	r.persist(k('temp'))
	jitter()
	r.getset(k('greeting'), 'good morning')
	jitter()

	# --- Multiple-key string commands ---
	r.mset({k('mkey1'): 'alpha', k('mkey2'): 'beta', k('mkey3'): 'gamma'})
	jitter()
	r.mget(k('mkey1'), k('mkey2'), k('mkey3'))
	jitter()
	r.exists(k('mkey1'), k('mkey2'), k('missing'))
	jitter()

	# --- Hash commands ---
	r.hset(k('user:1'), mapping={
		'name': 'Alice',
		'age': '30',
		'city': 'Portland',
		'score': '0',
	})
	jitter()
	r.hget(k('user:1'), 'name')
	jitter()
	r.hmget(k('user:1'), 'name', 'age', 'city')
	jitter()
	r.hgetall(k('user:1'))
	jitter()
	r.hlen(k('user:1'))
	jitter()
	r.hincrby(k('user:1'), 'score', 5)
	jitter()
	r.hincrbyfloat(k('user:1'), 'score', 1.5)
	jitter()
	r.hdel(k('user:1'), 'city')
	jitter()
	r.hkeys(k('user:1'))
	jitter()
	r.hvals(k('user:1'))
	jitter()
	r.hexists(k('user:1'), 'name')
	jitter()
	r.hsetnx(k('user:1'), 'role', 'admin')
	jitter()

	# --- List commands ---
	r.rpush(k('queue'), 'job-a', 'job-b', 'job-c')
	jitter()
	r.lpush(k('queue'), 'job-urgent')
	jitter()
	r.llen(k('queue'))
	jitter()
	r.lrange(k('queue'), 0, -1)
	jitter()
	r.lindex(k('queue'), 0)
	jitter()
	r.lset(k('queue'), 1, 'job-b-updated')
	jitter()
	r.linsert(k('queue'), 'BEFORE', 'job-b-updated', 'job-mid')
	jitter()
	r.lpop(k('queue'))
	jitter()
	r.rpop(k('queue'))
	jitter()
	r.lrem(k('queue'), 0, 'job-mid')
	jitter()
	r.rpush(k('stack'), 'frame1', 'frame2', 'frame3')
	jitter()
	r.rpoplpush(k('stack'), k('processed'))
	jitter()

	# --- Set commands ---
	r.sadd(k('tags'), 'python', 'redis', 'backend', 'database')
	jitter()
	r.scard(k('tags'))
	jitter()
	r.sismember(k('tags'), 'redis')
	jitter()
	r.smembers(k('tags'))
	jitter()
	r.srem(k('tags'), 'backend')
	jitter()
	r.sadd(k('tags2'), 'redis', 'nosql', 'caching')
	jitter()
	r.sinter(k('tags'), k('tags2'))
	jitter()
	r.sunion(k('tags'), k('tags2'))
	jitter()
	r.sdiff(k('tags'), k('tags2'))
	jitter()
	r.smove(k('tags'), k('tags2'), 'python')
	jitter()

	# --- Sorted set commands ---
	r.zadd(k('board'), {'alice': 100.0, 'bob': 85.5, 'carol': 92.0, 'dave': 78.0})
	jitter()
	r.zcard(k('board'))
	jitter()
	r.zscore(k('board'), 'alice')
	jitter()
	r.zrank(k('board'), 'bob')
	jitter()
	r.zrevrank(k('board'), 'carol')
	jitter()
	r.zincrby(k('board'), 10.0, 'bob')
	jitter()
	r.zrange(k('board'), 0, -1, withscores=True)
	jitter()
	r.zrevrange(k('board'), 0, 2, withscores=True)
	jitter()
	r.zrangebyscore(k('board'), 80.0, 110.0)
	jitter()
	r.zcount(k('board'), 80.0, 110.0)
	jitter()
	r.zrem(k('board'), 'dave')
	jitter()
	r.zpopmin(k('board'))
	jitter()

	# --- Binary data (exercises __b64__ encoding in the log) ---
	# all 256 byte values in sequence; not valid UTF-8 so must be base64-encoded
	binary_val = bytes(range(256))
	r.set(k('binary'), binary_val)
	jitter()
	r.get(k('binary'))
	jitter()
	r.strlen(k('binary'))
	jitter()
	# binary field name in a hash
	r.hset(k('binhash'), mapping={b'\xff\xfe': b'\x00\x01\x02'})
	jitter()
	r.hget(k('binhash'), b'\xff\xfe')
	jitter()

	# --- Key-level commands ---
	r.type(k('queue'))
	jitter()
	r.rename(k('greeting'), k('greeting_old'))
	jitter()
	r.expire(k('board'), 3600)
	jitter()
	r.ttl(k('board'))
	jitter()
	r.persist(k('board'))
	jitter()
	r.expireat(k('counter'), int(time.time()) + 7200)
	jitter()

	# --- Cleanup ---
	all_keys = [
		k('greeting_old'), k('counter'), k('temp'),
		k('mkey1'), k('mkey2'), k('mkey3'),
		k('user:1'), k('queue'), k('stack'), k('processed'),
		k('tags'), k('tags2'), k('board'),
		k('binary'), k('binhash'),
	]
	r.delete(*all_keys)
	jitter()


def main():
	'''Parse CLI arguments and run the test traffic generator.'''
	parser = argparse.ArgumentParser(
		description=(
			'Generate a mix of Redis commands with random microsecond delays '
			'to produce a realistic log for testing recorder.py and replay.py.'
		),
		formatter_class=argparse.ArgumentDefaultsHelpFormatter,
	)
	parser.add_argument(
		'--url',
		default=os.environ.get('REDIS_URL'),
		help='Redis connection URL (overrides REDIS_URL env var)',
	)
	args = parser.parse_args()

	if not args.url:
		print('Error: Redis URL required. Set the REDIS_URL environment variable or use --url.', file=sys.stderr, flush=True)
		sys.exit(1)

	try:
		r = redis.from_url(args.url, decode_responses=False)
		r.ping()
		print(f'Connected to {args.url!r}', flush=True)
		print('Generating test traffic...', flush=True)
		run(r)
		print('Done.', flush=True)
	except redis.exceptions.ConnectionError as exc:
		print(f'Error: Could not connect: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)
	except redis.exceptions.AuthenticationError as exc:
		print(f'Error: Authentication failed: {exc}', file=sys.stderr, flush=True)
		sys.exit(1)


if __name__ == '__main__':
	main()
