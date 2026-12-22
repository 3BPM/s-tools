#!/usr/bin/env python3
"""Print Python, CUDA, NVIDIA and ML framework versions for diagnostics.

Missing optional packages are reported as "not installed" instead of failing.
"""

import os
import platform
import shutil
import subprocess
import sys


def section(title):
    print("\n" + "=" * 20 + " " + title + " " + "=" * 20)


def run_quiet(args, timeout=10):
    try:
        result = subprocess.run(
            args, capture_output=True, text=True, timeout=timeout, check=True
        )
        return result.stdout.strip()
    except Exception:
        return ""


def python_section():
    section("Python")
    print(f"Version: {sys.version.split()[0]}")
    print(f"Executable: {sys.executable}")
    print(f"Platform: {platform.system()} {platform.release()} ({platform.machine()})")


def system_section():
    section("System")
    try:
        import psutil

        memory = psutil.virtual_memory()
        print(f"CPU cores (logical): {psutil.cpu_count()}")
        print(f"Memory: {memory.available / 1024**3:.1f} GB free / {memory.total / 1024**3:.1f} GB total")
    except ImportError:
        print("psutil: not installed (pip install psutil for memory details)")

    if platform.system() == "Linux" and os.path.exists("/proc/cpuinfo"):
        try:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as handle:
                for line in handle:
                    if line.lower().startswith("model name"):
                        print("CPU model: " + line.split(":", 1)[1].strip())
                        break
        except OSError:
            pass


def cuda_section():
    section("CUDA / NVIDIA")
    nvidia_smi = shutil.which("nvidia-smi")
    if not nvidia_smi:
        print("nvidia-smi: not found")
    else:
        driver = run_quiet(
            [nvidia_smi, "--query-gpu=driver_version", "--format=csv,noheader"]
        )
        if driver:
            print(f"NVIDIA driver: {driver.splitlines()[0]}")
        gpu_lines = run_quiet(
            [
                nvidia_smi,
                "--query-gpu=index,name,memory.total",
                "--format=csv,noheader,nounits",
            ]
        )
        if gpu_lines:
            for line in gpu_lines.splitlines():
                parts = [part.strip() for part in line.split(",")]
                if len(parts) >= 3:
                    print(f"GPU {parts[0]}: {parts[1]} ({parts[2]} MB)")

    nvcc = shutil.which("nvcc")
    if nvcc:
        output = run_quiet([nvcc, "--version"])
        for line in output.splitlines():
            if "release" in line:
                print("nvcc: " + line.strip())
                break
        else:
            print("nvcc: found")
    else:
        print("nvcc: not found on PATH")
    print(f"CUDA_HOME: {os.environ.get('CUDA_HOME', '(not set)')}")
    print(f"CUDA_VISIBLE_DEVICES: {os.environ.get('CUDA_VISIBLE_DEVICES', '(not set)')}")


def pytorch_section():
    section("PyTorch")
    try:
        import torch
    except Exception as exc:
        print(f"PyTorch: not installed or failed to import ({exc})")
        return
    print(f"Version: {torch.__version__}")
    print(f"CUDA build: {torch.version.cuda or 'none (CPU-only build)'}")
    print(f"cuDNN: {torch.backends.cudnn.version() if hasattr(torch.backends, 'cudnn') else 'unknown'}")
    print(f"CUDA available: {torch.cuda.is_available()}")
    if torch.cuda.is_available():
        count = torch.cuda.device_count()
        print(f"GPU count: {count}")
        for index in range(count):
            props = torch.cuda.get_device_properties(index)
            print(f"  GPU {index}: {props.name} ({props.total_memory / 1024**3:.1f} GB)")
    print(f"Installed at: {torch.__file__}")


def tensorflow_section():
    section("TensorFlow (optional)")
    try:
        import tensorflow as tf
    except Exception as exc:
        print(f"TensorFlow: not installed or failed to import ({exc})")
        return
    print(f"Version: {tf.__version__}")
    gpus = tf.config.list_physical_devices("GPU")
    print(f"GPU: {'available (' + str(len(gpus)) + ')' if gpus else 'not available'}")


def libraries_section():
    section("Scientific libraries")
    for module_name, display_name in (
        ("numpy", "NumPy"),
        ("pandas", "pandas"),
        ("sklearn", "scikit-learn"),
    ):
        try:
            module = __import__(module_name)
            print(f"{display_name}: {getattr(module, '__version__', 'unknown')}")
        except Exception as exc:
            print(f"{display_name}: not installed or failed to import ({exc})")


def main():
    python_section()
    system_section()
    cuda_section()
    pytorch_section()
    tensorflow_section()
    libraries_section()
    return 0


if __name__ == "__main__":
    sys.exit(main())
