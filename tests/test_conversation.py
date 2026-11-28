"""Offline tests for the AI-driven conversation. No network and no real model are used."""
import asyncio
import json
from contextlib import asynccontextmanager

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend import call_log, conversation, llm
from backend.caller_profile import clean_facts, contains_sensitive

SCHEMES = [
    {
        "slug": "pmuy", "title": "Pradhan Mantri Ujjwala Yojana", "short_name": "PMUY",
        "category": "Energy", "coverage": "India", "level": "Central",
        "summary": "Free LPG connection for women from poor households.",
        "tags": ["lpg", "cooking gas"], "official_url": "https://example.gov.in/pmuy",
        "documents": ["Ration card", "Photo"], "application_steps": "Apply at an LPG distributor.",
        "eligibility_text": "Adult woman from a poor household with no LPG connection.",
        "questions": {
            "adult": "Is the applicant an adult?", "woman": "Is the applicant a woman?",
            "no_lpg": "No LPG connection?", "poor_household": "Poor household?",
        },
    },
    {
        "slug": "aasara", "title": "Aasara Pension", "short_name": "Aasara", "category": "Pension",
        "coverage": "Telangana", "level": "State", "summary": "Monthly pension for widows.",
        "tags": ["widow", "pension"], "official_url": "https://example.gov.in/aasara",
        "questions": {},
    },
]


class ScriptedModel:
    """Stands in for generate_json: returns queued dicts through the real parse function."""

    def __init__(self, *outputs):
        self.outputs = list(outputs)
        self.calls = []

    async def __call__(self, messages, parse, *, max_tokens=900, time_budget=None, response_schema=None, allow_partial=False):
        self.calls.append(messages)
        if not self.outputs:
            return None
        item = self.outputs.pop(0)
        if item is None:
            return None
        if "SERVER CONTEXT (trusted)" in messages[1]["content"]:
            item = {"goal": "browse" if item.get("action") == "offer" else "general", **item}
        try:
            return parse(item), "fake"
        except ValueError:
            return None


@pytest.fixture
def client(monkeypatch):
    conversation.reset_catalogue()
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: SCHEMES)

    async def fake_localize(texts, language):
        telugu = {
            "Which state are you in?": "మీరు ఏ రాష్ట్రంలో ఉంటున్నారు?",
            "Monthly pension for widows.": "వితంతువులకు నెలవారీ పెన్షన్.",
            "Income support for eligible retirees.": "అర్హులైన వృద్ధులకు ఆదాయ సహాయం.",
            "Which scheme interests you? Say its number.": "మీకు ఏ పథకం కావాలి? దాని నంబర్ చెప్పండి.",
            "What kind of agriculture do you work in?": "మీరు ఏ రకమైన వ్యవసాయం చేస్తున్నారు?",
        }
        hindi = {"How old are you?": "आपकी उम्र कितनी है?"}
        translations = {"te": telugu, "hi": hindi}.get(language, {})
        return [translations.get(text, text) for text in texts]

    monkeypatch.setattr(conversation, "localize", fake_localize)
    app = FastAPI()
    app.state.database = None
    app.include_router(conversation.router)
    return TestClient(app)


def say(client, state, text, detected=None):
    body = {"transcript": text, "detected_language": detected, "state": state}
    response = client.post("/api/conversation/message", json=body)
    assert response.status_code == 200, response.text
    return response.json()


def agent_context(messages):
    prompt = messages[1]["content"]
    payload = prompt.removeprefix("SERVER CONTEXT (trusted):\n").split("\n\nCALLER SAID", 1)[0]
    return json.loads(payload)


def test_start_returns_greeting(client):
    data = client.post("/api/conversation/start").json()
    assert data["locale"] == "en-IN" and data["state"]["stage"] == "greeting"


def test_call_debug_log_groups_turns_and_redacts_sensitive_speech(client, monkeypatch, tmp_path):
    path = tmp_path / "log.txt"
    monkeypatch.setattr(call_log, "LOG_PATH", path)
    assert client.post("/api/conversation/start").json()["state"]["call_id"] is None
    assert not path.exists()
    monkeypatch.setenv("CALL_DEBUG_LOG", "1")

    async def fake_post(*args):
        return '{"goal":"browse"}'

    monkeypatch.setattr(llm, "post_chat", fake_post)
    opening = client.post("/api/conversation/start").json()
    call_id = opening["state"]["call_id"]
    text = "నాకు ఏ పథకాలు అందుబాటులో ఉన్నాయి?"
    result = client.post("/api/conversation/message", json={
        "state": opening["state"], "transcript": text, "detected_language": "te",
        "recognition_ms": 210, "recognition_source": "partial",
    }).json()
    say(client, result["state"], "My OTP is 123456")
    browser = client.post("/api/conversation/events", json={
        "call_id": call_id, "turn_id": result["turn_id"], "event": "repeat_question",
        "text": result["reply"],
    })
    assert browser.status_code == 204

    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert all(row["call"] == call_id for row in rows)
    assert [row["event"] for row in rows] == [
        "call_start", "caller", "model", "assistant", "caller", "assistant", "repeat_question",
    ]
    assert rows[1]["text"] == text and rows[1]["recognition_source"] == "partial"
    assert rows[1]["recognition_ms"] == 210
    assert rows[2]["provider"] == "local" and rows[2]["outcome"] == "ok"
    assert rows[3]["text"] == result["reply"] and rows[3]["locale"] == "te-IN"
    assert rows[1]["turn"] == rows[2]["turn"] == rows[3]["turn"] == rows[-1]["turn"]
    assert rows[4]["text"] == "[redacted]" and "123456" not in path.read_text(encoding="utf-8")


def test_greeting_is_eligible_for_murf_playback(client):
    data = client.post("/api/conversation/start").json()
    assert data.get("public_speech") is True


@pytest.mark.parametrize("language", conversation.LANGUAGES)
def test_murf_detection_sets_the_reply_locale(client, monkeypatch, language):
    monkeypatch.setattr(conversation, "generate_json", ScriptedModel(None))
    locale = conversation.LANGUAGES[language][0]
    state = client.post("/api/conversation/start").json()["state"]
    data = say(client, state, "Tell me which schemes are available", locale)
    assert data["locale"] == locale
    assert data["state"]["language_locked"]


