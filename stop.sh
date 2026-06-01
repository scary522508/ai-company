#!/bin/bash
# AI Company 停止所有服务

echo ">>> 正在停止所有服务..."

# 通过端口查找并结束进程
for port in 9527 3780 9528 3781; do
    pid=$(netstat -ano 2>/dev/null | grep ":$port.*LISTENING" | awk '{print $5}' | head -1)
    if [ -n "$pid" ]; then
        taskkill //PID "$pid" //F 2>/dev/null
        echo "    端口 $port (PID $pid) 已停止"
    fi
done

echo ">>> 完成"
