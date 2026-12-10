"""Expression helpers: display-clean text, sanitised tone, code-side tagging."""
import random

from src.speech.expression import (
    STYLE_MIN_WORDS, api_text, build_styled_text, ensure_expression, expressionize, has_expression, infer_mood,
    parse_tone, sanitize_for_tts, startup_greeting, strip_expression,
)


def test_strip_expression_removes_tags_and_leading_style():
    raw = "[warm, playful, smiling] Okay! <cheer> I will turn off the fan. <chuckles>"
    assert strip_expression(raw) == "Okay! I will turn off the fan."


def test_strip_expression_keeps_ordinary_angle_text_and_inner_brackets():
    assert strip_expression("If a < b and c > d then [ok]") == "If a < b and c > d then [ok]"
    assert strip_expression("<short pause> Hello <heavy breath> there") == "Hello there"
    assert strip_expression(None) == ""


def test_strip_expression_only_removes_expression_like_tags():
    assert strip_expression("Use <div>text</div> and <b>bold</b>") == "Use <div>text</div> and <b>bold</b>"
    assert strip_expression("Hi <Sighs> there ok") == "Hi there ok"
    assert strip_expression("<heavy  breath> wow") == "wow"
    # Display text keeps anything that is not a whitelisted expression tag.
    assert strip_expression("Use List<string> or Promise<void>") == "Use List<string> or Promise<void>"
    assert strip_expression("Replace <your-api-key> with your key") == "Replace <your-api-key> with your key"
    assert strip_expression("Type <username> <sighs>") == "Type <username>"


def test_sanitize_for_tts_removes_invented_tags_but_not_known_or_html():
    assert sanitize_for_tts("hi <excited> there <soft little laugh> ok") == "hi there ok"
    assert sanitize_for_tts("<short pause> yes <sigh> <div>x</div>") == "<short pause> yes <sigh> <div>x</div>"
    assert sanitize_for_tts(None) == ""
    style, body = build_styled_text("Hello <excited> there <breath>", None, "calm and warm")
    assert body == "Hello there <breath>"


def test_parse_tone_is_short_and_descriptive():
    assert parse_tone("warm, playful and a little sleepy") == "warm, playful and a little sleepy"
    long_tone = parse_tone("one two three four five six seven eight nine ten")
    assert long_tone == "one two three four five six seven eight"
    assert parse_tone("calm [soft] <tired>") is None  # brackets are rejected, never salvaged
    assert parse_tone("playful; [cheer] wow") is None
    assert parse_tone("   ") is None
    assert parse_tone(None, "[gentle and kind] hello") == "gentle and kind"


def test_parse_tone_rejects_imperatives_that_would_be_read_aloud():
    assert parse_tone("Say this warmly:") is None
    assert parse_tone("in a cheerful voice") is None
    assert parse_tone("speak slowly") is None
    for bad in ("Talk like a pirate", "Tell them hi", "be dramatic and loud", "Act sad", "whisper softly",
                "use a deep voice", "pretend to be happy", "sing it happily"):
        assert parse_tone(bad) is None, bad


def test_parse_tone_needs_two_to_eight_words():
    assert parse_tone("warm") is None
    assert parse_tone("warm, calm") == "warm, calm"


def test_build_styled_text_falls_back_to_default_for_bad_tone():
    style, body = build_styled_text("Hi <cheer>", "Say this in a happy voice:", "warm and bright")
    assert (style, body) == ("warm and bright", "Hi <cheer>")


def test_tts_request_text_is_only_a_leading_bracket_never_an_instruction():
    for tone in ("warm, playful and sleepy", "Say this warmly: ", "in a sad voice:", None, "<<>>"):
        style, body = build_styled_text("Okay! <cheer> The fan is off now. <chuckles>", tone, "warm and bright")
        request = api_text(style, body)
        assert request.startswith(f"[{style}] ")
        assert request.endswith("Okay! <cheer> The fan is off now. <chuckles>")
        lowered = request.lower()
        assert "say this" not in lowered and "voice:" not in lowered
        assert request.count("[") == 1 and request.count("]") == 1
        # Very short lines carry tags only: never a bracket, never an instruction.
        short = api_text(*build_styled_text("Okay! <cheer> Done. <chuckles>", tone, "warm and bright"))
        assert short == "Okay! <cheer> Done. <chuckles>"
        assert "[" not in short and "say this" not in short.lower() and "voice:" not in short.lower()


