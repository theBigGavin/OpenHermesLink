#!/bin/bash
# Restart the Hermes gateway and wait until the HermesLink node is linked again.
#
# Run this from OUTSIDE the gateway process (a systemd transient unit, a cron job, another
# shell): restarting the service kills everything inside its cgroup, including the agent that
# would otherwise be waiting for the result.
#
#   systemd-run --user --unit=hl-restart --collect --on-active=10s \
#     ~/hermes_space/hermeslink/gw/scripts/restart_gateway.sh
set -u

GW=http://127.0.0.1:8890
NODE=${HERMESLINK_NODE:-node-1}
echo "[$(date +%H:%M:%S)] restarting hermes-gateway.service"
systemctl --user restart hermes-gateway.service

for i in $(seq 1 60); do
    sleep 3
    online=$(curl -s --max-time 5 "$GW/healthz" | python3 -c \
        'import json,sys;print(",".join(json.load(sys.stdin).get("nodes_online",[])))' 2>/dev/null)
    if echo "$online" | grep -q "$NODE"; then
        echo "[$(date +%H:%M:%S)] node linked: $online"
        exit 0
    fi
done

echo "[$(date +%H:%M:%S)] node did NOT link within 180s (last: ${online:-none})"
echo "  journalctl --user -u hermes-gateway.service | grep -i hermeslink"
exit 1
