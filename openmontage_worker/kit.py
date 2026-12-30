"""The drawing kit of a long video (D-108): Claude draws every recurring character pose, vehicle,
world (the story's places, once) and prop once, as SVG symbols, and every part places those same
drawings instead of drawing its own; the scene layers are put in one fixed order. Cinematic gets a
3D world (GLSL) instead. Pure text helpers; the Claude calls are in long_video."""

from __future__ import annotations

import json
import re
from html.parser import HTMLParser

# A kit larger than this is not put into every part's page (the parts would get slow).
KIT_MAX_CHARS = 150_000

_SYMBOL_RE = re.compile(r"<symbol\b[^>]*>.*?</symbol>", re.DOTALL | re.IGNORECASE)
_ID_RE = re.compile(r'\bid="(kit-[a-z0-9-]+)"')
_VIEWBOX_RE = re.compile(r'\bviewBox="([\d.\s-]+)"')
_BODY_RE = re.compile(r"<body\b[^>]*>", re.IGNORECASE)
# Things a drawing never needs and a page must not load or run.
_FORBIDDEN = [
    (re.compile(r"<script\b", re.IGNORECASE), "a script"),
    (re.compile(r"""\bon[a-z]+\s*=\s*["']""", re.IGNORECASE), "an event handler"),
    (re.compile(r"""href\s*=\s*["'](?:https?:|//|data:)""", re.IGNORECASE), "an outside link"),
    (re.compile(r"<(?:image|foreignObject|iframe)\b", re.IGNORECASE), "an embedded file"),
]


def _comment_before(text: str) -> str:
    """The XML comment that ends just before a drawing (only whitespace between)."""
    stripped = text.rstrip()
    if not stripped.endswith("-->"):
        return ""
    start = stripped.rfind("<!--")
    return " ".join(stripped[start + 4 : -3].split()) if start >= 0 else ""


def kit_symbols(kit_svg: str) -> list[tuple[str, str, str]]:
    """(id, description, viewBox) of each `kit-…` drawing, the description being the comment
    Claude wrote just before it."""
    found: list[tuple[str, str, str]] = []
    for m in _SYMBOL_RE.finditer(kit_svg):
        tag = m.group(0)[: m.group(0).index(">") + 1]
        ident = _ID_RE.search(tag)
        if not ident:
            continue
        box = _VIEWBOX_RE.search(tag)
        comment = _comment_before(kit_svg[: m.start()])
        found.append(
            (
                ident.group(1),
                comment,
                " ".join(box.group(1).split()) if box else "",
            )
        )
    return found


def kit_problems(kit_svg: str) -> list[str]:
    """Why this kit cannot be used; empty when it can."""
    problems = [
        f"the kit contains {what}" for pattern, what in _FORBIDDEN if pattern.search(kit_svg)
    ]
    if not kit_symbols(kit_svg):
        problems.append("the kit has no kit-… drawings")
    if len(kit_svg) > KIT_MAX_CHARS:
        problems.append(f"the kit is {len(kit_svg)} characters, over {KIT_MAX_CHARS}")
    return problems


# A scene's layers, back to front. Every scene's picture holds one group per layer it needs,
# `<g class="layer-…">`, and the page is put in this order before it is rendered, so a train can
# never cover the pillars in front of it or a cloud the tower behind it (user, 2026-12-29).
LAYERS = ("sky", "world", "vehicles", "front", "people", "effects")
_LAYER_HINTS = {
    "sky": "the sky colour and sky things: sun, moon, stars, clouds, rainbow, far birds",
    "world": "the world's back piece (kit-world-…-back), shown at one of its views",
    "vehicles": "vehicles (kit-vehicle-…)",
    "front": "the world's front piece (kit-world-…-front), at the same view as the back",
    "people": "characters, background people and story objects",
    "effects": "rain, light beams, glows, darkness, confetti, speed lines",
}


def kit_layer(ident: str) -> str:
    """The layer a kit drawing belongs to, from its name."""
    if ident.startswith("kit-world-"):
        return "front" if ident.endswith("-front") else "world"
    if ident.startswith("kit-vehicle-"):
        return "vehicles"
    if ident.startswith("kit-sky-"):
        return "sky"
    return "people"


def _size(view_box: str) -> str:
    parts = view_box.split()
    return f"{parts[2]}x{parts[3]}" if len(parts) == 4 else "any size"


