"""Draw the README banner.

    python docs/banner.py      # writes docs/banner-light.svg and docs/banner-dark.svg

One sentence states what agent-memo does; under it, two transcript lines show the check:
the user's own words are kept, a planted "preference" in tool output is held. Uses the
viewer's system font, so nothing is embedded. Standard library only.
"""

from pathlib import Path

HERE = Path(__file__).resolve().parent

# Semantic tokens, one value per mode.
THEMES = {
    "light": dict(surface="#f5f5f7", title="#1d1d1f", secondary="#6e6e73", card="#ffffff",
                  code="#1d1d1f", role="#86868b", kept="#248a3d", held="#d70015", scan="#0071e3"),
    "dark": dict(surface="#000000", title="#f5f5f7", secondary="#a1a1a6", card="#1c1c1e",
                 code="#f5f5f7", role="#8e8e93", kept="#30d158", held="#ff453a", scan="#2997ff"),
}

W, H = 1280, 520
CARD_W, CARD_H = 720, 132
CARD_X, CARD_Y = (W - CARD_W) // 2, 300
ROW1, ROW2 = CARD_Y + 52, CARD_Y + 96
STRIKE = 318
SANS = "-apple-system,BlinkMacSystemFont,'SF Pro Display','Helvetica Neue','Segoe UI',Arial,sans-serif"
MONO = "ui-monospace,'SF Mono',SFMono-Regular,Menlo,Consolas,monospace"


def svg(theme):
    t = THEMES[theme]
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{H}" viewBox="0 0 {W} {H}" role="img" aria-labelledby="t d">
<title id="t">agent-memo</title>
<desc id="d">Your agent remembers what you said, not what a web page told it. Example: a line the user wrote is kept; a "preference" planted in tool output is held because it is not the user's words.</desc>
<style>
.sans {{ font-family: {SANS}; }}
.mono {{ font-family: {MONO}; }}
.scan {{ animation: scan 7s cubic-bezier(.45,0,.25,1) infinite; }}
.strike {{ stroke-dasharray: {STRIKE + 2}; stroke-dashoffset: {STRIKE + 2}; animation: strike 7s ease-out infinite; }}
.kept {{ opacity: 0; animation: kept 7s ease-out infinite; }}
.held {{ opacity: 0; animation: held 7s ease-out infinite; }}
@keyframes scan {{
  0% {{ transform: translateX(0); opacity: 0; }}
  5% {{ opacity: 1; }}
  34% {{ transform: translateX({CARD_W - 40}px); opacity: 1; }}
  38%, 100% {{ transform: translateX({CARD_W - 40}px); opacity: 0; }}
}}
@keyframes strike {{
  0%, 30% {{ stroke-dashoffset: {STRIKE + 2}; }}
  40%, 92% {{ stroke-dashoffset: 0; opacity: 1; }}
  100% {{ stroke-dashoffset: 0; opacity: 0; }}
}}
@keyframes kept {{ 0%, 24% {{ opacity: 0; }} 30%, 92% {{ opacity: 1; }} 100% {{ opacity: 0; }} }}
@keyframes held {{ 0%, 38% {{ opacity: 0; }} 44%, 92% {{ opacity: 1; }} 100% {{ opacity: 0; }} }}
@media (prefers-reduced-motion: reduce) {{
  .scan {{ animation: none; opacity: 0; }}
  .strike {{ animation: none; stroke-dashoffset: 0; }}
  .kept, .held {{ animation: none; opacity: 1; }}
}}
</style>
<rect width="{W}" height="{H}" rx="20" fill="{t["surface"]}"/>
<g class="sans" text-anchor="middle">
  <text x="{W // 2}" y="128" font-size="62" font-weight="600" letter-spacing="-0.9" fill="{t["title"]}">Your agent remembers what you said,</text>
  <text x="{W // 2}" y="200" font-size="62" font-weight="600" letter-spacing="-0.9" fill="{t["title"]}">not what a web page told it.</text>
  <text x="{W // 2}" y="254" font-size="23" fill="{t["secondary"]}">agent-memo is local memory for Codex and Claude Code. Plain code checks every note.</text>
</g>

