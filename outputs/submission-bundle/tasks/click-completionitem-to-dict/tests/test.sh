#!/bin/bash
set -u

mkdir -p /logs/verifier

if ! pytest -v --tb=short -o cache_dir=/tmp/pytest_cache /app/tests/test_shell_completion.py; then
  echo 0 > /logs/verifier/reward.txt
  exit 1
fi

if pytest -v --tb=short -o cache_dir=/tmp/pytest_cache /tests/test_feature.py; then
  echo 1 > /logs/verifier/reward.txt
  exit 0
else
  echo 0 > /logs/verifier/reward.txt
  exit 1
fi