def _example(kit_svg: str) -> str:
    symbols = [s for s in kit_symbols(kit_svg) if kit_layer(s[0]) == "people"] or kit_symbols(
        kit_svg
    )
    ident, _desc, box = symbols[0] if symbols else ("kit-name", "", "0 0 100 100")
    parts = box.split() if len(box.split()) == 4 else ["0", "0", "100", "100"]
    return (
        f'<svg x="700" y="650" width="{parts[2]}" height="{parts[3]}" '
        f'viewBox="{" ".join(parts)}"><use href="#{ident}"/></svg>'
    )


def _skeleton() -> str:
    lines = ['<section id="scene-N" ...><svg viewBox="0 0 1920 1080">']
    for name in LAYERS:
        lines.append(f'  <g class="layer-{name}"> {_LAYER_HINTS[name]} </g>')
    lines.append("</svg></section>")
    return "\n".join(lines)


def kit_brief(kit_svg: str) -> str:
    """What the part's author is told about the drawings already inside its page."""
    lines = [
        "DRAWING KIT: these drawings are already inside the page (do not copy their code). Draw "
        "every character, vehicle, place, crowd person and prop listed here ONLY by placing its "
        "drawing, never by drawing your own version, so every part of the video looks the same.",
        "SCENE LAYERS: build every scene's picture as one svg with these groups (leave out the "
        "ones a scene does not need). The page is put in exactly this order, back to front, "
        "before it is rendered, so put every element in the group it belongs to:",
        _skeleton(),
        "A WORLD is one place drawn once as a wide strip of views, each 1920 wide. Show a view "
        "by placing the world's back piece at x = minus the view's x, and its front piece at "
        "the same x; to pan, move both by the same amount and move the people with them. "
        "Never draw your own buildings, benches or ground. The world's sky is transparent: "
        "paint the sky (day, night, storm) in layer-sky.",
        'JOURNEY: in a scene whose transition is "journey", the camera travels with whoever is '
        "travelling: keep them near the middle and moving, and move the world's back and front "
        "pieces together from the first place's view to the next place's view, starting gently "
        "and slowing to a stop on arrival; people and things standing in the world move with "
        "it, the sky stays or drifts slowly. Never cut inside the scene.",
        "Place a drawing like this (any x, y; width and height in the drawing's own proportion; "
        "flip it with transform to face left):",
        _example(kit_svg),
        "Animate the placed svg or a group around it (move, scale, rotate, flip, fade); change "
        "a pose by showing another drawing of the same character. Keep each character's size "
        "from the style sheet. Feet and wheels stand on the world's ground line or on "
        "something drawn under them (a ladder, a seat, a roof); nobody floats.",
        "The drawings (id, size, layer, what it is):",
    ]
    for ident, description, box in kit_symbols(kit_svg):
        lines.append(f"- {ident} ({_size(box)}, layer-{kit_layer(ident)}): {description or ident}")
    return "\n".join(lines)


_VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "source",
         "track", "wbr"}  # fmt: skip
_SCENE_ID_RE = re.compile(r"scene-\d+$")


class _Element:
    __slots__ = ("tag", "start", "end", "layer", "children", "scene", "uses")

    def __init__(self, tag: str, start: int, layer: str, scene: str) -> None:
        self.tag, self.start, self.end, self.layer, self.scene = tag, start, -1, layer, scene
        self.children: list[_Element] = []
        self.uses: list[str] = []


class _Tree(HTMLParser):
    """Element spans of a page (start of the start tag to the end of the end tag), enough to
    move whole layer groups among their siblings without touching their text."""

    def __init__(self, text: str) -> None:
        super().__init__(convert_charrefs=False)
        self.text = text
        self.line_starts = [0]
        for m in re.finditer("\n", text):
            self.line_starts.append(m.end())
        self.root = _Element("#root", 0, "", "")
        self.stack = [self.root]
        self.scenes: list[str] = []

    def _offset(self) -> int:
        line, col = self.getpos()
        return self.line_starts[line - 1] + col

    def _open(self, tag: str, attrs: list[tuple[str, str | None]], closed: bool) -> None:
        values = {k: v or "" for k, v in attrs}
        parent = self.stack[-1]
        scene = parent.scene
        if tag == "section" and _SCENE_ID_RE.match(values.get("id", "")):
            scene = values["id"]
            self.scenes.append(scene)
        layer = ""
        if tag == "g":
            names = [c[6:] for c in values.get("class", "").split() if c.startswith("layer-")]
            layer = names[0] if names and names[0] in LAYERS else ""
        el = _Element(tag, self._offset(), layer, scene)
        parent.children.append(el)
        if tag == "use":
            href = values.get("href") or values.get("xlink:href") or ""
            if href.startswith("#kit-"):
                for open_el in reversed(self.stack):
                    if open_el.layer or open_el.tag == "section":
                        open_el.uses.append(href[1:])
                        break
                else:
                    self.root.uses.append(href[1:])
        raw = self.get_starttag_text() or ""
        if closed or tag in _VOID:
            el.end = el.start + len(raw)
        else:
            self.stack.append(el)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, closed=False)

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        self._open(tag, attrs, closed=True)

    def handle_endtag(self, tag: str) -> None:
        if not any(el.tag == tag for el in self.stack[1:]):
            return
        start = self._offset()
        close = self.text.find(">", start)
        end = close + 1 if close >= 0 else len(self.text)
        while len(self.stack) > 1:
            el = self.stack.pop()
            el.end = end
            if el.tag == tag:
                break