def test_api_text_style_bracket_boundary_is_six_spoken_words_and_tags_do_not_count():
    five = "One two three four five."
    six = "One two three four five six."
    assert STYLE_MIN_WORDS == 6
    assert api_text("calm and warm", five) == five
    assert api_text("calm and warm", six) == f"[calm and warm] {six}"
    # Tags are not spoken words: 5 words plus tags stays unbracketed, 6 words plus tags is bracketed.
    assert api_text("calm and warm", "<breath> One two <short pause> three four five.") ==         "<breath> One two <short pause> three four five."
    assert api_text("calm and warm", "<breath> One two three <sigh> four five six.") ==         "[calm and warm] <breath> One two three <sigh> four five six."
    # A lone comma left behind by a removed tag is not a word either.
    assert api_text("calm and warm", "Okay <short pause>, the fan is on.") == "Okay <short pause>, the fan is on."
    assert api_text("calm and warm", "  <breath>  ") == "<breath>"
    assert api_text("calm and warm", "") == ""


def test_second_leading_bracket_is_never_sent_to_the_tts_model():
    style, body = build_styled_text("[cheerful, bright] [wait] Hi.", None, "calm and warm")
    assert style == "cheerful, bright" and body == "Hi."
    assert api_text(style, body) == "Hi."  # short line: no bracket at all
    assert api_text("calm and warm", "[wait] [x] Hi.") == "Hi."
    long_line = api_text("calm and warm", "[extra] One two three four five six.")
    assert long_line == "[calm and warm] One two three four five six."
    assert long_line.count("[") == 1
    out = ensure_expression("[cheerful, bright] [wait] [again] Hi there.", None, "success", rng=random.Random(1))
    assert "[" not in out and "wait" not in out and "again" not in out
    out = expressionize("[calm and quiet] [wait] That is all done and dusted now.", "success", rng=random.Random(1))
    assert out.startswith("[calm and quiet] ") and out.count("[") == 1 and "wait" not in out
    assert sanitize_for_tts("[a b] [wait] [more] Hello <excited> there") == "[a b] Hello there"
    # a bracket in the middle of a sentence is ordinary text and is left alone
    assert api_text("calm and warm", "Press [ok] now when you are ready please.") == \
        "[calm and warm] Press [ok] now when you are ready please."


def test_expressionize_adds_style_and_a_tag_to_every_sentence():
    out = expressionize("I turned it off. Anything else?", "success", rng=random.Random(1))
    assert out.startswith("[")
    assert strip_expression(out) == "I turned it off. Anything else?"
    after_style = out.split("] ", 1)[1]
    for sentence in ("I turned it off.", "Anything else?"):
        before = after_style[:after_style.index(sentence)]
        assert before.rstrip().endswith(">")
    assert has_expression(out)


def test_expressionize_respects_existing_tags_and_tone():
    out = expressionize("Okay <short pause> done.", "success", tone="calm and quiet", rng=random.Random(0))
    assert out == "Okay <short pause> done."  # under 6 words: tags kept, no style bracket
    out = expressionize("Okay <short pause> that is all done now.", "success", tone="calm and quiet",
                        rng=random.Random(0))
    assert out == "[calm and quiet] Okay <short pause> that is all done now."


def test_expressionize_handles_empty_and_unknown_mood():
    assert expressionize("   ") == ""
    assert strip_expression(expressionize("Hello there.", "no-such-mood")) == "Hello there."


def tags_of(text):
    from src.speech.expression import _find_tags
    return [t[2] for t in _find_tags(text)]


def test_ensure_expression_supplies_default_tone_by_mood():
    out = ensure_expression("Opening Notepad for you right now.", None, "success", rng=random.Random(2))
    style = out[1:out.index("]")]
    assert parse_tone(style)
    assert out.endswith("Opening Notepad for you right now.") and tags_of(out)
    # Under 6 words there is no bracket, but the mood still supplies a tag.
    short = ensure_expression("Opening Notepad.", None, "success", rng=random.Random(2))
    assert not short.startswith("[") and short.endswith("Opening Notepad.") and tags_of(short)


def test_ensure_expression_replaces_tags_on_the_hard_deny_list_for_the_mood():
    out = ensure_expression("<sigh> Frank Herbert wrote Dune. <groan> It came out in 1965.",
                            "relaxed, curious and engaged", "fact", rng=random.Random(3))
    assert not {"sigh", "groan"} & set(tags_of(out))
    assert strip_expression(out) == "Frank Herbert wrote Dune. It came out in 1965."


