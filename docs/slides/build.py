"""Build the slide decks into docs/<name>.html and docs/<name>.pdf.

    python3 docs/slides/build.py           # build every deck
    python3 docs/slides/build.py --check   # also report anything outside the slide margins

Decks (see DECKS below):
    solution-presentation   5 slides: architecture, technology stack, key integrations
    scalability-approach    3 slides: pilot to 5 lakh retailers, geographies and languages
    slides                  the full 19-slide deck (order from deck.json)

Sources: deck.json (order and title), deck.css (shared styles), slides/<id>.html (one
<section> per slide, speaker notes in <aside>), fonts/ (Inter and Plus Jakarta Sans,
SIL Open Font License, embedded so the HTML file works offline). Needs google-chrome.
"""
import base64, json, pathlib, re, subprocess, sys, tempfile

HERE = pathlib.Path(__file__).resolve().parent
DOCS = HERE.parent


def font_css() -> str:
    css = (HERE / "fonts" / "fonts.css").read_text()
    def inline(m):
        data = base64.b64encode((HERE / "fonts" / m.group(1)).read_bytes()).decode()
        return f"url(data:font/woff2;base64,{data})"
    return re.sub(r"url\(([\w.-]+\.woff2)\)", inline, css)


VIEWER_CSS = """
@page { size: 1920px 1080px; margin: 0; }
html, body { margin: 0; height: 100%; }
body { background: #CBD5E1; overflow: hidden; font-family: 'Inter', Arial, sans-serif; }
#stage { position: fixed; inset: 0; }
#stage > section { position: absolute; left: 50%; top: 50%; width: 1920px; height: 1080px;
  transform-origin: center center; display: none; overflow: hidden;
  box-shadow: 0 20px 60px rgba(15, 23, 42, 0.25); }
#stage > section.active { display: flex; }
section aside { display: none; }
#bar { position: fixed; left: 50%; bottom: 14px; transform: translateX(-50%); display: flex; gap: 6px;
  align-items: center; background: rgba(15, 23, 42, 0.82); color: #F8FAFC; border-radius: 999px;
  padding: 6px 10px; font-size: 14px; z-index: 10; opacity: 0.25; transition: opacity 0.2s; }
#bar:hover, body.show-bar #bar { opacity: 1; }
#bar button { background: none; border: 0; color: inherit; font: inherit; cursor: pointer;
  padding: 6px 10px; border-radius: 999px; }
#bar button:hover { background: rgba(248, 250, 252, 0.15); }
#count { min-width: 64px; text-align: center; font-variant-numeric: tabular-nums; }
#notes { position: fixed; left: 0; right: 0; bottom: 0; max-height: 30vh; overflow: auto; display: none;
  background: #0F172A; color: #E2E8F0; font-size: 18px; line-height: 1.5; padding: 18px 28px 64px; z-index: 9; }
body.notes #notes { display: block; }
body.check { overflow: visible; background: #fff; }
body.check #stage { position: static; }
body.check #stage > section { position: relative; left: 0; top: 0; display: flex; transform: none !important; box-shadow: none; }
body.check #bar { display: none; }
body.check * { animation: none !important; }
@media print {
  html, body { height: auto; overflow: visible; background: #fff; }
  #stage { position: static; }
  #stage > section { position: relative; left: 0; top: 0; display: flex !important; transform: none !important;
    box-shadow: none; break-after: page; page-break-after: always; }
  #bar, #notes { display: none !important; }
  * { animation: none !important; -webkit-print-color-adjust: exact; print-color-adjust: exact; }
}
"""

