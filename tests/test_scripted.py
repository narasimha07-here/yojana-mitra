"""The scripted call flow: fixed questions and rule-based answers, no model on the normal path."""
import asyncio

import pytest
from fastapi.testclient import TestClient

from backend import conversation
from backend.main import create_app


pytestmark = pytest.mark.skip(reason="The scripted conversation implementation has been removed.")


class CountingModel:
    """Stands in for the language model; records every call and answers with a fixed reply."""

    def __init__(self, payload=None):
        self.calls = 0
        self.payload = payload

    async def __call__(self, messages, parse, **kwargs):
        self.calls += 1
        return None if self.payload is None else (parse(self.payload), "test")


@pytest.fixture
def client(tmp_path, monkeypatch):
    async def no_local_model(subject):
        return ""

    async def no_local_intent(*args, **kwargs):
        return None

    monkeypatch.setattr(conversation, "suggest_query", no_local_model)
    monkeypatch.setattr(conversation, "interpret_request", no_local_intent)
    with TestClient(create_app(f"sqlite:///{(tmp_path / 'scripted.sqlite3').as_posix()}")) as test_client:
        yield test_client


def turn(client, state, text, language=None):
    response = client.post("/api/conversation/message", json={
        "transcript": text, "state": state, "detected_language": language,
    })
    assert response.status_code == 200, response.text
    return response.json()


def test_english_gas_flow_never_calls_the_model(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]

    data = turn(client, state, "I want a gas connection")
    assert "Ujjwala" in data["reply"] and "How old" in data["reply"]
    for words, expected in (("45", "woman"), ("yes", "gas cylinder"), ("no", "poor"), ("yes", "group"), ("yes", "may qualify")):
        data = turn(client, data["state"], words)
        assert expected in data["reply"]

    answers = data["state"]["answers"]
    assert answers == {
        "adult": True, "woman": True, "no_lpg": True, "poor_household": True, "beneficiary_route": True,
    }
    assert model.calls == 0 and "pmuy" in data["state"]["delivered"]


def test_telugu_flow_uses_telugu_voice_and_no_model(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "నాకు గ్యాస్ కావాలి")
    assert data["locale"] == "te-IN" and "ఉజ్వల" in data["reply"]
    assert data["state"]["slug"] == "pmuy" and model.calls == 0


def test_underage_caller_gets_a_verdict_from_the_rules(client, monkeypatch):
    monkeypatch.setattr(conversation, "generate_json", CountingModel())
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "I want a gas connection")
    data = turn(client, data["state"], "16")
    for words in ("yes", "no", "yes", "yes"):
        data = turn(client, data["state"], words)
    assert data["state"]["answers"]["adult"] is False
    assert "not met" in data["reply"]


def test_unclear_answer_is_handed_to_the_model(client, monkeypatch):
    model = CountingModel({"action": "reply", "language": "en", "say": "Sorry, how old are you?",
                           "scheme": "pmuy", "asked": "adult"})
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "I want a gas connection")
    assert model.calls == 0
    data = turn(client, data["state"], "hmm well it depends on many things")
    assert model.calls == 1 and data["reply"] == "How old are you? Please say your age in years."


def test_sensitive_numbers_are_still_blocked_before_the_flow(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "my aadhaar is 1234 5678 9012")
    assert model.calls == 0 and "1234" not in data["reply"]


def test_named_import_and_followup_use_the_local_catalogue(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]

    data = turn(client, state, "Tell me about Atal Beemit Vyakti Kalyan Yojana")
    assert data["state"]["slug"] == "abvky"
    assert data["scheme"]["official_url"] == "https://www.myscheme.gov.in/schemes/abvky"
    followup = turn(client, data["state"], "How do I apply?")
    assert followup["scheme"] == data["scheme"]
    assert followup["official_detail"]["heading"] == "How to apply"
    assert followup["official_detail"]["text"]
    assert followup["timing_ms"]["model_calls"] == [] and model.calls == 0


def test_slow_model_returns_a_prompt_and_preserves_the_question(client, monkeypatch):
    cancelled = []

    async def slow_model(*args, **kwargs):
        try:
            await asyncio.Event().wait()
        finally:
            cancelled.append(True)

    monkeypatch.setattr(conversation, "generate_json", slow_model)
    monkeypatch.setenv("VOICE_MODEL_TIMEOUT", "0.05")
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "I want a gas connection")
    result = turn(client, data["state"], "hmm well it depends on many things")

    assert result["reply"] == "How old are you? Please say your age in years."
    assert result["state"]["asked"] == data["state"]["asked"] == "adult"
    assert cancelled == [True]