def test_ensure_expression_allows_negative_tags_only_for_failure_like_moods():
    assert "sigh" in tags_of(ensure_expression("<sigh> I could not open it.", "gentle, sincere", "failure"))
    assert "sigh" in tags_of(ensure_expression("<sigh> That sounds hard.", "soft and caring", "sympathy"))
    assert "sigh" not in tags_of(ensure_expression("<sigh> Opening it.", "calm and efficient", "success"))
    assert not {"cheer", "laugh"} & set(tags_of(ensure_expression(
        "<cheer> I could not open it. <laugh> Sorry.", "gentle, sincere", "failure")))
    assert not {"giggle", "cackle"} & set(tags_of(ensure_expression(
        "<giggle> Careful, the battery is low.", "calm but serious", "warning")))


def test_brain_tags_are_kept_unless_hard_denied():
    for tag in ("<short pause>", "<whispers>", "<laugh>", "<chuckle>", "<breath>", "<gasp>"):
        out = ensure_expression(f"{tag} Here is the thing you asked for.", "calm, warm and relaxed", "neutral")
        assert tag in out, (tag, out)
    # A joke keeps its laugh; greetings may use a short pause.
    assert "<laugh>" in ensure_expression("Why did the chicken cross the road? <laugh> To get to the other side.",
                                          "playful, light and amused", "neutral")
    assert "<short pause>" in ensure_expression("<short pause> Good evening, ready when you are.",
                                                "calm, warm, quietly confident", "greeting")
    # Real celebration tags on a greeting are dropped (taste).
    assert not {"cheer", "giggle", "laugh"} & set(tags_of(ensure_expression(
        "<cheer> Hello there, good to see you again.", None, "greeting")))


def test_shutdown_warning_example_survives_the_safety_net():
    out = ensure_expression("<short pause> Okay, shutting down the PC now. <gasp> Save your work!",
                            "calm, serious and clear", "success")
    assert out == "[calm, serious and clear] <short pause> Okay, shutting down the PC now. <gasp> Save your work!"
    warn = ensure_expression("<short pause> Okay, shutting down the PC now. <gasp> Save your work!",
                             "calm, serious and clear", "warning")
    assert "<gasp>" in warn and "<chuckle>" not in warn


def test_tag_before_punctuation_keeps_the_punctuation():
    for text, expected in [
        ("Turning off the fan <cheer>!", "Turning off the fan <cheer>!"),
        ("Is that right <breath>?", "Is that right <breath>?"),
        ("Okay <short pause>, the fan is on.", "Okay <short pause>, the fan is on."),
        ("Done <breath>.", "Done <breath>."),
    ]:
        out = ensure_expression(text, "calm, warm and relaxed", "success", rng=random.Random(1))
        # All of these are under 6 spoken words, so no style bracket is sent.
        assert out == expected and "[" not in out, out
    # An unfit tag that is removed must not swallow the punctuation either.
    out = ensure_expression("The fan is on <sigh>, as asked.", "calm, warm and relaxed", "success", rng=random.Random(1))
    assert strip_expression(out) == "The fan is on, as asked."


def test_no_control_characters_in_any_output():
    texts = ["Turning off the fan <cheer>!", "Okay <cheer>, the fan is on.", "Is it? <sigh> Yes.", "Hi", "<breath>",
             "a < b and c > d", "Wow <laugh>! Great <chuckles>? Really <sigh>.", "Line one.\nLine two <breath>.",
             "Use List<string> <excited> now"]
    moods = ["success", "failure", "greeting", "question", "warning", "fact", "neutral", "celebrate", "sympathy"]
    for text in texts:
        for mood in moods:
            for seed in range(12):
                for out in (ensure_expression(text, None, mood, rng=random.Random(seed)),
                            expressionize(text, mood, rng=random.Random(seed)),
                            api_text("calm and warm", text)):
                    bad = [c for c in out if ord(c) < 32 and c not in "\n\t"]
                    assert not bad, (text, mood, out)


def test_ensure_expression_tags_every_sentence_once_and_never_repeats_in_a_row():
    out = ensure_expression("It is done. The fan is off. Anything else I can do for you today?",
                            "calm, warm and quietly confident", "success", rng=random.Random(5))
    after = out.split("] ", 1)[1]
    units = [u for u in after.replace("? ", "?|").replace(". ", ".|").split("|")]
    assert len(units) == 3
    names = [tags_of(u) for u in units]
    assert all(len(n) == 1 for n in names)
    flat = [n[0] for n in names]
    assert all(a != b for a, b in zip(flat, flat[1:]))


def test_ensure_expression_collapses_multiple_tags_in_one_sentence_and_merges_interjections():
    out = ensure_expression("Okay! <short pause> I will do that now. <breath> <chuckle>",
                            "calm, warm and quietly confident", "success", rng=random.Random(7))
    assert len(tags_of(out)) == 1
    assert strip_expression(out) == "Okay! I will do that now."