def test_search_path_used_for_large_catalogue(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    model = ScriptedModel(
        {"action": "search", "query": "cooking gas lpg"},
        {"action": "reply", "say": "Which state are you in?", "scheme": "pmuy", "asked": "woman"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    data = say(client, state, "నాకు గ్యాస్ కనెక్షన్ కావాలి", "te")
    assert data["locale"] == "te-IN"
    assert data["state"]["slug"] == "pmuy" and data["state"]["stage"] == "active"
    assert data["scheme"]["title"].startswith("Pradhan")
    # The second call must contain the search results found in the database.
    assert "pmuy" in model.calls[1][1]["content"]
    assert len(data["timing_ms"]["model_calls"]) == 2


def test_small_catalogue_skips_search_round_trip(client, monkeypatch):
    model = ScriptedModel(
        {"action": "reply", "say": "How old are you?", "scheme": "pmuy", "asked": "adult"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    data = say(client, state, "నాకు గ్యాస్ కనెక్షన్ కావాలి", "te")
    assert len(model.calls) == 1 and data["state"]["slug"] == "pmuy"
    prompt = model.calls[0][1]["content"]
    assert '"all_schemes"' in prompt and "pmuy" in prompt and '"can_search": false' in prompt


def test_large_catalogue_clarifies_a_greeting_without_a_keyword_lookup(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    question = "What kind of help do you need?"
    model = ScriptedModel({"language": "en", "say": question})
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = say(client, state, "Hello there", "en_IN")
    assert data["reply"] == question and data["scheme"] is None
    assert not agent_context(model.calls[0]).get("search_results")
    assert len(data["timing_ms"]["model_calls"]) == 1


def test_scheme_discovery_asks_for_scope_before_recommendations(client, monkeypatch):
    model = ScriptedModel(
        {"goal": "eligibility", "say": "How old are you?", "scheme": "pmuy"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "Which benefits could I get?")
    assert first["reply"] == conversation.SCOPE_QUESTION["en"]
    assert first["state"]["scope"] is None and first["scheme"] is None
    assert agent_context(model.calls[0])["scope_pending"]
    followup = say(client, first["state"], "State")
    assert followup["state"]["scope"] == "State"
    assert followup["reply"] == "Which state do you live in?"


def test_localized_scope_answer_preserves_the_discovery_language(client, monkeypatch):
    model = ScriptedModel(
        {"goal": "eligibility"},
        {"say": "మీకు ఎలాంటి సహాయం కావాలి?"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "నాకు ఏ పథకాలు అందుబాటులో ఉన్నాయి?", "te")
    assert first["reply"] == conversation.SCOPE_QUESTION["te"]
    followup = say(client, first["state"], "కేంద్రం", "te")
    assert followup["locale"] == "te-IN" and followup["state"]["scope"] == "Central"


def test_missed_scope_reply_preserves_the_question_until_a_mixed_language_answer(client, monkeypatch):
    model = ScriptedModel(
        {"goal": "eligibility"},
        {"say": "Should we look at Central or State government schemes?", "scope": "State"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    opening = client.post("/api/conversation/start")
    assert opening.headers["Cache-Control"] == "no-store"
    asking = say(client, opening.json()["state"], "నాకు ఏ పథకాలు అందుబాటులో ఉన్నాయి?", "te")
    assert asking["pending_reply"] == conversation.SCOPE_QUESTION["te"]
    missed = say(client, asking["state"], "...", "en")
    assert missed["pending_reply"] == asking["pending_reply"] and missed["state"] == asking["state"]
    central = say(client, missed["state"], "సెంట్రల్ కావాలి.", "te")
    assert central["state"]["scope"] == "Central"
    assert central["pending_reply"] != conversation.HELP_QUESTION["te"]
    assert agent_context(model.calls[1])["broad_eligibility"]
    next_turn = say(client, central["state"], "I'd like help with setting up a business", "en")
    assert next_turn["state"]["scope"] == "Central"
    assert next_turn["pending_reply"] == central["pending_reply"]
    assert next_turn["state"]["history"][-1]["text"] == "I'd like help with setting up a business"
    assert not next_turn["state"]["previous_answers"]
    assert next_turn["reply"] != asking["reply"]
    fresh = client.post("/api/conversation/start").json()
    assert fresh["state"]["scope"] is None and fresh["state"]["previous_answers"] == []


def test_answer_is_saved_when_model_repeats_the_reviewed_question(client, monkeypatch):
    model = ScriptedModel(
        {"say": "Do you have an LPG connection?", "scheme": "pmuy", "asked": "no_lpg"},
        {"say": "Do you have an LPG connection?", "asked": "no_lpg", "facts": {"household_lpg": False}},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    question = say(client, state, "Can I get PMUY?")
    recorded = say(client, question["state"], "We do not have one.")
    assert recorded["state"]["answers"]["no_lpg"] is True
    assert recorded["state"]["previous_answers"][-1] == {
        "question": question["pending_reply"], "answer": "We do not have one.",
    }
    assert recorded["pending_reply"] == SCHEMES[0]["questions"]["adult"]


def test_full_flow_uses_rules_engine_and_compose(client, monkeypatch):
    model = ScriptedModel(
        {
            "action": "reply", "language": "en", "say": "You are 45. Do you have gas at home?",
            "scheme": "pmuy", "facts": {"age": "45", "gender": "female"},
            "answers": {"poor_household": True}, "asked": "no_lpg",
        },
        {
            "action": "reply", "language": "en", "say": "Thanks.",
            "facts": {"household_lpg": False}, "answers": {},
        },
        {"say": "You may qualify for the Ujjwala scheme. The department decides."},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "I want a gas connection, I am a 45 year old woman, poor household")
    answers = first["state"]["answers"]
    # adult and woman come from facts, not from the model's opinion.
    assert answers["adult"] is True and answers["woman"] is True and answers["poor_household"] is True
    assert "no_lpg" not in answers and first["state"]["asked"] == "no_lpg"
    final = say(client, first["state"], "no we have no gas")
    assert final["state"]["answers"]["no_lpg"] is True
    assert final["reply"].startswith("You may qualify")
    assert final["state"]["delivered"] == ["pmuy"]
    # The compose call received the verdict computed by assess().
    assert '"verdict": "Likely eligible"' in model.calls[2][1]["content"]


def test_null_only_counts_for_the_question_asked(client, monkeypatch):
    model = ScriptedModel(
        {"action": "reply", "say": "Are you poor?", "scheme": "pmuy", "asked": "poor_household"},
        {"action": "reply", "say": "Ok", "answers": {"poor_household": None, "no_lpg": None}},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state = say(client, state, "gas")["state"]
    answers = say(client, state, "not sure")["state"]["answers"]
    assert answers == {"poor_household": None}


def test_privacy_blocks_before_any_model(client, monkeypatch):
    model = ScriptedModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = say(client, state, "my aadhaar is 1234 5678 9012")
    assert model.calls == [] and "identity numbers" in data["reply"]
    assert data["state"]["history"] == []


def test_all_models_down_gives_retry_in_language(client, monkeypatch):
    monkeypatch.setattr(conversation, "generate_json", ScriptedModel(None))
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    data = say(client, state, "నాకు సహాయం కావాలి", "te")
    assert data["reply"] == conversation.RETRY["te"] and data["locale"] == "te-IN"


def test_mixed_language_answer_does_not_change_the_call(client, monkeypatch):
    model = ScriptedModel(
        {"say": "What type of work do you do?"},
        {"say": "What kind of agriculture do you work in?"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    first = say(client, state, "నాకు సహాయం కావాలి", "te")
    data = say(client, first["state"], "agriculture", "en")

    assert data["state"]["language"] == "te" and data["locale"] == "te-IN"
    assert data["reply"] == "మీరు ఏ రకమైన వ్యవసాయం చేస్తున్నారు?"
    assert "current_language" not in agent_context(model.calls[-1])


def test_first_full_request_after_english_greeting_sets_language(client, monkeypatch):
    model = ScriptedModel(
        {"say": "How can I help?"},
        {"goal": "browse"},
        {"say": "What kind of assistance are you looking for?"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    greeting = say(client, state, "Hello", "en")
    telugu = say(client, greeting["state"], "నాకు ఏ పథకాలు అందుబాటులో ఉన్నాయి?", "te")
    scope = say(client, telugu["state"], "State", "en")
    followup = say(client, scope["state"], "Please show central government schemes", "en")
    assert greeting["locale"] == "en-IN"
    assert greeting["state"]["language_locked"] is False
    assert telugu["state"]["language_locked"] is True
    assert telugu["locale"] == scope["locale"] == followup["locale"] == "te-IN"
    assert "current_language" not in agent_context(model.calls[1])
    assert "English" in model.calls[1][0]["content"]


def test_written_script_fills_in_a_missing_murf_language():
    mixed = "Central government schemes నాకు కావాలి"
    assert conversation.detected_language("en", mixed) == "en"
    assert conversation.detected_language(None, mixed) == "te"


@pytest.mark.parametrize(("code", "transcript"), [
    ("en", "What schemes are available?"), ("te", "నాకు ఏ సహాయం అందుతుంది?"),
    ("hi", "मुझे कौन सी सहायता मिल सकती है?"), ("ta", "எனக்கு என்ன உதவி கிடைக்கும்?"),
    ("bn", "আমি কোন সাহায্য পেতে পারি?"), ("as", "মই কি সহায় পাব পাৰোঁ?"),
    ("gu", "મને કઈ મદદ મળી શકે?"), ("kn", "ನನಗೆ ಯಾವ ಸಹಾಯ ಸಿಗಬಹುದು?"),
    ("ml", "എനിക്ക് എന്ത് സഹായം ലഭിക്കും?"), ("mr", "मला कोणती मदत मिळू शकते?"),
    ("or", "ମୋତେ କେଉଁ ସହାୟତା ମିଳିପାରେ?"), ("pa", "ਮੈਨੂੰ ਕਿਹੜੀ ਮਦਦ ਮਿਲ ਸਕਦੀ ਹੈ?"),
])
def test_transcript_language_and_murf_locale_for_supported_languages(code, transcript):
    locale = conversation.LANGUAGES[code][0]
    assert conversation.detected_language(locale, transcript) == code
    assert conversation.reply_matches_language(transcript, code)


def test_explicit_language_change_keeps_scheme_and_pending_check(client, monkeypatch):
    model = ScriptedModel(
        {"say": "How old are you?", "scheme": "pmuy", "asked": "adult"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "I need a cooking gas connection")
    changed = say(client, first["state"], "Switch to Hindi", "en")
    assert changed["locale"] == "hi-IN"
    assert changed["state"]["slug"] == "pmuy" and changed["state"]["asked"] == "adult"
    assert changed["state"]["language_locked"] is True
    assert changed["reply"] == "आपकी उम्र कितनी है?"
    assert len(model.calls) == 1
    assert changed["public_speech"] is False


def test_category_options_use_tags_and_select_by_number(client, monkeypatch):
    matching = {
        **SCHEMES[0], "slug": "rural-income", "title": "Rural Income Support", "short_name": "RIS",
        "category": "Social Welfare", "tags": ["pension"], "summary": "Income support for eligible retirees.",
        "questions": {},
    }
    irrelevant = {
        **SCHEMES[0], "slug": "travel-assistance", "title": "Travel Assistance", "short_name": "Travel",
        "category": "Transport", "tags": ["travel"], "summary": "Travel passes for pension recipients.",
    }
    pension = {**SCHEMES[1], "level": "Central", "coverage": "India"}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [matching, irrelevant, pension])
    model = ScriptedModel(
        {"action": "offer", "say": "Which scheme interests you? Say its number."},
        {"say": "Please choose one of the two listed numbers."},
        {"say": "Rural Income Support helps eligible retirees.", "selection": 2},
        {"say": "It provides income support."},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    offered = say(client, state, "List pension schemes")
    assert offered["state"]["options"] == ["aasara", "rural-income"]
    assert offered["scheme"] is None and len(model.calls) == 1
    assert "1. Aasara Pension. Monthly pension for widows." in offered["reply"]
    assert "2. Rural Income Support. Income support for eligible retirees." in offered["reply"]
    assert offered["reply"].endswith("Say its number.")
    assert "Travel Assistance" not in offered["reply"]

    invalid = say(client, offered["state"], "4")
    assert invalid["state"]["options"] == offered["state"]["options"]
    selected = say(client, invalid["state"], "I'll go with the second scheme on the list")
    assert selected["state"]["slug"] == "rural-income" and selected["state"]["options"] == []
    assert selected["reply"] == "Rural Income Support helps eligible retirees."
    assert agent_context(model.calls[2])["numbered_schemes"]["2"]["slug"] == "rural-income"
    say(client, selected["state"], "What does it cover?")
    context = agent_context(model.calls[3])
    assert context["current_scheme"]["tags"] == ["pension"]


@pytest.mark.parametrize("choice, slug", [("౨", "retirement-pension"), ("ఒకటి.", "aasara")])
def test_translated_menu_preserves_language_for_spoken_option(client, monkeypatch, choice, slug):
    second = {
        **SCHEMES[1], "slug": "retirement-pension", "title": "Retirement Support", "short_name": "RS",
        "level": "Central", "coverage": "India", "summary": "Income support for eligible retirees.",
    }
    first = {**SCHEMES[1], "level": "Central", "coverage": "India"}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [first, second])
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    model = ScriptedModel(
        {"query": "pension"},
        {"action": "offer", "say": "Which scheme interests you? Say its number."},
        {"selection": 1},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    offered = say(client, state, "పెన్షన్ పథకాలు ఏవి ఉన్నాయి?", "te")
    assert offered["locale"] == "te-IN" and "ఆదాయ సహాయం" in offered["reply"]
    selected = say(client, offered["state"], choice, "te")
    assert selected["state"]["slug"] == slug and selected["locale"] == "te-IN"
    if choice.isdecimal():
        assert selected["timing_ms"]["model_calls"] == [] and len(model.calls) == 2
    else:
        assert len(selected["timing_ms"]["model_calls"]) == 1 and len(model.calls) == 3
        assert "Translate the message" in model.calls[-1][0]["content"]


def test_bad_output_is_rejected():
    with pytest.raises(ValueError):
        conversation.check_output({"action": "reply", "say": "   "}, True)
    with pytest.raises(ValueError):
        conversation.check_output({"action": "search", "query": "x"}, False)
    out = conversation.check_output({"action": "reply", "say": "See https://x.in **now**"}, True)
    assert out.say == "See now"


def test_clean_facts_and_sensitive():
    assert clean_facts({"age": "45", "gender": "Female", "farmer": "true", "work": 5}) == {
        "age": 45, "gender": "woman", "farmer": True,
    }
    assert clean_facts({"age": 200, "farmer": "maybe"}) == {}
    assert contains_sensitive("నా ఆధార్ 1234") and not contains_sensitive("I am 45 years old")
    assert contains_sensitive("call 9876543210")


def test_local_success_skips_gemini(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    seen = []

    async def fake_post(client, provider, messages, max_tokens):
        seen.append(provider.name)
        return '{"say": "hello"}'

    monkeypatch.setattr(llm, "post_chat", fake_post)
    result = asyncio.run(llm.generate_json([], lambda raw: raw["say"]))
    assert result == ("hello", "local") and seen == ["local"]


def test_loopback_request_has_no_bearer_header():
    def handle(request):
        assert request.url == f"{llm.LOCAL_BASE_URL}/chat/completions"
        assert "Authorization" not in request.headers
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"say":"ok"}'}}]})

    async def run():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            return await llm.post_chat(client, llm.configured_providers()[0], [], 48)

    assert asyncio.run(run()) == '{"say":"ok"}'


@pytest.mark.parametrize("failure", ["connection", "timeout", "invalid_json", "invalid_reply"])
def test_gemini_fallback_runs_once_after_local_failure(monkeypatch, failure):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    monkeypatch.setenv("LOCAL_LLM_TIMEOUT", "0.05")
    calls = []

    async def fake_post(client, provider, messages, max_tokens):
        calls.append(provider.name)
        if provider.name == "gemini":
            return '{"say":"hello"}'
        if failure == "connection":
            raise httpx.ConnectError("down")
        if failure == "timeout":
            await asyncio.sleep(1)
        if failure == "invalid_reply":
            return "{}"
        return "not json"

    monkeypatch.setattr(llm, "post_chat", fake_post)
    assert asyncio.run(llm.generate_json([], lambda raw: raw["say"])) == ("hello", "gemini")
    assert calls == ["local", "gemini"]


def test_voice_budget_keeps_time_for_gemini_after_slow_local_model(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    calls = []

    async def fake_post(client, provider, messages, max_tokens):
        calls.append(provider.name)
        if provider.name == "local":
            await asyncio.sleep(1)
        return '{"say":"hello"}'

    @asynccontextmanager
    async def fake_client(**kwargs):
        yield None

    monkeypatch.setattr(llm, "post_chat", fake_post)
    monkeypatch.setattr(llm.httpx, "AsyncClient", fake_client)
    answer = asyncio.run(llm.generate_json([], lambda raw: raw["say"], time_budget=0.3))
    assert answer == ("hello", "gemini") and calls == ["local", "gemini"]


def test_gemini_provider_requires_a_key_and_uses_server_configuration(monkeypatch):
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    [local] = llm.configured_providers()
    assert local.name == "local" and local.base_url == llm.LOCAL_BASE_URL
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_MODEL", "test-model")
    monkeypatch.setenv("GEMINI_TIMEOUT", "3.5")
    [primary, provider] = llm.configured_providers()
    assert primary == local
    assert provider.name == "gemini" and provider.base_url == llm.GEMINI_BASE_URL
    assert provider.model == "test-model" and provider.timeout == 3.5
    monkeypatch.setenv("GEMINI_FALLBACK", "0")
    assert llm.configured_providers() == [local]


def test_murf_locale_and_translation_do_not_trigger_model_fallback(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    calls = []

    async def fake_post(client, provider, messages, max_tokens):
        calls.append(provider.name)
        assert "Telugu" not in messages[0]["content"]
        return json.dumps({"goal": "general", "say": "Which state are you in?"})

    monkeypatch.setattr(llm, "post_chat", fake_post)
    state = client.post("/api/conversation/start").json()["state"]
    reply = say(client, state, "నాకు సహాయం కావాలి", "te")
    assert reply["reply"] == "మీరు ఏ రాష్ట్రంలో ఉంటున్నారు?" and reply["locale"] == "te-IN"
    assert calls == ["local"]


def test_scheme_document_followup_receives_verified_record(client, monkeypatch):
    model = ScriptedModel(
        {"say": "The Ujjwala scheme provides an LPG connection.", "scheme": "pmuy"},
        {"say": "The listing asks for a ration card and a photo."},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "I want to make sure my kitchen stops filling with smoke")
    followup = say(client, first["state"], "What should I take with me?")
    context = agent_context(model.calls[1])
    assert context["current_scheme"]["documents"] == ["Ration card", "Photo"]
    assert context["recent_turns"][0]["text"] == "I want to make sure my kitchen stops filling with smoke"
    assert followup["state"]["slug"] == "pmuy"
    assert followup["scheme"]["official_url"] == SCHEMES[0]["official_url"]


def test_documents_for_a_named_scheme_come_from_the_catalogue_on_the_first_turn(client, monkeypatch):
    model = ScriptedModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    result = say(client, state, "What documents are needed for PMUY?")
    assert result["state"]["slug"] == "pmuy"
    assert "Ration card" in result["reply"] and "Photo" in result["official_detail"]["text"]
    assert model.calls == []


def test_scope_and_state_followups_resume_the_saved_topic(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    model = ScriptedModel(
        {"say": "Aasara Pension offers a monthly pension for widows.", "scheme": "aasara"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["topic_query"] = "pension"
    scope = say(client, state, "State")
    assert scope["state"]["scope"] == "State" and scope["scheme"] is None
    assert scope["reply"] == conversation.STATE_QUESTION["en"] and not model.calls
    location = say(client, scope["state"], "Telangana")
    assert location["state"]["region"] == "Telangana" and location["state"]["slug"] == "aasara"
    assert [result["slug"] for result in agent_context(model.calls[0])["search_results"]] == ["aasara"]


def test_central_eligibility_asks_about_the_applicant_when_the_model_is_unavailable(client, monkeypatch):
    model = ScriptedModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["goal"] = "eligibility"
    result = say(client, state, "Central")
    assert result["state"]["scope"] == "Central"
    assert result["reply"] == "What does the person applying do for work or study?"
    assert agent_context(model.calls[0])["broad_eligibility"]


def test_state_eligibility_continues_with_a_question_grounded_in_that_states_schemes(client, monkeypatch):
    state_scheme = {**SCHEMES[1], "eligibility_text": "Applicants must be widows living in Telangana."}
    other = {**state_scheme, "slug": "other-state-aid", "coverage": "Kerala", "eligibility_text": "From Kerala."}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [SCHEMES[0], state_scheme, other])
    model = ScriptedModel(
        {"goal": "eligibility"},
        {"say": "What is your current family situation?"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    discovery = say(client, state, "Which schemes am I eligible for?")
    assert discovery["reply"] == conversation.SCOPE_QUESTION["en"]
    region = say(client, discovery["state"], "State")
    assert region["reply"] == conversation.STATE_QUESTION["en"]
    assert len(model.calls) == 1
    asked = say(client, region["state"], "Telangana")
    assert asked["state"]["goal"] == "eligibility"
    assert asked["state"]["region"] == "Telangana"
    assert asked["reply"] == asked["pending_reply"] == "What is your current family situation?"
    assert asked["scheme"] is None
    assert agent_context(model.calls[1])["search_results"] == [
        {"category": "Pension", "eligibility": "Applicants must be widows living in Telangana."},
    ]


def test_logged_telugu_state_answer_continues_eligibility_after_generic_model_query(client, monkeypatch):
    model = ScriptedModel(
        {"goal": "eligibility", "query": "I want to select a scheme."},
        {"text": "I am located in Andhra Pradesh."}, None,
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    choosing_scope = say(client, state, "నేను ఏ స్కీమ్కి సెలెక్ట్ అవుతాను?", "te")
    assert choosing_scope["state"]["topic_query"] == ""
    choosing_region = say(client, choosing_scope["state"], "రాష్ట్ర ప్రభుత్వ పథకాలు కావాలి.", "te")
    assert choosing_region["reply"] == conversation.STATE_QUESTION["te"] and len(model.calls) == 1
    # Old calls may carry the generic topic saved by the previous build.
    choosing_region["state"]["topic_query"] = "I want to select a scheme."
    next_turn = say(client, choosing_region["state"], "నేను ఆంధ్రప్రదేశ్లో ఉంటున్నాను.", "te")
    assert next_turn["state"]["region"] == "Andhra Pradesh"
    assert next_turn["state"]["topic_query"] == ""
    assert next_turn["pending_reply"] == next_turn["reply"] and next_turn["reply"] != conversation.RETRY["te"]
    assert len(model.calls) == 3 and agent_context(model.calls[2])["broad_eligibility"]
    assert "Translate into English" in model.calls[1][0]["content"]


def test_mixed_opening_does_not_lock_to_english_and_unclear_state_stays_pending(client, monkeypatch):
    model = ScriptedModel(
        {"goal": "eligibility"},
        {"text": "Swiggy in Telugu"},
        {"language": "తెలుగు"},
        {"text": "I live in Andhra Pradesh."},
        {"say": "What’s the most pressing work situation you’re currently facing that’s preventing you from starting a new project or completing an existing one?"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    scope = say(client, state, "Yeah, I'm gonna do that. నేను ఏ స్కీమ్కి క్వాలిఫై అవుతాను?", "en")
    assert scope["locale"] == "te-IN" and scope["state"]["language_locked"]
    region = say(client, scope["state"], "స్టేట్ గవర్నమెంట్ స్కీమ్స్.", "te")
    assert region["pending_reply"] == conversation.STATE_QUESTION["te"]
    unclear = say(client, region["state"], "Swiggy in तेलुगु", "hi")
    assert unclear["state"]["region"] is None and unclear["pending_reply"] == region["pending_reply"]
    unclear["state"]["language"] = "en"
    switched = say(client, unclear["state"], "స్పీక్ ఇన్ తెలుగు.", "te")
    assert switched["locale"] == "te-IN" and switched["pending_reply"] == region["pending_reply"]
    assert switched["state"]["region"] is None and switched["state"]["topic_query"] == ""
    continued = say(client, switched["state"], "నేను ఆంధ్రప్రదేశ్లో ఉంటున్నాను.", "te")
    assert continued["state"]["region"] == "Andhra Pradesh"
    assert continued["pending_reply"] and len(continued["reply"].split()) <= 18


def test_scheme_selection_keeps_published_details_when_translation_times_out(client, monkeypatch):
    scheme = {**SCHEMES[1], "eligibility_text": "Applicants must be widows living in Telangana."}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [scheme])
    model = ScriptedModel({"selection": 1})
    monkeypatch.setattr(conversation, "generate_json", model)

    async def no_translation(texts, language):
        return None

    monkeypatch.setattr(conversation, "localize", no_translation)
    state = client.post("/api/conversation/start").json()["state"]
    state.update(
        stage="active", scope="State", region="Telangana", goal="eligibility", language="te",
        language_locked=True, options=[scheme["slug"]],
        pending_question={"text": conversation.REVIEW_QUESTION, "spoken": "", "language": "te"},
    )
    chosen = say(client, state, "ఒకటి.", "te")
    assert chosen["state"]["slug"] == scheme["slug"] and chosen["state"]["options"] == []
    assert chosen["locale"] == "te-IN" and chosen["caption_only"] and chosen["pending_reply"] is None
    assert chosen["official_detail"]["text"] == scheme["eligibility_text"]


@pytest.mark.parametrize(("transcript", "language", "outputs"), [
    ("उत्तर प्रदेश", "hi", [{"region": "Uttar Pradesh"}, None]),
    ("Uttara Pradesh", "en", [None]),
])
def test_bare_state_name_is_saved_without_switching_voice(client, monkeypatch, transcript, language, outputs):
    model = ScriptedModel(*outputs)
    monkeypatch.setattr(conversation, "generate_json", model)

    async def localize_name(texts, language):
        return ["उत्तर प्रदेश"] if texts == ["Uttar Pradesh"] and language == "hi" else texts

    monkeypatch.setattr(conversation, "localize", localize_name)
    state = client.post("/api/conversation/start").json()["state"]
    state.update(stage="active", scope="State", goal="eligibility", language="te", language_locked=True,
                 pending_question={"text": conversation.STATE_QUESTION["en"], "spoken": conversation.STATE_QUESTION["te"], "language": "te"})
    found = say(client, state, transcript, language)
    assert found["state"]["region"] == "Uttar Pradesh" and found["locale"] == "te-IN"
    assert found["pending_reply"] != conversation.STATE_QUESTION["te"]
    assert found["state"]["previous_answers"] == [
        {"question": conversation.STATE_QUESTION["en"], "answer": transcript},
    ]


def test_model_interprets_answer_using_original_question_and_replaces_old_topic(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    worker = {**SCHEMES[1], "slug": "worker", "title": "Labour welfare grant", "category": "Employment",
              "tags": ["labourer"], "eligibility_text": "Applicants must be registered as day labourers."}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [SCHEMES[1], worker])
    model = ScriptedModel(
        {"query": "day labourer", "category": "Employment", "answered_pending": True},
        {"say": "Are you registered as a day labourer?"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    question = "What does the person applying do for work or study?"
    state.update(stage="active", scope="State", region="Telangana", goal="eligibility", language="te",
                 language_locked=True, topic_query="pension",
                 pending_question={"text": question, "spoken": question, "language": "te"})
    answer = say(client, state, "కూలిపని.", "te")
    assert question in model.calls[0][0]["content"]
    assert answer["state"]["topic_category"] == "Employment" and answer["state"]["topic_query"] == "day labourer"
    assert answer["state"]["previous_answers"] == [{"question": question, "answer": "కూలిపని."}]
    assert answer["pending_reply"] == "Are you registered as a day labourer?"


def test_placeholder_search_does_not_replace_question_or_save_a_topic(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    scheme = {**SCHEMES[1], "tags": ["job title"], "title": "Employment Support"}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [scheme])
    model = ScriptedModel(
        {"query": "job title", "answered_pending": True},
        {"action": "search", "query": "job title", "answered_pending": True},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    question = "What does the person applying do for work or study?"
    state.update(stage="active", scope="State", region="Telangana", goal="eligibility", language="te",
                 language_locked=True, topic_query="job title",
                 pending_question={"text": question, "spoken": question, "language": "te"})
    answer = say(client, state, "కూలిపని.", "te")
    assert answer["state"]["topic_query"] == "" and answer["state"]["options"] == []
    assert answer["state"]["previous_answers"] == []
    assert answer["pending_reply"] == question


@pytest.mark.parametrize(("transcript", "language"), [("వంట పని.", "te"), ("Cooking.", "en")])
def test_work_answer_without_exact_scheme_is_categorized_and_remembered(client, monkeypatch, transcript, language):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    relevant = {**SCHEMES[1], "category": "Skills & Employment"}
    other_scope = {**SCHEMES[0], "category": "Cooking fuel"}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [relevant, other_scope])
    model = ScriptedModel({"category": "Skills & Employment", "say": "Do you want training for your cooking work?"})

    async def translate(text, code):
        return "Cooking." if code == "te" else ""

    monkeypatch.setattr(conversation, "translate_caller", translate)
    monkeypatch.setattr(conversation, "generate_json", model)
    question = "What does the person applying do for work or study?"
    state = client.post("/api/conversation/start").json()["state"]
    state.update(stage="active", scope="State", region="Telangana", goal="eligibility", language="te",
                 language_locked=True, pending_question={"text": question, "spoken": question, "language": "te"})
    result = say(client, state, transcript, language)
    assert len(model.calls) == 1 and question in model.calls[0][1]["content"]
    assert "Cooking fuel" not in model.calls[0][1]["content"]
    assert result["state"]["topic_query"] == "cooking"
    assert result["state"]["topic_category"] == "Skills & Employment"
    assert result["state"]["previous_answers"] == [{"question": question, "answer": transcript}]
    assert result["pending_reply"] == "Do you want training for your cooking work?" and result["locale"] == "te-IN"
    assert not result["state"]["options"]


def test_truncated_followup_preserves_the_complete_category():
    partial = '{"category":"Skills & Employment","say":"Do you want'
    assert llm.extract_json(partial, allow_partial=True) == {"category": "Skills & Employment"}
    with pytest.raises(ValueError):
        llm.extract_json(partial)


@pytest.mark.parametrize("transcript", ["కూలిపని.", "కూలి పని చేస్తాడు."])
def test_translated_answer_asks_a_catalogue_eligibility_question_in_one_model_call(client, monkeypatch, transcript):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    worker = {**SCHEMES[1], "slug": "worker", "title": "Workers' welfare grant", "tags": ["labour"],
              "eligibility_text": "Applicants must be registered with the labour board."}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [worker])

    async def translate(text, language):
        return "Labour." if text == "కూలిపని." else "He works."

    model = ScriptedModel({"say": "Are you registered with the labour board?"})
    monkeypatch.setattr(conversation, "translate_caller", translate)
    monkeypatch.setattr(conversation, "generate_json", model)
    question = "What does the person applying do for work or study?"
    state = client.post("/api/conversation/start").json()["state"]
    state.update(stage="active", scope="State", region="Telangana", goal="eligibility", language="te",
                 language_locked=True, pending_question={"text": question, "spoken": question, "language": "te"})
    result = say(client, state, transcript, "te")
    assert len(model.calls) == 1 and worker["eligibility_text"] in model.calls[0][1]["content"]
    assert result["state"]["topic_query"] == "labour" and not result["state"]["options"]
    assert result["state"]["previous_answers"] == [{"question": question, "answer": transcript}]
    assert result["pending_reply"] == "Are you registered with the labour board?"


def test_eligibility_answer_survives_model_timeout_and_can_open_published_requirements(client, monkeypatch):
    scheme = {**SCHEMES[1], "eligibility_text": "Applicants must be widows living in Telangana."}
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: [SCHEMES[0], scheme])
    model = ScriptedModel(None)
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    question = "Are you a widow?"
    state.update(
        stage="active", scope="State", region="Telangana", goal="eligibility", topic_query="pension",
        pending_question={"text": question, "spoken": question, "language": "en"},
    )
    shortlist = say(client, state, "Yes.")
    assert shortlist["state"]["previous_answers"] == [{"question": question, "answer": "Yes."}]
    assert shortlist["state"]["options"] == ["aasara"] and shortlist["scheme"] is None
    assert "Monthly pension for widows" in shortlist["reply"]
    chosen = say(client, shortlist["state"], "1")
    assert chosen["official_detail"]["text"] == scheme["eligibility_text"]
    assert chosen["timing_ms"]["model_calls"] == [] and len(model.calls) == 1


def test_numbered_menu_can_continue_and_selection_always_opens_requirements(client, monkeypatch):
    eligibility = "The applicant must be a widow living in Telangana."
    schemes = [
        {**SCHEMES[1], "slug": f"pension-{number}", "title": f"Pension option {number}", "eligibility_text": eligibility}
        for number in range(1, 6)
    ]
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: schemes)
    model = ScriptedModel({"action": "more"}, {"selection": 3}, {"selection": 1})
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state.update(
        stage="active", scope="State", region="Telangana", goal="eligibility", language="te", language_locked=True,
        topic_query="pension", options=[scheme["slug"] for scheme in schemes[:3]],
    )
    continued = say(client, state, "ఇంకా పథకాలు చెప్పండి.", "te")
    assert continued["state"]["options"] == ["pension-4", "pension-5"]
    assert continued["state"]["shown_options"] == [scheme["slug"] for scheme in schemes]
    corrected = say(client, continued["state"], "మూడు.", "te")
    assert corrected["state"]["options"] == ["pension-4", "pension-5"]
    assert "1, 2" in corrected["reply"]
    chosen = say(client, corrected["state"], "ఒకటి.", "te")
    assert chosen["state"]["slug"] == "pension-4" and chosen["pending_reply"]
    assert chosen["official_detail"]["text"] == eligibility


def test_last_reviewed_answer_gets_the_assessment_when_model_times_out(client, monkeypatch):
    model = ScriptedModel(None)
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    question = SCHEMES[0]["questions"]["woman"]
    state.update(
        stage="active", scope="Central", goal="eligibility", slug="pmuy", asked="woman",
        answers={"adult": True, "no_lpg": True, "poor_household": True},
        pending_question={"text": question, "spoken": question, "language": "en"},
    )
    response = say(client, state, "Yes, I am.")
    assert response["state"]["answers"]["woman"] is True
    assert response["pending_reply"] is None
    assert "you may qualify" in response["reply"] and "department makes the final decision" in response["reply"]
    assert len(model.calls) == 1


def test_echo_and_caller_role_replies_trigger_gemini_fallback(client, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    answers = iter([
        ("local", "Which schemes can I qualify for?"),
        ("gemini", "What kind of help are you looking for?"),
        ("local", "I'm in Delhi. What schemes are you offering?"),
        ("gemini", "What kind of work do you do?"),
    ])

    async def fake_post(client, provider, messages, max_tokens):
        expected, answer = next(answers)
        assert provider.name == expected
        return json.dumps({"goal": "eligibility", "say": answer})

    monkeypatch.setattr(llm, "post_chat", fake_post)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    first = say(client, state, "Which schemes can I qualify for?")
    assert first["reply"] == "What kind of help are you looking for?"
    next_turn = say(client, first["state"], "I would like help starting a small business")
    assert next_turn["reply"] == "What kind of work do you do?"
    assert next_turn["state"]["scope"] == "Central" and next_turn["state"]["region"] is None


def test_age_answer_advances_to_the_next_reviewed_question_even_if_model_repeats(client, monkeypatch):
    model = ScriptedModel(
        {"say": "How old are you?", "scheme": "pmuy", "asked": "adult"},
        {"say": "How old are you?", "asked": "adult"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "Can I qualify for PMUY?")
    next_turn = say(client, first["state"], "45")
    assert next_turn["state"]["answers"]["adult"] is True
    assert next_turn["state"]["asked"] == "woman"
    assert next_turn["reply"] == SCHEMES[0]["questions"]["woman"]


def test_personalized_discovery_uses_candidate_criteria_before_offering(client, monkeypatch):
    base = {**SCHEMES[0], "category": "Business & Entrepreneurship", "tags": ["business", "enterprise"], "questions": {}}
    records = [
        {**base, "slug": "new-enterprise", "short_name": "NES", "title": "New Enterprise Support",
         "eligibility_text": "The applicant must be starting a new enterprise.", "summary": "Support for new enterprises."},
        {**base, "slug": "expansion-support", "short_name": "EXP", "title": "Expansion Support",
         "eligibility_text": "The applicant must have a registered business.", "summary": "Support for established firms."},
    ]
    monkeypatch.setattr(conversation, "all_schemes", lambda engine: records)
    monkeypatch.setenv("GEMINI_API_KEY", "test-key")
    monkeypatch.setenv("GEMINI_FALLBACK", "1")
    calls = []
    answers = iter([
        ("local", {"goal": "eligibility", "say": "What kind of support would be useful to you?"}),
        ("local", {"goal": "browse", "action": "offer", "say": "Which option would you like?"}),
        ("gemini", {"goal": "eligibility", "say": "Are you starting a business, or do you already have one registered?"}),
        ("local", {"goal": "eligibility", "scheme": "expansion-support",
                   "eligibility_basis": "have a registered business",
                   "say": "Expansion Support may fit an existing registered business."}),
    ])

    async def fake_post(client, provider, messages, max_tokens):
        expected, answer = next(answers)
        assert provider.name == expected
        calls.append(agent_context(messages))
        return json.dumps(answer)

    monkeypatch.setattr(llm, "post_chat", fake_post)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    first = say(client, state, "What schemes am I eligible for?")
    assert first["state"]["goal"] == "eligibility" and first["scheme"] is None
    second = say(client, first["state"], "Business")
    assert second["state"]["goal"] == "eligibility" and not second["state"]["options"]
    assert "registered" in second["reply"]
    criteria = {record["eligibility"] for record in calls[1]["search_results"]}
    assert criteria == {record["eligibility_text"] for record in records}
    third = say(client, second["state"], "I already have a registered business")
    assert third["state"]["slug"] == "expansion-support"


def test_model_cannot_choose_a_scheme_absent_from_its_search_results(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    model = ScriptedModel(
        {"action": "search", "query": "cooking gas lpg"},
        {"action": "reply", "say": "Try Aasara Pension.", "scheme": "aasara"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state["scope"] = "Central"
    reply = say(client, state, "I need help getting a cooking gas connection.")
    assert {item["slug"] for item in agent_context(model.calls[1])["search_results"]} == {"pmuy"}
    assert reply["scheme"] is None
    assert "Aasara" not in reply["reply"]


def test_model_receives_published_check_and_cannot_save_an_unknown_key(client, monkeypatch):
    model = ScriptedModel(
        {"say": "How old are you?", "scheme": "pmuy", "asked": "adult"},
        {"say": "Do you have scheme documents?", "asked": "has_documents", "answers": {"has_documents": True}},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = say(client, state, "I need help getting a cooking gas connection.")
    assert first["state"]["asked"] == "adult"
    followup = say(client, first["state"], "I am 42")
    context = agent_context(model.calls[1])
    assert context["last_question_asked"]["condition"] == "the applicant is an adult"
    assert followup["state"]["asked"] == "woman"
    assert "has_documents" not in followup["state"]["answers"]


def test_model_search_cannot_invent_the_topic_of_a_broad_english_request(client, monkeypatch):
    monkeypatch.setattr(conversation, "FULL_CATALOGUE_LIMIT", 0)
    model = ScriptedModel(
        {"action": "search", "query": "cooking gas"},
        {"action": "reply", "say": "Try an LPG connection.", "scheme": "pmuy"},
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    result = say(client, state, "I am only looking for help with something.")
    assert result["scheme"] is None


def test_repeated_work_question_is_recovered_from_the_callers_words(client, monkeypatch):
    question = "What does the person applying do for work or study?"
    model = ScriptedModel(
        {"say": question},  # the main model only repeats the question
        {"kind": "fact", "work": "cook"},  # the reply-understanding call
    )
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state.update(stage="active", scope="Central", goal="eligibility",
                 pending_question={"text": question, "spoken": question, "language": "en"})
    data = say(client, state, "I work as a cook", "en")
    assert data["state"]["profile"]["work"] == "cook"
    assert data["reply"] != question


def test_replies_to_the_helpers_own_offer_are_understood_from_published_details(client, monkeypatch):
    model = ScriptedModel({"wants": "documents"}, {"wants": "more"})
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    question = "Would you like to hear who can apply or see more schemes?"
    state.update(stage="active", scope="Central", goal="eligibility", slug="pmuy", language="en",
                 offered="eligibility_text", offered_q=question,
                 pending_question={"text": "I've opened the eligibility requirements. " + question, "spoken": question, "language": "en"})
    first = say(client, state, "yes", "en")  # plain yes needs no model
    assert model.calls == [] and first["state"]["read_fields"] == ["eligibility_text"]
    assert first["state"]["offered"] == "documents"
    second = say(client, first["state"], "please tell me what papers to bring", "en")  # any wording: the model decides
    assert len(model.calls) == 1 and second["state"]["read_fields"] == ["eligibility_text", "documents"]