def test_state_and_topic_across_turns_stay_local(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]

    region = turn(client, state, "I am from Andhra Pradesh")
    assert region["state"]["region"] == "Andhra Pradesh"
    assert "What kind of help" in region["reply"]
    data = turn(client, region["state"], "Education")
    slug = data["state"]["slug"]
    assert client.get(f"/api/schemes/{slug}").json()["coverage"] == "Andhra Pradesh"
    assert data["scheme"]["official_url"] == f"https://www.myscheme.gov.in/schemes/{slug}"
    assert model.calls == 0


def test_telugu_state_search_uses_the_local_catalogue(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "తెలంగాణలో స్కాలర్‌షిప్ పథకాలు")

    assert data["state"]["region"] == "Telangana"
    assert data["state"]["slug"] == "cmossm"
    assert data["locale"] == "te-IN" and "పథకం" in data["reply"]
    assert model.calls == 0


@pytest.mark.parametrize(("language", "topic", "region"), [
    ("en", "State scholarship schemes", "Telangana"),
    ("te", "రాష్ట్ర ఉపకార వేతన పథకాలు", "తెలంగాణ"),
    ("hi", "राज्य की छात्रवृत्ति योजना", "तेलंगाना"),
    ("ta", "மாநில கல்வி உதவித்தொகை திட்டம்", "தெலங்கானா"),
    ("kn", "ರಾಜ್ಯ ವಿದ್ಯಾರ್ಥಿವೇತನ ಯೋಜನೆ", "ತೆಲಂಗಾಣ"),
    ("ml", "സംസ്ഥാന സർക്കാരിന്റെ സ്കോളർഷിപ്പ് പദ്ധതി", "തെലങ്കാന"),
    ("bn", "রাজ্য সরকারের বৃত্তি প্রকল্প", "তেলেঙ্গানা"),
    ("as", "ৰাজ্যৰ জলপানিৰ আঁচনি", "তেলেঙ্গানা"),
    ("mr", "राज्य सरकारची शिष्यवृत्ती योजना", "तेलंगाना"),
    ("gu", "રાજ્યની શિષ્યવૃત્તિ યોજના", "તેલંગાણા"),
    ("pa", "ਰਾਜ ਸਰਕਾਰ ਦੀ ਵਜ਼ੀਫ਼ਾ ਯੋਜਨਾ", "ਤੇਲੰਗਾਨਾ"),
    ("or", "ରାଜ୍ୟ ଛାତ୍ରବୃତ୍ତି ଯୋଜନା", "ତେଲେଙ୍ଗାନା"),
])
def test_local_state_search_in_every_voice_language(client, monkeypatch, language, topic, region):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    asked = turn(client, state, topic, language)
    assert asked["reply"] == conversation.STATE_Q[language]
    assert asked["locale"] == conversation.LANGUAGES[language][0]

    data = turn(client, asked["state"], region, language)
    assert data["state"]["region"] == "Telangana"
    assert data["state"]["slug"] == "cmossm"
    assert data["locale"] == conversation.LANGUAGES[language][0]
    assert region in data["reply"]
    assert model.calls == 0


def test_localized_topic_after_an_english_state_name(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, "Telangana", "en")
    result = turn(client, first["state"], "শিক্ষাবৃত্তি", "bn")
    assert result["state"]["slug"] == "cmossm"
    assert result["locale"] == "bn-IN"
    assert model.calls == 0


def test_scope_word_does_not_replace_a_provisional_language(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, "தமிழ்நாடு", "ta")
    next_turn = turn(client, first["state"], "central", "en")
    assert first["locale"] == next_turn["locale"] == "ta-IN"
    assert next_turn["state"]["scheme_level"] == "Central"
    assert model.calls == 0


