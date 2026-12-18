"""Gráficos SVG generados en el servidor (mismo estilo que la demo)."""
from html import escape
from math import floor, log10

COLORES = {
    "ml": "var(--series-1)",
    "wa": "var(--series-2)",
    "local": "var(--series-3)",
    "web": "var(--series-4)",
}


def _paso(x: float) -> float:
    p = 10 ** floor(log10(x or 1))
    m = x / p
    return (1 if m <= 1 else 2 if m <= 2 else 5 if m <= 5 else 10) * p


def _eje(v: float, dinero: bool) -> str:
    if not dinero:
        return f"{v:g}"
    if v >= 1e6:
        return f"{(v / 1e6):g}".replace(".", ",") + " M"
    return f"{v / 1e3:g} k"


def _fmt(v: float, dinero: bool) -> str:
    if not dinero:
        return f"{int(v)} u."
    if v >= 1e6:
        return "$ " + f"{v / 1e6:.1f}".replace(".", ",") + " M"
    return "$ " + f"{round(v):,}".replace(",", ".")


def _top_redondeado(x, y, w, h, r):
    r = min(r, h, w / 2)
    if h <= 0:
        return ""
    return f"M{x:.1f},{y + h:.1f}V{y + r:.1f}Q{x:.1f},{y:.1f} {x + r:.1f},{y:.1f}H{x + w - r:.1f}Q{x + w:.1f},{y:.1f} {x + w:.1f},{y + r:.1f}V{y + h:.1f}Z"


def barras_semanas(semanas: list[dict], canales: list[tuple[str, str]], dinero: bool) -> str:
    """semanas = [{'etiqueta': '01/12', 'valores': {canal: n}}], canales = [(id, nombre)]."""
    W, H, ml, mb, mt = 640, 240, 48, 24, 8
    pw, ph = W - ml - 8, H - mb - mt
    totales = [sum(s["valores"].values()) for s in semanas]
    maximo = (max(totales) if totales else 0) * 1.08 or 1
    paso = _paso(maximo / 4)
    ticks, t = [], 0.0
    while t <= maximo:
        ticks.append(t)
        t += paso
    top = max(maximo, ticks[-1])

    def Y(v):
        return mt + ph - (v / top) * ph

    bw = pw / max(len(semanas), 1)
    barw = min(30, bw * 0.62)
    s = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Ventas por semana y canal">']
    for t in ticks:
        s.append(f'<line x1="{ml}" x2="{W - 8}" y1="{Y(t):.1f}" y2="{Y(t):.1f}" stroke="var(--line)"/>'
                 f'<text x="{ml - 6}" y="{Y(t) + 4:.1f}" text-anchor="end">{_eje(t, dinero)}</text>')
    for i, sm in enumerate(semanas):
        x = ml + i * bw + (bw - barw) / 2
        acc = 0.0
        segs = [(cid, nombre, sm["valores"].get(cid, 0)) for cid, nombre in canales if sm["valores"].get(cid, 0) > 0]
        detalle = "; ".join(f"{n}: {_fmt(v, dinero)}" for _, n, v in segs) or "sin ventas"
        s.append(f'<g><title>Semana del {escape(sm["etiqueta"])} · {escape(detalle)} · Total {_fmt(totales[i], dinero)}</title>')
        for j, (cid, _, v) in enumerate(segs):
            y0, y1 = Y(acc), Y(acc + v)
            acc += v
            if j == len(segs) - 1:
                s.append(f'<path d="{_top_redondeado(x, y1, barw, y0 - y1, 4)}" fill="{COLORES[cid]}"/>')
            else:
                s.append(f'<rect x="{x:.1f}" y="{y1 + 2:.1f}" width="{barw:.1f}" height="{max(0, y0 - y1 - 2):.1f}" fill="{COLORES[cid]}"/>')
        if i % 2 == 1 or len(semanas) < 8:
            s.append(f'<text x="{x + barw / 2:.1f}" y="{H - 6}" text-anchor="middle">{escape(sm["etiqueta"])}</text>')
        s.append(f'<rect x="{ml + i * bw:.1f}" y="{mt}" width="{bw:.1f}" height="{ph}" fill="transparent"/></g>')
    s.append(f'<line x1="{ml}" x2="{W - 8}" y1="{Y(0):.1f}" y2="{Y(0):.1f}" stroke="var(--text-secondary)"/></svg>')
    return "".join(s)


def barras_top(top: list[tuple[str, int]]) -> str:
    if not top:
        return "<p class='hint'>Sin ventas.</p>"
    W, rowh, ml = 420, 26, 150
    H = len(top) * rowh + 4
    maximo, pw = top[0][1], W - ml - 36
    s = [f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="Más vendidos">']
    for i, (nombre, u) in enumerate(top):
        y = i * rowh + 4
        w = max(2, u / maximo * pw)
        s.append(
            f'<text x="{ml - 8}" y="{y + 14}" text-anchor="end" style="fill:var(--text-primary);font-size:12px">{escape(nombre)}</text>'
            f'<path d="M{ml},{y + 3}H{ml + w - 4:.1f}Q{ml + w:.1f},{y + 3} {ml + w:.1f},{y + 7}V{y + 15}Q{ml + w:.1f},{y + 19} {ml + w - 4:.1f},{y + 19}H{ml}Z" fill="var(--series-1)"><title>{escape(nombre)}: {u} unidades</title></path>'
            f'<text x="{ml + w + 6:.1f}" y="{y + 15}" style="font-size:12px;fill:var(--text-primary)">{u}</text>'
        )
    s.append("</svg>")
    return "".join(s)
