"""Binary pipe client for the experimental Rust executable."""

from contextlib import suppress
from pathlib import Path
from struct import pack, unpack
import subprocess
import sys


class RustProbeProcess:
    def __init__(self, executable, operation):
        self.executable = Path(executable).resolve(strict=True)
        self.operation = operation

    def __enter__(self):
        self.process = subprocess.Popen(
            [str(self.executable), f'--{self.operation}-worker'],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0),
        )
        try:
            if self.process.stdout.read(4) != b'PNP1':
                raise ValueError('Rust executable did not start the expected probe protocol.')
        except BaseException:
            self.__exit__(*sys.exc_info())
            raise
        return self

    def request(self, payload, limit):
        self.process.stdin.write(pack('<I', len(payload)))
        self.process.stdin.write(payload)
        self.process.stdin.flush()
        header = self.process.stdout.read(4)
        if len(header) != 4:
            raise ValueError('Rust executable ended without a response.')
        length, = unpack('<I', header)
        if length > limit:
            raise ValueError('Rust executable returned an oversized response.')
        response = self.process.stdout.read(length)
        if len(response) != length:
            raise ValueError('Rust executable returned a truncated response.')
        return response

    def __exit__(self, exc_type, _value, _traceback):
        with suppress(BrokenPipeError):
            self.process.stdin.close()
        try:
            code = self.process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self.process.kill()
            code = self.process.wait()
        finally:
            self.process.stdout.close()
        if code and exc_type is None:
            raise ValueError(f'Rust executable exited with status {code}.')
