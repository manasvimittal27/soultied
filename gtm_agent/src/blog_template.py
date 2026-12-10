"""Render an article dict into a Soultied-branded HTML blog page.

Brand tokens (colors, Pixelify Sans, the chunky 3px pixel borders/buttons) are pulled
verbatim from soultied.app's live CSS via src.soultied_facts.BRAND, so pages match the real
UI: dark backdrop, cream pixel-bordered card, ink text, terracotta links, uppercase eyebrow.

The most relevant Soultied feature is BACKLINKED and VISIBLE two ways: inline (the first
mention becomes a terracotta link) and as a chunky pixel-button CTA after the intro.
"""
from __future__ import annotations

import html
import re

from .soultied_facts import BRAND, SITE

V = BRAND["vars"]


def esc(s: str) -> str:
    return html.escape(s or "", quote=False)


def _css() -> str:
    rootvars = "\n".join(f"      {k}: {v};" for k, v in V.items())
    return f"""
    @font-face {{
      font-family: "Pixelify Sans";
      src: url("{BRAND['font_ttf']}") format("truetype");
      font-weight: 400 700; font-display: swap;
    }}
    :root {{
{rootvars}
    }}
    * {{ box-sizing: border-box; }}
    html, body {{ margin: 0; }}
    body {{
      background: {BRAND['page_bg']};
      color: {BRAND['body_color']};
      font-family: {BRAND['font_stack']};
      font-size: {BRAND['body_size']}; line-height: {BRAND['body_lh']};
      -webkit-font-smoothing: none; padding: 40px 16px;
    }}
    .wrap {{ max-width: 760px; margin: 0 auto; }}
    .card {{
      background: var(--paper); color: var(--ink);
      box-shadow: {BRAND['pixel_shadow']};
      padding: 40px 36px 32px; border-radius: 0;
    }}
    .eyebrow {{
      text-transform: uppercase; letter-spacing: 2.16px; font-size: 13.5px;
      font-weight: 600; color: var(--terracotta-d); margin: 0 0 10px;
    }}
    h1 {{ font-size: 40px; font-weight: 700; color: var(--ink-soft); line-height: 1.05;
         margin: 0 0 14px; }}
    h2 {{ font-size: 25px; font-weight: 700; color: var(--ink-soft); margin: 30px 0 8px; }}
    p {{ margin: 0 0 14px; color: var(--muted); }}
    .card > p, .answer p {{ color: var(--ink); }}
    a {{ color: var(--terracotta); font-weight: 600; text-decoration: underline;
        text-underline-offset: 2px; }}
    a:hover {{ color: var(--terracotta-d); }}
    .meta {{ color: var(--muted); font-size: 15px; margin: 0 0 24px; }}
    .answer {{
      background: var(--paper-hi); box-shadow: {BRAND['pixel_shadow']};
      padding: 18px 20px; margin: 4px 0 8px;
    }}
    .answer p {{ margin: 0; font-size: 19px; }}
    .cta-row {{ margin: 20px 0 8px; }}
    .cta {{
      display: inline-block; background: var(--paper); color: var(--ink-soft) !important;
      font-weight: 600; text-decoration: none !important; padding: 11px 18px; margin: 4px 0;
      box-shadow: {BRAND['button_shadow']};
    }}
    .cta:hover {{ transform: translateY(-1px); }}
    .cta-inline {{ background: var(--butter); color: var(--ink) !important; font-weight: 700; }}
    section {{ margin: 0 0 6px; }}
    table {{ border-collapse: separate; border-spacing: 0; width: 100%; margin: 14px 0 20px;
            box-shadow: {BRAND['pixel_shadow']}; background: var(--paper-hi); }}
    th, td {{ padding: 9px 12px; text-align: left; font-size: 16px;
             border-bottom: var(--px) solid var(--paper-shade);
             border-right: var(--px) solid var(--paper-shade); color: var(--ink); }}
    th {{ background: var(--paper-2); font-weight: 700; }}
    tr td:last-child, tr th:last-child {{ border-right: 0; }}
    .faq {{ margin-top: 10px; }}
    .faq details {{ background: var(--paper-hi); box-shadow: {BRAND['pixel_shadow']};
                   padding: 12px 16px; margin: 0 0 10px; }}
    .faq summary {{ font-weight: 700; color: var(--ink-soft); cursor: pointer; }}
    .faq p {{ margin: 8px 0 0; color: var(--ink); }}
    footer {{ text-align: center; color: var(--paper-shade); font-size: 14px;
             margin: 26px 0 0; }}
    footer a {{ color: var(--butter); }}
    .brandmark {{ color: var(--paper); font-weight: 700; }}
    """


