#!/bin/sh
# No raw SDK, matcher or conversion output in Harbor's logs. A named error without
# the reward key is infrastructure to Hermit, including an import or setup failure.
if ! python -I /tests/grade.py >/dev/null 2>&1; then
    echo '{"grading_error": 1}' > /logs/verifier/reward.json
    echo 'LAB grading failed. Check verifier credentials, dependencies and judge availability.' > /logs/verifier/feedback.txt
fi
