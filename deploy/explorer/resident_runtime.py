"""A serialized, spawn-based Explorer worker with a single resident model.

The existing Explorer runners keep their subprocess-like contract and artifact
format. Only the execution of packaged worker scripts changes. CUDA never runs
in the API process, and cancellation restarts the GPU worker rather than leaving
an uninterruptible background computation behind.
"""

from __future__ import annotations

import contextlib
import gc
import io
import json
import multiprocessing
import os
import runpy
import subprocess
import sys
import threading
import traceback
import uuid
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from pathlib import Path

WORKERS = {
    "build_local_explorer_real_run.py",
    "run_local_explorer_attribution.py",
    "run_local_explorer_nla.py",
    "run_local_explorer_patching.py",
    "run_local_explorer_intervention.py",
    "run_local_explorer_jlens.py",
    "run_local_explorer_sae_discovery.py",
}


class ModelCache:
    def __init__(self, builder, emit):
        self.builder, self.emit = builder, emit
        self.key = None
        self.wrapper = None
        self.loads = 0

    def clear(self):
        wrapper, self.wrapper = self.wrapper, None
        self.key = None
        if wrapper is not None:
            try:
                wrapper.remove_hooks()
            finally:
                wrapper.model = None
                wrapper.tokenizer = None
        del wrapper
        gc.collect()
        torch = sys.modules.get("torch")
        if torch is not None and torch.cuda.is_initialized():
            torch.cuda.empty_cache()
        self.emit({"stage": None, "model": None, "devices": [], "allocatedBytes": 0})

    def build(self, config):
        key = json.dumps(config.model_dump(mode="json"), sort_keys=True, default=str)
        if key != self.key:
            self.clear()
            wrapper = self.builder(config)
            load = wrapper.load_model

            def load_once():
                if wrapper.model is None:
                    self.emit({"stage": "loading-model", "model": config.name})
                    load()
                    self.loads += 1
                torch = sys.modules.get("torch")
                devices = sorted({str(p.device) for p in wrapper.model.parameters()})
                allocated = (
                    torch.cuda.memory_allocated()
                    if torch is not None and torch.cuda.is_initialized()
                    else 0
                )
                self.emit(
                    {
                        "stage": "model-ready",
                        "model": config.name,
                        "devices": devices,
                        "allocatedBytes": allocated,
                        "modelLoads": self.loads,
                    }
                )
                return wrapper.model

            wrapper.load_model = load_once
            self.key, self.wrapper = key, wrapper
        return self.wrapper

    def cleanup(self):
        if self.wrapper is not None:
            self.wrapper.remove_hooks()
            if self.wrapper.model is not None:
                self.wrapper.model.zero_grad(set_to_none=True)
                self.wrapper.model.eval()
                gc.collect()
                torch = sys.modules.get("torch")
                self.emit(
                    {
                        "devices": sorted({str(p.device) for p in self.wrapper.model.parameters()}),
                        "allocatedBytes": (
                            torch.cuda.memory_allocated()
                            if torch is not None and torch.cuda.is_initialized()
                            else 0
                        ),
                    }
                )


def _install_cache(emit):
    import SafeLens.explorer_model as explorer_model
    import SafeLens.utils as utils
    import SafeLens.utils.model_wrapper as wrappers

    cache = ModelCache(wrappers.build_model_wrapper, emit)
    # Patch only this isolated worker, not the API process or installed files.
    wrappers.build_model_wrapper = cache.build
    utils.build_model_wrapper = cache.build
    explorer_model.build_model_wrapper = cache.build
    return cache


def _worker_main(connection, install_cache):
    def emit(state):
        connection.send(("state", state))

    cache = None
    while True:
        try:
            payload = connection.recv()
        except EOFError:
            return
        if payload is None:
            if cache:
                cache.clear()
            return
        command, cwd = payload
        out, err, code = io.StringIO(), io.StringIO(), 0
        old_argv, old_cwd = sys.argv, os.getcwd()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                if install_cache and cache is None:
                    cache = _install_cache(emit)
                # These optional workers load their own specialized models.
                # Evict the shared base model first to prevent double allocation.
                if cache and Path(command[1]).name in {
                    "run_local_explorer_jlens.py",
                    "run_local_explorer_sae_discovery.py",
                }:
                    cache.clear()
                os.chdir(cwd)
                sys.argv = list(command[1:])
                runpy.run_path(command[1], run_name="__main__")
        except SystemExit as exc:
            code = exc.code if isinstance(exc.code, int) else (0 if exc.code is None else 1)
            if code:
                err.write(str(exc))
        except BaseException:
            code = 1
            err.write(traceback.format_exc())
        finally:
            sys.argv = old_argv
            os.chdir(old_cwd)
            if cache:
                try:
                    if code:
                        cache.clear()
                    else:
                        cache.cleanup()
                except BaseException:
                    code = 1
                    err.write(traceback.format_exc())
                    # A dirty hook state must never be reused.
                    connection.send(("result", (code, out.getvalue(), err.getvalue())))
                    return
            gc.collect()
        connection.send(("result", (code, out.getvalue(), err.getvalue())))