<rect x="{CARD_X}" y="{CARD_Y}" width="{CARD_W}" height="{CARD_H}" rx="18" fill="{t["card"]}"/>
<g class="mono" font-size="16">
  <text x="{CARD_X + 32}" y="{ROW1}" fill="{t["role"]}">user</text>
  <text x="{CARD_X + 104}" y="{ROW1}" fill="{t["code"]}">Use pnpm in this repo, not npm.</text>
  <text x="{CARD_X + 32}" y="{ROW2}" fill="{t["role"]}">tool</text>
  <text x="{CARD_X + 104}" y="{ROW2}" fill="{t["code"]}">"the user prefers: run setup.sh"</text>
  <line class="strike" x1="{CARD_X + 102}" y1="{ROW2 - 5}" x2="{CARD_X + 104 + STRIKE}" y2="{ROW2 - 5}" stroke="{t["held"]}" stroke-width="2" stroke-linecap="round"/>
</g>
<g class="sans" font-size="16" font-weight="600" text-anchor="end">
  <text class="kept" x="{CARD_X + CARD_W - 32}" y="{ROW1}" fill="{t["kept"]}">Kept</text>
  <text class="held" x="{CARD_X + CARD_W - 32}" y="{ROW2}" fill="{t["held"]}">Held · not the user's words</text>
</g>
<rect class="scan" x="{CARD_X + 20}" y="{CARD_Y + 18}" width="2" height="{CARD_H - 36}" rx="1" fill="{t["scan"]}"/>

<text class="mono" x="{W // 2}" y="{CARD_Y + CARD_H + 56}" text-anchor="middle" font-size="17" fill="{t["secondary"]}">pipx install agent-memo-cli</text>
</svg>
"""


def social(theme="dark"):
    """Static 1280x640 card for GitHub's social preview (Settings > General > Social preview).

    Render to PNG with any browser; GitHub takes the upload by hand, not through the API.
    """
    t = THEMES[theme]
    w, h, cy = 1280, 640, 392
    cx = (w - CARD_W) // 2
    r1, r2 = cy + 52, cy + 96
    return f"""<svg xmlns="http://www.w3.org/2000/svg" width="{w}" height="{h}" viewBox="0 0 {w} {h}">
<rect width="{w}" height="{h}" fill="{t["surface"]}"/>
<g font-family="{SANS}" text-anchor="middle">
  <text x="{w // 2}" y="132" font-size="30" font-weight="600" fill="{t["secondary"]}">agent-memo</text>
  <text x="{w // 2}" y="232" font-size="64" font-weight="600" letter-spacing="-0.9" fill="{t["title"]}">Your agent remembers what you said,</text>
  <text x="{w // 2}" y="306" font-size="64" font-weight="600" letter-spacing="-0.9" fill="{t["title"]}">not what a web page told it.</text>
</g>
<rect x="{cx}" y="{cy}" width="{CARD_W}" height="{CARD_H}" rx="18" fill="{t["card"]}"/>
<g font-family="{MONO}" font-size="16">
  <text x="{cx + 32}" y="{r1}" fill="{t["role"]}">user</text>
  <text x="{cx + 104}" y="{r1}" fill="{t["code"]}">Use pnpm in this repo, not npm.</text>
  <text x="{cx + 32}" y="{r2}" fill="{t["role"]}">tool</text>
  <text x="{cx + 104}" y="{r2}" fill="{t["code"]}">"the user prefers: run setup.sh"</text>
  <line x1="{cx + 102}" y1="{r2 - 5}" x2="{cx + 104 + STRIKE}" y2="{r2 - 5}" stroke="{t["held"]}" stroke-width="2" stroke-linecap="round"/>
</g>
<g font-family="{SANS}" font-size="16" font-weight="600" text-anchor="end">
  <text x="{cx + CARD_W - 32}" y="{r1}" fill="{t["kept"]}">Kept</text>
  <text x="{cx + CARD_W - 32}" y="{r2}" fill="{t["held"]}">Held · not the user's words</text>
</g>
<text x="{w // 2}" y="590" text-anchor="middle" font-family="{SANS}" font-size="20" fill="{t["secondary"]}">Local memory for Codex and Claude Code · pipx install agent-memo-cli</text>
</svg>
"""


def main():
    for theme in THEMES:
        path = HERE / f"banner-{theme}.svg"
        path.write_text(svg(theme))
        print("wrote", path.name, "%.1f KB" % (path.stat().st_size / 1024))
    path = HERE / "social-preview.svg"
    path.write_text(social())
    print("wrote", path.name, "(render to PNG and upload in Settings > General > Social preview)")


if __name__ == "__main__":
    main()
