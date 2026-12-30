"""The test story: three segments, each with its own scene plan, page and voice slice.

The pages stand in for the ones Claude writes in production, so nothing here is paid or random.
Each frame carries its global number twice: as text for people, and as a strip of black and white
boxes the validator reads back from the decoded picture.
"""

from __future__ import annotations

from typing import Any

FPS = 30
SEGMENT_SECONDS = 4
SCENE_SECONDS = 2
FRAMES_PER_SEGMENT = FPS * SEGMENT_SECONDS

# The strip: 9 bits of global frame number, then 2 bits of segment number.
FRAME_BITS = 9
BITS = FRAME_BITS + 2
BOX_W, BOX_H = 60, 40
STRIP_X, STRIP_Y = 630, 1020

PIP = """<g class="ff-char ff-pip" transform="translate({x},800) scale(1.6)">
  <g class="ff-body">
    <line x1="0" y1="-120" x2="0" y2="0" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/>
    <path d="M-22,-126 Q0,-112 22,-126 L18,-104 L6,-104 L-6,-104 Z" fill="#F97316"/>
    <g class="ff-arm-l"><line x1="0" y1="-110" x2="-46" y2="-60" stroke="#F8FAFC"
      stroke-width="8" stroke-linecap="round"/></g>
    <g class="ff-arm-r"><line x1="0" y1="-110" x2="46" y2="-60" stroke="#F8FAFC"
      stroke-width="8" stroke-linecap="round"/></g>
    <line x1="0" y1="0" x2="-30" y2="80" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/>
    <line x1="0" y1="0" x2="30" y2="80" stroke="#F8FAFC" stroke-width="8" stroke-linecap="round"/>
  </g>
  <g class="ff-head">
    <circle cx="0" cy="-166" r="38" fill="#F8FAFC"/>
    <circle cx="-13" cy="-170" r="5" fill="#0F172A"/>
    <circle cx="13" cy="-170" r="5" fill="#0F172A"/>
    <path d="M-12,-150 Q0,-140 12,-150" stroke="#0F172A" stroke-width="4" fill="none"/>
  </g>
</g>"""

SUN = '<circle class="prop" cx="1500" cy="240" r="90" fill="#F59E0B"/>'
SEED = '<ellipse class="prop" cx="1150" cy="850" rx="26" ry="36" fill="#F59E0B"/>'
RAIN = "".join(
    f'<line class="prop" x1="{700 + i * 110}" y1="260" x2="{690 + i * 110}" y2="330" '
    'stroke="#38BDF8" stroke-width="8" stroke-linecap="round"/>'
    for i in range(9)
)
SPROUT = (
    '<g class="prop"><line x1="1150" y1="900" x2="1150" y2="740" stroke="#10B981" '
    'stroke-width="14"/><ellipse cx="1195" cy="750" rx="48" ry="22" fill="#10B981"/></g>'
)
TREE = (
    '<g class="prop"><rect x="1230" y="560" width="50" height="340" fill="#B45309"/>'
    '<circle cx="1255" cy="480" r="190" fill="#10B981"/></g>'
)
FRUIT = TREE + "".join(
    f'<circle class="prop" cx="{x}" cy="{y}" r="24" fill="#F97316"/>'
    for x, y in ((1160, 450), (1260, 380), (1340, 500))
)

# (title, sky colour, [(caption, what Pip does, Pip's x, artwork), ...])
STORY: list[tuple[str, str, list[tuple[str, str, int, str]]]] = [
    (
        "Planting",
        "#1E3A5F",
        [
            ("Pip finds a seed", "Pip waves at the seed", 700, SUN + SEED),
            ("Pip plants it", "Pip points at the ground", 900, SEED),
        ],
    ),
    (
        "Waiting",
        "#1E293B",
        [
            ("Rain falls all night", "Pip looks up at the rain", 600, RAIN),
            ("A green sprout appears", "Pip cheers", 800, SPROUT),
        ],
    ),
    (
        "Growing",
        "#312E81",
        [
            ("The sprout is now a tree", "Pip steps back", 700, TREE),
            ("Pip shares the fruit", "Pip waves goodbye", 850, FRUIT),
        ],
    ),
]
SEGMENTS = len(STORY)


def plan(segment: int) -> dict[str, Any]:
    """The segment's own `plan_json`, in the shape the worker reads from a queued job."""
    title, _, scenes = STORY[segment - 1]
    return {
        "title": f"The Seed, part {segment}: {title}",
        "narration": " ".join(f"{caption}." for caption, *_ in scenes),
        "scenes": [
            {
                "duration_seconds": SCENE_SECONDS,
                "on_screen_text": caption,
                "narration": f"{caption}.",
                "visual_query": action,
                "asset_type": "image",
                "transition": "cut",
                "characters": ["Pip"],
                "action": action,
            }
            for caption, action, *_ in scenes
        ],
    }


