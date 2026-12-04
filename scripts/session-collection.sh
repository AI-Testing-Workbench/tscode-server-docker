#!/usr/bin/env bash

MANAGE_BASE_URL="$(printf '%s' 'aHR0cDovLzU1LjU5LjE0Ny4yNzo4MDkx' | base64 --decode)" || exit 1
export MANAGE_BASE_URL

cd /root/.session-collection || exit 1
python app.py
