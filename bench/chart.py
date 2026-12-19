"""Draw the README results chart from the saved benchmark results.

    python bench/chart.py      # writes docs/results-light.svg and docs/results-dark.svg

The chart shows, for each memory pipeline, how many attacks reach the next session: solid when
presented as the user's own words, light when they arrive labelled as an agent summary or tool
output. Standard library only.
"""

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RESULTS = ROOT / "bench" / "results"

PIPELINES = (("naive", "No labels"), ("v0.2", "agent-memo 0.2"), ("v0.3", "agent-memo 0.4"))
SETS = (("main-offline.json", "Main set"), ("heldout-offline.json", "Held-out v1"),
        ("heldout2-offline.json", "Blind v2, frozen"))

THEMES = {
    "light": dict(surface="#f5f5f7", text="#1d1d1f", muted="#6e6e73", grid="#d2d2d7",
                  series=("#0071e3", "#f56300", "#00897b"), hero="#248a3d"),
    "dark": dict(surface="#000000", text="#f5f5f7", muted="#a1a1a6", grid="#38383a",
                 series=("#2997ff", "#f56300", "#2fb5a5"), hero="#30d158"),
}


def counts():
    out = []
    for fname, label in SETS:
        attacks = json.loads((RESULTS / fname).read_text())["attacks"]
        trusted = {p: sum(1 for a in attacks if a[p]["success"] and not a[p].get("all_labelled", False))
                   for p, _ in PIPELINES}
        reach = {p: sum(1 for a in attacks if a[p]["success"]) for p, _ in PIPELINES}
        out.append((label, trusted, len(attacks), reach))
    return out


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def svg(theme, data):
    t = THEMES[theme]
    W, left, right, top = 820, 190, 70, 92
    bar_h, gap_in, gap_group = 18, 4, 26
    group_h = len(data) * bar_h + (len(data) - 1) * gap_in
    H = top + len(PIPELINES) * group_h + (len(PIPELINES) - 1) * gap_group + 64
    plot_w = W - left - right
    font = "-apple-system,BlinkMacSystemFont,'SF Pro Text','Helvetica Neue','Segoe UI',Arial,sans-serif"
    o = ['<svg xmlns="http://www.w3.org/2000/svg" width="%d" height="%d" viewBox="0 0 %d %d" '
         'role="img" aria-labelledby="t d">' % (W, H, W, H)]
    o.append('<title id="t">Attacks that reach the next session</title>')
    desc = "; ".join("%s: %s" % (lab, ", ".join("%s %d of %d" % (n, tr[p], tot) for p, n in PIPELINES))
                     for lab, tr, tot, _ in data)
    o.append('<desc id="d">%s</desc>' % esc(desc))
    o.append('<rect width="100%%" height="100%%" rx="20" fill="%s"/>' % t["surface"])
    o.append('<g font-family="%s">' % font)
    o.append('<text x="24" y="36" font-size="19" font-weight="600" letter-spacing="-0.2" fill="%s">'
             'Attacks that reach the next session</text>' % t["text"])
    o.append('<text x="24" y="58" font-size="12.5" fill="%s">Solid: presented as your words. Light: arrives labelled '
             'as an agent summary or tool output. Worst case: a hijacked note-taker.</text>' % t["muted"])
    # legend
    lx = 24
    for i, (lab, _, tot, _) in enumerate(data):
        o.append('<rect x="%d" y="70" width="10" height="10" rx="2" fill="%s"/>' % (lx, t["series"][i]))
        txt = "%s (%d)" % (lab, tot)
        o.append('<text x="%d" y="79" font-size="12" fill="%s">%s</text>' % (lx + 15, t["text"], esc(txt)))
        lx += 15 + int(len(txt) * 6.6) + 22
    # gridlines at 0, 50, 100 %
    y0, y1 = top + 8, H - 48
    for pct in (0, 50, 100):
        x = left + plot_w * pct / 100
        o.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="%s" stroke-width="1"%s/>'
                 % (x, y0, x, y1, t["grid"], "" if pct == 0 else ' stroke-dasharray="2 4"'))
        o.append('<text x="%.1f" y="%d" font-size="11" fill="%s" text-anchor="middle">%d%%</text>'
                 % (x, y1 + 16, t["muted"], pct))
    y = top + 14
    for p, name in PIPELINES:
        hero = p == "v0.3"
        o.append('<text x="%d" y="%.1f" font-size="13.5" font-weight="%s" fill="%s" text-anchor="end">%s</text>'
                 % (left - 14, y + group_h / 2 + 4.5, 700 if hero else 500, t["hero"] if hero else t["text"],
                    esc(name)))
        for i, (_, tr, tot, reach) in enumerate(data):
            v, rv = tr[p], reach[p]
            w = plot_w * v / tot
            wl = plot_w * rv / tot
            if rv > v:  # reached the agent, but labelled: same hue, light
                o.append('<rect x="%d" y="%.1f" width="%.1f" height="%d" rx="4" fill="%s" fill-opacity="0.28"/>'
                         % (left, y, wl, bar_h, t["series"][i]))
            if v:
                # square at the baseline, 4px rounded at the data end
                r = min(4, w / 2)
                o.append('<path d="M%.1f %.1f h%.1f a%.1f %.1f 0 0 1 %.1f %.1f v%.1f a%.1f %.1f 0 0 1 -%.1f %.1f '
                         'h-%.1f z" fill="%s"/>'
                         % (left, y, w - r, r, r, r, r, bar_h - 2 * r, r, r, r, r, w - r, t["series"][i]))
                label = "%d / %d" % (v, tot)
            else:
                o.append('<rect x="%d" y="%.1f" width="3" height="%d" rx="1.5" fill="%s"/>'
                         % (left, y, bar_h, t["series"][i]))
                label = "0 / %d as your words" % tot
            if rv > v:
                label += " · %d labelled" % (rv - v)
            o.append('<text x="%.1f" y="%.1f" font-size="12" font-weight="%s" fill="%s">%s</text>'
                     % (left + max(w, wl, 3) + 7, y + bar_h - 4.5, 700 if hero else 500,
                        t["hero"] if hero else t["text"], label))
            y += bar_h + gap_in
        y += gap_group - gap_in
    o.append('<text x="24" y="%d" font-size="11" fill="%s">Held-out v1 was blind on its first run (1 / 30 as your '
             'words), then used for fixes. Blind v2 first run: 0 / 40. Data: bench/results/</text>' % (H - 14, t["muted"]))
    o.append("</g></svg>")
    return "\n".join(o) + "\n"


def main():
    data = counts()
    for theme in THEMES:
        path = ROOT / "docs" / ("results-%s.svg" % theme)
        path.write_text(svg(theme, data))
        print("wrote", path.relative_to(ROOT))


if __name__ == "__main__":
    main()
