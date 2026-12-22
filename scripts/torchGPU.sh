#!/usr/bin/env bash
# Quick check: PyTorch version and CUDA availability.
exec python3 -c "import torch; print(torch.__version__, torch.cuda.is_available())"
