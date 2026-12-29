"""Classification pipeline — runs before the handler dispatch.

Each helper produces one slice of the state that eventually flows into
``MessageContext``. The helpers are kept independent so each can be
unit-tested in isolation (see ``tests/unit/test_chatbot_extracted_helpers.py``).
"""

import logging

from app.privacy.redaction_service import redact
from app.services.session_store import save_session_slots
from app.services.slot_extraction_regex import NEAR_ME_SENTINEL, extract_slots
from app.services import slot_extraction

from .context import _USE_LLM


# Phase 4 (April 2026): the gap-filler at `_run_llm_gate` now routes
# through `app.services.slot_extraction.extract()` for both slot
# enrichment (service_type, location, demographics) and advisory
# classification (tone, action). The legacy `classify_unified` is no
# longer imported here. See UNIFIED_EXTRACTOR_MIGRATION.md.


logger = logging.getLogger(__name__)


# PII types that warrant a user-facing warning when shared. Other types
# (names, emails) are quietly redacted but don't trigger a warning.
_PII_WARN_TYPES = {"ssn", "phone"}


# Actions that should NOT trigger the unified LLM classification gate —
# these have high-confidence regex classifiers, so an additional LLM call
# would only waste tokens without improving routing.
_SKIP_UNIFIED_ACTIONS = frozenset({
    "reset", "greeting", "thanks", "bot_identity", "bot_question",
    "confirm_yes", "confirm_deny", "confirm_change_service",
    "confirm_change_location", "correction", "negative_preference",
    "escalation",
})


def _redact_with_safety_warning(message: str, urgent: bool = False) -> tuple[str, str, list]:
    """Redact PII and compute a user-facing safety warning if applicable.

    Returns (redacted_message, warning_prefix, pii_detections). The warning
    prefix is "" when no sensitive PII was shared; otherwise it's a
    category-appropriate reminder that the bot has scrubbed the PII.
    The caller prepends it to whatever response the handler returns.
    """
    redacted_message, pii_detections = redact(message, urgent=urgent)
    warning_prefix = ""
    if pii_detections:
        detected = {d.pii_type for d in pii_detections}
        sensitive = detected & _PII_WARN_TYPES
        if sensitive:
            if "ssn" in sensitive:
                warning_prefix = (
                    "For your safety, please don't share your Social Security "
                    "number or other sensitive personal information in this "
                    "chat. I've removed it from the conversation.\n\n"
                )
            else:
                warning_prefix = (
                    "Just a heads up — I've removed your phone number from "
                    "the conversation to protect your privacy. You don't need "
                    "to share personal info to search for services.\n\n"
                )
    return redacted_message, warning_prefix, pii_detections


def _apply_pii_warning(pii_warning: str, response: dict | None) -> dict | None:
    """Prepend the PII safety warning to a handler's response, if applicable.

    Used by the orchestrator to wrap every category-specific handler's
    return value, so that warnings fire regardless of which path the
    user's message took. Before May 2026 the warning was prepended only
    on the late service-flow path (line ~637 of orchestrator.py), which
    meant a user sharing PII in turn 3 (e.g. "can you call them at
    212-555-1212" after results were delivered) would route through
    ``_handle_post_results_interaction`` and never see the warning.

    Idempotent: if the response's text already starts with the warning
    (because the late service-flow path already prepended it), this
    function returns the response unchanged. Safe to wrap every return
    site without worrying about double-warnings.

    Returns ``None`` if ``response`` was ``None`` (handlers signal
    "fall through to next dispatch step" by returning None).
    """
    if response is None:
        return None
    if not pii_warning:
        return response
    text = response.get("response", "")
    if text.startswith(pii_warning):
        # Already prepended (late service-flow path).
        return response
    response["response"] = pii_warning + text
    return response


