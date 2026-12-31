#!/bin/bash
# Runs in the separate verifier container. The hidden scenario and the independent checker are in /tests; the run
# record (transcript, world history, scorecard) comes from the world container as artifacts. A crash is a zero.
mkdir -p /logs/verifier
python3 -I /tests/check.py || echo '{"reward": 0, "crashed": 1}' > /logs/verifier/reward.json
