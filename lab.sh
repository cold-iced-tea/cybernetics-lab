#!/bin/bash
# Run the lab's frozen Summonr against the lab home, with the local Gemma key in the environment only.
cd "$(dirname "$0")"
export SUMMONR_HOME="$PWD/home"
export GEMMA_API_KEY="$(cat $HOME/.local/state/summonr-herdr-local/api-key)"
exec bin/summonr-lab "$@"
