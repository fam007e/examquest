#!/usr/bin/env python3
"""
Script to set up the virtual environment and run both backend and frontend servers.
"""
import hashlib
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

VENV_DIR = ".venv"
REQUIREMENTS_STAMP = os.path.join(VENV_DIR, ".requirements.sha256")
NPM_STAMP = os.path.join("frontend", "node_modules", ".package-lock.sha256")
BACKEND_URL = "http://127.0.0.1:8000"
BACKEND_READY_TIMEOUT = 30  # seconds

IS_WINDOWS = os.name == 'nt'
NPM = "npm.cmd" if IS_WINDOWS else "npm"


def get_python_executable():
    """Return the path to the python executable in the virtual environment."""
    if IS_WINDOWS:
        return os.path.join(VENV_DIR, "Scripts", "python.exe")
    return os.path.join(VENV_DIR, "bin", "python")


def file_digest(path):
    """Return the SHA-256 of a file, or '' if it does not exist."""
    try:
        with open(path, "rb") as f:
            return hashlib.sha256(f.read()).hexdigest()
    except OSError:
        return ""


def read_stamp(path):
    """Return the digest stored in a stamp file, or '' if there is none."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    except OSError:
        return ""


def write_stamp(path, digest):
    """Record the digest of the dependency file that was last installed."""
    with open(path, "w", encoding="utf-8") as f:
        f.write(digest)


def setup_venv():
    """Create a virtual environment if needed and install dependencies when they changed.

    Installing only when requirements.txt changed keeps startup fast and lets the app
    start offline once dependencies are in place.
    """
    created = not os.path.exists(VENV_DIR)
    if created:
        print("🛠️  Creating virtual environment (.venv)...")
        subprocess.run(  # nosec B603 # nosemgrep
            [sys.executable, "-m", "venv", VENV_DIR], check=True
        )

    digest = file_digest("requirements.txt")
    if not created and read_stamp(REQUIREMENTS_STAMP) == digest:
        print("📦  Python dependencies are up to date.")
        return

    print("📦  Installing Python dependencies...")
    subprocess.run(  # nosec B603 # nosemgrep
        [get_python_executable(), "-m", "pip", "install", "-r", "requirements.txt"], check=True
    )
    write_stamp(REQUIREMENTS_STAMP, digest)


def setup_frontend():
    """Install frontend dependencies when missing or when package-lock.json changed."""
    digest = file_digest(os.path.join("frontend", "package-lock.json"))
    if os.path.exists(os.path.join("frontend", "node_modules")) \
            and read_stamp(NPM_STAMP) == digest:
        return

    print("📦 Installing frontend dependencies...")
    subprocess.run([NPM, "install"], cwd="frontend", check=True)  # nosec B603 # nosemgrep
    write_stamp(NPM_STAMP, digest)


def build_node_env():
    """Return the environment for Node, silencing the DEP0205 warning where supported."""
    node_env = os.environ.copy()
    try:
        # Feature-detect: only add the flag if this Node accepts it
        res = subprocess.run(  # nosec B603 # nosemgrep
            ["node", "--disable-warning=DEP0205", "-v"],
            capture_output=True,
            check=False
        )
        if res.returncode == 0:
            node_opts = node_env.get("NODE_OPTIONS", "")
            node_env["NODE_OPTIONS"] = f"{node_opts} --disable-warning=DEP0205".strip()
    except FileNotFoundError:
        # Node.js is not installed; handled later during Vite launch
        pass
    except subprocess.SubprocessError as e:
        print(f"⚠️ Warning during Node warning-suppression check: {e}")
    return node_env


def wait_for_backend(backend_proc):
    """Block until the API answers, failing fast if the backend process dies."""
    deadline = time.monotonic() + BACKEND_READY_TIMEOUT
    while time.monotonic() < deadline:
        if backend_proc.poll() is not None:
            raise RuntimeError(f"Backend exited during startup (code {backend_proc.returncode})")
        try:
            with urllib.request.urlopen(f"{BACKEND_URL}/boards", timeout=2):  # nosec
                return
        except (urllib.error.URLError, OSError):
            time.sleep(0.5)
    raise RuntimeError(f"Backend did not become ready within {BACKEND_READY_TIMEOUT}s")


def stop_process(proc):
    """Stop a child process (and, on Windows, its whole tree) and wait for it to exit."""
    if proc is None or proc.poll() is not None:
        return
    if IS_WINDOWS:
        # npm.cmd spawns node as a child; terminate() would leave it holding the port
        subprocess.run(  # nosec B603 # nosemgrep
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            check=False, capture_output=True
        )
    else:
        proc.terminate()
    try:
        proc.wait(timeout=10)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.wait()


def describe_exit(name, proc):
    """Print why a server stopped; a clean exit (e.g. 'q' in Vite) is not a crash."""
    if proc.returncode == 0:
        print(f"ℹ️  {name} exited.")
    else:
        print(f"❌ {name} stopped unexpectedly (exit code {proc.returncode}).")


def run_app():
    """Start both backend and frontend servers and monitor them."""
    python_exe = get_python_executable()
    backend_proc = None
    frontend_proc = None

    try:
        # 1. Start the Backend (bound to localhost only)
        print("🚀 Starting Backend (FastAPI)...")
        # The command is a fixed argument list (no shell) and the interpreter path is built
        # from the constant VENV_DIR, so no external input reaches this call.
        if not os.path.isfile(python_exe):
            raise RuntimeError(f"Virtual environment interpreter not found: {python_exe}")
        # We do not pipe stdout/stderr to avoid buffer saturation issues on Windows.
        # Logs will flow naturally to the console.
        # pylint: disable=consider-using-with
        backend_proc = subprocess.Popen(  # nosec B603 # nosemgrep
            [python_exe, "-m", "uvicorn", "main:app", "--app-dir", "backend",
             "--host", "127.0.0.1", "--port", "8000"]
        )

        # 2. Wait for the backend to actually answer requests
        wait_for_backend(backend_proc)

        # 3. Install (if needed) and start the Frontend
        setup_frontend()
        print("💻 Starting Frontend (Vite)...")
        # pylint: disable=consider-using-with
        frontend_proc = subprocess.Popen(  # nosec B603 # nosemgrep
            [NPM, "run", "dev"],
            cwd="frontend",
            env=build_node_env()
        )

        print("\n" + "="*40)
        print("✅ Application is running!")
        print("👉 Backend:  http://localhost:8000")
        print("👉 Frontend: http://localhost:5173")
        print("="*40)
        print("\nPress Ctrl+C to stop both servers.\n")

        while True:
            time.sleep(1)
            # Check if processes are still alive
            if backend_proc.poll() is not None:
                describe_exit("Backend", backend_proc)
                break
            if frontend_proc.poll() is not None:
                describe_exit("Frontend", frontend_proc)
                break
    except KeyboardInterrupt:
        print("\n🛑 Stopping servers...")
    finally:
        # Clean shutdown regardless of how we exited; wait so no process outlives us
        stop_process(frontend_proc)
        stop_process(backend_proc)
        print("👋 Goodbye!")


if __name__ == "__main__":
    try:
        setup_venv()
        run_app()
    except Exception as e: # pylint: disable=broad-exception-caught
        print(f"❌ Error during startup: {e}")
        sys.exit(1)
