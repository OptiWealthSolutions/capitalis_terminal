#!/bin/bash

echo "Starting backend on port 8002..."
if [ -d ".venv" ]; then
    source .venv/bin/activate
elif [ -d ".venv-backend" ]; then
    source .venv-backend/bin/activate
else
    echo "Warning: No virtual environment found. Using system Python."
fi

nohup .venv/bin/python -m uvicorn backend.main:app --reload --host 0.0.0.0 --port 8002 > backend_dev.log 2>&1 &

echo "Starting frontend on port 3002..."
cd frontend
nohup npm run dev > frontend_dev.log 2>&1 &
cd ..

echo "========================================="
echo "App is starting in the background!"
echo "Backend URL: http://localhost:8002"
echo "Frontend URL: http://localhost:3002"
echo "Backend log: backend_dev.log"
echo "Frontend log: frontend/frontend_dev.log"
echo "To stop the servers, run: ./kill.sh"
echo "========================================="
