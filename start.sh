#!/bin/bash
# AI Company 一键启动脚本
# 使用冷门端口避免冲突，Ctrl+C 优雅退出所有进程

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"

# 加载 .env 文件
if [ -f "$PROJECT_DIR/.env" ]; then
    export $(grep -v '^#' "$PROJECT_DIR/.env" | grep -v '^$' | xargs)
fi

BACKEND_PORT=${BACKEND_PORT:-9527}
FRONTEND_PORT=${FRONTEND_PORT:-3780}
PIDS=()

cleanup() {
    echo ""
    echo ">>> 正在停止所有服务..."
    for pid in "${PIDS[@]}"; do
        kill "$pid" 2>/dev/null
    done
    # Windows 下额外清理端口占用
    if command -v netstat &>/dev/null; then
        for port in $BACKEND_PORT $FRONTEND_PORT; do
            pid=$(netstat -ano 2>/dev/null | grep ":$port.*LISTENING" | awk '{print $5}' | head -1)
            if [ -n "$pid" ]; then
                taskkill //PID "$pid" //F 2>/dev/null
            fi
        done
    fi
    echo ">>> 所有服务已停止"
    exit 0
}

trap cleanup SIGINT SIGTERM

echo "========================================="
echo "  AI Company 启动中..."
echo "  后端: http://localhost:$BACKEND_PORT"
echo "  前端: http://localhost:$FRONTEND_PORT"
echo "  按 Ctrl+C 停止所有服务"
echo "========================================="

# 1. 启动 Docker（PostgreSQL + Redis）
if command -v docker &>/dev/null; then
    echo "[1/3] 检查 Docker 容器..."
    docker compose -f "$PROJECT_DIR/docker/docker-compose.yaml" up -d 2>/dev/null
    if [ $? -eq 0 ]; then
        echo "      Docker 容器已就绪"
    else
        echo "      Docker 未运行，跳过（使用本地数据库）"
    fi
else
    echo "[1/3] Docker 未安装，跳过"
fi

sleep 1

# 2. 启动后端
echo "[2/3] 启动后端 (端口 $BACKEND_PORT)..."
cd "$PROJECT_DIR/backend"
uvicorn app.main:app --host 0.0.0.0 --port "$BACKEND_PORT" --reload &
PIDS+=($!)
sleep 3

# 检查后端是否启动成功
if curl -s "http://localhost:$BACKEND_PORT/" > /dev/null 2>&1; then
    echo "      后端启动成功 ✓"
else
    echo "      后端启动失败 ✗"
fi

# 3. 启动前端
echo "[3/3] 启动前端 (端口 $FRONTEND_PORT)..."
cd "$PROJECT_DIR/frontend"
npm run dev -- --port "$FRONTEND_PORT" &
PIDS+=($!)
sleep 3

if curl -s "http://localhost:$FRONTEND_PORT/" > /dev/null 2>&1; then
    echo "      前端启动成功 ✓"
else
    echo "      前端启动失败 ✗"
fi

echo ""
echo "========================================="
echo "  全部启动完成！"
echo "  前端: http://localhost:$FRONTEND_PORT"
echo "  后端: http://localhost:$BACKEND_PORT"
echo "  Ctrl+C 停止所有服务"
echo "========================================="

# 等待所有后台进程
wait
