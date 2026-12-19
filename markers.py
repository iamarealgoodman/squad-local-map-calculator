"""Distinct map symbols: weapon emplacement versus target reticle."""


def draw_mortar(canvas, x, y, scale=1.0, color='#69dfb3'):
    # Circular equipment badge with barrel, bipod, and base plate.
    s = max(.3, float(scale))
    def p(dx, dy):
        return x + dx*s, y + dy*s
    outline = max(1.1, 2*s)
    barrel = max(1.6, 5*s)
    support = max(1.1, 2*s)
    canvas.create_oval(*p(-17,-17), *p(17,17), fill='#17201d',
                       outline=color, width=outline)
    canvas.create_line(*p(-3,6), *p(6,-8), fill=color,
                       width=barrel, capstyle='round')
    canvas.create_line(*p(2,-11), *p(10,-6), fill=color,
                       width=max(1.2, 3*s), capstyle='round')
    canvas.create_line(*p(0,0), *p(-9,10), fill=color, width=support)
    canvas.create_line(*p(0,0), *p(7,10), fill=color, width=support)
    canvas.create_oval(*p(-11,8), *p(10,12), fill=color, outline='')


def draw_target(canvas, x, y, color, selected=False, scale=1.0):
    s = max(.3, float(scale))
    def p(dx, dy):
        return x + dx*s, y + dy*s
    if selected:
        canvas.create_oval(*p(-19,-19), *p(19,19), outline=color,
                           width=max(1.2, 2*s))
    # Dark under-stroke keeps the sight legible on both light and dark terrain.
    for width, ink in [(max(2.0,5*s),'#17201d'),(max(1.0,2*s),color)]:
        canvas.create_oval(*p(-8,-8), *p(8,8), outline=ink, width=width)
        for x0,y0,x1,y1 in [(-16,0,-10,0),(10,0,16,0),
                            (0,-16,0,-10),(0,10,0,16)]:
            canvas.create_line(*p(x0,y0), *p(x1,y1), fill=ink, width=width)
    canvas.create_oval(*p(-2,-2), *p(2,2), fill=color, outline='')
