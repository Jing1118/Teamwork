#!/usr/bin/env bash
# ProCode Workflow · 第五组 · macOS / Linux 启动脚本
set -u
cd "$(dirname "$0")"

echo ""
echo "================================================"
echo "  ProCode Workflow 多智能体开发编排器"
echo "  第五组 · 一键启动"
echo "================================================"
echo ""

BACKEND="workflow/backend"
FRONTEND="workflow/frontend"

[ -f "$BACKEND/main.py" ] || { echo "[x] 找不到 $BACKEND/main.py，请先解压整个交付包"; exit 1; }
[ -f "$FRONTEND/package.json" ] || { echo "[x] 找不到 $FRONTEND/package.json"; exit 1; }

PY=""
for c in python3 python; do
  if command -v "$c" >/dev/null 2>&1; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "[x] 没有找到 python3，请先安装 Python 3.9+"; exit 1; }

command -v node >/dev/null 2>&1 || { echo "[x] 没有找到 node，请安装 Node 18+（推荐 20 LTS）"; exit 1; }
NODE_MAJOR=$(node -p "process.versions.node.split('.')[0]")
if [ "$NODE_MAJOR" -lt 18 ]; then
  echo "[x] 当前 Node 是 v$NODE_MAJOR，Vite 5 需要 18+；请安装 Node 20 LTS"
  exit 1
fi

if [ ! -d "$FRONTEND/node_modules" ]; then
  echo "[1/3] 首次运行，安装前端依赖（1-3 分钟）…"
  ( cd "$FRONTEND" && npm install )
fi

echo "[2/3] 启动后端 http://127.0.0.1:8000 …"
( cd "$BACKEND" && FAST=1 "$PY" main.py > ../backend.log 2>&1 ) &
BACK_PID=$!
sleep 3

echo "[3/3] 启动前端 http://127.0.0.1:5173 …"
( cd "$FRONTEND" && npm run dev > ../frontend.log 2>&1 ) &
FRONT_PID=$!
sleep 6

if command -v open >/dev/null 2>&1; then open "http://127.0.0.1:5173"; 
elif command -v xdg-open >/dev/null 2>&1; then xdg-open "http://127.0.0.1:5173"; fi

echo ""
echo "已启动：http://127.0.0.1:5173  （看到右上角「后端在线」即成功）"
echo "日志：workflow/backend.log、workflow/frontend.log"
echo "按 Ctrl+C 停止两个服务"
trap 'kill $BACK_PID $FRONT_PID 2>/dev/null' INT TERM
wait
