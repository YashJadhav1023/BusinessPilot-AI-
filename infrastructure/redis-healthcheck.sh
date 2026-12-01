#!/bin/sh
# Redis healthcheck that keeps the password out of the process list (REDISCLI_AUTH).
set -eu
REDISCLI_AUTH="$REDIS_PASSWORD" redis-cli ping | grep -q PONG
