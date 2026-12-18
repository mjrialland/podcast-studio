"""Script direction presets and style definitions."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ScriptStylePreset:
    id: str
    name: str
    description: str
    directions: str
    recommended_tone: str
    recommended_depth: str


SCRIPT_STYLE_PRESETS: list[ScriptStylePreset] = [
    ScriptStylePreset(
        id="conversational_educational",
        name="Conversational Educational",
        description="Curious, engaging explanation that makes complex ideas click naturally.",
        directions=(
            "Write as an engaging, unscripted-feeling conversation where one host unpacks core concepts "
            "with crisp analogies while the other asks sharp clarifying questions, reacts naturally, and "
            "connects ideas to practical implications. Avoid lecture monologues."
        ),
        recommended_tone="warm, curious, witty",
        recommended_depth="intermediate",
    ),
    ScriptStylePreset(
        id="executive_tech_brief",
        name="Executive Technical Brief",
        description="Two sharp presenters pitching & stress-testing a technical proposal for leadership.",
        directions=(
            "Frame the conversation as a focused, high-signal technical briefing between two colleagues "
            "preparing or presenting an architecture/idea to executive leadership. Emphasize ROI, concrete "
            "trade-offs, risks, timelines, and crisp answers to tough executive skepticism while keeping natural banter."
        ),
        recommended_tone="sharp, authoritative, pragmatic",
        recommended_depth="executive-technical",
    ),
    ScriptStylePreset(
        id="comedic_storytellers",
        name="Comedic Storytellers",
        description="Funny, expressive friends riffing on an amusing story or bizarre real-world events.",
        directions=(
            "Write as two genuinely funny hosts swapping an entertaining story with comedic timing, "
            "callbacks, playful sarcasm, audible chuckles/laughter, disbelief reactions, and short tangents "
            "before snapping back to the main arc."
        ),
        recommended_tone="humorous, playful, expressive",
        recommended_depth="accessible",
    ),
    ScriptStylePreset(
        id="investigative_discussion",
        name="Investigative Discussion",
        description="Methodical deep look at evidence, gaps, and unanswered questions.",
        directions=(
            "Treat the topic like an investigative audio documentary discussion. Follow the evidence trail, "
            "highlight surprising contradictions, distinguish verified facts from speculation, and build curiosity."
        ),
        recommended_tone="focused, probing, dramatic",
        recommended_depth="deep",
    ),
    ScriptStylePreset(
        id="friendly_debate",
        name="Friendly Debate",
        description="Spirited disagreement with smart pushback, interruptions, and mutual respect.",
        directions=(
            "Give the hosts clearly contrasting perspectives. Include genuine pushback, mid-thought "
            "interruptions, conceding good points when earned, and witty rebuttals without hostility."
        ),
        recommended_tone="spirited, sharp, collegial",
        recommended_depth="intermediate",
    ),
    ScriptStylePreset(
        id="skeptical_analysis",
        name="Skeptical Analysis",
        description="Critical examination of claims, methodology, incentives, and hype.",
        directions=(
            "Have at least one host play the rigorous skeptic challenging assumptions, sample sizes, "
            "incentives, and hype while the other defends or contextualizes the strongest evidence."
        ),
        recommended_tone="skeptical, incisive, dry humor",
        recommended_depth="deep",
    ),
    ScriptStylePreset(
        id="technical_deep_dive",
        name="Technical Deep Dive",
        description="Practitioner-level walkthrough of architecture, benchmarks, and edge cases.",
        directions=(
            "Go deep on implementation mechanics, failure modes, benchmarks, and engineering trade-offs. "
            "Keep turns brisk and conversational rather than reading a textbook aloud."
        ),
        recommended_tone="enthusiastic, precise, nerdy",
        recommended_depth="expert",
    ),
    ScriptStylePreset(
        id="news_analysis",
        name="News Analysis",
        description="Fast-paced breakdown of recent developments and what happens next.",
        directions=(
            "Open with a sharp hook on what changed and why it matters now, then unpack context, "
            "second-order effects, and competing interpretations in tight conversational turns."
        ),
        recommended_tone="brisk, informed, conversational",
        recommended_depth="accessible",
    ),
]


def get_preset(preset_id: str) -> ScriptStylePreset | None:
    for p in SCRIPT_STYLE_PRESETS:
        if p.id == preset_id:
            return p
    return None
