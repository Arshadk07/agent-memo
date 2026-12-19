# Regenerate with:  vhs docs/demo.tape   (run from the repo root, after `pip install -e .`)
# Uses a throwaway HOME with made-up example notes; nothing from your machine is shown.
Output docs/demo.gif

Set Shell "bash"
Set FontSize 14
Set Width 1440
Set Height 330
Set Padding 18
Set TypingSpeed 28ms
Set Theme "Catppuccin Mocha"
Set WindowBar Colorful

Hide
Type `export PATH="$PWD/.venv/bin:$PATH" D=$(mktemp -d) && export HOME=$D CODEX_HOME=$D/.codex MEMO_HOME=$D/.agent-memo && mkdir -p $D/.codex $D/shop-api && printf 'model = "gpt-5.6-luna"\n' > $D/.codex/config.toml && cd $D/shop-api`
Enter
Type `memo add --type decision "Order queue uses Postgres advisory locks" "Redis locks dropped jobs during failover; advisory locks release with the transaction." >/dev/null && memo add --type gotcha "Stripe webhooks can arrive before the order row commits" "Retry the lookup with a 2s backoff instead of returning 404." >/dev/null && memo add --type progress "Refunds: API endpoint done, email template next" "POST /refunds is merged; the customer email template is next." >/dev/null`
Enter
Type "PS1='\[\e[1;35m\]shop-api \$\[\e[0m\] ' && clear"
Enter
Sleep 500ms
Show

Type "# 1. Connect agent-memo to Codex (your config is backed up first)"
Enter
Type "memo setup codex --write"
Sleep 300ms
Enter
Sleep 3s

Hide
Type "clear"
Enter
Show
Type "# 2. Work as usual. Each session's decisions and gotchas are saved automatically:"
Enter
Type "memo recent"
Sleep 300ms
Enter
Sleep 4s

Hide
Type "clear"
Enter
Show
Type "# 3. The next Codex session in this project starts with this context:"
Enter
Type "memo context"
Sleep 300ms
Enter
Sleep 6s

Hide
Type "clear"
Enter
Show
Type "# Search everything, any time:"
Enter
Type "memo search stripe webhook"
Sleep 300ms
Enter
Sleep 4s