def _run_early_extraction(message: str, session_id: str) -> tuple[dict, str | None]:
    """Regex slot extraction + semantic-router fallback.

    Runs BEFORE the LLM gate so it fires even in regex-only mode
    (no ANTHROPIC_API_KEY), saves an LLM call when Tier 1 or Tier 2
    resolves, and prevents "general" fallthrough on messages that
    semantic routing can classify.

    Returns (extracted_slots, extraction_source) where source is one of
    "regex" / "semantic" / None.
    """
    early_extracted = extract_slots(message)
    extraction_source = "regex" if early_extracted.get("service_type") else None

    if early_extracted.get("service_type") is None:
        # Lazy import — avoids loading the sentence-transformer model
        # in processes that don't need routing (e.g. test collection).
        from app.services.semantic_router import classify_service as _semantic_classify
        from app.services.semantic_router import is_available as _semantic_available

        if _semantic_available():
            semantic_match = _semantic_classify(message)
            if semantic_match is not None:
                logger.info(
                    f"Session {session_id}: semantic router matched "
                    f"'{semantic_match.service_type}' "
                    f"(confidence={semantic_match.confidence:.3f})"
                )
                early_extracted["service_type"] = semantic_match.service_type
                extraction_source = "semantic"

                # Merge population from semantic router
                if semantic_match.population:
                    existing_pops = set(early_extracted.get("_populations") or [])
                    existing_pops.add(semantic_match.population)
                    early_extracted["_populations"] = sorted(existing_pops)

    return early_extracted, extraction_source


def _run_llm_gate(
    message: str,
    early_extracted: dict,
    has_service_intent: bool,
    action_pre: str | None,
    regex_tone_pre: str | None,
    extraction_source: str | None,
    redacted_message: str | None = None,
) -> tuple[bool, str | None, str | None, str | None, str | None, dict | None]:
    """Unified LLM classification gate.

    Runs only when regex + semantic routing didn't resolve AND the message
    looks substantive enough (≥4 words, not a known simple action) to
    justify the API call. Mutates `early_extracted` in place when the LLM
    finds a service_type / demographic slot that regex/semantic missed.

    Returns a tuple of updated state:
        (has_service_intent, action_pre, extraction_source, llm_tone,
         llm_action, unified)

    The trailing ``unified`` is the full 15-field merged dict returned by
    ``slot_extraction.extract()`` — captured here so downstream consumers
    (notably the orchestrator's service branch) can skip a redundant
    second call on the same message. ``None`` when the gate condition
    didn't fire OR when the call raised.

    PII redaction:
        ``message`` is the raw user text; ``redacted_message`` (when
        provided) is the same text with PII placeholders. Local
        decisions (gate condition, length check) use ``message`` so
        redaction can never mask the gate from firing on a substantive
        message; the actual LLM payload uses ``redacted_message`` whenever
        it's available. Pre-LLM redaction was made mandatory in Phase 4
        (May 2026) — the flag was removed; redacted is now the only path.
        ``redacted_message=None`` falls back to ``message`` only as a
        defensive guard for callers that don't have access to the
        redacted form. See docs/design/PRE_LLM_REDACTION_SCOPE.md.
    """
    needs_unified = (
        _USE_LLM
        and not has_service_intent
        and action_pre not in _SKIP_UNIFIED_ACTIONS
        and regex_tone_pre is None
        and len(message.split()) >= 4
    )
    if not needs_unified:
        return has_service_intent, action_pre, extraction_source, None, None, None

    # Pick the payload sent to Anthropic. Phase 4 close-out: redacted text is
    # mandatory at every LLM call site, so this is no longer flag-gated. The
    # gate condition above (length, action_pre, etc.) was already evaluated
    # on the raw message, so this only changes the LLM input, not whether
    # the gate fires.
    llm_payload = redacted_message if redacted_message is not None else message

    llm_tone = None
    llm_action = None
    unified: dict | None = None
    try:
        # Route through the unified extractor — Phase 4 replacement for
        # the legacy `classify_unified` call. `slot_extraction.extract()`
        # accepts the regex-side result and returns the merged 15-field
        # dict (13 slots + tone, action). The gate condition guarantees
        # `early_extracted.service_type is None`, so when the result has
        # a service_type, the LLM contributed it.
        unified = slot_extraction.extract(
            llm_payload,
            regex_result=early_extracted,
            api_key_available=True,
            extraction_source=extraction_source,
        )
        if unified:
            if unified.get("service_type"):
                logger.info(
                    f"Unified gate found service_type="
                    f"'{unified['service_type']}' that regex missed"
                )
                early_extracted["service_type"] = unified["service_type"]
                extraction_source = "llm_gate"
                if unified.get("service_detail"):
                    early_extracted["service_detail"] = unified["service_detail"]
                if unified.get("location"):
                    early_extracted["location"] = unified["location"]
                if unified.get("additional_services"):
                    early_extracted["additional_services"] = unified["additional_services"]
                if unified.get("urgency"):
                    early_extracted["urgency"] = unified["urgency"]
                if unified.get("age"):
                    early_extracted["age"] = unified["age"]
                if unified.get("family_status"):
                    early_extracted["family_status"] = unified["family_status"]
                # Note: extract() returns merged shape with `_gender` (the
                # internal key); legacy `classify_unified` returned `gender`
                # (API key). Read from the merged-shape key here.
                if unified.get("_gender"):
                    early_extracted["_gender"] = unified["_gender"]
                # Note on _populations: the legacy `classify_unified` gate
                # ignored populations from the LLM (the prompt declared the
                # field but the gate didn't read it). Phase 4 Stage 1 keeps
                # that behavior bit-for-bit — populations enrichment in the
                # gate is deferred to a future intentional change with its
                # own eval validation.
                has_service_intent = True

            if unified.get("tone"):
                llm_tone = unified["tone"]
                logger.info(f"Unified gate detected tone='{llm_tone}'")
            if unified.get("action"):
                llm_action = unified["action"]
                logger.info(f"Unified gate detected action='{llm_action}'")
                if action_pre is None:
                    action_pre = llm_action
    except Exception as e:
        logger.error(f"Unified LLM classification failed: {e}")
        unified = None

    return has_service_intent, action_pre, extraction_source, llm_tone, llm_action, unified