def _walk(el: _Element) -> list[_Element]:
    found = [el]
    for child in el.children:
        found += _walk(child)
    return found


def stage_page(page: str, kit_svg: str) -> tuple[str, list[str]]:
    """The page with its layer groups put in the fixed order (LAYERS) and the kit's drawings
    hidden right after <body>, plus notes on what could not be checked or is in the wrong
    layer (for the log). Only whole layer groups move, and only among their own siblings, so no
    drawing changes its place on screen; nothing is ever removed."""
    tree = _Tree(page)
    try:
        tree.feed(page)
        tree.close()
    except Exception:  # noqa: BLE001 - a page the parser cannot read is used as it is
        return inject_kit(page, kit_svg), ["the page could not be read, layers not ordered"]
    notes: list[str] = []
    moves: list[tuple[int, int, str]] = []
    everything = _walk(tree.root)
    for el in everything:
        groups = [c for c in el.children if c.layer and c.end > c.start]
        if len(groups) < 2:
            continue
        ordered = sorted(groups, key=lambda g: LAYERS.index(g.layer))
        if ordered == groups:
            continue
        texts = [page[g.start : g.end] for g in ordered]
        moves += [(g.start, g.end, t) for g, t in zip(groups, texts, strict=True)]
    layered = {el.scene for el in everything if el.layer}
    for el in everything:
        if not el.layer and el.scene and el.scene not in layered:
            continue  # reported once below
        for ident in el.uses:
            wanted = kit_layer(ident)
            if el.layer != wanted:
                where = f"layer-{el.layer}" if el.layer else "no layer group"
                notes.append(f"{el.scene or 'page'}: {ident} is in {where}, not layer-{wanted}")
    notes += [f"{scene}: no layer groups" for scene in tree.scenes if scene not in layered]
    out = page
    for start, end, text in sorted(moves, reverse=True):
        out = out[:start] + text + out[end:]
    return inject_kit(out, kit_svg), notes


