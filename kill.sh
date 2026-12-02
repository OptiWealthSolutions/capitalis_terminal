#!/bin/bash

echo "Stopping Next.js (port 3002)..."
lsof -ti:3002 | xargs kill -9 2>/dev/null
if [ $? -eq 0 ]; then
    echo "Frontend stopped."
else
    echo "No process running on port 3002."
fi

echo "Stopping Uvicorn backend (port 8002)..."
lsof -ti:8002 | xargs kill -9 2>/dev/null
if [ $? -eq 0 ]; then
    echo "Backend stopped."
else
    echo "No process running on port 8002."
fi

echo "App has been completely stopped."
