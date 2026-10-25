#!/bin/zsh
set -eu
cd "${0:A:h}"
if [[ ! -x .venv/bin/python ]]; then
  print '请先按 C_剪烫操作模型_使用与交接.md 创建 .venv 并安装依赖。'
  read -k 1 '?按任意键退出'
  exit 1
fi
exec .venv/bin/python -m hair_ops serve --root . --port 8770 --open
