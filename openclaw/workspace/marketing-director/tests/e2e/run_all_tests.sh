#!/bin/bash
set -e

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"

echo "=============================================="
echo " Starting AI Marketing E2E & Guardrail Tests  "
echo "=============================================="

/home/ncthang/CongThang/AI-Marketing/external_repos/mem0/.venv/bin/python test_runner.py

echo "=============================================="
echo " Tests Complete. See report.md and report.json"
echo "=============================================="
