#!/usr/bin/env bash
# Install the laptop user units of the life dashboard (no sudo). Run on the LAPTOP after git pull.
set -euo pipefail
REPO_DIR=/home/prabhanshu/Programs/life-dashboard
UNIT_DIR="$HOME/.config/systemd/user"
mkdir -p "$UNIT_DIR"
cp "$REPO_DIR/deploy/laptop/life-youtube-likes.service" "$REPO_DIR/deploy/laptop/life-youtube-likes.timer" "$UNIT_DIR/"
systemctl --user daemon-reload
systemctl --user enable --now life-youtube-likes.timer
systemctl --user list-timers --all --no-pager | grep life-youtube-likes || true