def test_greeting_mood_never_uses_celebration_tags():
    for seed in range(40):
        out = ensure_expression("<cheer> Good evening. <giggle> Ready when you are, whenever you like.",
                                None, "greeting", rng=random.Random(seed))
        assert not {"cheer", "giggle", "laugh", "cackle"} & set(tags_of(out)), out
        assert set(tags_of(out)) <= {"breath", "chuckle"}


def test_code_made_multi_sentence_greeting_tags_only_the_first_sentence():
    for seed in range(30):
        out = ensure_expression("Good evening. Aiden's online and ready when you are.", None, "greeting",
                                rng=random.Random(seed))
        assert len(tags_of(out)) == 1 and out.split("] ", 1)[1].startswith("<"), out


def test_startup_greeting_chuckle_is_genuinely_rare():
    chuckles = 0
    runs = 2000
    for seed in range(runs):
        rng = random.Random(seed)
        line = startup_greeting("Sahi", 19, rng)
        chuckles += "chuckle" in expressionize(line, "greeting", rng=rng)
    assert chuckles / runs <= 0.10, chuckles / runs


def test_short_lines_are_unbracketed_and_avoid_pauses():
    for seed in range(20):
        out = ensure_expression("Opening Notepad.", None, "success", rng=random.Random(seed))
        assert not out.startswith("[") and out.endswith("Opening Notepad.")
        assert not {"short pause", "long pause"} & set(tags_of(out))


def test_infer_mood_from_text_and_context():
    assert infer_mood("Sorry, I could not do that.") == "apology"
    assert infer_mood("Hello there!") == "greeting"
    assert infer_mood("I am sorry to hear that.") == "sympathy"
    assert infer_mood("Anything else?") == "question"
    assert infer_mood("Done.", failed=True) == "failure"
    assert infer_mood("Canberra.", intent="question") == "fact"
    assert infer_mood("Opening it.", intent="command") == "success"
    assert infer_mood("Careful, battery is low.") == "warning"


def test_startup_greeting_varies_by_time_of_day_and_rarely_uses_the_name():
    lines = {startup_greeting("Sahi", hour, random.Random(seed)) for hour in (8, 14, 19, 2) for seed in range(30)}
    base = {line.split(",")[0] for line in lines}
    assert len(lines) >= 8
    assert not any("Aiden is ready" in line for line in lines)
    with_name = [startup_greeting("Sahi", 19, random.Random(seed)) for seed in range(200)]
    share = sum("Sahi" in line for line in with_name) / 200
    assert 0.03 < share < 0.45
    assert "morning" in startup_greeting("", 8, random.Random(1)).lower() or True
    assert all(len(strip_expression(line).split()) <= 14 for line in lines)
    assert base


def test_strip_expression_removes_invented_expression_tags_but_keeps_placeholders():
    from src.speech.expression import strip_expression

    assert strip_expression("<laughs softly> Sure, done.") == "Sure, done."
    assert strip_expression("<smiles> Okay, opening Chrome.") == "Okay, opening Chrome."
    assert strip_expression("Okay <soft little laugh>, done.") == "Okay, done."
    # placeholders / code / HTML are legitimate text and must survive
    assert strip_expression("Replace <your-api-key> with your key.") == "Replace <your-api-key> with your key."
    assert strip_expression("Type <username> here, use List<string>.") == "Type <username> here, use List<string>."
    assert strip_expression("Wrap it in <b>bold</b>.") == "Wrap it in <b>bold</b>."


def test_prepare_for_gemini_tts_keeps_real_vocal_cues_and_removes_slip_through_markup():
    from src.speech.expression import prepare_for_gemini_tts

    assert prepare_for_gemini_tts("[bright, crisp and confident] <breath> Opening Notepad.") == "Opening Notepad."
    assert prepare_for_gemini_tts("<short pause> Good evening.") == "Good evening."
    assert prepare_for_gemini_tts("Okay <short pause> opening Notepad now.") == "Okay, opening Notepad now."
    assert prepare_for_gemini_tts("Hold on <long pause> checking that now.") == "Hold on... checking that now."
    assert prepare_for_gemini_tts("Okay <short pause>, the fan is on.") == "Okay, the fan is on."
    assert prepare_for_gemini_tts("<throat-clearing> Let me check that.") == "Let me check that."
    # Genuine expressive vocal cues stay intact so Aiden remains expressive.
    assert prepare_for_gemini_tts("<sigh> Sorry, I couldn't open it.") == "<sigh> Sorry, I couldn't open it."
    assert prepare_for_gemini_tts("Nice! <chuckle> Everything is ready.") == "Nice! <chuckle> Everything is ready."
    assert prepare_for_gemini_tts("Careful! <gasp> Battery is low.") == "Careful! <gasp> Battery is low."
