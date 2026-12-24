<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/wordmark-dark.png">
    <img src="docs/assets/wordmark-light.png" alt="KKC CODE" width="340">
  </picture>
</p>

<p align="center"><b>Hand several tasks to Claude Code on your Mac. From your phone, answer only the ones that need you.</b></p>
<p align="center">KKC CODE is a web screen for Claude Code that runs on your own Mac. See all your conversations at a glance, answer questions while you're out,<br>
and keep long work going across compactions and restarts with a work note.</p>

<p align="center">
  <a href="#quick-start">Install</a> · <a href="#how-is-it-different-from-the-claude-apps-remote-control">vs. the Claude app</a> · <a href="#how-you-use-it">How you use it</a> · <a href="#troubleshooting">Troubleshooting</a> · <a href="#security-and-data">Security</a>
  <br><a href="README.md">한국어</a> · <b>English</b>
</p>

<p align="center">
  <img src="docs/assets/demo-phone-en.webp" alt="Phone: picking a cell that waits for you and answering with a choice" width="300"><br>
  <sub>On your phone: pick the cells waiting for you and answer with a tap (cells and chats shown are examples)</sub>
</p>

> No KKC CODE account and no server to rent. Install it on your Mac and use your existing Claude Code login. MIT.
>
> Screens follow your browser language (English or Korean), and the installer follows your Mac's language. A few deeper settings screens are still in Korean.

## Who it's for

- You hit Claude Code's **usage limit mid-task and everything stalls**: continue on another account or hand off to Codex, and see every account's usage at a glance.
- You hand off several tasks and keep opening each one to see **which conversation is waiting for you**.
- You want to **answer Claude Code from your phone** while you're out, so the work doesn't stall.
- You're tired of **explaining a multi-day task from scratch** every time.

## How is it different from the Claude app's Remote Control?