_SOULTIED = re.compile(r"Soultied Plus|Soultied", re.I)


def _linkify_first(body_html: str, url: str, done: list) -> str:
    """Turn the first 'Soultied'(+Plus) mention in a section into a visible link, once."""
    if done:
        return body_html
    m = _SOULTIED.search(body_html)
    if not m:
        return body_html
    done.append(True)
    s, e = m.span()
    return (body_html[:s] + f'<a href="{url}">{body_html[s:e]}</a>' + body_html[e:])


def render(article: dict, primary_url: str, primary_anchor: str) -> str:
    title = esc(article.get("title", "Untitled"))
    meta = esc(article.get("meta_description", ""))
    answer = esc(article.get("answer", ""))
    eyebrow = esc(article.get("type", "guide").replace("_", " ") + " · Soultied")

    linked = []        # ensure exactly one inline backlink appears
    body_parts: list[str] = []

    # intro answer + CTA button (always visible)
    body_parts.append(f'<div class="answer"><p>{answer}</p></div>')
    body_parts.append(f'<div class="cta-row"><a class="cta" href="{primary_url}">'
                      f'{esc(primary_anchor)} →</a></div>')

    # comparison table (optional)
    tbl = article.get("table")
    if tbl and tbl.get("columns") and tbl.get("rows"):
        head = "".join(f"<th>{esc(str(c))}</th>" for c in tbl["columns"])
        body = ""
        for row in tbl["rows"]:
            body += "<tr>" + "".join(f"<td>{esc(str(c))}</td>" for c in row) + "</tr>"
        body_parts.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")

    # sections
    for sec in article.get("sections", []):
        h = esc(sec.get("heading", ""))
        paras = [p for p in re.split(r"\n{2,}", sec.get("body", "").strip()) if p.strip()]
        sec_html = f"<section><h2>{h}</h2>"
        for para in paras:
            ptxt = _linkify_first(esc(para), primary_url, linked)
            sec_html += f"<p>{ptxt}</p>"
        # contextual CTA — an actionable, UTM-tagged pixel-button where this section
        # recommends doing something on Soultied
        cta = sec.get("cta")
        if isinstance(cta, dict) and cta.get("url") and cta.get("label"):
            sec_html += (f'<div class="cta-row"><a class="cta cta-inline" '
                         f'href="{cta["url"]}">{esc(cta["label"])} →</a></div>')
            linked.append(True)   # an on-brand action link landed in-body
        sec_html += "</section>"
        body_parts.append(sec_html)

    # if no inline link landed in any section, add a closing line that carries it
    if not linked:
        body_parts.append(f'<p>Want the one-room version? <a href="{primary_url}">'
                          f'{esc(primary_anchor)}</a>.</p>')

    # FAQ
    faq = article.get("faq", [])
    if faq:
        faq_html = '<section><h2>FAQ</h2><div class="faq">'
        for item in faq:
            faq_html += (f'<details><summary>{esc(item.get("q",""))}</summary>'
                         f'<p>{esc(item.get("a",""))}</p></details>')
        faq_html += "</div></section>"
        body_parts.append(faq_html)

    inner = "\n".join(body_parts)
    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{meta}">
<link rel="preconnect" href="https://fonts.googleapis.com">
<link href="{BRAND['google_font']}" rel="stylesheet">
<style>{_css()}</style>
</head>
<body>
  <div class="wrap">
    <article class="card">
      <p class="eyebrow">{eyebrow}</p>
      <h1>{title}</h1>
      <p class="meta">{meta}</p>
      {inner}
    </article>
    <footer>
      <span class="brandmark">Soultied</span> — a home for two, however far apart ·
      <a href="{SITE}/">soultied.app</a>
    </footer>
  </div>
</body>
</html>"""
