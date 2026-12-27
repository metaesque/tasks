"""Sanitizer-safe zero-CDN HTML, CSS, SVG sparkline, and JS asset builders."""

import html
from typing import Any, Dict, List, Mapping, Optional, Sequence


class HealthMatrixAssets:
    """Builds sanitizer-safe HTML5 tags, dark CSS, SVG sparklines, and JS."""

    TONE_COLORS: Dict[str, str] = {
        "green": "#22c55e",
        "amber": "#f59e0b",
        "red": "#ef4444",
        "muted": "#64748b",
    }
    _LT = chr(60)
    _GT = chr(62)

    @staticmethod
    def escape(value: object) -> str:
        """Escape arbitrary text safely for HTML body and attribute contexts."""
        return html.escape(str("" if value is None else value), quote=True)

    @classmethod
    def openTag(
        cls, name: str, attrs: Optional[Mapping[str, object]] = None
    ) -> str:
        """Build an opening HTML or SVG tag using chr(60)/chr(62) delimiters."""
        parts: List[str] = [str(name)]
        for key, val in (attrs or {}).items():
            if val is None or val is False:
                continue
            if val is True:
                parts.append(str(key))
            else:
                parts.append(f'{key}="{cls.escape(val)}"')
        return cls._LT + " ".join(parts) + cls._GT

    @classmethod
    def closeTag(cls, name: str) -> str:
        """Build a closing HTML or SVG tag using chr(60)/chr(62) delimiters."""
        return cls._LT + "/" + str(name) + cls._GT

    @classmethod
    def wrapTag(
        cls,
        name: str,
        body: str = "",
        attrs: Optional[Mapping[str, object]] = None,
    ) -> str:
        """Wrap body content inside matching opening and closing tags."""
        return cls.openTag(name, attrs) + str(body) + cls.closeTag(name)

    @classmethod
    def renderSparklineSvg(
        cls,
        points: Sequence[Mapping[str, Any]],
        width: int = 84,
        height: int = 18,
    ) -> str:
        """Render a compact 7-day inline SVG status sparkline bar strip."""
        w = max(24, int(width))
        h = max(12, int(height))
        items = list(points or ())
        if not items:
            empty_rect = cls.wrapTag(
                "rect",
                "",
                {
                    "x": 0,
                    "y": h - 3,
                    "width": w,
                    "height": 3,
                    "rx": 1,
                    "fill": cls.TONE_COLORS["muted"],
                    "opacity": "0.35",
                },
            )
            return cls.wrapTag(
                "svg",
                empty_rect,
                {
                    "class": "spark",
                    "width": w,
                    "height": h,
                    "viewBox": f"0 0 {w} {h}",
                    "role": "img",
                    "aria-label": "No history",
                },
            )

        count = len(items)
        gap = 2
        bar_w = max(3, int((w - gap * max(0, count - 1)) / max(1, count)))
        rects: List[str] = []
        for idx, pt in enumerate(items):
            tone = str(pt.get("tone") or "muted").lower()
            fill = cls.TONE_COLORS.get(tone, cls.TONE_COLORS["muted"])
            bar_h = h if tone == "red" else (int(h * 0.72) if tone == "amber" else int(h * 0.5))
            x_pos = idx * (bar_w + gap)
            y_pos = h - bar_h
            tip = f"{pt.get('recorded_at') or '-'} {pt.get('status') or 'UNRUN'}"
            title_el = cls.wrapTag("title", cls.escape(tip))
            rects.append(
                cls.wrapTag(
                    "rect",
                    title_el,
                    {
                        "x": x_pos,
                        "y": y_pos,
                        "width": bar_w,
                        "height": bar_h,
                        "rx": 1,
                        "fill": fill,
                    },
                )
            )
        return cls.wrapTag(
            "svg",
            "".join(rects),
            {
                "class": "spark",
                "width": w,
                "height": h,
                "viewBox": f"0 0 {w} {h}",
                "role": "img",
                "aria-label": f"{count}-point health sparkline",
            },
        )

    @classmethod
    def renderCss(cls) -> str:
        """Return dark high-contrast zero-CDN CSS for the health matrix UI."""
        return "\n".join(
            [
                ":root{color-scheme:dark;--bg:#0b0f17;--card:#131a26;--bd:#243044;",
                "  --fg:#e5edf7;--mut:#94a3b8;--grn:#22c55e;--amb:#f59e0b;--red:#ef4444;}",
                "*{box-sizing:border-box;}",
                "body{margin:0;background:var(--bg);color:var(--fg);",
                "  font:13px/1.45 ui-monospace,SFMono-Regular,Menlo,monospace;}",
                ".wrap{max-width:1280px;margin:0 auto;padding:16px 20px 36px;}",
                ".top{display:flex;flex-wrap:wrap;justify-content:space-between;align-items:center;",
                "  gap:12px;border-bottom:1px solid var(--bd);padding-bottom:12px;margin-bottom:16px;}",
                ".top h1{margin:0;font-size:18px;letter-spacing:0.02em;}",
                ".meta{color:var(--mut);font-size:12px;}",
                ".kpis{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));",
                "  gap:10px;margin-bottom:18px;}",
                ".kpi{background:var(--card);border:1px solid var(--bd);border-radius:6px;padding:10px 12px;}",
                ".kpi .lbl{color:var(--mut);font-size:11px;text-transform:uppercase;}",
                ".kpi .val{font-size:20px;font-weight:700;margin-top:2px;}",
                ".sec-title{margin:18px 0 10px;font-size:14px;color:#cbd5e1;letter-spacing:0.03em;}",
                ".grid{display:grid;grid-template-columns:repeat(auto-fill,minmax(230px,1fr));gap:10px;}",
                ".tile{background:var(--card);border:1px solid var(--bd);border-left:4px solid var(--mut);",
                "  border-radius:6px;padding:10px 12px;display:flex;flex-direction:column;gap:6px;}",
                ".tile.green{border-left-color:var(--grn);}.tile.amber{border-left-color:var(--amb);}",
                ".tile.red{border-left-color:var(--red);}",
                ".row-hd{display:flex;justify-content:space-between;align-items:center;gap:8px;}",
                ".badge{display:inline-block;padding:2px 7px;border-radius:999px;font-size:11px;font-weight:700;}",
                ".badge.green{background:#052e16;color:#86efac;border:1px solid #166534;}",
                ".badge.amber{background:#451a03;color:#fcd34d;border:1px solid #92400e;}",
                ".badge.red{background:#450a0a;color:#fca5a5;border:1px solid #991b1b;}",
                ".badge.muted{background:#1e293b;color:#cbd5e1;border:1px solid #334155;}",
                "table{width:100%;border-collapse:collapse;background:var(--card);",
                "  border:1px solid var(--bd);border-radius:6px;overflow:hidden;}",
                "th,td{text-align:left;padding:7px 9px;border-bottom:1px solid var(--bd);font-size:12px;}",
                "th{color:var(--mut);font-weight:600;background:#0f1520;}",
                ".acts{display:flex;gap:6px;flex-wrap:wrap;}",
                "button.btn{background:#1e293b;color:var(--fg);border:1px solid #334155;",
                "  border-radius:4px;padding:4px 8px;font:11px inherit;cursor:pointer;}",
                "button.btn:hover{background:#334155;}",
                "button.btn.pri{background:#1d4ed8;border-color:#2563eb;color:#fff;}",
                ".toast{position:fixed;right:16px;bottom:16px;background:#0f172a;color:#e2e8f0;",
                "  border:1px solid #38bdf8;border-radius:6px;padding:8px 12px;display:none;z-index:20;}",
                ".spark{display:block;}",
            ]
        )

    @classmethod
    def renderJs(cls, actionz_path: str = "/actionz") -> str:
        """Return zero-CDN client JS for repair-prompt copy and /actionz staging."""
        safe_path = cls.escape(actionz_path or "/actionz")
        return "\n".join(
            [
                "(function(){",
                f"  var ACTIONZ = '{safe_path}';",
                "  function showToast(msg){",
                "    var el = document.getElementById('wmc-toast');",
                "    if(!el){ return; }",
                "    el.textContent = String(msg || '');",
                "    el.style.display = 'block';",
                "    clearTimeout(el._t);",
                "    el._t = setTimeout(function(){ el.style.display = 'none'; }, 3200);",
                "  }",
                "  function copyText(txt){",
                "    if(navigator.clipboard && navigator.clipboard.writeText){",
                "      return navigator.clipboard.writeText(txt);",
                "    }",
                "    return new Promise(function(resolve){",
                "      var ta = document.createElement('textarea');",
                "      ta.value = txt; document.body.appendChild(ta); ta.select();",
                "      try{ document.execCommand('copy'); }catch(_e){}",
                "      document.body.removeChild(ta); resolve();",
                "    });",
                "  }",
                "  function postAction(actionId, payload){",
                "    return fetch(ACTIONZ, {",
                "      method: 'POST',",
                "      headers: {'Content-Type': 'application/json'},",
                "      body: JSON.stringify({action_id: actionId, payload: payload || {}})",
                "    }).then(function(r){ return r.json().then(function(d){ return {status: r.status, data: d}; }); });",
                "  }",
                "  document.addEventListener('click', function(ev){",
                "    var btn = ev.target && ev.target.closest ? ev.target.closest('button[data-act]') : null;",
                "    if(!btn){ return; }",
                "    var act = btn.getAttribute('data-act');",
                "    if(act === 'copy'){",
                "      var txt = btn.getAttribute('data-prompt') || '';",
                "      copyText(txt).then(function(){ showToast('Copied repair prompt'); });",
                "    } else if(act === 'stage'){",
                "      var p = btn.getAttribute('data-prompt') || '';",
                "      var tgt = btn.getAttribute('data-target') || '';",
                "      var knd = btn.getAttribute('data-kind') || 'project';",
                "      postAction('stage_repair_prompt', {prompt: p, target: tgt, kind: knd})",
                "        .then(function(res){",
                "          showToast(res.status === 200 ? 'Staged repair prompt for ' + tgt : 'Stage failed (' + res.status + ')');",
                "        }).catch(function(err){ showToast('Stage error: ' + err); });",
                "    } else if(act === 'sweep'){",
                "      showToast('Running workspace health sweep...');",
                "      postAction('run_health_sweep', {})",
                "        .then(function(res){",
                "          showToast(res.status === 200 ? 'Sweep complete; reload to refresh' : 'Sweep error (' + res.status + ')');",
                "        }).catch(function(err){ showToast('Sweep error: ' + err); });",
                "    }",
                "  });",
                "})();",
            ]
        )

    @classmethod
    def renderDocument(
        cls,
        title: str,
        body_html: str,
        actionz_path: str = "/actionz",
    ) -> str:
        """Assemble a complete sanitizer-safe zero-CDN HTML5 document."""
        doctype = cls._LT + "!DOCTYPE html" + cls._GT
        meta_utf = cls.openTag("meta", {"charset": "utf-8"})
        meta_vp = cls.openTag(
            "meta",
            {"name": "viewport", "content": "width=device-width,initial-scale=1"},
        )
        title_el = cls.wrapTag("title", cls.escape(title))
        style_el = cls.wrapTag("style", cls.renderCss())
        head_el = cls.wrapTag("head", meta_utf + meta_vp + title_el + style_el)
        toast_el = cls.wrapTag("div", "", {"id": "wmc-toast", "class": "toast"})
        script_el = cls.wrapTag("script", cls.renderJs(actionz_path=actionz_path))
        body_el = cls.wrapTag("body", body_html + toast_el + script_el)
        return doctype + cls.wrapTag("html", head_el + body_el, {"lang": "en"})
