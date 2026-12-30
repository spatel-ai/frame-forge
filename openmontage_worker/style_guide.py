# ruff: noqa: E501  (the embedded SVG rig keeps its markup on one line per element)
"""Character design and animation guidance from the Cartoon Shorts Reference Library (D-091).

Source: the owner's Google Sheet "Cartoon Shorts Reference Library"
(https://docs.google.com/spreadsheets/d/1fDi6fUNm7rGux1vA2BdTFHAAJ9GXUUFN4e6O0bddF44),
snapshot 2026-12-17 in `reference/reference_library.csv` (same columns as the sheet). To refresh,
use File > Download > CSV in Google Sheets and replace that file; keep the header row.

How it is used:
- The sheet has no reusable asset files (every "Related Asset Availability" is Not Available /
  Not Verified) and most references are study-only (licence "Permission Required"; "Do not copy
  Koro"). So references give technique (pacing, staging, gag structure, motion), never characters.
- To avoid designing characters from scratch for every video, Frameforge has one fixed, original
  HOUSE CAST with a ready inline-SVG rig. Every video reuses it, which also keeps videos visually
  consistent.

Standard library only, so `openmontage_worker/style_guide.py` can be an identical copy (the worker
imports nothing from backend/app). A test keeps the two copies and the two CSVs identical.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any

LIBRARY_CSV = Path(__file__).resolve().parent / "reference" / "reference_library.csv"
SHEET_URL = "https://docs.google.com/spreadsheets/d/1fDi6fUNm7rGux1vA2BdTFHAAJ9GXUUFN4e6O0bddF44"

_UNKNOWN = re.compile(r"[^.;]*\bTo Be (Reviewed|Verified)\b[^.;]*[.;]?", re.IGNORECASE)
_WORD = re.compile(r"[a-z0-9]+")
_PAREN = re.compile(r"\s*\([^)]*\)")
_CLAUSE = re.compile(r";|\.\s")

# Extra words each pipeline looks for in a reference's genre, category and tags.
_PIPELINE_HINTS: dict[str, tuple[str, ...]] = {
    "animated-explainer": ("explainer", "educational", "storytelling", "stick", "stickman", "2d"),
    "documentary-montage": ("storytelling", "history", "explainer", "narration", "engineering"),
    "cinematic": ("fantasy", "drama", "emotional", "wordless", "adventure", "atmosphere"),
}

# --- The house cast: original Frameforge characters, reused in every video ------------------

HOUSE_CAST_TEXT = """LOOK: a real 2D cartoon, like a modern animated TV series. Every character has a full, solid body:
filled shapes with a dark outline, clothes, hair or fur, hands and feet. NEVER stick figures, line
limbs, wireframes or white-line drawings on a dark page.

HOUSE CAST (original Frameforge characters; reuse them, do not redesign them):
- PIP, the guide (main narrator/host): a friendly kid with a big round head, warm skin, messy
  chestnut hair, large eyes with highlights, rosy cheeks, orange scarf, teal jacket, navy trousers
  and brown boots. Calm, confident, explains with open-hand gestures.