VIEWER_JS = """
(function () {
  const slides = Array.from(document.querySelectorAll('#stage > section'));
  const count = document.getElementById('count');
  const notes = document.getElementById('notes');
  let i = 0;
  function fit() {
    const s = Math.min(window.innerWidth / 1920, window.innerHeight / 1080) * 0.96;
    slides.forEach(el => el.style.transform = 'translate(-50%, -50%) scale(' + s + ')');
  }
  function show(n) {
    i = Math.max(0, Math.min(slides.length - 1, n));
    slides.forEach((el, k) => el.classList.toggle('active', k === i));
    count.textContent = (i + 1) + ' / ' + slides.length;
    const aside = slides[i].querySelector('aside');
    notes.textContent = aside ? aside.textContent : 'No speaker notes.';
    if (location.hash !== '#' + (i + 1)) history.replaceState(null, '', '#' + (i + 1));
  }
  document.getElementById('prev').onclick = () => show(i - 1);
  document.getElementById('next').onclick = () => show(i + 1);
  document.getElementById('note-btn').onclick = () => document.body.classList.toggle('notes');
  document.getElementById('full-btn').onclick = () => document.fullscreenElement ? document.exitFullscreen() : document.documentElement.requestFullscreen();
  document.getElementById('print-btn').onclick = () => window.print();
  document.addEventListener('keydown', e => {
    if (['ArrowRight', 'PageDown', ' ', 'Enter'].includes(e.key)) { e.preventDefault(); show(i + 1); }
    else if (['ArrowLeft', 'PageUp', 'Backspace'].includes(e.key)) { e.preventDefault(); show(i - 1); }
    else if (e.key === 'Home') show(0);
    else if (e.key === 'End') show(slides.length - 1);
    else if (e.key === 'n' || e.key === 'N') document.body.classList.toggle('notes');
    else if (e.key === 'f' || e.key === 'F') document.getElementById('full-btn').click();
  });
  document.getElementById('stage').addEventListener('click', e => {
    if (e.target.closest('a')) return;
    show(e.clientX > window.innerWidth / 3 ? i + 1 : i - 1);
  });
  window.addEventListener('resize', fit);
  window.addEventListener('hashchange', () => show(parseInt(location.hash.slice(1), 10) - 1 || 0));
  if (location.search.includes('check')) {
    document.body.classList.add('check');
    document.fonts.ready.then(() => {
      const out = [];
      slides.forEach((s, k) => {
        const box = s.getBoundingClientRect();
        s.querySelectorAll('*').forEach(el => {
          if (el.closest('aside') || el.closest('.foot') || el.closest('svg') && el.tagName !== 'svg') return;
          const r = el.getBoundingClientRect();
          if (!r.width && !r.height) return;
          const bottom = r.bottom - box.top, right = r.right - box.left;
          if (bottom > 953 || right > 1793 || r.left - box.left < 127 || r.top - box.top < 0)
            out.push(s.id + ': <' + el.tagName.toLowerCase() + ' class="' + (el.getAttribute('class') || '') + '"> bottom ' + Math.round(bottom) + ', right ' + Math.round(right));
        });
      });
      const pre = document.createElement('pre'); pre.id = 'check-result';
      pre.textContent = out.length ? out.join('\\n') : 'ALL SLIDES INSIDE MARGINS';
      document.body.appendChild(pre);
    });
    return;
  }
  fit();
  show((parseInt(location.hash.slice(1), 10) || 1) - 1);
})();
"""


AUTHOR = "Shah Parv"
DECKS = [
    {"name": "solution-presentation", "label": "Solution presentation",
     "title": "AI Telecalling Agent for General Trade – Solution Presentation – Shah Parv",
     "order": ["sp-overview", "sp-architecture", "sp-stack", "sp-integrations", "sp-logic"], "footer": True},
    {"name": "scalability-approach", "label": "Scalability approach",
     "title": "AI Telecalling Agent for General Trade – Scalability Approach – Shah Parv",
     "order": ["sc-phases", "sc-platform", "sc-languages"], "footer": True},
    {"name": "slides", "label": "Full deck",
     "title": "AI Telecalling Agent for General Trade – Shah Parv", "order": None, "footer": False},
]


def build_html(deck: dict) -> str:
    order = deck["order"] or json.loads((HERE / "deck.json").read_text())["order"]
    css = (HERE / "deck.css").read_text()
    parts = []
    for k, sid in enumerate(order, 1):
        html = (HERE / "slides" / f"{sid}.html").read_text().rstrip()
        if deck["footer"]:
            foot = (f'<div class="foot"><span><b>{AUTHOR}</b> · AI telecalling agent for General Trade</span>'
                    f'<span>{deck["label"]} · {k} / {len(order)}</span></div>\n')
            html = html[: html.rindex("</section>")] + foot + "</section>"
        parts.append(html)
    slides = "\n".join(parts)
    title = deck["title"]
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<style>{font_css()}</style>
<style>{css}</style>
<style>{VIEWER_CSS}</style>
</head><body>
<div id="stage">
{slides}
</div>
<div id="notes"></div>
<div id="bar" title="Arrow keys to move, N for notes, F for full screen">
<button id="prev" aria-label="Previous slide">&#8592;</button><span id="count"></span>
<button id="next" aria-label="Next slide">&#8594;</button>
<button id="note-btn">Notes</button><button id="full-btn">Full screen</button><button id="print-btn">Print / PDF</button>
</div>
<script>{VIEWER_JS}</script>
</body></html>
"""


def chrome(*args):
    return subprocess.run(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox", *args],
                          check=True, capture_output=True, text=True)


def main():
    for deck in DECKS:
        html_path = DOCS / f"{deck['name']}.html"
        pdf_path = DOCS / f"{deck['name']}.pdf"
        html_path.write_text(build_html(deck))
        chrome("--no-pdf-header-footer", "--virtual-time-budget=10000", f"--print-to-pdf={pdf_path}", html_path.as_uri())
        print(f"wrote {html_path.name} and {pdf_path.name}")
        if "--check" in sys.argv:
            dom = chrome("--window-size=1920,1080", "--virtual-time-budget=10000", "--dump-dom",
                         html_path.as_uri() + "?check").stdout
            m = re.search(r'<pre id="check-result">(.*?)</pre>', dom, re.S)
            print("  ", m.group(1) if m else "check did not run")


if __name__ == "__main__":
    main()
