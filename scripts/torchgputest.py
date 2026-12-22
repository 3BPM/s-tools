#!/usr/bin/env python3
"""Run a synthetic GEMM benchmark on the default CUDA device and print TFLOP/s.

The default 16384x16384 matrix needs roughly 1.5GB per operand plus workspace;
lower --size on GPUs with less memory.
"""

import argparse
import sys


def main():
    parser = argparse.ArgumentParser(description="PyTorch matrix multiplication benchmark.")
    parser.add_argument("--size", type=int, default=16384, help="Matrix size N (default: 16384).")
    parser.add_argument("--iters", type=int, default=50, help="Benchmark iterations (default: 50).")
    parser.add_argument(
        "--dtype",
        choices=("fp16", "bf16", "fp32"),
        default="fp16",
        help="Matrix data type (default: fp16).",
    )
    args = parser.parse_args()
    if args.size < 256 or args.iters < 1:
        parser.error("--size must be >= 256 and --iters must be >= 1")

    try:
        import torch
        from torch.utils import benchmark
    except ImportError as exc:
        print(f"Error: PyTorch is required: {exc}", file=sys.stderr)
        return 1

    if not torch.cuda.is_available():
        print("Error: CUDA is not available.", file=sys.stderr)
        return 1

    dtype = {"fp16": torch.float16, "bf16": torch.bfloat16, "fp32": torch.float32}[args.dtype]
    n = args.size
    a = torch.randn(n, n, dtype=dtype, device="cuda")
    b = torch.randn(n, n, dtype=dtype, device="cuda")
    timer = benchmark.Timer(stmt="a @ b", globals={"a": a, "b": b})
    measurement = timer.timeit(args.iters)
    tflops = 2 * n**3 / measurement.median / 1e12
    print(f"GPU: {torch.cuda.get_device_name(0)}")
    print(f"dtype={args.dtype} size={n} iters={args.iters}")
    print(f"TFlops: {tflops:.2f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