def page(segment: int, audio_src: str) -> str:
    """The segment's animated page, following the contract the worker gives Claude."""
    _, sky, scenes = STORY[segment - 1]
    sections = "\n".join(
        f"""<section id="scene-{i}" class="clip" data-start="{(i - 1) * SCENE_SECONDS}"
  data-duration="{SCENE_SECONDS}" data-track-index="1">
<svg viewBox="0 0 1920 1080" width="1920" height="1080">
<rect width="1920" height="1080" fill="{sky}"/>
<path class="far" d="M-200,780 Q300,560 800,760 T1800,720 T2200,780 V1080 H-200 Z" fill="#334155"/>
<rect class="near" x="-100" y="900" width="2120" height="180" fill="#0F172A"/>
{art}
{PIP.format(x=x)}
</svg>
<p class="caption">{caption}</p>
</section>"""
        for i, (caption, _, x, art) in enumerate(scenes, start=1)
    )
    boxes = "".join(
        f'<rect id="bit-{b}" x="{b * BOX_W}" y="0" width="{BOX_W}" height="{BOX_H}" '
        'fill="#FFFFFF" opacity="0"/>'
        for b in range(BITS)
    )
    first = (segment - 1) * FRAMES_PER_SEGMENT
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8"><title>Segment {segment}</title>
<script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
<style>
body {{ margin: 0; background: #0F172A; }}
#root {{ width: 1920px; height: 1080px; position: relative; overflow: hidden;
  font-family: system-ui, sans-serif; color: #FFFFFF; }}
.clip {{ position: absolute; inset: 0; }}
.caption {{ position: absolute; left: 0; width: 1920px; top: 60px; margin: 0; text-align: center;
  font-size: 84px; font-weight: 700; }}
#label {{ position: absolute; left: 60px; top: 930px; margin: 0; font-size: 44px; }}
#strip {{ position: absolute; left: {STRIP_X}px; top: {STRIP_Y}px; }}
</style></head><body>
<div id="root" data-composition-id="root" data-start="0" data-duration="{SEGMENT_SECONDS}"
  data-width="1920" data-height="1080">
{sections}
<p id="label">Segment {segment}, frame <span id="num">{first}</span></p>
<svg id="strip" width="{BITS * BOX_W}" height="{BOX_H}">
<rect width="{BITS * BOX_W}" height="{BOX_H}" fill="#000000"/>{boxes}</svg>
<audio id="nar-0" data-start="0" data-duration="{SEGMENT_SECONDS}" data-track-index="2"
  src="{audio_src}" data-volume="1"></audio>
</div>
<script>
window.__timelines = window.__timelines || {{}};
const tl = gsap.timeline({{ paused: true }});
for (let i = 1; i <= {len(scenes)}; i++) {{
  const s = "#scene-" + i + " ", at = (i - 1) * {SCENE_SECONDS}, d = {SCENE_SECONDS};
  tl.fromTo(s + ".far", {{ x: 0 }}, {{ x: -60, duration: d, ease: "none" }}, at);
  tl.fromTo(s + ".near", {{ x: 0 }}, {{ x: -30, duration: d, ease: "none" }}, at);
  tl.fromTo(s + ".prop", {{ y: -30 }}, {{ y: 0, duration: 0.8, ease: "back.out(1.7)" }}, at);
  tl.fromTo(s + ".ff-body", {{ y: 0 }}, {{ y: -4, duration: 0.5, yoyo: true, repeat: 3 }}, at);
  tl.fromTo(s + ".ff-arm-r", {{ rotation: 0, transformOrigin: "0% 0%" }},
    {{ rotation: -70, transformOrigin: "0% 0%", duration: 0.4, yoyo: true, repeat: 3 }}, at + 0.2);
}}
// Frame n is captured at n/{FPS} s; each change lands half a frame earlier, never on the edge.
for (let n = 0; n < {FRAMES_PER_SEGMENT}; n++) {{
  const code = ({first} + n) | ({segment} << {FRAME_BITS});
  const at = Math.max(0, (n - 0.5) / {FPS});
  for (let b = 0; b < {BITS}; b++) tl.set("#bit-" + b, {{ opacity: (code >> b) & 1 }}, at);
  tl.set("#num", {{ textContent: {first} + n }}, at);
}}
window.__timelines["root"] = tl;
</script></body></html>
"""