def test_selecting_a_scheme_locks_language_after_short_inputs(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    region = turn(client, state, "తెలంగాణ", "te")
    selected = turn(client, region["state"], "Indiramma Indlu", "hi")
    assert not region["state"]["language_locked"]
    assert selected["state"]["language_locked"] and selected["state"]["slug"] == "indiramma-indlu"
    for question, hint in [
        ("ਕਿਹੜੇ ਦਸਤਾਵੇਜ਼ ਚਾਹੀਦੇ ਹਨ?", "pa"),
        ("என்ன ஆவணங்கள் தேவை?", "ta"),
        ("How do I apply?", "en"),
    ]:
        selected = turn(client, selected["state"], question, hint)
        assert selected["state"]["slug"] == "indiramma-indlu" and selected["locale"] == "te-IN"
    assert model.calls == 0


@pytest.mark.parametrize(("language", "question"), [
    ("en", "What paperwork is needed?"),
    ("te", "ఏ పత్రాలు కావాలి?"),
    ("hi", "कौन से दस्तावेज़ चाहिए?"),
    ("ta", "என்ன ஆவணங்கள் தேவை?"),
    ("kn", "ಯಾವ ದಾಖಲೆಗಳು ಬೇಕು?"),
    ("ml", "എന്തൊക്കെ രേഖകൾ വേണം?"),
    ("bn", "কী কী নথি লাগবে?"),
    ("as", "কি কি নথিপত্ৰ লাগিব?"),
    ("mr", "कोणती कागदपत्रे लागतील?"),
    ("gu", "કયા દસ્તાવેજ જોઈએ?"),
    ("pa", "ਕਿਹੜੇ ਦਸਤਾਵੇਜ਼ ਚਾਹੀਦੇ ਹਨ?"),
    ("or", "କେଉଁ କାଗଜପତ୍ର ଦରକାର?"),
])
def test_document_followup_keeps_the_selected_scheme_and_question(client, monkeypatch, language, question):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    selected = turn(client, state, f"Speak in {conversation.language_name(language)}")
    first = turn(client, selected["state"], "I want a gas connection", "en")
    result = turn(client, first["state"], question, language)

    assert result["locale"] == f"{language}-IN"
    assert result["state"]["slug"] == "pmuy" and result["state"]["asked"] == "adult"
    assert "Ration card" in result["official_detail"]["text"]
    assert result["official_detail"]["url"] == result["scheme"]["official_url"]
    assert model.calls == 0


def test_scheme_name_and_a_different_recognition_hint_keep_the_call_language(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, "నాకు పథకాల గురించి తెలుసుకోవాలి", "te")
    named = turn(client, first["state"], "Chief Minister's Overseas Scholarship Scheme for Minorities", "hi")
    followup = turn(client, named["state"], "How do I apply?", "en")

    assert first["state"]["language_locked"] is True
    assert named["state"]["slug"] == followup["state"]["slug"] == "cmossm"
    assert named["locale"] == followup["locale"] == "te-IN"
    assert followup["official_detail"]["heading"] == "దరఖాస్తు విధానం"
    assert model.calls == 0


def test_explicit_language_change_keeps_the_scheme_and_current_question(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, "I want a gas connection", "en")
    changed = turn(client, first["state"], "हिंदी में बोलिए", "hi")
    continued = turn(client, changed["state"], "45", "en")

    assert changed["locale"] == continued["locale"] == "hi-IN"
    assert changed["state"]["slug"] == "pmuy" and changed["state"]["asked"] == "adult"
    assert continued["state"]["profile"]["age"] == 45
    assert model.calls == 0


def test_english_amount_question_reads_the_official_amount(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, "Andhra Pradesh education schemes")
    result = turn(client, first["state"], "How much do I get?")

    assert result["state"]["slug"] == "bse"
    assert "₹5,000" in result["reply"] and "₹5,000" in result["official_detail"]["text"]
    assert model.calls == 0


def test_state_without_a_match_does_not_return_a_central_scheme(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "Ladakh housing schemes")

    assert data["state"]["region"] == "Ladakh"
    assert data["scheme"] is None and "in the catalogue" in data["reply"]
    assert model.calls == 0


def test_explicit_central_scheme_in_a_state_keeps_its_script(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    data = turn(client, state, "I want a gas connection in Telangana")

    assert data["state"]["region"] == "Telangana"
    assert data["state"]["slug"] == "pmuy" and "How old" in data["reply"]
    assert model.calls == 0


@pytest.mark.parametrize(("topic", "choice", "language", "expected_term"), [
    ("agri", "central", "en", "agri"),
    ("coconut", "national", "en", "coconut"),
    ("వ్యవసాయం", "కేంద్రం", "te", "agri"),
])
def test_scope_choice_keeps_the_topic_and_returns_a_central_scheme(
    client, monkeypatch, topic, choice, language, expected_term,
):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    menu = turn(client, state, "What scheme I am eligible?", language)
    pending = turn(client, menu["state"], topic, language)
    assert pending["state"]["asked"] == "_scope_choice" and pending["state"]["topic"]

    result = turn(client, pending["state"], choice, language)
    assert result["state"]["scheme_level"] == "Central"
    assert result["locale"] == f"{language}-IN"
    slug = result["state"]["slug"]
    scheme = client.get(f"/api/schemes/{slug}").json()
    assert scheme["level"] == "Central"
    assert expected_term in " ".join([scheme["title"], scheme["category"], *scheme["tags"]]).lower()
    assert result["scheme"]["official_url"] == scheme["official_url"]
    assert model.calls == 0


def test_state_scope_uses_the_same_catalogue_search_for_other_topics(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    pending = turn(client, state, "Handloom")
    result = turn(client, pending["state"], "Andhra Pradesh")

    assert result["state"]["scheme_level"] == "State"
    scheme = client.get(f"/api/schemes/{result['state']['slug']}").json()
    assert scheme["level"] == "State" and scheme["coverage"] == "Andhra Pradesh"
    assert "Handloom" in scheme["tags"]
    assert model.calls == 0


def test_repeating_scope_keeps_the_result_and_switching_scope_keeps_the_topic(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    topic = turn(client, state, "agri")
    broad = turn(client, topic["state"], "state")
    redundant = turn(client, broad["state"], "state schemes please")
    assert broad["scheme"] and broad["state"]["search_all_states"]
    assert redundant["scheme"] == broad["scheme"]
    assert redundant["state"]["topic"] == "agri"
    assert redundant["reply"] == conversation.SCOPE_SAVED["en"]

    result = turn(client, redundant["state"], "Gujarat")
    assert result["scheme"] and result["state"]["topic"] == "agri"
    assert not result["state"]["search_all_states"]
    for confirmation in ("Gujarat", "same state", "state government"):
        repeated = turn(client, result["state"], confirmation)
        assert repeated["scheme"] == result["scheme"]
        assert repeated["state"]["topic"] == "agri"
        assert repeated["reply"] == conversation.SCOPE_SAVED["en"]

    national = turn(client, result["state"], "I said central")
    assert national["state"]["scheme_level"] == "Central" and national["scheme"]
    assert national["state"]["topic"] == "agri"
    repeated = turn(client, national["state"], "central again")
    assert repeated["scheme"] == national["scheme"]
    assert repeated["reply"] == conversation.SCOPE_SAVED["en"]
    assert model.calls == 0


@pytest.mark.parametrize(("language", "scope", "repeat", "topic"), [
    ("en", "central", "central government only", "handloom"),
    ("te", "తెలంగాణ", "అదే రాష్ట్రం", "స్కాలర్‌షిప్"),
    ("hi", "तेलंगाना", "वही राज्य", "छात्रवृत्ति"),
])
def test_repeating_scope_before_a_topic_keeps_waiting_for_the_topic(
    client, monkeypatch, language, scope, repeat, topic,
):
    monkeypatch.setattr(conversation, "generate_json", CountingModel())
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, scope, language)
    again = turn(client, first["state"], repeat, language)
    assert first["state"]["asked"] == again["state"]["asked"] == "_region_topic"
    assert again["reply"] == conversation.SCOPE_SAVED[language] and again["reply"] != first["reply"]
    found = turn(client, again["state"], topic, language)
    assert found["scheme"] and found["state"]["scheme_level"] == first["state"]["scheme_level"]


def test_scope_confirmation_preserves_an_eligibility_question(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    central = turn(client, state, "central")
    selected = turn(client, central["state"], "I want a gas connection")
    saved = turn(client, selected["state"], "central")
    assert saved["state"]["asked"] == selected["state"]["asked"] == "adult"
    assert saved["state"]["slug"] == "pmuy"
    age = turn(client, saved["state"], "45")
    assert age["state"]["asked"] == "woman" and age["state"]["answers"]["adult"]
    assert model.calls == 0


def test_legacy_scope_question_still_accepts_central(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    state.update(stage="active", asked="_region_name", topic="coconut")
    result = turn(client, state, "central")
    assert result["state"]["slug"] == "cpis"
    assert model.calls == 0


@pytest.mark.parametrize(("phrase", "language"), [
    ("Dalit Bandhu", "en"), ("दलित बंधु", "hi"), ("దళిత బంధు", "te"),
])
def test_named_scheme_can_be_found_after_a_different_state(client, monkeypatch, phrase, language):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    region = turn(client, state, "Gujarat", language)
    result = turn(client, region["state"], phrase, language)

    assert result["state"]["slug"] == "dalit-bandhu"
    assert result["state"]["region"] == "Gujarat"
    assert "Telangana" in result["official_detail"]["text"]
    assert model.calls == 0


def test_spaced_scheme_acronym_finds_its_existing_screening(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    result = turn(client, state, "P M J J B Y")
    assert result["state"]["slug"] == "pmjjby" and result["state"]["asked"] == "entry_age"
    assert model.calls == 0


def test_local_model_only_repairs_missed_searches(client, monkeypatch):
    model = CountingModel()
    calls = []

    async def suggest(subject):
        calls.append(subject)
        return "Coconut Palm Insurance Scheme"

    monkeypatch.setattr(conversation, "generate_json", model)
    monkeypatch.setattr(conversation, "suggest_query", suggest)
    state = client.post("/api/conversation/start").json()["state"]
    central = turn(client, state, "central")
    direct = turn(client, central["state"], "coconut")
    assert direct["state"]["slug"] == "cpis" and not calls
    request = "नारियल के पेड़ों की सुरक्षा"
    assisted = turn(client, central["state"], request, "hi")
    assert assisted["state"]["slug"] == "cpis" and calls == [request]
    assert model.calls == 0


def test_ai_rewrite_with_partial_word_agreement_finds_official_scheme(client, monkeypatch):
    model = CountingModel()
    calls = []

    async def suggest(subject):
        calls.append(subject)
        return "coconut tree protection"

    monkeypatch.setattr(conversation, "generate_json", model)
    monkeypatch.setattr(conversation, "suggest_query", suggest)
    started = client.post("/api/conversation/start").json()["state"]
    central = turn(client, started, "केंद्र", "hi")
    query = "नारियल के पेड़ों की सुरक्षा"
    result = turn(client, central["state"], query, "hi")
    assert result["state"]["slug"] == "cpis"
    assert result["locale"] == "hi-IN"
    assert calls == [query] and model.calls == 0


def test_related_other_scope_can_reuse_ai_query_after_user_accepts(client, monkeypatch):
    model = CountingModel()
    calls = []

    async def suggest(subject):
        calls.append(subject)
        return "coconut tree protection"

    monkeypatch.setattr(conversation, "generate_json", model)
    monkeypatch.setattr(conversation, "suggest_query", suggest)
    started = client.post("/api/conversation/start").json()["state"]
    state = turn(client, started, "Uttarakhand")
    question = "नारियल के पेड़ों की सुरक्षा"
    offer = turn(client, state["state"], question, "hi")

    assert offer["state"]["scheme_level"] == "State"
    assert offer["state"]["region"] == "Uttarakhand"
    assert offer["scheme"] is None
    assert offer["reply"] == conversation.SCOPE_ALTERNATIVES["hi"][0]

    result = turn(client, offer["state"], "central", "en")
    assert result["state"]["scheme_level"] == "Central" and result["state"]["slug"] == "cpis"
    assert result["state"]["topic"] == question
    assert calls == [question] and model.calls == 0


@pytest.mark.parametrize(("language", "initial", "reply"), [
    ("en", "State scholarship schemes", "only state"),
    ("hi", "राज्य की छात्रवृत्ति योजना", "राज्य"),
    ("te", "రాష్ట్ర ఉపకార వేతన పథకాలు", "రాష్ట్రం"),
])
def test_state_reply_without_name_can_show_state_scheme(client, monkeypatch, language, initial, reply):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    pending = turn(client, state, initial, language)
    assert pending["state"]["asked"] == "_region_name"

    result = turn(client, pending["state"], reply, language)
    assert result["state"]["region"] is None and result["state"]["search_all_states"]
    assert result["state"]["asked"] is None
    record = client.get(f"/api/schemes/{result['state']['slug']}").json()
    assert record["level"] == "State" and record["coverage"]
    coverage = conversation.LOCAL_STATE_NAMES.get(record["coverage"], {}).get(language, record["coverage"])
    assert coverage in result["reply"]
    assert result["state"]["answers"] == {} and model.calls == 0


def test_state_only_asks_for_topic_then_respects_the_selected_level(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    chosen = turn(client, state, "state")
    assert chosen["state"]["asked"] == "_region_topic"
    assert chosen["reply"] == conversation.ALL_STATE_LINES["en"][0]

    result = turn(client, chosen["state"], "gas connection")
    assert result["state"]["scheme_level"] == "State" and result["state"]["slug"] != "pmuy"
    assert model.calls == 0


def test_ai_timeout_is_not_reported_as_missing_catalogue_record(client, monkeypatch):
    async def timed_out(subject):
        return None

    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    monkeypatch.setattr(conversation, "suggest_query", timed_out)
    state = client.post("/api/conversation/start").json()["state"]
    state = turn(client, state, "central")["state"]
    result = turn(client, state, "unrecognized topic qzxplm")
    assert result["reply"] == conversation.RETRY["en"]
    assert result["state"]["topic"] == "unrecognized topic qzxplm"
    assert result["state"]["scheme_level"] == "Central" and model.calls == 0


@pytest.mark.parametrize(("opening", "language", "topic", "choice", "next_topic"), [
    ("I need help with a government scheme", "en", "వ్యవసాయం", "स्टेट", "ਬਿਜ਼ਨਸ"),
    ("నాకు సహాయం కావాలి", "te", "agriculture", "state", "business"),
    ("నాకు సహాయం కావాలి", "te", "అగ్రికల్చర్", "స్టేట్", "బిజినెస్"),
    ("मुझे सहायता चाहिए", "hi", "agriculture", "స్టేట్", "business"),
    ("எனக்கு உதவி வேண்டும்", "ta", "அக்ரிகல்ச்சர்", "ஸ்டேட்", "பிசினஸ்"),
    ("ನನಗೆ ಸಹಾಯ ಬೇಕು", "kn", "ಅಗ್ರಿಕಲ್ಚರ್", "ಸ್ಟೇಟ್", "ಬಿಸಿನೆಸ್"),
    ("എനിക്ക് സഹായം വേണം", "ml", "അഗ്രികൾച്ചർ", "സ്റ്റേറ്റ്", "ബിസിനസ്"),
    ("আমার সাহায্য দরকার", "bn", "এগ্রিকালচার", "স্টেট", "বিজনেস"),
    ("মোক সহায় লাগে", "as", "এগ্ৰীকালচাৰ", "স্টেইট", "বিজিনেছ"),
    ("मला मदत हवी आहे", "mr", "एग्रीकल्चर", "स्टेट", "बिझनेस"),
    ("મને મદદ જોઈએ છે", "gu", "એગ્રીકલ્ચર", "સ્ટેટ", "બિઝનેસ"),
    ("ਮੈਨੂੰ ਮਦਦ ਚਾਹੀਦੀ ਹੈ", "pa", "ਐਗਰੀਕਲਚਰ", "ਸਟੇਟ", "ਬਿਜ਼ਨਸ"),
    ("ମୋତେ ସହାୟତା ଦରକାର", "or", "ଏଗ୍ରିକଲ୍ଚର", "ଷ୍ଟେଟ୍", "ବିଜିନେସ୍"),
])
def test_mixed_language_topic_and_scope_progress_without_switching_voice(
    client, monkeypatch, opening, language, topic, choice, next_topic,
):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    started = client.post("/api/conversation/start").json()["state"]
    first = turn(client, started, opening, language)
    pending = turn(client, first["state"], topic, "en")
    assert pending["state"]["asked"] == "_scope_choice"
    selected = turn(client, pending["state"], choice, "en")
    assert selected["state"]["scheme_level"] == "State" and selected["scheme"]
    assert selected["state"]["asked"] is None

    changed = turn(client, selected["state"], next_topic, "en")
    assert changed["state"]["scheme_level"] == "State"
    assert changed["scheme"] and changed["state"]["slug"] != selected["state"]["slug"]
    assert changed["state"]["topic"] == "business"
    assert all(result["locale"] == f"{language}-IN" for result in (first, pending, selected, changed))
    assert model.calls == 0


def test_transliterated_application_followup_keeps_the_scheme(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    state = client.post("/api/conversation/start").json()["state"]
    first = turn(client, state, "తెలుగులో చెప్పండి", "te")
    selected = turn(client, first["state"], "ABVKY", "en")
    asked = turn(client, selected["state"], "ఎలా అప్లై?", "te")
    assert asked["state"]["slug"] == "abvky" and asked["locale"] == "te-IN"
    assert asked["official_detail"]["heading"] == "దరఖాస్తు విధానం"
    assert asked["official_detail"]["text"] and model.calls == 0


def test_document_request_does_not_open_the_scheme_list(client):
    start = client.post("/api/conversation/start").json()["state"]
    selected = turn(client, start, "PMUY")
    result = turn(client, selected["state"], "Give me all documents for the scheme")
    assert result["state"]["slug"] == "pmuy"
    assert result["official_detail"]["heading"] == "Documents"
    assert "Ration card" in result["official_detail"]["text"]


def test_explicit_list_honors_the_state_named_in_the_request(client):
    start = client.post("/api/conversation/start").json()["state"]
    result = turn(client, start, "List all schemes in Karnataka")
    entries = result["official_detail"]["text"].splitlines()
    assert entries and any(line.endswith("(Karnataka)") for line in entries)
    assert not any(line.endswith("(India)") or line.endswith("(Gujarat)") for line in entries)
    assert result["state"]["slug"] == ""


def test_asking_about_another_state_keeps_the_scheme(client):
    start = client.post("/api/conversation/start").json()["state"]
    selected = turn(client, start, "Supply of Tool Kits to their Trained Workers")
    assert selected["state"]["slug"] == "stkk"
    result = turn(client, selected["state"], "Can I apply from Gujarat?")
    assert result["state"]["slug"] == "stkk"
    assert result["state"]["region"] == selected["state"]["region"]
    assert result["official_detail"]["heading"] == "How to apply"
    assert "Karnataka" in result["official_detail"]["text"]


def test_clear_age_answer_skips_intent_model(client, monkeypatch):
    async def no_model(*args, **kwargs):
        raise AssertionError("The age answer should use the eligibility parser")

    start = client.post("/api/conversation/start").json()["state"]
    selected = turn(client, start, "PMUY")
    monkeypatch.setattr(conversation, "interpret_request", no_model)
    monkeypatch.setattr(conversation, "generate_json", no_model)
    result = turn(client, selected["state"], "I am 45 years old")
    assert result["state"]["profile"]["age"] == 45
    assert result["state"]["asked"] == "woman"



def test_free_form_need_uses_local_intent_before_tentative_search(client, monkeypatch):
    calls = []

    async def understand(text, context):
        calls.append(text)
        return {"action": "find", "query": "tool kit"}

    monkeypatch.setattr(conversation, "interpret_request", understand)
    started = client.post("/api/conversation/start").json()["state"]
    state = turn(client, started, "Karnataka")["state"]
    spoken = "Our small workshop needs equipment for the workers"
    result = turn(client, state, spoken)
    assert calls == [spoken]
    assert result["state"]["slug"] == "stkk"
    assert result["state"]["region"] == "Karnataka"


def test_model_cannot_assign_an_unmentioned_scheme_name(client, monkeypatch):
    async def understand(text, context):
        return {"action": "find", "query": "PMUY"}

    monkeypatch.setattr(conversation, "interpret_request", understand)
    started = client.post("/api/conversation/start").json()["state"]
    result = turn(client, started, "Is there any government help for someone in my situation?")
    assert result["state"]["slug"] != "pmuy"


def test_model_query_does_not_select_a_scheme_from_one_incidental_word(client, monkeypatch):
    async def understand(text, context):
        return {"action": "find", "query": "small workshop equipment"}

    monkeypatch.setattr(conversation, "interpret_request", understand)
    started = client.post("/api/conversation/start").json()["state"]
    state = turn(client, started, "Karnataka")["state"]
    result = turn(client, state, "Our small workshop needs equipment for the workers")
    assert result["state"]["region"] == "Karnataka"
    assert result["scheme"] is None


@pytest.mark.parametrize("language", conversation.LANGUAGES)
def test_public_scheme_prompts_can_use_murf_but_personalized_reply_cannot(language):
    state = conversation.CallState(language=language)
    scheme = {
        "slug": "test-public-scheme",
        "title": "Public scheme",
        "level": "Central",
        "official_url": "https://www.myscheme.gov.in/schemes/test-public-scheme",
        "documents": ["Address proof"],
    }
    text, detail = conversation.listing_answer(state, scheme, "documents")
    assert conversation.reply(state, text, scheme, official_detail=detail)["public_speech"]
    private_text = "Your previous answer included a private financial detail."
    assert not conversation.reply(state, private_text, scheme, official_detail=detail)["public_speech"]


def test_imported_eligibility_questions_quote_the_selected_scheme(client, monkeypatch):
    model = CountingModel()
    monkeypatch.setattr(conversation, "generate_json", model)
    start = client.post("/api/conversation/start").json()["state"]
    scheme_state = turn(client, start, "cspblisuk")["state"]
    first = turn(client, scheme_state, "Am I eligible?")
    assert first["state"]["asked"] == conversation.SOURCE_CHECKS[0]
    assert "resident of Uttarakhand" in first["official_detail"]["text"]
    assert first["public_speech"]
    second = turn(client, first["state"], "yes")
    assert second["state"]["asked"] == conversation.SOURCE_CHECKS[1]
    assert "engaged in agricultural activities" in second["official_detail"]["text"]
    stopped = turn(client, second["state"], "no")
    assert stopped["state"]["asked"] is None
    assert stopped["official_detail"]["heading"] == "Eligibility"
    assert model.calls == 0


@pytest.mark.parametrize("question, language", [
    ("What schemes am I eligible for?", "en"),
    ("Which schemes can I qualify for?", "en"),
    ("What schemes I am eligible", "en"),
    ("Could my family qualify for any benefits?", "en"),
    ("Are there any government schemes we can apply to?", "en"),
    ("I want to know which government benefits I can get", "en"),
    ("Which programs could my mother qualify for?", "en"),
    ("मैं किन योजनाओं के लिए पात्र हूं?", "hi"),
    ("எந்த திட்டங்களுக்கு நான் தகுதியானவன்?", "ta"),
    ("నేను ఏ పథకాలకు అర్హుడిని?", "te"),
])
def test_general_eligibility_needs_more_than_a_scope_choice(client, monkeypatch, question, language):
    def fail(*args, **kwargs):
        raise AssertionError("A scope choice does not require model search")

    monkeypatch.setattr(conversation, "generate_json", fail)
    start = client.post("/api/conversation/start").json()["state"]
    asked = turn(client, start, question, language)
    assert asked["state"]["asked"] == conversation.SCOPE_CHOICE
    assert asked["state"]["eligibility_requested"] and not asked["state"]["topic"]
    central = turn(client, asked["state"], "Central")
    assert central["state"]["scheme_level"] == "Central"
    assert central["state"]["asked"] == conversation.REGION_TOPIC
    assert central["locale"] == f"{language}-IN" and central["scheme"] is None
    state = turn(client, asked["state"], "State")
    assert state["state"]["scheme_level"] == "State"
    assert state["state"]["asked"] == conversation.REGION_NAME
    assert state["locale"] == f"{language}-IN" and state["scheme"] is None


def test_eligibility_discovery_starts_published_check_on_first_relevant_match(client):
    start = client.post("/api/conversation/start").json()["state"]
    broad = turn(client, start, "Which schemes can I qualify for?")
    scope = turn(client, broad["state"], "State")
    region = turn(client, scope["state"], "Uttarakhand")
    assert region["scheme"] is None and region["state"]["asked"] == conversation.REGION_TOPIC
    found = turn(client, region["state"], "solar pump")
    assert found["state"]["slug"] == "cspblisuk"
    assert found["state"]["asked"] == conversation.SOURCE_CHECKS[0]
    assert "resident of Uttarakhand" in found["official_detail"]["text"]
    assert found["public_speech"]



def test_eligibility_frame_keeps_a_relationship_word_when_it_is_part_of_the_topic():
    query = conversation.discovery_query("Which family pension benefits could my mother qualify for?")
    assert query == "family pension"


@pytest.mark.parametrize(("question", "scope", "place", "language"), [
    ("నేను ఏ పథకాలకు అర్హుడిని?", "రాష్ట్ర పథకాలు కావాలి", "నేను ఆంధ్రప్రదేశ్‌లో ఉంటున్నాను", "te"),
    ("मैं किन योजनाओं के लिए पात्र हूं?", "State", "मैं आंध्र प्रदेश में रहता हूँ", "hi"),
    ("Which schemes can I qualify for?", "State", "I live in Andhra Pradesh", "en"),
])
def test_location_answer_continues_personal_discovery(client, monkeypatch, question, scope, place, language):
    async def no_model(*args, **kwargs):
        raise AssertionError("A clear location answer should bypass model inference")

    monkeypatch.setattr(conversation, "interpret_request", no_model)
    monkeypatch.setattr(conversation, "suggest_query", no_model)
    start = client.post("/api/conversation/start").json()["state"]
    asked = turn(client, start, question, language)
    selected = turn(client, asked["state"], scope)
    found = turn(client, selected["state"], place, language)

    assert found["state"]["region"] == "Andhra Pradesh"
    assert found["state"]["asked"] == conversation.REGION_TOPIC
    assert found["reply"] == conversation.ELIGIBILITY_DISCOVERY[language]
    assert found["locale"] == f"{language}-IN"
    assert found["scheme"] is None and found["public_speech"]


def test_uncertain_location_keeps_topic_until_the_caller_confirms(client, monkeypatch):
    async def understand(text, context):
        assert context["awaiting"] == conversation.REGION_NAME
        assert context["topic"] == "solar pump"
        return {"action": "region", "region": "Uttarakhand"}

    monkeypatch.setattr(conversation, "interpret_request", understand)
    start = client.post("/api/conversation/start").json()["state"]
    start.update(
        stage="active", scheme_level="State", asked=conversation.REGION_NAME,
        eligibility_requested=True, topic="solar pump",
    )
    uncertain = turn(client, start, "Dehradun")
    assert uncertain["state"]["region"] is None and uncertain["scheme"] is None
    assert uncertain["state"]["region_candidate"] == "Uttarakhand"
    assert uncertain["public_speech"]
    confirmed = turn(client, uncertain["state"], "yes")
    assert confirmed["state"]["region_candidate"] is None
    assert confirmed["state"]["region"] == "Uttarakhand"
    assert confirmed["state"]["slug"] == "cspblisuk"
    assert confirmed["state"]["asked"] == conversation.SOURCE_CHECKS[0]