Remote Control in the Claude app and claude.ai/code also lets you continue a Claude Code session on your Mac from your phone. The differences (per the [official docs](https://code.claude.com/docs/en/remote-control), 2026-12-16):

| | KKC CODE | Claude app Remote Control |
|---|---|---|
| Multiple sessions | Many cells on one screen; **see only the ones waiting for you** | One remote session per interactive process (more with server mode) |
| Hitting the usage limit | **Continue on another account or hand off to Codex** (set per cell in advance; the conversation carries on) · every account's usage at a glance | Wait and continue automatically when the limit resets, or add usage credits (same account) |
| Conversation history | Stays on your Mac (parts go to phone notifications and the browser) | Stored on Anthropic servers while connected |
| Supported sign-in | Whatever your Claude Code runs with | Subscription sign-in only (Pro, Max, …); no API keys, Bedrock or gateways |
| What you see | A readable chat view + **the real terminal** (shells or other tools in tmux windows too) | The Claude Code conversation |
| Long work | After compaction or restart, the work note is read back in | Claude Code's built-in compaction summary |
| Files and photos | Open photos, videos and files from your Mac that appear in the chat; attach photos from your phone | Send photos and files from your phone |
| Setup | Install on your Mac; Tailscale for the phone | Nothing to install: the Claude app or a browser |
| Access from outside | Only inside your own Tailscale network | Anywhere (through Anthropic's servers) |

For quick, no-install continuation, use Remote Control. To run many cells at once and keep the history on your Mac, use KKC CODE.

## How you use it

In KKC CODE, each Claude Code workspace is called a **cell**.

1. **Hand over the first task.** After installing, the first cell is already open. Type a task in the input box.
2. **Add more tasks.** Use "＋ New cell" to pick a recent project or your home folder; Claude Code starts there.
3. **Answer from your phone.** In the cell list, tap the cell under "Needs answer", then tap a choice or type a reply.
4. **Continue on the Mac.** Open the same cell to see your answer and what happened next. "Terminal" at the top switches to the real terminal.

When a task finishes, the steps fold into one line so you see the conclusion first. If a reply is hard to follow, "Explain simply" asks for the same thing in plain words.

| Phone · cell list | Phone · answering a choice | Desktop · cell list, chat and cell info |
|---|---|---|
| <img src="docs/assets/phone-list-en.png" width="220" alt="Cell list: needs answer, working, idle"> | <img src="docs/assets/phone-chat-en.png" width="220" alt="Choice card under the chat"> | <img src="docs/assets/desktop-en.png" width="420" alt="Desktop: cell list on the left, chat in the middle, cell info on the right (model, account, context)"> |

<p align="center">
  <img src="docs/assets/demo-desktop-en.webp" alt="Desktop: opening the waiting cell from the list, picking a choice, and the work carrying on" width="720"><br>
  <sub>On the Mac: open the cell under "Needs answer", pick a choice, and the work carries on (cells and chats shown are examples)</sub>
</p>

### How long work carries on

When a conversation gets long, Claude Code summarizes the earlier part (**compaction**), and finished work or next steps can get lost.

- KKC CODE asks Claude Code to keep a **work note** (`WORK_STATUS.md`: done, next, don'ts) in the project folder.
- After a compaction or restart, that note and the git state are put back into the conversation (automatic).
- Before pausing important work, ask: "Write what we've done and what's next into the work note."

<details><summary>What gets installed</summary>

| Included | What it does | When |
|---|---|---|
| Charter (`~/.kkc-code/CLAUDE.md`) | Working rules for every cell (keep the work note; only say "fixed" after checking) | Always |
| Start and compaction briefing hook | Puts the work note and git state back after a compaction or fresh start | Automatic |
| Pre-compaction trace hook | Records git state and recently changed files | Automatic |
| `kkc-checkpoint` and `kkc-reflect` skills | Save "done, next"; sum up lessons when you wrap up | When asked |
| Rulebook (`~/.kkc-code/RULEBOOK.md`) | Real shell and tool pitfalls and how to avoid them; new lessons added after you approve | Always |
| Messages between cells | Pass results or next steps to another cell | When asked |
| Guard hook | Blocks some dangerous commands and edits to sensitive config files | Automatic |
</details>

## Quick start

**First decide where you'll use it.**

| | Mac only | Phone too |
|---|---|---|
| Install on | Your Mac | Your Mac |
| [Tailscale](https://tailscale.com) | Not needed | On the Mac and the phone, same account |
| Address | `http://localhost:9090` | The `https://<your-mac>.ts.net:9443` the installer shows |
| Away from home · notifications | — | Works while the Mac is on · turn notifications on separately |

Requirements: macOS · [Homebrew](https://brew.sh) · Git · [Claude Code](https://docs.claude.com/claude-code). While logged in on this Mac, open the Terminal app and run line by line:

```bash
brew install python@3.12 tmux ttyd node
git clone https://github.com/KKC-Labs/kkc-code.git
cd kkc-code && ./install.sh
```

The installer may ask: whether to turn on the phone address (if Tailscale is there), whether to add one line to your existing `~/.claude/CLAUDE.md` that loads the KKC CODE rules, and for folder access for previews (a window appears on the Mac). Settings are backed up before any change.

### First open

1. At the end, open the **one-time registration link** (`…/#reg=…`) in your browser. It works for 15 minutes; don't share it.
2. Tap "Register passkey" and use Touch ID / Face ID. Afterwards, open the plain address without `#reg=`.
3. Finish the Claude Code login in the first cell. If you see "No conversation yet", press "Terminal" at the top to finish first-run setup.
4. **For the phone**: open `https://<your-mac>.ts.net:9443`, unlock with your passkey and add it to the home screen. Turn on notifications in Settings → Display & notifications → Turn on notifications here.

Try it: ask the first cell "Suggest two names for a to-do app and ask me which one I prefer", then answer from "Needs answer" on your phone.

- **Update**: in the cloned `kkc-code` folder, `git pull && ./install.sh` (settings, history, passkeys and the port are kept; the rulebook and skills you haven't edited are updated, edited ones get the new version as `.new`)
- **Uninstall**: `./install.sh --uninstall` (stops the services and moves the app files aside; added accounts, attachments, passkeys, history and running cells stay in place)

## Troubleshooting

| Symptom | What to do |
|---|---|
| A required program is missing | Run the `brew install …` the installer shows, then install again |
| The port is used by another program | `KKC_PORT=9091 ./install.sh` |
| The page doesn't open | Check "Hub responds" in the installer output and `~/Library/Logs/kkc-code/webhub.log` |
| The registration link expired | On the Mac: `python3 ~/.kkc-code/reg-open.py` |
| No phone address, or adding a phone later | Check Tailscale is connected and HTTPS certificates are enabled in its admin console, then run `./install.sh --readdress`. If the address changes, register your passkey again with the new link the installer shows (the old passkey is moved aside) |
| No phone notifications | Settings → Display & notifications → Notifications on this device, the phone's notification permission, Do Not Disturb |
| File previews don't work | At the Mac: Settings → Preview folder access → Ask again. For files in other folders, tap the path in the chat and KKC CODE offers to add that folder |

## Security and data

- The hub listens only on this Mac (loopback). Phone access is opened only inside your own Tailscale network.
- Sign-in is passkeys only. The first passkey is accepted only through the one-time link shown by the installer.
- Conversations and files stay on your Mac, and KKC CODE sends no usage statistics. Phone notifications do carry the cell name and part of the last reply, and the browser keeps drafts and recently sent messages. Claude Code's own traffic follows Claude Code's settings.
- New cells follow Claude Code's default permission settings; requests that need approval are answered from the hub.
- Where files go: `~/.kkc-code` · `~/Library/Application Support/kkc-code` · `~/Library/Logs/kkc-code` · hooks in `~/.claude/settings.json` (existing entries are kept; ours are only added)

Please report security issues privately as described in [SECURITY.md](SECURITY.md), not in public issues.

## FAQ

<details><summary>Windows or Linux?</summary>

macOS only for now (built around launchd, the Keychain and macOS permission prompts). Phones use the browser, iPhone or Android.
</details>

<details><summary>Codex or other tools?</summary>

Each cell is a tmux window, so the terminal can run anything. The chat view, inbox and notifications are built for Claude Code.
</details>

<details><summary>Can I work in English?</summary>

Yes. The screens follow your browser language (English or Korean; switch in Settings → 언어 · Language). The notes inserted at compaction and restart are in Korean for now, but they tell Claude to reply in the language you write in. Setting a response language in Claude Code's `/config` makes it stick.
</details>

## Contributing

Bugs and ideas go to [Issues](https://github.com/KKC-Labs/kkc-code/issues); fixes as Pull Requests. New here? Telling us where installation got stuck, which screen text is hard to follow, or what breaks in your phone's browser already helps a lot. See [CONTRIBUTING.md](CONTRIBUTING.md).

## License

[MIT](LICENSE) · Copyright (c) 2026 KKC Labs · notices for bundled fonts and libraries in [THIRD-PARTY-NOTICES.md](THIRD-PARTY-NOTICES.md)
