"""Backend: talks to a real Betaflight flight controller through its own text CLI.

Two transports reach the same firmware CLI:
  * serial  - a real FC on USB (``/dev/ttyACM0``, ``COM3``), via pyserial
  * tcp     - the Betaflight SITL build (``tcp://127.0.0.1:5761``), UART1 over TCP

Nothing here reimplements Betaflight: every read and write is a command typed into
the firmware's CLI (``get``, ``set``, ``diff all``, ``batch``, ``save``), and the
firmware's own replies decide what is valid.
"""

from __future__ import annotations

import os
import shutil
import signal
import socket
import subprocess
import time
from dataclasses import dataclass

DEFAULT_PORT = "tcp://127.0.0.1:5761"
PROMPT = "\r\n# "
ERROR_MARK = "###ERROR"

SITL_INSTALL_HINT = (
    "Betaflight SITL binary not found. Build it from the Betaflight source:\n"
    "  git clone https://github.com/betaflight/betaflight && cd betaflight\n"
    "  make TARGET=SITL\n"
    "then put obj/main/betaflight_SITL.elf on PATH as 'betaflight_SITL' or pass\n"
    "--binary /path/to/betaflight_SITL.elf (env BETAFLIGHT_SITL also works)."
)


class BackendError(RuntimeError):
    """The flight controller could not be reached or refused a command."""


class CommandError(BackendError):
    """The Betaflight CLI answered a command with ###ERROR###."""

    def __init__(self, command: str, output: str):
        self.command = command
        self.output = output
        super().__init__(f"Betaflight rejected '{command}': {first_error_line(output)}")


def first_error_line(output: str) -> str:
    for line in output.splitlines():
        if ERROR_MARK in line:
            return line.strip().strip("#").strip()
    return output.strip()


# ── transports ─────────────────────────────────────────────────────────


class _TcpTransport:
    def __init__(self, host: str, port: int, timeout: float):
        try:
            self.sock = socket.create_connection((host, port), timeout=timeout)
        except OSError as exc:
            raise BackendError(
                f"Cannot connect to tcp://{host}:{port} ({exc}). Is the SITL running? "
                "Start one with: cli-anything-betaflight sitl start"
            ) from exc

    def write(self, data: bytes) -> None:
        self.sock.sendall(data)

    def read(self, timeout: float) -> bytes:
        self.sock.settimeout(timeout)
        try:
            data = self.sock.recv(65536)
        except socket.timeout:
            return b""
        if not data:
            raise BackendError("Flight controller closed the connection")
        return data

    def close(self) -> None:
        self.sock.close()


class _SerialTransport:
    def __init__(self, device: str, baud: int, timeout: float):
        try:
            import serial  # pyserial
        except ImportError as exc:
            raise BackendError("pyserial is required for serial ports: pip install pyserial") from exc
        try:
            self.ser = serial.Serial(device, baud, timeout=timeout)
        except serial.SerialException as exc:
            raise BackendError(
                f"Cannot open {device} ({exc}). Check the USB cable, that Betaflight "
                "Configurator is closed, and that you can access the port (dialout group)."
            ) from exc

    def write(self, data: bytes) -> None:
        self.ser.write(data)
        self.ser.flush()

    def read(self, timeout: float) -> bytes:
        self.ser.timeout = timeout
        waiting = self.ser.in_waiting
        return self.ser.read(waiting or 1)

    def close(self) -> None:
        self.ser.close()


def open_transport(port: str, baud: int = 115200, timeout: float = 5.0):
    if port.startswith("tcp://"):
        host, _, num = port[len("tcp://"):].rpartition(":")
        if not host or not num.isdigit():
            raise BackendError(f"Bad TCP port '{port}', expected tcp://HOST:PORT")
        return _TcpTransport(host, int(num), timeout)
    return _SerialTransport(port, baud, timeout)


# ── CLI session ────────────────────────────────────────────────────────


