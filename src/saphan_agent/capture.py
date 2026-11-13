import os
import selectors
import signal
import subprocess
import time


class OutputLimitExceeded(Exception):
    pass


def run_bounded(
    argv: list[str], *, input: bytes, timeout: float, max_output_bytes: int, cwd: str | None = None
) -> subprocess.CompletedProcess:
    if timeout <= 0 or max_output_bytes <= 0:
        raise ValueError("process capture limits must be positive")
    if cwd is not None and not os.path.isabs(cwd):
        raise ValueError("process-cwd-relative: child workdir must be absolute")
    process = subprocess.Popen(
        argv,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        start_new_session=os.name == "posix",
        cwd=cwd,
    )
    output = bytearray()
    input_offset = 0
    input_view = memoryview(input)
    deadline = time.monotonic() + timeout
    finished = False
    try:
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout, selectors.EVENT_READ)
            if input:
                selector.register(process.stdin, selectors.EVENT_WRITE)
            else:
                process.stdin.close()
            while selector.get_map():
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(argv, timeout)
                for key, _ in selector.select(remaining):
                    if key.fileobj is process.stdout:
                        chunk = os.read(process.stdout.fileno(), max_output_bytes - len(output) + 1)
                        if not chunk:
                            selector.unregister(process.stdout)
                            process.stdout.close()
                        else:
                            output.extend(chunk)
                            if len(output) > max_output_bytes:
                                raise OutputLimitExceeded()
                    else:
                        try:
                            input_offset += os.write(process.stdin.fileno(), input_view[input_offset:])
                        except BrokenPipeError:
                            input_offset = len(input)
                        if input_offset >= len(input):
                            selector.unregister(process.stdin)
                            process.stdin.close()
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise subprocess.TimeoutExpired(argv, timeout)
        try:
            returncode = process.wait(timeout=remaining)
        except subprocess.TimeoutExpired:
            raise subprocess.TimeoutExpired(argv, timeout) from None
        finished = True
        return subprocess.CompletedProcess(argv, returncode, bytes(output), b"")
    finally:
        if not finished:
            if os.name == "posix":
                try:
                    os.killpg(process.pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass
            elif process.poll() is None:
                process.kill()
            process.wait()
        if process.stdin and not process.stdin.closed:
            process.stdin.close()
        if process.stdout and not process.stdout.closed:
            process.stdout.close()