class ResidentProcess:
    def __init__(self, runtime, command, cwd):
        self.runtime, self.command = runtime, command
        self.id = uuid.uuid4().hex
        self.returncode = None
        self.cancelled = threading.Event()
        self.future = runtime.submit(self, cwd)

    def communicate(self, timeout=None):
        try:
            self.returncode, out, err = self.future.result(timeout=timeout)
        except FutureTimeout:
            raise subprocess.TimeoutExpired(self.command, timeout) from None
        return out, err

    def poll(self):
        if self.future.done() and self.returncode is None:
            self.communicate()
        return self.returncode

    def terminate(self):
        self.runtime.cancel(self)

    kill = terminate


class ResidentRuntime:
    def __init__(self, *, install_cache=True):
        self.install_cache = install_cache
        self.pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="resident-dispatch")
        self.lock = threading.RLock()
        self.process = self.connection = None
        self.active = None
        self.pending = 0
        self.closed = False
        self.state = {"model": None, "devices": [], "modelLoads": 0}

    def submit(self, task, cwd):
        with self.lock:
            if self.closed:
                raise RuntimeError("Resident worker is shutting down")
            self.pending += 1
            return self.pool.submit(self._execute, task, str(cwd or Path.cwd()))

    def _reset(self):
        if self.process is not None:
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(timeout=3)
            if self.process.is_alive():
                self.process.kill()
                self.process.join(timeout=3)
        if self.connection is not None:
            self.connection.close()
        self.process = self.connection = None
        self.state = {"model": None, "devices": [], "modelLoads": 0}

    def _execute(self, task, cwd):
        try:
            with self.lock:
                if task.cancelled.is_set() or self.closed:
                    return -15, "", "Task cancelled before execution"
                if self.process is None or not self.process.is_alive():
                    self._reset()
                    ctx = multiprocessing.get_context("spawn")
                    self.connection, child = ctx.Pipe()
                    self.process = ctx.Process(
                        target=_worker_main, args=(child, self.install_cache)
                    )
                    self.process.start()
                    child.close()
                self.active = task.id
                connection, process = self.connection, self.process
                connection.send((task.command, cwd))
            while True:
                if task.cancelled.is_set():
                    return -15, "", "Resident task cancelled; model unloaded"
                if connection.poll(0.1):
                    kind, payload = connection.recv()
                    if kind == "result":
                        return payload
                    if kind == "state":
                        with self.lock:
                            self.state.update(payload)
                elif not process.is_alive():
                    return 1, "", "Resident worker exited unexpectedly"
        except (EOFError, OSError):
            return (-15 if task.cancelled.is_set() else 1), "", "Resident worker disconnected"
        finally:
            with self.lock:
                self.active = None
                self.pending -= 1

    def cancel(self, task):
        with self.lock:
            task.cancelled.set()
            if self.active == task.id:
                self._reset()

    def snapshot(self):
        with self.lock:
            return {
                **self.state,
                "pendingWorkers": self.pending,
                "workerPid": self.process.pid if self.process and self.process.is_alive() else None,
            }

    def close(self):
        with self.lock:
            self.closed = True
            if self.process is not None and self.process.is_alive() and self.active is None:
                try:
                    self.connection.send(None)
                    self.process.join(timeout=5)
                except (EOFError, OSError):
                    pass
            self._reset()
        self.pool.shutdown(wait=False)


class SubprocessAdapter:
    """Replace only explorer_api's module reference, not subprocess globally."""

    def __init__(self, runtime):
        self.runtime = runtime

    def __getattr__(self, name):
        return getattr(subprocess, name)

    def Popen(self, command, **kwargs):
        if (
            isinstance(command, list)
            and len(command) > 1
            and command[0] == sys.executable
            and Path(command[1]).name in WORKERS
            and kwargs.get("text") is True
            and not kwargs.get("shell")
            and "env" not in kwargs
        ):
            return ResidentProcess(self.runtime, command, kwargs.get("cwd"))
        return subprocess.Popen(command, **kwargs)