class BetaflightCLI:
    """One connection to the firmware CLI. Use as a context manager."""

    def __init__(self, port: str = DEFAULT_PORT, baud: int = 115200, timeout: float = 5.0):
        self.port = port
        self.timeout = timeout
        self.transport = open_transport(port, baud, timeout)
        self.banner = self._enter_cli()

    def __enter__(self) -> "BetaflightCLI":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        # Leave the FC in CLI mode: 'exit' would reboot and drop unsaved changes.
        self.transport.close()

    def _read_until_prompt(self, timeout: float | None = None) -> str:
        deadline = time.monotonic() + (timeout or self.timeout)
        buf = ""
        while time.monotonic() < deadline:
            chunk = self.transport.read(0.1).decode("utf-8", errors="replace")
            if chunk:
                buf += chunk
                continue
            if buf.endswith(PROMPT) or buf == "# " or buf.endswith("\n# "):
                return buf
        raise BackendError(
            f"Timed out waiting for the Betaflight prompt on {self.port}; got: {buf[-200:]!r}"
        )

    def _enter_cli(self) -> str:
        self.transport.write(b"#")
        banner = ""
        try:
            banner = self._read_until_prompt(timeout=3.0)
        except BackendError:
            pass
        if "Entering CLI Mode" not in banner:
            # Already in CLI mode from an earlier connection: our '#' started a
            # comment line. End it so the next command starts on a clean line.
            self.transport.write(b"\r\n")
            banner += self._read_until_prompt()
        return banner

    def run(self, command: str, timeout: float | None = None, check: bool = True) -> str:
        """Send one CLI line, return its output (echo and prompt stripped)."""
        self.transport.write(command.encode() + b"\r\n")
        raw = self._read_until_prompt(timeout)
        out = raw.replace("\r\n", "\n")
        if out.startswith(command):
            out = out[len(command):]
        if out.endswith("\n# "):
            out = out[: -len("\n# ")]
        out = out.strip("\n")
        if check and ERROR_MARK in out:
            raise CommandError(command, out)
        return out

    def save(self) -> str:
        """'save' writes EEPROM and reboots the FC; the connection drops."""
        self.transport.write(b"save\r\n")
        out = ""
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                chunk = self.transport.read(0.2).decode("utf-8", errors="replace")
            except BackendError:
                break
            out += chunk
            if "Rebooting" in out:
                break
        if "saving" not in out:
            raise BackendError(f"FC did not confirm save: {out!r}")
        self.close()
        return out.replace("\r\n", "\n").strip()


# ── SITL process (real firmware compiled for Linux) ────────────────────


def find_sitl(binary: str | None = None) -> str:
    candidates = [binary, os.environ.get("BETAFLIGHT_SITL"), shutil.which("betaflight_SITL")]
    for cand in candidates:
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return os.path.abspath(cand)
    raise BackendError(SITL_INSTALL_HINT)


@dataclass(frozen=True)
class SitlInfo:
    pid: int
    binary: str
    workdir: str
    port: str


def _pid_file(workdir: str) -> str:
    return os.path.join(workdir, "sitl.pid")


def _pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().split()[2] != "Z"
    except OSError:
        return True


def wait_for_port(port: str, timeout: float = 10.0) -> None:
    host, _, num = port[len("tcp://"):].rpartition(":")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            socket.create_connection((host, int(num)), timeout=0.5).close()
            return
        except OSError:
            time.sleep(0.1)
    raise BackendError(f"SITL did not open {port} within {timeout}s")


def sitl_start(workdir: str, binary: str | None = None, port: str = DEFAULT_PORT) -> SitlInfo:
    """Start SITL in workdir (its eeprom.bin lives there). Idempotent."""
    os.makedirs(workdir, exist_ok=True)
    running = sitl_status(workdir)
    if running:
        return running
    exe = find_sitl(binary)
    log = open(os.path.join(workdir, "sitl.log"), "ab")
    proc = subprocess.Popen(
        [exe], cwd=workdir, stdout=log, stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL, start_new_session=True,
    )
    with open(_pid_file(workdir), "w") as f:
        f.write(f"{proc.pid}\n{exe}\n{port}\n")
    wait_for_port(port)
    # Give the scheduler a moment past the TCP accept so the CLI answers.
    time.sleep(0.5)
    return SitlInfo(proc.pid, exe, os.path.abspath(workdir), port)


def sitl_status(workdir: str) -> SitlInfo | None:
    try:
        with open(_pid_file(workdir)) as f:
            pid_s, exe, port = (f.read().split("\n") + ["", ""])[:3]
    except FileNotFoundError:
        return None
    pid = int(pid_s)
    if not _pid_alive(pid):
        os.remove(_pid_file(workdir))
        return None
    return SitlInfo(pid, exe, os.path.abspath(workdir), port or DEFAULT_PORT)


def sitl_stop(workdir: str) -> bool:
    info = sitl_status(workdir)
    if not info:
        return False
    os.kill(info.pid, signal.SIGTERM)
    for _ in range(50):
        if not _pid_alive(info.pid):
            break
        time.sleep(0.1)
    else:
        os.kill(info.pid, signal.SIGKILL)
    if os.path.exists(_pid_file(workdir)):
        os.remove(_pid_file(workdir))
    return True


def sitl_wait_exit(workdir: str, timeout: float = 5.0) -> None:
    """After 'save' the SITL process resets (exits); wait for it."""
    info = sitl_status(workdir)
    deadline = time.monotonic() + timeout
    while info and _pid_alive(info.pid) and time.monotonic() < deadline:
        time.sleep(0.1)
    if info and _pid_alive(info.pid):
        sitl_stop(workdir)
    elif os.path.exists(_pid_file(workdir)):
        os.remove(_pid_file(workdir))
