"""Run TermVisage in a separate process with gpty styling."""

def main():
    """Run TermVisage while preserving source pixels for native graphics protocols.

    term-image 0.7 assumes a 1x2-pixel cell when pixel-size queries are unsupported.
    Its graphics encoder then downsamples an otherwise HD image to character-grid
    resolution. Keep layout in terminal cells, but encode the original pixel size.
    The block renderer is unaffected. This shim is isolated to the viewer process.
    """
    from term_image.image.common import GraphicsImage
    from termvisage import tui
    from termvisage.__main__ import main as viewer_main

    colors = {
        "default": ("#bfbdb6", "#0d1017"),
        "default bold": ("#bfbdb6,bold", "#0d1017"),
        "reverse": ("#bfbdb6", "#1e242f"),
        "reverse bold": ("#e6b450,bold", "#1e242f"),
        "inactive": ("#5a6378", "#0d1017"),
        "white on black": ("#bfbdb6", "#10141c"),
        "black on white": ("#765b24", "#e6b450"),
        "focused entry": ("#bfbdb6", "#1e242f"),
        "unfocused box": ("#1b1f29", "#0d1017"),
        "focused box": ("#e6b450", "#0d1017"),
        "green fg": ("#70bf56", "#0d1017"),
        "key": ("#e6b450,bold", "#141821"),
        "action": ("#bfbdb6", "#0d1017"),
        "disabled key": ("#5a6378,italics", "#141821"),
        "disabled action": ("#5a6378,italics", "#0d1017"),
        "error": ("#d95757,bold", "#10141c"),
        "warning": ("#ffb454,bold", "#0d1017"),
        "notif context": ("#39bae6,bold", "#0d1017"),
        "high-res": ("#e6b450", "#0d1017"),
    }
    tui.palette = [
        (name, "light gray", "black", "", foreground, background)
        for name, (foreground, background) in colors.items()
    ]

    original = GraphicsImage._get_render_size
    GraphicsImage._get_render_size = lambda image: image._original_size
    try:
        return viewer_main()
    finally:
        GraphicsImage._get_render_size = original


if __name__ == "__main__":
    main()
