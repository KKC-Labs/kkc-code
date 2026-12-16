if [ -z "${TMUX_PANE:-}" ] && [ -z "${TMUX:-}" ] && [ -n "${WEBTERM_NOTIFY:-}" ]; then
  _cpe_t=/opt/homebrew/bin/tmux; [ -x "$_cpe_t" ] || _cpe_t=tmux
  _cpe_out="$(/usr/bin/python3 -c '
import subprocess, sys, re
pid, t = sys.argv[1], sys.argv[2]
try:
    lp = subprocess.run([t, "-L", "claude-web", "list-panes", "-a", "-F", "#{pane_pid} #{pane_id} #{socket_path},#{pid},#{session_id}"],
                        capture_output=True, text=True, timeout=2).stdout
    M = {}
    for l in lp.splitlines():
        m = re.match(r"^(\d+) (%\d+) (\S+)$", l)
        if m: M[m.group(1)] = (m.group(2), m.group(3).replace("$", ""))
    P = {}
    for l in subprocess.run(["ps", "-axo", "pid=,ppid="], capture_output=True, text=True, timeout=2).stdout.splitlines():
        m = re.match(r"\s*(\d+)\s+(\d+)", l)
        if m: P[m.group(1)] = m.group(2)
    for _ in range(64):
        if pid in M:
            print(M[pid][0] + " " + M[pid][1]); break
        pid = P.get(pid)
        if not pid or pid in ("0", "1"): break
except Exception:
    pass
' "${CPE_START_PID:-$PPID}" "$_cpe_t" 2>/dev/null || true)"
  if [ -n "$_cpe_out" ]; then export TMUX_PANE="${_cpe_out%% *}" TMUX="${_cpe_out#* }"; fi
  unset _cpe_t _cpe_out
fi
true