- NOVA, the sidekick (asks the viewer's question, reacts, gets things wrong first): shorter and
  rounder, darker skin, black curly hair under an indigo beanie, yellow dungarees over a white
  shirt, red shoes; bigger eyes; bouncier timing than Pip.
- Together they are a contrasting duo (calm/curious). Use Pip alone for simple explainers, both for
  dialogue, comparisons, mistakes and reveals.

DRAWING RULES (characters, props and settings alike):
- Outline: one dark tint (#2B1B2E) 5px on characters and main props, thinner or none far away.
- Three tones on every main shape: base colour, a darker shadow shape on the side away from the
  light, a small highlight. Use gradients for sky, water, ground and glows.
- Proportions: head about a third of a person's height, thick rounded limbs, readable hands.
- Faces act: brows, eyelids, pupils with highlights and several mouth shapes (smile, open, "o",
  worried) shown and hidden by opacity as the feeling changes.
- Every character stands on a soft ground shadow and is large: a lead is 35 to 60% of the frame
  height in most shots; mix wide, medium and close shots.
- Settings are full-colour places filled edge to edge, wider than the frame so that no camera move
  shows an empty edge: sky with clouds or stars, far, middle and near layers, textured ground,
  plants, buildings with doors, windows and warm light, foreground pieces framing the shot.
- Choose a rich palette for the story's place, time of day and mood, and change light and colour as
  the story turns. Captions: rounded, bold, high contrast, never over a face or a key prop, with
  their lower edge at least 70px above the bottom of the frame.
- Framing holds to the end of every camera move: a full-body shot keeps the feet and their shadow
  in frame; a closer shot cuts at the waist or chest, never at the ankles or knees."""

STORY_CAST_TEXT = """STORY CHARACTERS: when the prompt names its own characters (for example a fox and a
star), those characters are the cast, not Pip and Nova. Build each one as its own rig,
<g class="ff-char ff-<name>">, with jointed part groups (ff-body, ff-head and the limbs, ears, tail
or rays it needs) as the rig contract says, with the same solid shapes, outline, three tones
and expressive face as the rig below. Animals get real anatomy: a filled body, muzzle or beak,
paws or wings, tail, fur or feather marks. Give each one a clear silhouette and its own colours and
clothes, and keep its design identical in every scene. Pip and Nova appear only if a narrator or
guide suits the story. With no named characters, use the house cast."""

SCENE_REQUIREMENTS = """REQUIRED IN EVERY SCENE (a page that misses any of these is rejected and sent back):
- At least one character rig (an element with class "ff-char") inside that scene's <section>, directed
  with FF.actor, and FF.camera on the scene's svg. At least 4 acting calls (.walk .run .jump .pose
  .feel .look .talk ...) for every scene of the page, with only the pose and feeling names listed.
- A drawn, full-colour setting with depth: layers with data-depth for sky, far, middle and near.
- The story is told through staging and action. Captions are short (about 8 words at most); no
  paragraphs, no bullet lists, no text-only or title-card scenes."""

# The rig Claude copies: one <g> per character, moved by the cartoon kit.
HOUSE_CAST_RIG_SVG = """<!-- PIP rig: feet at y=0, about 305 units tall, x=0 in the middle. Place it with
     <g id="s1-pip" transform="translate(x,y) scale(s)">rig</g>, s 1.2 to 2. The kit draws arms and legs from data-*; you draw
     hands and feet around 0,0 (the wrist or ankle), pointing down. -->
<g class="ff-char ff-pip" data-rig="biped">
  <ellipse class="ff-shadow" cx="0" cy="2" rx="66" ry="11" fill="#1B1026"/>
  <g class="ff-leg-l" data-from="-17 -96" data-len="44 44" data-w="25" data-color="#2F3E63"/>
  <g class="ff-foot-l"><path d="M-14,-12 L13,-12 L13,14 L-34,14 Q-38,-1 -14,-4 Z" fill="#8A4B2A" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/></g>
  <g class="ff-leg-r" data-from="17 -96" data-len="44 44" data-w="25" data-color="#3B4D7A"/>
  <g class="ff-foot-r"><path d="M14,-12 L-13,-12 L-13,14 L34,14 Q38,-1 14,-4 Z" fill="#A35B33" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/></g>
  <g class="ff-body" data-joint="0 -92">
    <g class="ff-arm-l" data-from="-31 -164" data-len="40 38" data-w="21" data-color="#157F7A"/>
    <g class="ff-hand-l"><path d="M-10,-5 L10,-5 Q15,14 5,20 Q-6,23 -12,15 Q-15,6 -10,-5 Z M9,3 Q19,5 16,13" fill="#F2B48C" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/></g>
    <path d="M-33,-176 Q0,-188 33,-176 Q46,-130 41,-84 Q0,-72 -41,-84 Q-46,-130 -33,-176 Z" fill="#1FA39B" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/>
    <path d="M-31,-173 Q-20,-130 -26,-81 L-38,-85 Q-43,-130 -31,-173 Z" fill="#157F7A"/>
    <path d="M2,-180 L3,-79" stroke="#0E5F5B" stroke-width="4"/><circle cx="12" cy="-140" r="4" fill="#FFD58A"/><circle cx="12" cy="-112" r="4" fill="#FFD58A"/>
    <g class="ff-lag" data-joint="10 -166" data-amount="1.3"><path d="M2,-168 L20,-168 L30,-112 L8,-108 Z" fill="#E8722A" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/></g>
    <g class="ff-head" data-joint="0 -182">
      <g class="ff-lag" data-joint="0 -290" data-amount="0.9"><path d="M-14,-292 L-26,-330 L2,-308 L20,-334 L20,-292 Z" fill="#7A4326" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/></g>
      <ellipse cx="-60" cy="-240" rx="11" ry="14" fill="#F2B48C" stroke="#2B1B2E" stroke-width="5"/><ellipse cx="60" cy="-240" rx="11" ry="14" fill="#FFC9A3" stroke="#2B1B2E" stroke-width="5"/>
      <path d="M0,-302 Q62,-300 60,-240 Q56,-182 0,-180 Q-56,-182 -60,-240 Q-62,-300 0,-302 Z" fill="#FFC9A3" stroke="#2B1B2E" stroke-width="5"/>
      <path d="M-57,-252 Q-60,-188 -6,-183 Q-40,-200 -44,-252 Z" fill="#F2B48C"/>
      <g class="ff-face">
        <ellipse cx="-38" cy="-210" rx="9" ry="6" fill="#FF8F7A" opacity="0.55"/><ellipse cx="38" cy="-210" rx="9" ry="6" fill="#FF8F7A" opacity="0.55"/>
        <g class="ff-eyes" data-y="-232"><ellipse cx="-23" cy="-232" rx="14" ry="17" fill="#FFFFFF" stroke="#2B1B2E" stroke-width="4"/><ellipse cx="23" cy="-232" rx="14" ry="17" fill="#FFFFFF" stroke="#2B1B2E" stroke-width="4"/>
          <g class="ff-pupils"><circle cx="-22" cy="-231" r="8" fill="#3A2416"/><circle cx="22" cy="-231" r="8" fill="#3A2416"/><circle cx="-19" cy="-235" r="3" fill="#FFFFFF"/><circle cx="25" cy="-235" r="3" fill="#FFFFFF"/></g></g>
        <g class="ff-brows"><path data-joint="-24 -258" d="M-36,-256 Q-24,-264 -12,-257" stroke="#5B2F19" stroke-width="6" fill="none" stroke-linecap="round"/><path data-joint="24 -258" d="M12,-257 Q24,-264 36,-256" stroke="#5B2F19" stroke-width="6" fill="none" stroke-linecap="round"/></g>
        <path d="M-3,-218 Q4,-212 8,-218" stroke="#C9764F" stroke-width="4" fill="none" stroke-linecap="round"/>
        <g class="ff-mouth" data-at="0 -200" data-w="17"/>
      </g>
      <path d="M-63,-246 Q-74,-316 0,-318 Q74,-316 63,-246 Q56,-272 38,-278 L30,-264 L16,-282 L0,-264 L-14,-282 L-32,-262 Q-52,-270 -63,-246 Z" fill="#7A4326" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/>
      <path d="M-34,-302 Q-10,-312 14,-307" stroke="#A8653B" stroke-width="6" fill="none" stroke-linecap="round"/>
    </g>
    <path d="M-38,-184 Q0,-162 38,-184 L36,-168 Q0,-146 -37,-168 Z" fill="#FF8A3D" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round"/>
    <g class="ff-arm-r" data-from="31 -164" data-len="40 38" data-w="21" data-color="#1FA39B"/>
    <g class="ff-hand-r"><path d="M10,-5 L-10,-5 Q-15,14 -5,20 Q6,23 12,15 Q15,6 10,-5 Z M-9,3 Q-19,5 -16,13" fill="#FFC9A3" stroke="#2B1B2E" stroke-width="5" stroke-linejoin="round" stroke-linecap="round"/></g>
  </g>
</g>
<!-- NOVA rig: the same groups and finish, class ff-nova, 80% of Pip's height with a rounder body, in
     her own colours; her beanie is a filled dome with a folded band, drawn after the hair. -->"""

# A four-legged animal, seen from the side. Its legs sit in front of and behind the body.
ANIMAL_RIG_SVG = """<g class="ff-char ff-fox" data-rig="quad"><ellipse class="ff-shadow" cx="0" cy="2" rx="95" ry="11" fill="#1B1026"/>
<g class="ff-leg-r" data-from="52 -66" data-len="29 29" data-w="17" data-color="#C75B1E" data-color2="#3A2320"/><g class="ff-foot-r"><path d="M-9,-4 L9,-4 Q22,4 18,14 L-10,14 Z" fill="#3A2320" stroke="#2B1B2E" stroke-width="5"/></g>
<g class="ff-leg-br" data-from="-46 -66" data-len="29 29" data-w="19" data-color="#C75B1E" data-color2="#3A2320"/><g class="ff-foot-br"><path d="M-9,-4 L9,-4 Q22,4 18,14 L-10,14 Z" fill="#3A2320" stroke="#2B1B2E" stroke-width="5"/></g>
<g class="ff-body" data-joint="0 -80"><g class="ff-tail" data-joint="-70 -92"><path d="M-68,-100 Q-130,-150 -168,-112 Q-150,-66 -68,-80 Z" fill="#F07F2E" stroke="#2B1B2E" stroke-width="5"/><path d="M-138,-126 Q-164,-124 -168,-112 Q-160,-92 -140,-86 Q-150,-106 -138,-126 Z" fill="#FFF3E0"/></g>
<path d="M-78,-92 Q-70,-126 0,-122 Q66,-130 74,-96 Q72,-56 30,-54 L-46,-54 Q-80,-58 -78,-92 Z" fill="#F07F2E" stroke="#2B1B2E" stroke-width="5"/><path d="M-50,-60 Q0,-40 48,-62 Q30,-54 -46,-54 Z" fill="#FFF3E0"/>
<g class="ff-head" data-joint="62 -112"><g class="ff-lag" data-joint="62 -186" data-amount="0.5"><path d="M46,-180 L50,-222 L78,-190 Z" fill="#F07F2E" stroke="#2B1B2E" stroke-width="5"/></g><g class="ff-lag" data-joint="96 -188" data-amount="0.5"><path d="M84,-190 L104,-226 L116,-184 Z" fill="#F07F2E" stroke="#2B1B2E" stroke-width="5"/></g>
<path d="M38,-146 Q40,-196 86,-196 Q122,-192 126,-158 L156,-138 Q152,-116 112,-112 Q44,-104 38,-146 Z" fill="#F07F2E" stroke="#2B1B2E" stroke-width="5"/><path d="M96,-132 Q126,-150 154,-136 Q150,-116 112,-112 Q80,-110 74,-118 Q84,-124 96,-132 Z" fill="#FFF3E0"/><ellipse cx="154" cy="-140" rx="9" ry="7" fill="#2B1B2E"/>
<g class="ff-face"><g class="ff-eyes" data-y="-160"><ellipse cx="100" cy="-160" rx="11" ry="14" fill="#fff" stroke="#2B1B2E" stroke-width="4"/><g class="ff-pupils"><circle cx="102" cy="-159" r="7" fill="#2B1B2E"/><circle cx="105" cy="-162" r="2.5" fill="#fff"/></g></g><g class="ff-brows"><path data-joint="100 -182" d="M88,-181 Q100,-188 112,-181" stroke="#7A3510" stroke-width="5" fill="none" stroke-linecap="round"/></g><g class="ff-mouth" data-at="126 -126" data-w="13"/></g></g></g>
<g class="ff-leg-l" data-from="42 -66" data-len="29 29" data-w="18" data-color="#F07F2E" data-color2="#3A2320"/><g class="ff-foot-l"><path d="M-9,-4 L9,-4 Q22,4 18,14 L-10,14 Z" fill="#4A2D28" stroke="#2B1B2E" stroke-width="5"/></g>
<g class="ff-leg-bl" data-from="-56 -66" data-len="29 29" data-w="21" data-color="#F07F2E" data-color2="#3A2320"/><g class="ff-foot-bl"><path d="M-9,-4 L9,-4 Q22,4 18,14 L-10,14 Z" fill="#4A2D28" stroke="#2B1B2E" stroke-width="5"/></g></g>"""

ANIMATION_RULES = """CARTOON KIT (Frameforge puts window.FF into your page before your script; call it, never write or
copy it). It moves characters like a real cartoon: elbows and knees bend, planted feet never slide,
moves start with a wind-up, overshoot and settle, hair and scarves trail behind, faces change
smoothly, and nobody is ever frozen (breathing, blinking and small shifts are automatic). You are the
DIRECTOR: you give the acting, the camera and the effects. Never tween a rig part (.ff-*) yourself.

RIG CONTRACT
- <g id="sN-leo" transform="translate(x,y) scale(s)"><g class="ff-char ff-leo" data-rig="biped">...
  Feet stand at y=0. data-rig: biped (seen from the front, like PIP), quad or bird (seen from the
  side, drawn facing RIGHT; the kit turns them round).
- Limbs are EMPTY groups the kit draws as bending tubes: <g class="ff-arm-r" data-from="shoulder x y"
  data-len="upper lower" data-w="thickness" data-color="sleeve" data-color2="bare lower half
  (optional)"/>, the same for ff-arm-l, ff-leg-l, ff-leg-r and, on a quad, the hind legs ff-leg-bl and
  ff-leg-br. Leg lengths add up to about the hip height minus 8. Right after each limb draw its end
  around 0,0: ff-hand-l/r (pointing down) and ff-foot-l/r/bl/br (sole at y=14). A held prop is drawn
  inside ff-hand-r.
- ff-body (data-joint = hips) holds the arms, the torso and ff-head (data-joint = neck). ff-face holds
  ff-eyes (data-y = eye centre) with ff-pupils inside, ff-brows (two paths, left then right, each with
  data-joint) and an EMPTY ff-mouth (data-at="x y" data-w="half width"; the kit draws it).
- Everything soft goes in <g class="ff-lag" data-joint="where it hangs from" data-amount="0.5-1.5">:
  pigtails, ponytails, scarf ends, skirts, ears, bag flaps. Two or more per character.
- ff-tail, ff-wing-l and ff-wing-r take data-joint too. Put no transform on any of these groups.

DIRECTING (tl = your paused timeline; all times are seconds on the page; places are scene x, y)
- const leo = FF.actor(tl, "#s1-leo"); then chain, in time order:
  .walk(x, t0, t1) .run(x, t0, t1) .sneak(x, t0, t1) (add {y} to change depth) .jump(t, {height, to})
  .fly([[x,y],...], t0, t1) for birds and anything airborne
  .pose(name, t, {dur, mirror}) names: stand relaxed hips wave point pointUp cheer think shrug present
  explain hold show crouch peek scared recoil sad proud hug lookOut
  .feel(name, t) names: calm happy excited laugh surprised scared sad angry curious determined
  worried sleepy
  .look("left"|"right"|"up"|"down"|"front" | [x, y] | otherActor, t)
  .talk(t0, t1) .waveHand(t0, t1) .laugh(t0, t1) .nod(t) .shakeHead(t) .shiver(t0, t1) .dance(t0, t1)
- FF.camera(tl, "#sN-cam", [{x, y, zoom}, {t, x, y, zoom, dur, ease}, ...], {follow: leo, followFrom,
  followTo, shake: [{t, power}]}): x, y is the point in the middle of the picture, zoom 1 to 2.6. A
  dur of 0.01 is a cut to a new shot.
- FF.prop(tl, "#box", [{t, x, y, rotate, scale, opacity, dur, ease}]) moves things with weight (changes
  from how it is drawn; ease: act pop bounce in out inOut linear). FF.sway(tl, ".s1-grass", {amount,
  period}) for plants, flags, lamps and boats (each has data-joint).
- FF.puff(tl, "#sN-fx", x, y, t) dust; FF.sparkle(...) magic; FF.pops(...) a surprise or a hit;
  FF.weather(tl, "#sN-fx", "leaves"|"petals"|"snow"|"rain"|"dust"|"fireflies", t0, t1, {width}).
- FF.caption(tl, "#cN", t0, t1). Use plain tl.to only for what the kit has no word for (doors, light,
  the sun, a fade between scenes).

SCENE SKELETON
<section id="scene-N" class="clip" ...><svg id="sN-cam" data-world="2880 1080" width="1920" height="1080"
 viewBox="0 0 1920 1080"><g data-depth="0.15">sky</g><g data-depth="0.45">far</g><g data-depth="1">ground,
 buildings, props, characters, <g id="sN-fx"></g></g><g data-depth="1.3">a few leaves or posts at the very
 edges</g></svg><div class="cap" id="cN">...</div></section>
Every layer is drawn over the full data-world width. Ids start with sN-, also in <defs>.

ACTING RULES (what makes it a cartoon and not a puppet)
- Something new happens every 1 to 1.5 seconds: a move, a pose, a look, a feeling. Never let a
  character keep one pose for more than 2 seconds; never rely on the camera alone for movement.
- Characters GO somewhere: they enter, cross, run, climb, hide, reach, pick up and react.
- Think first, then act: look at the thing, change feeling, then move. Big feelings use the whole
  body (surprised + recoil + jump + pops; happy + cheer + jump).
- Everybody in the shot acts: the others look, nod, react a beat later, never stand and wait.
- Two or three shots in every scene (wide, then close on a face, then follow the action) with cuts
  or quick moves; the setting is alive (sway, weather, birds, smoke, water).
- One clear story beat per scene: want, try, surprise, result. Captions are short, timed to the
  narration. Transitions follow each scene's "transition" value (cut, fade, whip)."""

_RULES_TEXT = """REFERENCE USE RULES:
- References are for technique only: pacing, staging, gag structure, motion and mood.
- Never reproduce a referenced character, its name, logo, design or a creator's signature look
  (many are study-only or need permission). Use the house cast instead.
- Fields that were unknown in the library are omitted; do not invent details about references."""


@dataclass(frozen=True)
class Reference:
    ref_id: str
    title: str
    category: str
    subcategory: str
    genre: str
    visual_style: str
    tags: str
    licence: str
    notes: str
    video_format: str

    def search_words(self) -> set[str]:
        text = " ".join(
            (self.category, self.subcategory, self.genre, self.tags.replace("_", " "), self.title)
        ).lower()
        return set(_WORD.findall(text))


def _clean(text: str) -> str:
    """Drop clauses the library marks as unknown ("To Be Reviewed")."""
    return " ".join(_UNKNOWN.sub("", text or "").split()).strip(" ;,.")


def _technique_style(visual_style: str) -> str:
    """Visual style without creator/studio names: "(X style)" parentheticals are removed so the
    brief describes a technique, never a specific creator's look."""
    return " ".join(_PAREN.sub("", visual_style).split()).strip(" ;,.")


def _technique_notes(notes: str) -> str:
    """Keep only what transfers: "study ..." techniques and the runtime (pacing)."""
    kept: list[str] = []
    for clause in _CLAUSE.split(notes):
        c = clause.strip()
        low = c.lower()
        if low.startswith("study ") or low.startswith(("approx.", "duration:")) or "runtime" in low:
            kept.append(c.rstrip("."))
    return "; ".join(kept)


@lru_cache(maxsize=1)
def load_reference_library(path: str = str(LIBRARY_CSV)) -> tuple[Reference, ...]:
    """Read the CSV snapshot. Missing file -> no references (the house cast still applies)."""
    csv_path = Path(path)
    if not csv_path.is_file():
        return ()
    refs: list[Reference] = []
    with csv_path.open(encoding="utf-8", newline="") as fh:
        for row in csv.DictReader(fh):
            ref_id = (row.get("Reference ID") or "").strip()
            if not ref_id:
                continue
            refs.append(
                Reference(
                    ref_id=ref_id,
                    title=(row.get("Video Title") or "").strip(),
                    category=(row.get("Animation Category") or "").strip(),
                    subcategory=(row.get("Animation Subcategory") or "").strip(),
                    genre=(row.get("Genre / Theme") or "").strip(),
                    visual_style=_technique_style(_clean(row.get("Visual Style") or "")),
                    tags=(row.get("Tags / Keywords") or "").strip(),
                    licence=(row.get("Source / License Information") or "").strip(),
                    notes=_technique_notes(_clean(row.get("Additional Notes") or "")),
                    video_format=(row.get("Video Format") or "").strip(),
                )
            )
    return tuple(refs)


def select_references(
    prompt: str, pipeline: str, *, limit: int = 3, library: tuple[Reference, ...] | None = None
) -> list[Reference]:
    """The `limit` references closest to the topic and pipeline (deterministic, ties by id)."""
    refs = load_reference_library() if library is None else library
    topic = set(_WORD.findall(prompt.lower()))
    hints = set(_PIPELINE_HINTS.get(pipeline, ()))

    def score(ref: Reference) -> tuple[float, str]:
        words = ref.search_words()
        value = 3.0 * len(topic & words) + 2.0 * len(hints & words)
        if ref.video_format.lower() == "youtube shorts":
            value += 0.5  # Frameforge makes short-form video; prefer short-form pacing
        return (-value, ref.ref_id)

    return sorted(refs, key=score)[:limit]


def reference_brief(prompt: str, pipeline: str, *, limit: int = 3) -> str:
    """Per-job block for the user message: the chosen references as technique notes."""
    chosen = select_references(prompt, pipeline, limit=limit)
    if not chosen:
        return "STYLE REFERENCES: none available; follow the house cast and animation rules."
    lines = ["STYLE REFERENCES (technique only, chosen for this topic):"]
    for ref in chosen:
        parts = [f"{ref.category} / {ref.subcategory}", ref.genre]
        if ref.visual_style:
            parts.append(ref.visual_style)
        if ref.notes:
            parts.append(ref.notes)
        lines.append(f"- {ref.ref_id}: " + "; ".join(p for p in parts if p))
    return "\n".join(lines)


def atelier_style_system_text() -> str:
    """Static block appended to the Atelier (HTML animation) system prompt."""
    return "\n\n".join(
        (
            HOUSE_CAST_TEXT,
            STORY_CAST_TEXT,
            "RIG TO COPY:\n" + HOUSE_CAST_RIG_SVG,
            "ANIMAL RIG (an example of a quad; give every animal its own shapes):\n"
            + ANIMAL_RIG_SVG,
            ANIMATION_RULES,
            SCENE_REQUIREMENTS,
            _RULES_TEXT,
        )
    )


def planner_style_system_text() -> str:
    """Static block appended to the scene-planner system prompt."""
    return (
        HOUSE_CAST_TEXT
        + "\n"
        + STORY_CAST_TEXT
        + '\nEvery scene must add "characters" (the names of the characters on screen: the '
        'story\'s own characters, or "Pip"/"Nova") and "action" (one short line of what they do '
        "and where). Plan a story told through action, not a lecture; keep on_screen_text to about "
        "8 words. Keep every other key exactly as specified.\n\n" + _RULES_TEXT
    )


# ---- The cartoon kit (D-113) -----------------------------------------------------------------

CARTOON_KIT_JS = Path(__file__).resolve().parent / "cartoon_kit.js"
_KIT_RE = re.compile(r'<script id="ff-cartoon-kit">.*?</script>\n?', re.S)
_ACT_RE = re.compile(
    r"\.(?:walk|run|sneak|go|jump|fly|pose|feel|look|talk|waveHand|laugh|nod|shakeHead|shiver|dance)\("
)
MIN_ACTS_PER_SCENE = 4


def uses_cartoon_kit(doc: str) -> bool:
    return "FF.actor(" in _KIT_RE.sub("", doc)


def strip_cartoon_kit(doc: str) -> str:
    """The page as Claude wrote it."""
    return _KIT_RE.sub("", doc)


def inject_cartoon_kit(doc: str) -> str:
    """Put the kit before the page's first script that is written in the page itself."""
    doc = strip_cartoon_kit(doc)
    if not uses_cartoon_kit(doc):
        return doc
    kit = f'<script id="ff-cartoon-kit">{CARTOON_KIT_JS.read_text(encoding="utf-8")}</script>\n'
    for m in re.finditer(r"<script\b[^>]*>", doc, re.I):
        if "src=" not in m.group(0).lower():
            return doc[: m.start()] + kit + doc[m.start() :]
    return doc


@lru_cache(maxsize=1)
def _kit_names() -> dict[str, frozenset[str]]:
    """The pose and feeling names, read from the kit so that the two cannot differ."""
    kit = CARTOON_KIT_JS.read_text(encoding="utf-8")
    out = {}
    for call, table in (("pose", "POSES"), ("feel", "FEELINGS")):
        body = kit.split(f"var {table} = {{", 1)[1].split("\n  };", 1)[0]
        out[call] = frozenset(re.findall(r"^\s+(\w+): \{", body, re.M))
    return out


def _acting_problems(scripts: str, scene_count: int) -> list[str]:
    problems: list[str] = []
    if "FF.actor(" not in scripts:
        return ["No character is directed: call FF.actor for every character of every scene."]
    if "FF.camera(" not in scripts:
        problems.append("No camera: call FF.camera on every scene's svg.")
    acts, least = len(_ACT_RE.findall(scripts)), MIN_ACTS_PER_SCENE * scene_count
    if acts < least:
        problems.append(
            f"The characters stand still too much: {acts} acting calls for {scene_count} scenes; "
            f"give at least {least}, with something new every 1 to 1.5 seconds."
        )
    for call, known in _kit_names().items():
        for name in sorted(set(re.findall(rf"\.{call}\(\s*[\"'](\w+)[\"']", scripts)) - known):
            problems.append(f'.{call}("{name}") does not exist; use {", ".join(sorted(known))}.')
    return problems


# ---- Checking an authored page (D-092) ------------------------------------------------------

_SECTION_RE = re.compile(r"<section\b([^>]*)>(.*?)</section>", re.S | re.I)
_SCENE_ID_RE = re.compile(r'id="scene-(\d+)"')
_SCRIPT_RE = re.compile(r"<script\b[^>]*>(.*?)</script>", re.S | re.I)


def character_page_problems(
    doc: str, audio_rel_src: str, scene_count: int, *, kit: bool = True
) -> list[str]:
    """What stops `doc` from being a character animation the pipeline accepts; empty if none.
    `kit=False` is for editing a page made before the cartoon kit."""
    problems: list[str] = []
    lower = doc.lower()
    for ok, msg in (
        ("<html" in lower, "The answer is not a complete HTML document."),
        (
            'data-composition-id="root"' in doc,
            'The root div with data-composition-id="root" is missing.',
        ),
        (
            "window.__timelines" in doc,
            "The paused GSAP timeline registered on window.__timelines is missing.",
        ),
        (
            audio_rel_src in doc,
            f"The narration <audio> element with src={audio_rel_src} is missing.",
        ),
    ):
        if not ok:
            problems.append(msg)
    scenes: dict[int, str] = {}
    for attrs, body in _SECTION_RE.findall(doc):
        m = _SCENE_ID_RE.search(attrs)
        if m:
            scenes[int(m.group(1))] = body
    for i in range(1, scene_count + 1):
        if i not in scenes:
            problems.append(f'Scene {i}: no <section id="scene-{i}"> element.')
        elif "ff-char" not in scenes[i]:
            problems.append(f'Scene {i}: no character rig (an element with class "ff-char").')
    scripts = " ".join(_SCRIPT_RE.findall(doc))
    if kit:
        problems += _acting_problems(scripts, scene_count)
    elif ".ff-" not in scripts:
        problems.append("No GSAP tween moves a character part (no .ff- selector in the timeline).")
    return problems


def check_report_problems(report: Any) -> list[str]:
    """Error findings from a `hyperframes check --json` report as short lines for Claude."""
    out: list[str] = []
    if not isinstance(report, dict):
        return out
    for section, value in report.items():
        findings = value.get("findings") if isinstance(value, dict) else None
        for f in findings or []:
            if not isinstance(f, dict) or f.get("severity") != "error":
                continue
            where = f.get("selector") or ""
            when = f" at {f['time']}s" if f.get("time") is not None else ""
            hint = f" Fix: {f['fixHint']}" if f.get("fixHint") else ""
            out.append(f"[{section}/{f.get('code')}] {where}{when}: {f.get('message')}{hint}"[:500])
    return out[:20]


def repair_request(problems: list[str]) -> str:
    """User message asking Claude to correct its own page."""
    listed = "\n".join(f"- {p}" for p in problems)
    return (
        "Your HTML page was rejected. Fix every problem below and return the complete corrected "
        "HTML document only. Keep the same characters, story, scenes, timings and audio element.\n"
        f"{listed}"
    )
