# 0028. Cyclic garbage is collected on the GUI thread only

- Status: accepted
- Date: 2026-12-06

## Context

The "Linux AppImage" job of `release-builds.yml` sometimes hung in
`tests/test_main_window.py` until the job's 30-minute limit, on a tree whose
"Linux" job in `tests.yml` passed. Six parallel copies of the job, each
running the suite three times with `faulthandler_timeout` and a `gdb`
watchdog, caught one hang. It was not in libmpv. Two threads waited for each
other:

- python-mpv's event thread had started Python's cyclic garbage collector
  (from `_Py_HandlePending` while running a property-change callback). The
  collector freed a `QObject` made in Python; the object's C++ destructor
  (`QObject::~QObject()`) calls `disconnectNotify()` on every object whose
  signals it receives, while it holds a mutex from Qt's signal-slot mutex
  pool. That call goes to PySide's override lookup
  (`Sbk_GetPyOverride()`), which waits for the GIL. Shiboken releases the
  GIL while a C++ destructor runs, so the GUI thread had taken it.
- The GUI thread, holding the GIL, was building the next test's
  `MainWindow` and called `connect()`, which waited in
  `QObjectPrivate::connectImpl()` for a mutex of the same pool.

Qt shares a pool of 131 mutexes between all objects, picked by address, so
any `connect()` or `disconnect()` on the GUI thread can need the mutex the
destructor holds. The hang therefore needs the collector to run on another
thread while it frees a Qt object, and the GUI thread to make Qt connection
calls at that moment: rare and timing-dependent, which is why it showed up
only on CI's slower runners, in tests that create a window and a player
after the previous test's window and player became garbage.

The interpreter runs the collector on whichever thread executes Python code
when a collection falls due; there is no way to restrict it to one thread.
In Tarkka, Python code also runs on python-mpv's event thread and on worker
threads (subtitle extraction and its pipe readers, the bookmark writer, the
screenshot writer, the system information collector), so the application is
exposed the same way as the tests. Freeing a Qt object on the wrong thread
is unsafe for other reasons too (timers, widgets).

The deadlock reproduces in a few seconds with PySide6 alone: a worker thread
that allocates while `QObject`s with incoming connections become cyclic
garbage, and a GUI thread that connects signals in a loop. Its native stacks
are the same as on CI. With the collection moved to the GUI thread the same
program ran 30 seconds without a hang.

Alternatives considered:

- Break the reference cycles of the objects involved (for example the
  bound methods of `MpvPlayer` that python-mpv keeps as callbacks). Cycles
  between PySide objects and Python code are everywhere (signal
  connections to lambdas, handler tables, parents), and missing one brings
  the hang back.
- Delete Qt objects explicitly on the GUI thread (`deleteLater()`) so that
  the collector only frees Python wrappers. Every object would need it,
  with the same weakness.

## Decision

1. **Automatic collection is off; the GUI thread collects.**
   `tarkka.garbage_collector.GarbageCollector` calls `gc.disable()` and
   checks every 500 ms, on a `QTimer` in the GUI thread, whether the
   interpreter would have collected: the oldest generation whose count
   (`gc.get_count()`) exceeds its threshold (`gc.get_threshold()`), with
   all younger ones, is collected with `gc.collect(generation)`.
2. `app.py` starts it right after creating the `QApplication`, and the test
   suite starts it in a session fixture (`tests/conftest.py`), so the tests
   run as the application does.
3. Nothing else calls `gc.enable()` or `gc.collect()` outside the GUI
   thread, and worker threads never hold the last reference to a Qt object
   (they post results through queued signals, as before).

## Consequences

- Cyclic garbage stays in memory up to 500 ms longer than before, longer if
  the GUI thread is busy. Reference counting frees everything else as
  before.
- Collections now run only on the GUI thread, which is also mpv's render
  thread. Most of them ran there before as well; their cost is unchanged.
- `tests/test_garbage_collector.py` checks the precondition of the hang
  without timing: a `QObject` in a cycle, dropped while a worker allocates
  enough to start several collections, is freed on the GUI thread. Without
  the collector the interpreter frees it on the worker.
- A hang that a debugger shows as `QBasicMutex::lockInternal()` on the GUI
  thread and `Shiboken::GilState::acquire()` under `QObject::~QObject()` on
  another thread means a Qt object was freed off the GUI thread again.
