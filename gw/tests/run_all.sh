#!/usr/bin/env bash
# Every gateway/plugin test, with the interpreter each one actually needs.
#
# Two interpreters on purpose:
#   * gateway protocol tests talk to the live gateway over HTTP/WS — the project venv
#     (aiohttp, asyncpg) is enough;
#   * e2e_test imports the shipped plugin, which imports Hermes' own modules, so it must run
#     under the hermes-agent venv (that is why `.venv/bin/python e2e_test.py` dies on
#     `ModuleNotFoundError: ruamel`).
#
#   gw/tests/run_all.sh            # all of them
#   gw/tests/run_all.sh replay_batch_test   # just the named ones
set -uo pipefail

cd "$(dirname "$0")/../.." || exit 1
PY_PROJ=./.venv/bin/python

# The hermes runtime is generation-managed (PM): the selected venv moves whenever
# `hermes update` rebuilds it, and the legacy checkout `venv/` is stale — running a
# plugin test under a non-selected interpreter makes hermes_cli re-exec the script
# under the store interpreter, which has no site-packages (ModuleNotFoundError:
# aiohttp). Resolve the SELECTED venv the same way the launcher does, and keep the
# lazy-install re-exec off for the duration (tests install nothing).
_hermes_runtime_python() {
  local root=/home/user/.hermes/hermes-agent store v
  for store in /home/user/.hermes/tools/python-*/bin/python3; do
    [ -x "$store" ] || continue
    v=$("$store" -I -c "
import sys, pathlib, os
sys.path.insert(0, '$root')
from pm.environments import selected_venv
p = os.path.join(str(selected_venv(pathlib.Path('$root'))), 'bin', 'python')
print(p if os.path.exists(p) else '')" 2>/dev/null | tail -1)
    if [ -n "$v" ] && [ -x "$v" ]; then echo "$v"; return; fi
  done
  echo "$root/venv/bin/python"
}
PY_HERMES=$(_hermes_runtime_python)
export HERMES_DISABLE_LAZY_INSTALLS=1

tests=("$@")
if [ ${#tests[@]} -eq 0 ]; then
  tests=(e2e_test app_ws_test app_socket_supersede_test card_flow_test history_paging_test typing_relay_test model_badge_relay_test cert_pins_test replay_batch_test \
         decision_producer_live_test \
         client_at_test approval_resolve_test convergence_test node_media_upload_test \
         node_attachment_test plugin_send_document_test plugin_send_video_test conversation_delete_test \
         message_delete_test markdown_render_test share_render_test handoff_state_test \
         stream_broadcast_test stream_buffer_test stream_guard_test media_orphan_janitor_test)
fi

fail=0
for name in "${tests[@]}"; do
  case "$name" in
    *e2e_test*|*plugin_send_document_test*|*stream_buffer_test*|*stream_guard_test*) interp="$PY_HERMES" ;;
    *)          interp="$PY_PROJ" ;;
  esac
  out=$("$interp" "gw/tests/${name%.py}.py" 2>&1)
  rc=$?
  pass=$(printf '%s\n' "$out" | grep -c '^PASS')
  bad=$(printf '%s\n' "$out" | grep -c '^FAIL')
  printf '%-24s rc=%s pass=%s fail=%s  %s\n' "$name" "$rc" "$pass" "$bad" \
    "$(printf '%s\n' "$out" | tail -1 | cut -c1-60)"
  if [ "$rc" -ne 0 ]; then
    fail=1
    printf '%s\n' "$out" | tail -15 | sed 's/^/    /'
  fi
done

if [ "$fail" -eq 0 ]; then
  echo "ALL GATEWAY TESTS OK"
else
  echo "SOME GATEWAY TESTS FAILED"
fi
exit "$fail"