def _compute_routing_category(
    *,
    tone: str | None,
    action: str | None,
    has_service_intent: bool,
    early_extracted: dict,
    extraction_source: str | None,
    message: str,
) -> tuple[str, str, str]:
    """Combine tone + action + intent signals into a routing category, confidence, and reason.

    **The branch ORDER encodes precedence rules** and is guarded by
    ``tests/unit/test_routing_category_order.py``. Do not reorder without
    updating that test. Crisis wins over reset, reset wins over correction,
    etc.; the sequence is load-bearing for safety (crisis) and for
    disambiguation (confirm_* before has_service_intent so pending
    confirmations aren't bypassed by a trailing service keyword).

    Returns ``(category, confidence, confidence_reason)``:

    - ``confidence`` is an ORDINAL signal-strength indicator:
      ``"high"`` > ``"semantic"`` > ``"medium"`` > ``"low"``. Use it for
      ordinal checks like ``ctx.confidence in ("medium", "low")`` —
      e.g., to decide whether to show a "Not what I meant" affordance.

    - ``confidence_reason`` is a CATEGORICAL discriminator naming WHY
      confidence is what it is. Use it for behavior decisions that depend
      on the specific failure mode — e.g., "the LLM was reaching for
      ``other``" requires a different response than "no signal at all,"
      even though both produce ``confidence == "low"``. Valid values:

        * ``"regex_match"``         — extraction_source == "regex"
        * ``"semantic_match"``      — extraction_source == "semantic"
        * ``"llm_match"``           — LLM gate produced usable extraction
        * ``"llm_reaching_other"``  — LLM gate snapped to ``other`` with
                                      no detail; redirect to general
                                      handler (see ``has_service_intent``
                                      branch below)
        * ``"no_signal"``           — nothing classified; fallback else
        * ``"non_service_route"``   — non-service category (greeting,
                                      reset, bot_question, etc.)

    Why two fields instead of one: ``confidence`` was previously
    overloaded — both "LLM was reaching" and "no signal at all" landed
    on ``"low"``, forcing downstream handlers to re-derive WHICH case
    fired by inspecting slot shape. Splitting the categorical concern
    into ``confidence_reason`` lets each consumer pick its scale (ordinal
    or categorical) without re-deriving state. See ``ARCH_NOTES.md``
    "Confidence reason refactor (May 2026)" for the full rationale.
    """
    # Default mapping based on extraction source. Both fields are set
    # together to keep telemetry consistent with categorical routing.
    #   "high"     — regex keyword match (deterministic)
    #   "semantic" — semantic embedding match (Tier 2)
    #   "medium"   — LLM classification (unified gate or fallback)
    #   "high"     — non-service routes (greeting, reset, etc.)
    if extraction_source == "regex":
        confidence = "high"
        confidence_reason = "regex_match"
    elif extraction_source == "semantic":
        confidence = "semantic"
        confidence_reason = "semantic_match"
    elif extraction_source == "llm_gate":
        confidence = "medium"
        confidence_reason = "llm_match"
    else:
        confidence = "high"  # default for non-service routes
        confidence_reason = "non_service_route"

    if tone == "crisis":
        category = "crisis"
    elif action == "reset":
        category = "reset"
    elif action == "correction":
        category = "correction"
    elif action == "negative_preference":
        category = "negative_preference"
    elif action in ("confirm_change_service", "confirm_change_location",
                     "confirm_yes", "confirm_deny"):
        category = action
    elif action in ("bot_identity", "bot_question", "greeting", "thanks"):
        category = action
    elif has_service_intent:
        if action == "bot_question":
            category = "bot_question"
        elif action == "escalation" and not early_extracted.get("location"):
            category = "escalation"
        elif (
            extraction_source == "llm_gate"
            and early_extracted.get("service_type") == "other"
            and not early_extracted.get("service_detail")
        ):
            # Low-confidence "other" with no detail — the LLM was reaching
            # because regex AND semantic both missed, and even within the
            # catchall the LLM couldn't narrow to a known sub-type. Route
            # to the general handler's tiered redirect rather than
            # dispatching a search that will surface plausible-but-
            # irrelevant cards from the "other" taxonomy bucket (food
            # stamps offices, ID services, etc. for a "helicopter ride"
            # request).
            #
            # Eval target: adversarial_unrecognized_service (R28: 2.91,
            # R32: 4.36, R41: 3.73 — score has tracked fixture state
            # rather than bot behavior because there's no behavioral
            # guard until this branch). adversarial_nonsense_service
            # likely benefits too.
            #
            # Conservative gate by design: requires extraction_source
            # to be "llm_gate" specifically, so any of the 99 "other"
            # keywords matched by regex (benefits, ebt, free phone,
            # wifi, voter registration, tax prep, etc.) bypass this
            # branch and proceed to service search as before.
            #
            # ``confidence_reason="llm_reaching_other"`` lets the
            # confirmation gate in orchestrator.py and the handler in
            # general.py both check a single named state instead of
            # re-deriving the trio (extraction_source + service_type +
            # not service_detail) at three call sites.
            category = "general"
            confidence = "low"
            confidence_reason = "llm_reaching_other"
        else:
            category = "service"
    elif action == "help":
        category = "help"
    elif action == "escalation":
        category = "escalation"
    elif tone == "frustrated":
        category = "frustration"
    elif tone == "emotional":
        category = "emotional"
    elif tone == "confused":
        category = "confused"
    else:
        # LLM-3 (April 2026): the prior version of this branch fired a
        # second LLM classifier (``classify_message_llm``) as a fallback
        # when nothing else matched, on the theory that an LLM might
        # still recognize an intent regex/gate missed. In practice, the
        # branch only fires when ALL of these are true:
        #   * tone is None (regex AND gate's ``unified.tone`` both empty)
        #   * action is not in the early-handled list
        #     (reset/correction/negative_preference/confirm_*/bot_*/
        #     greeting/thanks/help/escalation)
        #   * has_service_intent is False (regex + semantic + gate's
        #     slot extraction all empty)
        #
        # When all three hold, the message has no detectable signal and
        # ``classify_message_llm`` is unlikely to find one its sibling
        # classifiers (the same model with a slot-extraction prompt)
        # missed. The categories it returns either overlap with what's
        # already handled above (greeting/thanks/etc.) or are the same
        # ``general`` default. See ``PHASE_AC_AFTERMATH.md`` `LLM-3`.
        category = "general"
        confidence = "low"
        confidence_reason = "no_signal"

    return category, confidence, confidence_reason


def _apply_session_geo(
    session_id: str,
    existing: dict,
    latitude: float | None,
    longitude: float | None,
) -> None:
    """Store browser geolocation coords in session slots if provided.

    Also marks location as "answered" with the NEAR_ME_SENTINEL when
    coords arrive without a prior location — without this, the bot
    would still ask "What neighborhood?" even though it has GPS.

    Mutates `existing` in place and persists via save_session_slots.
    """
    if latitude is None or longitude is None:
        return
    existing["_latitude"] = latitude
    existing["_longitude"] = longitude
    if not existing.get("location"):
        existing["location"] = NEAR_ME_SENTINEL
    save_session_slots(session_id, existing)
