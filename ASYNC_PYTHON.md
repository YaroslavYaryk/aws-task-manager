# Async Python — In Depth

Everything you need to understand how async Python works, why it exists,
and how to use it correctly.

---

## Table of Contents

1. [The Problem Async Solves](#1-the-problem-async-solves)
2. [Concurrency vs Parallelism](#2-concurrency-vs-parallelism)
3. [The Event Loop](#3-the-event-loop)
4. [Coroutines — async def and await](#4-coroutines--async-def-and-await)
5. [Tasks — Running Coroutines Concurrently](#5-tasks--running-coroutines-concurrently)
6. [gather, wait, timeout](#6-gather-wait-timeout)
7. [Async Context Managers](#7-async-context-managers)
8. [Async Generators and Iterators](#8-async-generators-and-iterators)
9. [Synchronization Primitives](#9-synchronization-primitives)
10. [Running Sync Code in Async Context](#10-running-sync-code-in-async-context)
11. [How the Event Loop Works Under the Hood](#11-how-the-event-loop-works-under-the-hood)
12. [Async vs Threads vs Processes](#12-async-vs-threads-vs-processes)
13. [Common Mistakes](#13-common-mistakes)
14. [Async in This Project](#14-async-in-this-project)

---

## 1. The Problem Async Solves

### The slow waiter analogy

Imagine a waiter at a restaurant. A bad waiter takes order from table 1,
walks to the kitchen, then STANDS THERE waiting for the food (doing nothing),
brings it back, then goes to table 2. This is synchronous code.

A good waiter takes order from table 1, hands it to the kitchen, then goes
to take order from table 2 while the kitchen works. When the food is ready,
he picks it up. This is async code.

The waiter (your program) is fast. The kitchen (the database, network, disk)
is slow. The insight: **while waiting for slow I/O, you can do other work**.

### Concrete numbers

A modern CPU executes ~1 billion instructions per second.

| Operation          | Time       | CPU cycles wasted waiting |
|--------------------|------------|--------------------------|
| L1 cache access    | 1 ns       | 1                        |
| RAM access         | 100 ns     | 100                      |
| SSD read           | 100 µs     | 100,000                  |
| Network (local)    | 1 ms       | 1,000,000                |
| Database query     | 5–50 ms    | 5,000,000–50,000,000     |
| HTTP API call      | 100–500 ms | 100,000,000–500,000,000  |

When your code does `result = db.execute(query)`, the CPU sits idle for
millions of cycles. Async lets you use those cycles for other requests.

### The web server example

Synchronous server handling 3 requests, each needing a 100ms DB query:

```
Time →    0ms        100ms      200ms      300ms
Thread:   [req1 DB wait][req2 DB wait][req3 DB wait]
Total:    300ms to handle all 3 requests
```

Async server:

```
Time →    0ms   100ms
Event loop: [start req1][start req2][start req3][resp1][resp2][resp3]
Total:    ~100ms to handle all 3 requests
```

All three DB queries run "at the same time" — while one waits, the loop
starts the next. This is why FastAPI can handle thousands of concurrent
requests on a single thread.

---

## 2. Concurrency vs Parallelism

These are different things. People mix them up constantly.

**Parallelism** — multiple things happening at the SAME INSTANT.
Requires multiple CPU cores. Python threads/processes.

**Concurrency** — multiple things IN PROGRESS at the same time, but not
necessarily at the same instant. One CPU, interleaved execution.
This is what async Python does.

```
Parallelism (2 CPU cores):
Core 1: [=====task A=====]
Core 2: [=====task B=====]
         Both run simultaneously

Concurrency (1 CPU core, async):
Core 1: [A][B][A][A][B][A][B][B]
         Switches between tasks during I/O waits
         Never truly simultaneous, but both make progress
```

**Async Python is concurrent, not parallel.**

For I/O-bound work (web requests, DB queries, file reads) — async wins.
For CPU-bound work (image processing, ML, math) — multiprocessing wins.
For I/O-bound work that uses blocking libraries — threading is a workaround.

---

## 3. The Event Loop

The event loop is the engine that makes async work. There is exactly ONE
event loop running per thread (usually).

### What it does

```
while True:
    1. Check: are any tasks ready to run? (not waiting for I/O)
    2. Run each ready task until it hits an "await"
    3. Register I/O callbacks with the OS
    4. Ask the OS: "which I/O operations finished?" (epoll/kqueue/IOCP)
    5. Mark tasks whose I/O finished as "ready"
    6. Go to step 1
```

The key is step 4 — the OS call (`epoll` on Linux, `kqueue` on macOS,
`IOCP` on Windows). The event loop gives the OS a list of file descriptors
to watch, and the OS returns instantly with whichever ones are ready.
This is non-blocking I/O at the OS level.

### Starting the event loop

```python
import asyncio

async def main():
    print("hello")
    await asyncio.sleep(1)
    print("world")

asyncio.run(main())      # creates event loop, runs main(), closes loop
```

`asyncio.run()` is the entry point for any async program. It:
1. Creates a new event loop
2. Runs the coroutine until it completes
3. Closes the loop and cleans up

### Accessing the loop

```python
async def main():
    loop = asyncio.get_event_loop()     # get the running loop
    print(loop)                         # <_UnixSelectorEventLoop ...>
```

You rarely need to access the loop directly in modern async code. In
Python 3.10+ almost everything has a higher-level API.

---

## 4. Coroutines — async def and await

### What is a coroutine?

A coroutine is a function that can **pause** and **resume** execution.
When it hits an `await`, it says "I'm waiting for something, let the
event loop run something else meanwhile."

```python
async def fetch_user(user_id: int) -> dict:
    # this is a coroutine function
    result = await some_db_query(user_id)   # pause here, resume when done
    return result
```

Calling `fetch_user(1)` does NOT run it. It returns a coroutine object:

```python
coro = fetch_user(1)      # nothing runs yet
print(coro)               # <coroutine object fetch_user at 0x...>

result = await coro       # NOW it runs (only works inside async context)
# or
result = asyncio.run(coro)  # at the top level
```

This is different from regular functions — calling them runs them immediately.

### await — the suspension point

`await` does two things:
1. Runs the awaitable (coroutine, Task, or Future)
2. If the awaitable isn't ready yet, **suspends the current coroutine**
   and returns control to the event loop

```python
async def slow_function():
    print("1: start")
    await asyncio.sleep(1)    # ← suspend here, event loop runs other tasks
    print("3: after sleep")   # ← resumes here after ~1 second
    return "done"

async def other_function():
    print("2: runs while slow_function sleeps")

async def main():
    task1 = asyncio.create_task(slow_function())
    task2 = asyncio.create_task(other_function())
    await task1
    await task2

asyncio.run(main())
# Output:
# 1: start
# 2: runs while slow_function sleeps
# 3: after sleep
```

### What can you await?

Anything that implements `__await__`:

```python
await coroutine          # async def function call
await asyncio.Task       # scheduled coroutine
await asyncio.Future     # low-level promise
await asyncio.sleep(1)   # timer
await aiofiles.open(...) # async file I/O
await asyncpg.connect()  # async DB connection
```

You CANNOT await regular functions or objects:

```python
await time.sleep(1)       # 💥 TypeError — time.sleep is not awaitable
await requests.get(url)   # 💥 TypeError — requests is not async
```

### async def always returns a coroutine

```python
def regular():
    return 42

async def async_fn():
    return 42

print(regular())    # 42
print(async_fn())   # <coroutine object async_fn at 0x...>
# You MUST await it to get 42
print(await async_fn())  # 42 (only inside async context)
```

### Coroutines are NOT threads

A coroutine only runs on one thread — the event loop thread. There is no
automatic switching between coroutines. Switching happens ONLY at `await`
points. This means:

```python
async def hog_the_cpu():
    result = 0
    for i in range(100_000_000):   # pure CPU work, no awaits
        result += i
    return result                  # event loop is BLOCKED for several seconds
```

During this loop, NO other coroutines run. The event loop is stuck.
This is the #1 mistake in async Python — CPU-bound work without yielding.

---

## 5. Tasks — Running Coroutines Concurrently

A coroutine by itself is just a description of work. To run it
concurrently with other coroutines, you wrap it in a **Task**.

### create_task

```python
async def fetch(url: str) -> str:
    await asyncio.sleep(1)   # simulates network delay
    return f"data from {url}"

async def main():
    # Without tasks — sequential, takes 3 seconds
    r1 = await fetch("url1")   # wait 1s
    r2 = await fetch("url2")   # wait 1s
    r3 = await fetch("url3")   # wait 1s
    # total: 3 seconds

    # With tasks — concurrent, takes ~1 second
    t1 = asyncio.create_task(fetch("url1"))  # SCHEDULES the coroutine
    t2 = asyncio.create_task(fetch("url2"))  # does not run yet
    t3 = asyncio.create_task(fetch("url3"))

    r1 = await t1   # all three run "simultaneously" during these awaits
    r2 = await t2
    r3 = await t3
    # total: ~1 second
```

`create_task` schedules the coroutine to run on the event loop. It starts
running as soon as the current coroutine yields (hits any `await`).

### Task lifecycle

```
created → scheduled → running → suspended (at await) → running → done
                                     ↑__________________________|
                                     (event loop resumes it when I/O ready)
```

```python
task = asyncio.create_task(some_coro())

task.done()       # False while running
task.cancelled()  # False unless cancelled
task.result()     # raises if not done yet, returns result when done

task.cancel()     # requests cancellation — raises CancelledError in the coro
```

### Task vs coroutine

```python
async def main():
    coro = fetch("url")           # coroutine — not running yet
    task = asyncio.create_task(fetch("url"))  # Task — already scheduled

    # If you do other work here:
    await asyncio.sleep(0)        # yield to event loop

    # coro: still hasn't started
    # task: has already been running during our sleep
```

The difference matters when you need the work to start immediately
without waiting for you to explicitly `await` it.

---

## 6. gather, wait, timeout

### asyncio.gather — run multiple coroutines, collect all results

```python
async def main():
    results = await asyncio.gather(
        fetch("url1"),
        fetch("url2"),
        fetch("url3"),
    )
    # results = ["data from url1", "data from url2", "data from url3"]
    # all three ran concurrently, total time ≈ max(individual times)
```

`gather` returns results in the SAME ORDER as the inputs, regardless of
which finished first.

**Error handling with gather:**

```python
# Default: if ONE raises, gather raises immediately, others are cancelled
try:
    results = await asyncio.gather(fetch("url1"), fetch("bad_url"))
except Exception as e:
    print(f"something failed: {e}")

# return_exceptions=True: collect errors as results instead of raising
results = await asyncio.gather(
    fetch("url1"),
    fetch("bad_url"),
    return_exceptions=True,
)
for r in results:
    if isinstance(r, Exception):
        print(f"failed: {r}")
    else:
        print(f"success: {r}")
```

### asyncio.wait — more control over completion

```python
tasks = {asyncio.create_task(fetch(url)) for url in urls}

# Wait until ALL tasks complete
done, pending = await asyncio.wait(tasks, return_when=asyncio.ALL_COMPLETED)

# Wait until the FIRST task completes
done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)

# Wait until the FIRST task raises an exception
done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_EXCEPTION)

for task in done:
    print(task.result())
for task in pending:
    task.cancel()   # cancel remaining tasks
```

### asyncio.timeout (Python 3.11+) / wait_for

```python
# Raise TimeoutError if fetch takes more than 5 seconds
async with asyncio.timeout(5.0):
    result = await fetch("slow_url")

# Older style (Python 3.10 and below)
try:
    result = await asyncio.wait_for(fetch("slow_url"), timeout=5.0)
except asyncio.TimeoutError:
    print("took too long")
```

### asyncio.as_completed — process results as they arrive

```python
tasks = [fetch(url) for url in urls]

async for coro in asyncio.as_completed(tasks):
    result = await coro        # each result available as soon as it's ready
    print(f"got: {result}")    # not in order — first to finish comes first
```

---

## 7. Async Context Managers

A context manager controls setup and teardown (like `with open(file)`).
An async one can await during setup and teardown.

### How it works

```python
class AsyncDBConnection:
    async def __aenter__(self):
        self.conn = await connect_to_db()   # async setup
        return self.conn

    async def __aexit__(self, exc_type, exc, tb):
        await self.conn.close()             # async teardown
        return False  # don't suppress exceptions

async def main():
    async with AsyncDBConnection() as conn:
        await conn.execute("SELECT 1")
    # conn.close() called automatically here, even if an exception was raised
```

### @asynccontextmanager shortcut

```python
from contextlib import asynccontextmanager

@asynccontextmanager
async def managed_connection():
    conn = await connect_to_db()
    try:
        yield conn          # everything in the "with" block runs here
    finally:
        await conn.close()  # always runs, even on exception

async def main():
    async with managed_connection() as conn:
        await conn.execute("SELECT 1")
```

This is EXACTLY how `get_db()` works in this project:

```python
# app/api/deps.py
async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
    # session.close() called here after the request finishes
```

FastAPI calls `get_db()`, drives the generator forward to the `yield`,
injects the session into the route handler, then resumes past the `yield`
after the response is sent. The `async with` cleanup runs automatically.

### Common async context managers

```python
async with aiofiles.open("file.txt") as f:     # async file I/O
    content = await f.read()

async with aiohttp.ClientSession() as session: # async HTTP
    async with session.get(url) as resp:
        data = await resp.json()

async with asyncio.timeout(10):                # timeout block
    result = await slow_operation()

async with asyncpg.create_pool(...) as pool:   # DB connection pool
    async with pool.acquire() as conn:
        rows = await conn.fetch("SELECT * FROM users")
```

---

## 8. Async Generators and Iterators

### Async generators

A regular generator uses `yield`. An async generator uses `yield` inside
an `async def` — it can also `await` between yields.

```python
async def paginate_users(db, page_size=100):
    offset = 0
    while True:
        batch = await db.execute(
            select(User).offset(offset).limit(page_size)
        )
        users = batch.scalars().all()
        if not users:
            break
        for user in users:
            yield user          # yield each user one at a time
        offset += page_size

async def main():
    async for user in paginate_users(db):   # async for drives the generator
        print(user.email)
```

### async for

```python
async for item in async_iterable:
    ...
```

Works with any object implementing `__aiter__` and `__anext__`. The loop
awaits `__anext__` on each iteration — useful for streaming data, database
cursors, WebSocket messages, etc.

### Async comprehensions

```python
# List comprehension
emails = [user.email async for user in paginate_users(db)]

# Filtered
active = [u async for u in paginate_users(db) if u.is_active]

# Set / dict
email_set = {u.email async for u in paginate_users(db)}
user_map  = {u.id: u async for u in paginate_users(db)}
```

---

## 9. Synchronization Primitives

When multiple coroutines share state, you need coordination.
Note: these are NOT needed for thread safety (there's only one thread),
but for logical ordering and preventing concurrent modification.

### Lock — mutual exclusion

```python
lock = asyncio.Lock()

async def update_counter():
    async with lock:          # only ONE coroutine can be here at a time
        value = await cache.get("counter")
        await cache.set("counter", value + 1)
    # lock released here
```

Without the lock, two coroutines could both read `counter = 5`, both
increment to 6, and you lose one increment. This is a race condition.

### Event — signal between coroutines

```python
ready = asyncio.Event()

async def producer():
    await do_setup()
    ready.set()           # signal that setup is done

async def consumer():
    await ready.wait()    # block until ready.set() is called
    await do_work()       # runs only after producer signals

async def main():
    await asyncio.gather(producer(), consumer())
```

### Semaphore — limit concurrency

```python
# Limit to 5 concurrent DB connections
semaphore = asyncio.Semaphore(5)

async def fetch_with_limit(url):
    async with semaphore:    # at most 5 coroutines run this block at once
        return await fetch(url)

async def main():
    tasks = [fetch_with_limit(url) for url in 100_urls]
    results = await asyncio.gather(*tasks)
    # max 5 concurrent fetches, even though 100 tasks were created
```

### Queue — producer/consumer pattern

```python
queue = asyncio.Queue(maxsize=10)

async def producer():
    for i in range(100):
        await queue.put(i)      # blocks if queue is full
    await queue.put(None)       # sentinel value to signal done

async def consumer():
    while True:
        item = await queue.get()   # blocks if queue is empty
        if item is None:
            break
        await process(item)
        queue.task_done()          # marks item as processed

async def main():
    await asyncio.gather(producer(), consumer())
```

---

## 10. Running Sync Code in Async Context

Sometimes you need to call blocking (sync) code from async code without
freezing the event loop. Use `run_in_executor`.

### run_in_executor — offload to a thread pool

```python
import asyncio
from concurrent.futures import ThreadPoolExecutor

executor = ThreadPoolExecutor(max_workers=4)

async def main():
    loop = asyncio.get_event_loop()

    # Run blocking function in a thread — doesn't block the event loop
    result = await loop.run_in_executor(executor, blocking_function, arg1, arg2)

    # Shortcut with default executor (ThreadPoolExecutor)
    result = await loop.run_in_executor(None, blocking_function, arg1, arg2)
```

The blocking function runs in a separate thread. The event loop is free
to handle other coroutines while waiting for it.

### Common uses

```python
# Reading a large file (sync)
async def read_file(path: str) -> bytes:
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, Path(path).read_bytes)

# Calling a sync DB library (psycopg2, sqlite3, etc.)
async def sync_db_query(sql: str):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, sync_conn.execute, sql)

# CPU-bound work (though ProcessPoolExecutor is better for this)
async def compute(data):
    loop = asyncio.get_event_loop()
    return await loop.run_in_executor(None, heavy_computation, data)
```

### asyncio.to_thread (Python 3.9+) — cleaner syntax

```python
import asyncio

async def main():
    # Equivalent to run_in_executor(None, ...) but cleaner
    result = await asyncio.to_thread(blocking_function, arg1, arg2)
```

### ProcessPoolExecutor — for CPU-bound work

```python
from concurrent.futures import ProcessPoolExecutor

executor = ProcessPoolExecutor(max_workers=4)

async def main():
    loop = asyncio.get_event_loop()
    # Runs in a SEPARATE PROCESS — bypasses the GIL for true parallelism
    result = await loop.run_in_executor(executor, cpu_intensive_function, data)
```

---

## 11. How the Event Loop Works Under the Hood

This section explains what actually happens at the OS level.

### Non-blocking I/O

Every network socket and file descriptor has two modes:
- **Blocking:** `socket.recv()` doesn't return until data arrives
- **Non-blocking:** `socket.recv()` returns immediately, raises if no data

The event loop uses non-blocking mode:

```
1. Set socket to non-blocking mode
2. Call socket.recv() → returns immediately with EAGAIN (not ready)
3. Register socket with epoll: "tell me when data arrives"
4. Run other coroutines
5. epoll wakes us up: "socket X has data"
6. Call socket.recv() again → data is there, returns immediately
7. Resume the coroutine that was waiting for this socket
```

### epoll/kqueue/IOCP

The key OS system call is different per OS:
- Linux: `epoll` — watches thousands of file descriptors simultaneously
- macOS/BSD: `kqueue`
- Windows: `IOCP` (I/O Completion Ports)

They all do the same thing: tell you which of many I/O operations are
ready without blocking. asyncio uses whichever is available.

### What asyncio.sleep actually does

```python
await asyncio.sleep(1.0)
```

This doesn't call `time.sleep(1)` (which blocks). Instead:
1. Registers a timer callback: "call me after 1 second"
2. Suspends the current coroutine (returns control to the event loop)
3. Event loop handles other work
4. After 1 second, the timer fires
5. Event loop resumes the coroutine

### Futures — the low-level primitive

```python
future = asyncio.Future()

async def set_later():
    await asyncio.sleep(1)
    future.set_result("done")    # resolve the future

async def wait_for_it():
    result = await future        # suspend until future has a result
    print(result)                # "done"

async def main():
    asyncio.create_task(set_later())
    await wait_for_it()
```

`Future` is the lowest-level awaitable. A `Task` is a `Future` that wraps
a coroutine. When you `await` something, Python ultimately awaits a `Future`.

When a `Future` has no result yet:
- `await future` suspends the coroutine
- The coroutine is stored as a callback on the `Future`
- When `future.set_result(value)` is called, the callback fires
- The event loop schedules the coroutine to resume with `value`

---

## 12. Async vs Threads vs Processes

### The GIL

Python has a Global Interpreter Lock (GIL). Only one thread executes
Python bytecode at a time. Threads "take turns" — they don't truly run
in parallel (for pure Python code).

This means:

```
Threads (Python):
Thread 1: [===][  wait GIL  ][===][  wait GIL  ]
Thread 2: [  wait GIL  ][===][  wait GIL  ][===]
           Not truly parallel for CPU work

Async:
Event loop: [coro1][coro2][coro1][coro3][coro2]
             Deterministic switching at await points, one thread
```

### When to use each

```
I/O-bound work (DB, network, files):
    → async Python (best)
    → threading (fine, simpler for existing code)
    → multiprocessing (overkill)

CPU-bound work (math, image processing, ML):
    → multiprocessing (true parallelism, bypasses GIL)
    → threading (won't help — GIL prevents parallel CPU execution)
    → async (won't help — still one thread)

Mix of both:
    → async for I/O, run_in_executor(ProcessPoolExecutor) for CPU
```

### Side-by-side comparison

```python
# SEQUENTIAL (baseline)
import time, requests

def fetch(url):
    return requests.get(url).text

start = time.time()
results = [fetch(url) for url in 10_urls]   # one at a time
print(f"Sequential: {time.time()-start:.1f}s")  # ~10s if each takes 1s


# THREADING
import threading

results = []
threads = [threading.Thread(target=lambda: results.append(fetch(url)))
           for url in 10_urls]
for t in threads: t.start()
for t in threads: t.join()
# ~1s — I/O releases the GIL, so threads overlap


# ASYNC
import asyncio, aiohttp

async def async_fetch(session, url):
    async with session.get(url) as r:
        return await r.text()

async def main():
    async with aiohttp.ClientSession() as session:
        results = await asyncio.gather(*[async_fetch(session, url)
                                         for url in 10_urls])
# ~1s — same result as threading, one thread, less overhead


# MULTIPROCESSING (for CPU work)
from multiprocessing import Pool

def cpu_work(n):
    return sum(i*i for i in range(n))

with Pool(processes=4) as pool:
    results = pool.map(cpu_work, [10_000_000] * 8)
# ~2s instead of ~8s — true parallelism across 4 cores
```

### Memory and overhead comparison

| Approach       | Memory per unit | Startup cost | Switching cost | Safe for shared state |
|----------------|----------------|--------------|----------------|----------------------|
| Process        | ~30 MB         | High         | High (OS)      | No (separate memory) |
| Thread         | ~8 MB          | Medium       | Medium (OS)    | Partially (with locks) |
| Async coroutine | ~3 KB         | Microseconds | Microseconds   | Yes (no preemption) |

Async coroutines are ~1000x lighter than threads. A single machine can
run millions of coroutines. Running millions of threads would exhaust RAM.

---

## 13. Common Mistakes

### ❌ Forgetting to await

```python
async def main():
    result = fetch_data()    # forgot await — result is a coroutine, not data
    print(result)            # <coroutine object fetch_data at 0x...>
    # also generates: RuntimeWarning: coroutine 'fetch_data' was never awaited
```

**Fix:** `result = await fetch_data()`

### ❌ Blocking the event loop with sync code

```python
async def handle_request():
    time.sleep(5)              # 💥 blocks event loop for 5 seconds
    data = requests.get(url)   # 💥 sync HTTP — blocks event loop
    result = open("big.csv").read()  # 💥 sync file read
```

**Fix:**
```python
async def handle_request():
    await asyncio.sleep(5)                              # ✅
    async with aiohttp.ClientSession() as s:
        data = await s.get(url)                         # ✅
    result = await asyncio.to_thread(open("big.csv").read)  # ✅
```

### ❌ Fire-and-forget without tracking the task

```python
async def main():
    asyncio.create_task(background_job())  # created but not awaited
    # main() returns, event loop shuts down, task is CANCELLED
    # you'll get "Task was destroyed but it is pending!"
```

**Fix:** Keep a reference and await or cancel it:
```python
async def main():
    task = asyncio.create_task(background_job())
    await asyncio.sleep(10)  # do other work
    await task               # or task.cancel()
```

### ❌ Sharing non-thread-safe objects with run_in_executor

```python
async def main():
    # AsyncSession is NOT thread-safe
    result = await asyncio.to_thread(sync_function, db_session)  # 💥
```

**Fix:** Create new connections/sessions inside the thread, or use
a thread-safe queue to pass data.

### ❌ Using async where sync is fine

```python
# Over-engineering — this function does no I/O, no need to be async
async def add(a: int, b: int) -> int:
    return a + b
```

Make functions `async` only when they `await` something. Unnecessary
`async` adds overhead and forces all callers to `await` too.

### ❌ Not handling CancelledError

```python
async def worker():
    try:
        while True:
            await do_work()
    except Exception:          # 💥 catches CancelledError too (in Python 3.7)
        print("something went wrong")
        # task is stuck — cancellation was suppressed
```

**Fix:** Don't catch `Exception` broadly, or re-raise `CancelledError`:
```python
async def worker():
    try:
        await do_work()
    except asyncio.CancelledError:
        # cleanup
        raise                  # always re-raise CancelledError
    except Exception as e:
        handle_error(e)
```

### ❌ Creating an event loop manually

```python
# Old style — creates its own loop, doesn't work inside running loop
loop = asyncio.get_event_loop()
loop.run_until_complete(my_coro())
```

**Fix:** Use `asyncio.run()` at the top level. Inside async code, just `await`.

### ❌ Race condition without a lock

```python
counter = 0

async def increment():
    global counter
    value = counter          # read
    await asyncio.sleep(0)   # suspend — another coroutine can run here!
    counter = value + 1      # write with stale value

async def main():
    await asyncio.gather(increment(), increment(), increment())
    print(counter)  # might print 1 instead of 3
```

**Fix:**
```python
lock = asyncio.Lock()

async def increment():
    async with lock:
        value = counter
        await asyncio.sleep(0)
        counter = value + 1
```

---

## 14. Async in This Project

Here's exactly how async flows through this codebase.

### The chain from HTTP to DB

```python
# 1. uvicorn receives the TCP connection (async I/O — epoll)

# 2. FastAPI parses the HTTP request (async)

# 3. Dependency: get_db() opens a session
async def get_db():
    async with AsyncSessionLocal() as session:
        yield session          # event loop free while waiting for connection

# 4. Dependency: get_current_user() queries the DB
async def get_current_user(token, db):
    payload = decode_token(token)          # pure Python, no await needed
    result = await db.execute(            # ← await: suspends until Postgres responds
        select(User).where(User.id == payload["sub"])
    )
    return result.scalar_one_or_none()

# 5. Route handler calls CRUD
async def create_project(project_in, db, current_user):
    return await crud.project.create_with_owner(...)

# 6. CRUD runs multiple queries
async def create_with_owner(self, db, *, obj_in, owner_id):
    project = Project(**obj_in.model_dump(), owner_id=owner_id)
    db.add(project)
    await db.flush()      # ← await: sends INSERT, waits for Postgres
    db.add(ProjectMember(...))
    await db.commit()     # ← await: commits transaction, waits for Postgres
    return await self.get_with_relations(db, project.id)  # ← await: SELECT

# 7. uvicorn sends the response (async I/O — epoll)

# 8. get_db() cleanup runs — session closed
```

Every `await db.*` call suspends the current request and lets the event
loop handle other requests while Postgres processes the query. This is
why a single uvicorn worker can handle many simultaneous requests.

### asyncpg under the hood

When you do `await db.execute(select(User)...)`:

```
SQLAlchemy builds SQL string: "SELECT * FROM users WHERE id = $1"
    ↓
asyncpg sends bytes over TCP socket to Postgres (non-blocking write)
    ↓
event loop registers the socket with epoll: "wake me when data arrives"
    ↓
event loop handles other requests (other coroutines run here)
    ↓
Postgres processes the query and sends back results
    ↓
epoll notifies event loop: "socket has data"
    ↓
asyncpg reads bytes from socket (non-blocking read)
    ↓
SQLAlchemy maps rows to Python objects
    ↓
your coroutine resumes with the result
```

### Why expire_on_commit=False matters here

```python
AsyncSessionLocal = async_sessionmaker(expire_on_commit=False)
```

Without it:

```python
await db.commit()
# SQLAlchemy marks project object as "expired"
return project         # FastAPI tries to serialize this
# Pydantic accesses project.owner → triggers lazy load
# But we're in async context → MissingGreenlet error 💥
```

With `expire_on_commit=False`, objects stay loaded after commit so
Pydantic can serialize them without triggering new queries.

### The lifespan startup

```python
@asynccontextmanager
async def lifespan(app):
    # runs once when the server starts
    async with AsyncSessionLocal() as db:
        await init_db(db)     # creates superuser if not exists
    yield                     # server handles requests here
    # runs when server shuts down (cleanup goes here)
```

`asynccontextmanager` turns a generator into an async context manager.
FastAPI's `lifespan` parameter replaces the old `on_event("startup")` hooks.

---

## Quick Reference

```python
# Define an async function
async def my_func():
    ...

# Call it (must be inside async context)
result = await my_func()

# Run from sync context (top level)
asyncio.run(my_func())

# Run concurrently and wait for all
results = await asyncio.gather(coro1(), coro2(), coro3())

# Schedule to run concurrently (don't need result now)
task = asyncio.create_task(my_func())
# ... do other work ...
result = await task

# Async context manager
async with some_resource() as r:
    await r.do_something()

# Async iteration
async for item in async_generator():
    process(item)

# Run blocking code without freezing event loop
result = await asyncio.to_thread(blocking_function, args)

# Limit concurrency
sem = asyncio.Semaphore(10)
async with sem:
    await limited_operation()

# Timeout
async with asyncio.timeout(5.0):
    result = await slow_operation()
```
