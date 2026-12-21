#!/bin/sh
# Stands in for the cartography command while the conformance checker runs.
# Prints each argument, and fails slowly for the `analysis` module.
for arg in "$@"; do echo "ARG:$arg"; done
for arg in "$@"; do
  if [ "$arg" = "--selected-modules=analysis" ]; then
    sleep 3
    echo "stub failure"
    exit 3
  fi
done
