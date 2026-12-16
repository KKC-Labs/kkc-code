module.exports = function fillPaneEnv() {
  try {
    if (process.env.TMUX_PANE || process.env.TMUX || !process.env.WEBTERM_NOTIFY) return false;
    const { execSync } = require('child_process'), fs = require('fs');
    let tmux = '/opt/homebrew/bin/tmux'; try { if (!fs.existsSync(tmux)) tmux = 'tmux'; } catch (e) { tmux = 'tmux'; }
    const lp = execSync(tmux + " -L claude-web list-panes -a -F '#{pane_pid} #{pane_id} #{socket_path},#{pid},#{session_id}'",
      { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
    const M = {};
    for (const l of lp.split('\n')) { const m = l.match(/^(\d+) (%\d+) (\S+)$/); if (m) M[m[1]] = [m[2], m[3].replace(/\$/g, '')]; }
    if (!Object.keys(M).length) return false;
    const out = execSync('ps -axo pid=,ppid=', { timeout: 800, stdio: ['ignore', 'pipe', 'ignore'] }).toString();
    const P = {};
    for (const l of out.split('\n')) { const m = l.match(/^\s*(\d+)\s+(\d+)/); if (m) P[m[1]] = m[2]; }
    let pid = String(process.env.CPE_START_PID || process.ppid);
    for (let k = 0; k < 64 && pid && pid !== '0' && pid !== '1'; k++) {
      if (M[pid]) { process.env.TMUX_PANE = M[pid][0]; process.env.TMUX = M[pid][1]; return true; }
      pid = P[pid];
    }
  } catch (e) {}
  return false;
};
