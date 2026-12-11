"""Turn one idea into a validated vertical-video script and shot list (US-049)."""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

import httpx
from pydantic import ValidationError as PydanticValidationError

from app.core.config import Settings

from .policy import check_content_policy, check_texts_policy
from .prompts import (
    PROMPT_VERSION,
    build_anthropic_system_blocks,
    build_generation_messages,
    build_repair_messages,
)
from .schemas import (
    CallTokenUsageOut,
    GeneratedScriptPlan,
    GenerateScriptOut,
    SupportedLanguagesOut,
    TokenUsageSummaryOut,
    count_spoken_words,
)

log = logging.getLogger(__name__)

MAX_REPAIR_ATTEMPTS = 2
ANTHROPIC_MESSAGES_URL = "https://api.anthropic.com/v1/messages"
ANTHROPIC_VERSION = "2023-06-01"

_JSON_FENCE_RE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)


class ScriptGenerationError(Exception):
    """Domain error mapped cleanly to ApiError by HTTP routes."""

    def __init__(
        self,
        status_code: int,
        detail: str,
        code: str,
        fields: dict[str, str] | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail
        self.code = code
        self.fields = fields


@dataclass(frozen=True)
class LlmCallResult:
    raw_text: str
    model: str
    input_tokens: int
    output_tokens: int
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0


class ScriptLlmClient(Protocol):
    async def complete(
        self,
        *,
        model: str,
        system_blocks: list[dict[str, Any]],
        messages: list[dict[str, str]],
        max_tokens: int = 2048,
    ) -> LlmCallResult: ...


class AnthropicScriptClient:
    """Server-side Claude Messages API client with system prompt caching."""

    def __init__(
        self,
        api_key: str,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 60.0,
    ) -> None:
        if not api_key.strip():
            raise ValueError("ANTHROPIC_API_KEY must not be empty.")
        self._api_key = api_key.strip()
        self._transport = transport
        self._timeout = timeout

    async def complete(
        self,
        *,
        model: str,
        system_blocks: list[dict[str, Any]],
        messages: list[dict[str, str]],
        max_tokens: int = 2048,
    ) -> LlmCallResult:
        headers = {
            "x-api-key": self._api_key,
            "anthropic-version": ANTHROPIC_VERSION,
            "content-type": "application/json",
        }
        payload = {
            "model": model,
            "max_tokens": max_tokens,
            "temperature": 0.2,
            "system": system_blocks,
            "messages": messages,
        }
        try:
            async with httpx.AsyncClient(
                transport=self._transport, timeout=self._timeout
            ) as client:
                response = await client.post(ANTHROPIC_MESSAGES_URL, headers=headers, json=payload)
        except httpx.HTTPError as exc:
            raise ScriptGenerationError(
                502,
                "The script generator could not be reached. Please try again.",
                "script_provider_error",
            ) from exc

        if response.status_code >= 400:
            raise ScriptGenerationError(
                502,
                f"The script generator returned status {response.status_code}. Please try again.",
                "script_provider_error",
            )

        try:
            body = response.json()
        except ValueError as exc:
            raise ScriptGenerationError(
                502,
                "The script generator returned an unreadable response. Please try again.",
                "script_provider_error",
            ) from exc
        if not isinstance(body, dict):
            raise ScriptGenerationError(
                502,
                "The script generator returned an unexpected payload. Please try again.",
                "script_provider_error",
            )
        blocks = body.get("content") or []
        text_parts = [
            str(block.get("text", ""))
            for block in blocks
            if isinstance(block, dict) and block.get("type") == "text"
        ]
        usage = body.get("usage") or {}
        return LlmCallResult(
            raw_text="\n".join(text_parts).strip(),
            model=str(body.get("model") or model),
            input_tokens=int(usage.get("input_tokens") or 0),
            output_tokens=int(usage.get("output_tokens") or 0),
            cache_creation_input_tokens=int(usage.get("cache_creation_input_tokens") or 0),
            cache_read_input_tokens=int(usage.get("cache_read_input_tokens") or 0),
        )


def _mock_plan_json(idea: str, language: str) -> str:
    topic = " ".join(idea.strip().split())[:60].rstrip(".")
    short_topic = " ".join(topic.split()[:4]) or "this topic"
    if language == "Hindi":
        lines = [
            ("hook", "क्या आप जानते हैं यह आसान तरीका?", "Close-up", "Slow push-in", "बड़ा राज़"),
            ("setup", f"आज हम बात करेंगे {short_topic} के बारे में।", "Medium", "Static", "सीधी बात"),
            ("turn", "सही कदम अपनाकर आप बेहतर नतीजे पा सकते हैं।", "Medium", "Pan right", "3 आसान स्टेप्स"),
            ("payoff", "अभी आज़माएँ और फर्क खुद देखें।", "Close-up", "Static", "अभी शुरू करें"),
        ]
        title = f"{short_topic} — 14 सेकंड गाइड"
        desc = f"{short_topic} को आसान तरीके से समझें।"
        cover = "अभी देखें"
    elif language == "Punjabi":
        lines = [
            ("hook", "ਕੀ ਤੁਸੀਂ ਇਹ ਆਸਾਨ ਤਰੀਕਾ ਜਾਣਦੇ ਹੋ?", "Close-up", "Slow push-in", "ਖ਼ਾਸ ਗੱਲ"),
            ("setup", f"ਅੱਜ ਅਸੀਂ {short_topic} ਬਾਰੇ ਗੱਲ ਕਰਾਂਗੇ।", "Medium", "Static", "ਸਿੱਧੀ ਗੱਲ"),
            ("turn", "ਸਹੀ ਕਦਮ ਨਾਲ ਤੁਸੀਂ ਵਧੀਆ ਨਤੀਜੇ ਪਾ ਸਕਦੇ ਹੋ।", "Medium", "Pan right", "3 ਸੌਖੇ ਕਦਮ"),
            ("payoff", "ਹੁਣੇ ਅਜ਼ਮਾਓ ਅਤੇ ਫ਼ਰਕ ਖ਼ੁਦ ਦੇਖੋ।", "Close-up", "Static", "ਹੁਣੇ ਸ਼ੁਰੂ ਕਰੋ"),
        ]
        title = f"{short_topic} — 14 ਸਕਿੰਟ ਗਾਈਡ"
        desc = f"{short_topic} ਨੂੰ ਆਸਾਨ ਤਰੀਕੇ ਨਾਲ ਸਮਝੋ।"
        cover = "ਹੁਣੇ ਦੇਖੋ"
    else:
        lines = [
            (
                "hook",
                f"Stop wasting hours on {short_topic} today.",
                "Close-up",
                "Slow push-in",
                "Save Hours",
            ),
            (
                "setup",
                f"Most teams overcomplicate {short_topic} and lose momentum.",
                "Medium",
                "Static",
                "Common Trap",
            ),
            (
                "turn",
                f"Switch to one clear checklist for {short_topic} and ship faster cleanly.",
                "Medium-close",
                "Subtle pan",
                "3-Step Shift",
            ),
            (
                "payoff",
                "Try it on your next project and subscribe.",
                "Close-up",
                "Static",
                "Try It Now",
            ),
        ]
        title = f"Faster {short_topic} in 14 Seconds"
        desc = f"How to simplify {short_topic} with one clear routine."
        cover = "3-Step Shift"

    beats_windows = [
        ("hook", 0.0, 2.0, "Immediate scroll-stopping opener"),
        ("setup", 2.0, 6.0, "Frame the everyday problem"),
        ("turn", 6.0, 11.0, "Show the key insight and steps"),
        ("payoff", 11.0, 14.0, "Payoff and direct call to action"),
    ]
    durations = [2.0, 4.0, 5.0, 3.0]
    transitions = ["whip-cut", "match-cut", "cut", "fade-out"]
    sfx_cues = [
        "subtle riser + ducked beat (-20 dB)",
        "ducked ambient groove (-20 dB)",
        "soft chime + ducked beat (-20 dB)",
        "clean resolve sting (-18 dB)",
    ]
    payload = {
        "language": language,
        "total_duration_seconds": 14.0,
        "character_bible": {
            "name": "Aarav",
            "personality": "Sharp, practical, encouraging mentor",
            "visual_spec": (
                "9:16 1080x1920 at 30 fps, soft key light, clean studio background, smart-casual"
            ),
            "voice_direction": "Warm confident delivery around 2.5 words/s at -14 LUFS",
        },
        "beats": [
            {"beat": name, "start_seconds": start, "end_seconds": end, "summary": summary}
            for name, start, end, summary in beats_windows
        ],
        "script_lines": [
            {"speaker": "Aarav", "text": spoken, "beat": beat} for beat, spoken, _, _, _ in lines
        ],
        "shot_list": [
            {
                "scene_number": idx + 1,
                "beat": beat,
                "duration_seconds": durations[idx],
                "shot_size": shot_size,
                "camera_move": cam_move,
                "on_screen_text": overlay,
                "dialogue_line": spoken,
                "sfx": sfx_cues[idx],
                "transition": transitions[idx],
                "caption_safe_zone": "Keep clear of top 12%, bottom 25%, right 10%",
            }
            for idx, (beat, spoken, shot_size, cam_move, overlay) in enumerate(lines)
        ],
        "publishing_copy": {
            "title": title,
            "description": desc,
            "hashtags": ["#Frameforge", "#Shorts", "#Productivity"],
            "cover_text": cover,
        },
    }
    return json.dumps(payload, ensure_ascii=False)


class MockScriptClient:
    """Offline Claude substitute returning strict JSON without network calls (D-021/D-076)."""

    def __init__(
        self,
        responder: Callable[[str, list[dict[str, str]], int], str] | None = None,
    ) -> None:
        self._responder = responder
        self._call_index = 0

    async def complete(
        self,
        *,
        model: str,
        system_blocks: list[dict[str, Any]],
        messages: list[dict[str, str]],
        max_tokens: int = 2048,
    ) -> LlmCallResult:
        del system_blocks, max_tokens
        self._call_index += 1
        prompt_text = messages[-1]["content"] if messages else ""
        if self._responder is not None:
            raw = self._responder(model, messages, self._call_index)
        else:
            language = "English"
            idea = "creator productivity tip"
            for line in prompt_text.splitlines():
                if line.startswith("Requested language:"):
                    language = line.split(":", 1)[1].strip()
                elif line.startswith("Customer idea:"):
                    idea = line.split(":", 1)[1].strip()
            raw = _mock_plan_json(idea, language)
        return LlmCallResult(
            raw_text=raw,
            model=model,
            input_tokens=420,
            output_tokens=260,
            cache_creation_input_tokens=0,
            cache_read_input_tokens=310,
        )


def _strip_json_fences(raw_text: str) -> str:
    match = _JSON_FENCE_RE.match(raw_text.strip())
    return match.group(1) if match else raw_text.strip()


def validate_raw_script_json(
    raw_text: str,
    *,
    expected_language: str,
) -> tuple[GeneratedScriptPlan | None, list[str]]:
    """Parse raw model output into GeneratedScriptPlan or return detailed validation errors."""
    cleaned = _strip_json_fences(raw_text)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        return None, [f"Invalid JSON: {exc.msg} at line {exc.lineno} column {exc.colno}"]

    if not isinstance(parsed, dict):
        return None, ["Root JSON value must be an object."]

    try:
        plan = GeneratedScriptPlan.model_validate(parsed)
    except PydanticValidationError as exc:
        return None, [
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()
        ]

    if plan.language != expected_language:
        return None, [f"language must be {expected_language!r}, got {plan.language!r}."]
    return plan, []


def check_generated_plan_policy(plan: GeneratedScriptPlan) -> None:
    """Enforce content policy across all generated text before showing to the customer."""
    pairs: list[tuple[str, str]] = [
        ("character_bible.name", plan.character_bible.name),
        ("character_bible.personality", plan.character_bible.personality),
        ("character_bible.visual_spec", plan.character_bible.visual_spec),
        ("character_bible.voice_direction", plan.character_bible.voice_direction),
        ("publishing_copy.title", plan.publishing_copy.title),
        ("publishing_copy.description", plan.publishing_copy.description),
        ("publishing_copy.cover_text", plan.publishing_copy.cover_text),
    ]
    for idx, line in enumerate(plan.script_lines):
        pairs.append((f"script_lines[{idx}].text", line.text))
    for idx, shot in enumerate(plan.shot_list):
        pairs.append((f"shot_list[{idx}].dialogue_line", shot.dialogue_line))
        pairs.append((f"shot_list[{idx}].on_screen_text", shot.on_screen_text))
    check_texts_policy(pairs)


def supported_script_languages(settings: Settings) -> SupportedLanguagesOut:
    """Return languages enabled for script generation (English always required; AC 6)."""
    verified = [lang for lang in settings.languages if lang in settings.voice_verified_languages]
    if "English" not in verified:
        verified.insert(0, "English")
    return SupportedLanguagesOut(
        required_language="English",
        supported_languages=verified,
        voice_verified_languages=verified,
        all_configured_languages=list(settings.languages),
        prompt_version=PROMPT_VERSION,
    )


class ScriptGeneratorService:
    """Coordinates policy checks, prompt-cached Claude calls, <=2 repairs, and token logging."""

    def __init__(self, settings: Settings, client: ScriptLlmClient) -> None:
        self.settings = settings
        self.client = client

    def supported_languages(self) -> SupportedLanguagesOut:
        return supported_script_languages(self.settings)

    def _check_language_gate(self, language: str) -> SupportedLanguagesOut:
        lang_status = self.supported_languages()
        if language not in self.settings.languages:
            raise ScriptGenerationError(
                422,
                f"Language must be one of: {', '.join(self.settings.languages)}.",
                "invalid_language",
                fields={"language": "Choose a supported language."},
            )
        if language not in lang_status.supported_languages:
            raise ScriptGenerationError(
                422,
                f"{language} scripts are unavailable until the voice step passes for {language}. "
                f"Currently supported: {', '.join(lang_status.supported_languages)}.",
                "language_voice_not_verified",
                fields={"language": f"Voice step has not passed for {language} yet."},
            )
        return lang_status

    async def _call_and_log(
        self,
        *,
        stage: Literal["draft", "final", "repair"],
        attempt: int,
        model: str,
        system_blocks: list[dict[str, Any]],
        messages: list[dict[str, str]],
        usage_records: list[CallTokenUsageOut],
    ) -> LlmCallResult:
        result = await self.client.complete(
            model=model,
            system_blocks=system_blocks,
            messages=messages,
        )
        usage_records.append(
            CallTokenUsageOut(
                stage=stage,
                attempt=attempt,
                model=result.model,
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                cache_creation_input_tokens=result.cache_creation_input_tokens,
                cache_read_input_tokens=result.cache_read_input_tokens,
            )
        )
        log.info(
            "claude_script_call stage=%s attempt=%d model=%s prompt_version=%s "
            "input_tokens=%d output_tokens=%d cache_creation_input_tokens=%d "
            "cache_read_input_tokens=%d",
            stage,
            attempt,
            result.model,
            PROMPT_VERSION,
            result.input_tokens,
            result.output_tokens,
            result.cache_creation_input_tokens,
            result.cache_read_input_tokens,
        )
        return result

    async def generate(
        self,
        idea: str,
        language: str = "English",
        *,
        use_sonnet_draft: bool = False,
    ) -> GenerateScriptOut:
        """Generate a strict validated script + shot list from one idea."""
        cleaned_idea = idea.strip()
        if len(cleaned_idea) < 3:
            raise ScriptGenerationError(
                422,
                "Please enter at least 3 characters describing your idea.",
                "invalid_input",
                fields={"idea": "Describe your idea in a few words."},
            )

        lang_status = self._check_language_gate(language)
        check_content_policy(cleaned_idea, field="idea")

        system_blocks = build_anthropic_system_blocks()
        usage_records: list[CallTokenUsageOut] = []

        draft_json: str | None = None
        draft_model_used: str | None = None
        if use_sonnet_draft:
            draft_res = await self._call_and_log(
                stage="draft",
                attempt=1,
                model=self.settings.script_draft_model,
                system_blocks=system_blocks,
                messages=build_generation_messages(cleaned_idea, language),
                usage_records=usage_records,
            )
            draft_json = draft_res.raw_text
            draft_model_used = draft_res.model

        final_res = await self._call_and_log(
            stage="final",
            attempt=1,
            model=self.settings.script_final_model,
            system_blocks=system_blocks,
            messages=build_generation_messages(cleaned_idea, language, draft_json=draft_json),
            usage_records=usage_records,
        )
        current_raw = final_res.raw_text
        plan, errors = validate_raw_script_json(current_raw, expected_language=language)

        repair_attempts = 0
        while plan is None and repair_attempts < MAX_REPAIR_ATTEMPTS:
            repair_attempts += 1
            repair_res = await self._call_and_log(
                stage="repair",
                attempt=repair_attempts,
                model=self.settings.script_final_model,
                system_blocks=system_blocks,
                messages=build_repair_messages(cleaned_idea, language, current_raw, errors),
                usage_records=usage_records,
            )
            current_raw = repair_res.raw_text
            plan, errors = validate_raw_script_json(current_raw, expected_language=language)

        if plan is None:
            raise ScriptGenerationError(
                422,
                "Generated script did not meet timing or schema checks after 2 revisions: "
                + "; ".join(errors[:3]),
                "script_generation_invalid",
            )

        check_generated_plan_policy(plan)

        word_count = count_spoken_words(plan.script_lines)
        words_per_second = round(word_count / plan.total_duration_seconds, 2)
        usage_summary = TokenUsageSummaryOut(
            input_tokens=sum(c.input_tokens for c in usage_records),
            output_tokens=sum(c.output_tokens for c in usage_records),
            cache_creation_input_tokens=sum(c.cache_creation_input_tokens for c in usage_records),
            cache_read_input_tokens=sum(c.cache_read_input_tokens for c in usage_records),
            calls_count=len(usage_records),
            per_call=usage_records,
        )
        return GenerateScriptOut(
            prompt_version=PROMPT_VERSION,
            model=final_res.model,
            draft_model=draft_model_used,
            repair_attempts=repair_attempts,
            word_count=word_count,
            words_per_second=words_per_second,
            supported_languages=lang_status.supported_languages,
            voice_verified_languages=lang_status.voice_verified_languages,
            token_usage=usage_summary,
            plan=plan,
        )


def build_script_client(settings: Settings) -> ScriptLlmClient:
    """Build MockScriptClient unless live provider + key are configured (D-021/D-076)."""
    if settings.provider != "mock" and settings.anthropic_api_key:
        return AnthropicScriptClient(settings.anthropic_api_key)
    return MockScriptClient()
