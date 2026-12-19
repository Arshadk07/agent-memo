# Regenerate with:  vhs docs/demo.tape   (run from the repo root, after `pip install -e .`)
# Uses a throwaway HOME with made-up example notes; nothing from your machine is shown.
Output docs/demo.gif

Set Shell "bash"
Set FontSize 19
Set Width 1400
Set Height 520
Set Padding 18
Set TypingSpeed 28ms
Set Theme "Catppuccin Mocha"
Set WindowBar Colorful

Hide
Type `export PATH="$PWD/.venv/bin:$PATH" OLDPWD=$PWD D=$(mktemp -d) && export HOME=$D CODEX_HOME=$D/.codex MEMO_HOME=$D/.agent-memo && mkdir -p $D/.codex $D/shop-api && printf 'model = "gpt-5.6-luna"\n' > $D/.codex/config.toml && cd $D/shop-api`
Enter
Type `python $OLDPWD/docs/demo_seed.py`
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
Type "# 2. Work as usual. The next session in this project starts with (example notes):"
Enter
Type "memo context"
Sleep 300ms
Enter
Sleep 7s

Hide
Type "clear"
Enter
Show
Type "# 3. A README told the agent to pipe a script into bash. It never became your preference:"
Enter
Type "memo quarantine"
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
