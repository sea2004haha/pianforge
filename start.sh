#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
PY=()
# 逐个探测并校验版本（Windows Git Bash 的 python3 可能是会返回 9009 的应用商店占位程序）。
for cand in ".venv/bin/python" "python3" "python"; do
  if [ -x "$cand" ] || command -v "$cand" >/dev/null 2>&1; then
    if "$cand" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)' >/dev/null 2>&1; then
      PY=("$cand")
      break
    fi
  fi
done
if [ ${#PY[@]} -eq 0 ] && command -v py >/dev/null 2>&1; then
  for ver in 3.13 3.12 3.11; do
    if py "-$ver" -c 'import sys' >/dev/null 2>&1; then
      PY=(py "-$ver")
      break
    fi
  done
fi
if [ ${#PY[@]} -eq 0 ]; then
  echo "未找到可用的 Python 3.11+。请安装 Python 3.12（https://www.python.org/downloads/）后重试。" >&2
  exit 1
fi
exec "${PY[@]}" scripts/bootstrap.py "$@"