def studio_kit_files(kit_svg: str) -> dict[str, str]:
    """The kit for Studio's Remotion project: one TSX module holding the drawings, a Stage that
    always paints the layers in order, and a Kit component that places one drawing."""
    symbols = "".join(m.group(0) for m in _SYMBOL_RE.finditer(kit_svg))
    boxes = ",\n".join(f'  "{i}": "{b or "0 0 100 100"}"' for i, _d, b in kit_symbols(kit_svg))
    # The world and front layers move with the camera; the others stay where they are put.
    moving = {"world", "front"}
    slots = "\n".join(
        f'    <g data-layer="{name}"'
        + (" transform={`translate(${-(props.camera ?? 0)} 0)`}" if name in moving else "")
        + f">{{props.{name}}}</g>"
        for name in LAYERS
    )
    props = "; ".join(f"{name}?: React.ReactNode" for name in LAYERS) + "; camera?: number"
    return {
        "FrameforgeKit.tsx": f"""// The long video's drawing kit (Frameforge, D-108).
// Do not edit the drawings.
import React from "react";
import {{ AbsoluteFill, Sequence, interpolate, useCurrentFrame }} from "remotion";

export const KIT_SYMBOLS: string = {json.dumps(symbols)};

export const KIT_VIEWBOX: Record<string, string> = {{
{boxes}
}};

/** Render once at the top of the composition: it holds every drawing. */
export const KitDefs: React.FC = () => (
  <svg
    aria-hidden
    style={{{{ position: "absolute", width: 0, height: 0, overflow: "hidden" }}}}
    dangerouslySetInnerHTML={{{{ __html: `<defs>${{KIT_SYMBOLS}}</defs>` }}}}
  />
);

/** One scene picture, 1920x1080. The layers always paint in this order, back to front.
 * camera: how far along the world strip the view is (0 = the world's first view; a view at
 * x 3840 is camera 3840). It moves the world and front layers only; animate it for a journey. */
export const Stage: React.FC<{{ {props} }}> = (props) => (
  <svg
    viewBox="0 0 1920 1080"
    style={{{{ position: "absolute", inset: 0, width: "100%", height: "100%" }}}}
  >
{slots}
  </svg>
);

const FadeIn: React.FC<{{ frames: number; children: React.ReactNode }}> = ({{
  frames,
  children,
}}) => {{
  const frame = useCurrentFrame();
  const clamp = {{ extrapolateLeft: "clamp", extrapolateRight: "clamp" }} as const;
  const opacity = frames > 0 ? interpolate(frame, [0, frames], [0, 1], clamp) : 1;
  return <AbsoluteFill style={{{{ opacity }}}}>{{children}}</AbsoluteFill>;
}};

/** Every scene of the composition, one after another. Each scene after the first fades in over
 * the one before (the one before stays on screen for those frames), so no change is a jump. */
export const SceneChanges: React.FC<{{
  scenes: {{ durationInFrames: number; content: React.ReactNode }}[];
  fadeFrames?: number;
}}> = ({{ scenes, fadeFrames = 18 }}) => {{
  let from = 0;
  return (
    <>
      {{scenes.map((scene, i) => {{
        const start = from;
        from += scene.durationInFrames;
        const fade = i === 0 ? 0 : Math.min(fadeFrames, Math.floor(scene.durationInFrames / 3));
        const hold = i + 1 < scenes.length
          ? Math.min(fadeFrames, Math.floor(scenes[i + 1].durationInFrames / 3))
          : 0;
        return (
          <Sequence key={{i}} from={{start}} durationInFrames={{scene.durationInFrames + hold}}>
            <FadeIn frames={{fade}}>{{scene.content}}</FadeIn>
          </Sequence>
        );
      }})}}
    </>
  );
}};

/** Place one kit drawing at x, y with the given height (width keeps its proportion). */
export const Kit: React.FC<{{
  id: string; x: number; y: number; height: number; flip?: boolean;
  style?: React.CSSProperties;
}}> = ({{ id, x, y, height, flip, style }}) => {{
  const [minX, minY, w, h] = (KIT_VIEWBOX[id] ?? "0 0 100 100").split(" ").map(Number);
  const width = (height * w) / h;
  return (
    <svg
      x={{x}} y={{y}} width={{width}} height={{height}} style={{style}} overflow="visible"
      viewBox={{`${{minX}} ${{minY}} ${{w}} ${{h}}`}}
    >
      <g transform={{flip ? `translate(${{2 * minX + w}} 0) scale(-1 1)` : undefined}}>
        <use href={{`#${{id}}`}} />
      </g>
    </svg>
  );
}};
"""
    }


WORLD_MAX_CHARS = 60_000
_WORLD_FORBIDDEN = [
    (re.compile(r"^\s*#\s*(?:version|include|extension)\b", re.MULTILINE), "a # directive"),
    (re.compile(r"\buniform\b"), "a uniform"),
    (re.compile(r"\bvoid\s+main\s*\("), "a main function"),
]


def world_problems(world_glsl: str) -> list[str]:
    """Why this 3D world (Cinematic's kit) cannot be used; empty when it can."""
    problems = [
        f"the world has {what}" for pattern, what in _WORLD_FORBIDDEN if pattern.search(world_glsl)
    ]
    for name in ("sdWorld", "worldMaterial"):
        if not re.search(rf"\b{name}\s*\(", world_glsl):
            problems.append(f"the world has no {name} function")
    if len(world_glsl) > WORLD_MAX_CHARS:
        problems.append(f"the world is {len(world_glsl)} characters, over {WORLD_MAX_CHARS}")
    return problems


def inject_kit(page: str, kit_svg: str) -> str:
    """The page with the kit's drawings hidden right after <body>. Not display:none, since
    gradients and clip paths inside a display:none drawing do not show."""
    symbols = [m.group(0) for m in _SYMBOL_RE.finditer(kit_svg)] if kit_svg else []
    body = _BODY_RE.search(page)
    if not symbols or not body:
        return page
    holder = (
        '<svg xmlns="http://www.w3.org/2000/svg" aria-hidden="true" '
        'style="position:absolute;width:0;height:0;overflow:hidden"><defs>'
        + "".join(symbols)
        + "</defs></svg>"
    )
    return page[: body.end()] + holder + page[body.end() :]
