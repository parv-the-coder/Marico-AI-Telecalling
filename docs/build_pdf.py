"""Markdown -> styled HTML (pandoc) -> PDF (headless Chrome), rendering mermaid diagrams."""
import html, re, subprocess, sys, tempfile, pathlib

src, out = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
title = sys.argv[3] if len(sys.argv) > 3 else src.stem
body = subprocess.run(["pandoc", str(src), "-f", "gfm", "-t", "html5"],
                      capture_output=True, text=True, check=True).stdout
# pandoc: <pre class="mermaid"><code>...</code></pre>  ->  <pre class="mermaid">source</pre>
body = re.sub(r'<pre class="mermaid"><code>(.*?)</code></pre>',
              lambda m: '<pre class="mermaid">' + m.group(1) + "</pre>", body, flags=re.S)
css = """
@page { size: A4; margin: 16mm 15mm 18mm 15mm; }
body { font-family: "Inter", "Segoe UI", "Noto Sans", "Noto Sans Devanagari", "Noto Sans Tamil",
       Arial, sans-serif; font-size: 10.2pt; line-height: 1.45; color: #1d2733; }
h1 { font-size: 20pt; color: #0f2d52; margin: 0 0 6pt; }
h2 { font-size: 14.5pt; color: #0f2d52; border-bottom: 1.5px solid #2370cd; padding-bottom: 3pt;
     margin-top: 18pt; break-after: avoid; }
h3 { font-size: 11.5pt; color: #1a4f8f; margin-top: 12pt; break-after: avoid; }
table { border-collapse: collapse; width: 100%; margin: 6pt 0 10pt; font-size: 9pt;
        break-inside: auto; }
th { background: #eaf1fb; text-align: left; }
th, td { border: 1px solid #c9d6e6; padding: 4pt 5pt; vertical-align: top; }
tr { break-inside: avoid; }
code { font-family: "JetBrains Mono", Consolas, monospace; font-size: 8.8pt; background: #f3f5f8;
       padding: 0 2px; border-radius: 3px; }
pre { background: #f3f5f8; padding: 7pt 9pt; border-radius: 4px; font-size: 8.6pt;
      white-space: pre-wrap; break-inside: avoid; }
pre.mermaid { background: none; text-align: center; padding: 0; margin: 8pt 0 12pt; }
pre.mermaid svg { max-height: 135mm; max-width: 100%; height: auto; }
p:has(+ pre.mermaid) { break-after: avoid; }
blockquote { border-left: 3px solid #2370cd; margin: 8pt 0; padding: 2pt 10pt; color: #34465c;
             background: #f6f9fd; }
hr { border: none; border-top: 1px solid #d5dde8; margin: 14pt 0; }
a { color: #1a5fb4; text-decoration: none; }
"""
doc = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>{css}</style></head><body>{body}
<script src="https://cdn.jsdelivr.net/npm/mermaid@11/dist/mermaid.min.js"></script>
<script>mermaid.initialize({{startOnLoad: false, theme: "neutral",
  flowchart: {{htmlLabels: true, useMaxWidth: true, nodeSpacing: 22, rankSpacing: 30}}}});
mermaid.run({{querySelector: "pre.mermaid"}}).then(() => document.title += " ");</script>
</body></html>"""
tmp = pathlib.Path(tempfile.mkdtemp()) / "doc.html"
tmp.write_text(doc, encoding="utf-8")
subprocess.run(["google-chrome", "--headless=new", "--disable-gpu", "--no-sandbox",
                "--no-pdf-header-footer", "--virtual-time-budget=15000",
                f"--print-to-pdf={out}", tmp.as_uri()], check=True,
               capture_output=True)
print("wrote", out, out.stat().st_size, "bytes; html:", tmp)
