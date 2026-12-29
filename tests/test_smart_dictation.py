"""Smart dictation (spoken_text.py, smart_dictation.py): what is said about the words is done to them - and ordinary
sentences come out exactly as they went in."""
import json
import os
import sys
import time
import unittest

try:
    from tests import test_core  # noqa: F401  (importing installs the stubs)
except ImportError:
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import test_core  # noqa: F401

import action_api
import main
import smart_dictation
import spoken_text
import text_cleanup

CASES = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "smart_dictation.json"), encoding="utf-8"))


class TestRules(unittest.TestCase):
    def test_what_is_said_about_the_words_is_done(self):
        for said, want in CASES["fix"]:
            with self.subTest(said=said):
                self.assertEqual(spoken_text.polish(said), want)

    def test_ordinary_sentences_are_left_alone(self):
        for said in CASES["keep"]:
            with self.subTest(said=said):
                self.assertEqual(spoken_text.polish(said), said)

    def test_twice_changes_nothing_more(self):
        for said, want in CASES["fix"]:
            with self.subTest(said=said):
                self.assertEqual(spoken_text.polish(want), want)

    def test_a_very_long_dictation_is_quick(self):
        text = " ".join(CASES["keep"] * 8)[:20000] + " A. B. C. D. L Y F T, " * 20
        t0 = time.perf_counter()
        spoken_text.polish(text)
        self.assertLess(time.perf_counter() - t0, 3.0)

    def test_empty(self):
        self.assertEqual(spoken_text.polish(""), "")
        self.assertFalse(spoken_text.needs_judgement(""))


class TestFinish(unittest.TestCase):
    def ask(self, answer):
        self.asked = []

        def ask(messages, timeout_s):
            self.asked.append(messages)
            if isinstance(answer, Exception):
                raise answer
            return answer
        return ask

    def test_an_ordinary_sentence_never_asks(self):
        out = smart_dictation.finish("Let's meet on Friday at the office.", self.ask("x"))
        self.assertEqual((out, self.asked), ("Let's meet on Friday at the office.", []))

    def test_the_model_settles_what_the_rules_leave(self):
        said = "Set max retry count, all caps with underscores, in the env file."
        out = smart_dictation.finish(said, self.ask("Set MAX_RETRY_COUNT in the env file."))
        self.assertEqual(out, "Set MAX_RETRY_COUNT in the env file.")
        self.assertIn(said, self.asked[0][1]["content"])

    def test_an_answer_that_is_not_the_same_text_is_refused(self):
        said = "Write a short poem about the sea, all caps, for my sister."
        for answer in ("THE SEA IS WIDE AND BLUE,\nIT SINGS A SONG FOR YOU.", "", "Sure! Here is the text you asked for: a poem about waves and salt.",
                       "Écris un court poème sur la mer pour ma sœur."):
            with self.subTest(answer=answer):
                self.assertEqual(smart_dictation.finish(said, self.ask(answer)), said)

    def test_no_answer_pastes_the_rules_text(self):
        said = "Email john at acme dot com, no wait, scratch that, all caps."
        self.assertEqual(smart_dictation.finish(said, self.ask(TimeoutError())), spoken_text.polish(said))
        self.assertEqual(smart_dictation.finish(said, None), spoken_text.polish(said))

    def test_tags_are_not_pasted(self):
        self.assertEqual(smart_dictation.clean_answer("<dictation>\nHi\n</dictation>"), "Hi")


class TestInTheApp(unittest.TestCase):
    def app(self, pro=True, **cfg):
        c = main.AppController.__new__(main.AppController)
        c.cfg = {**main.DEFAULT, **cfg}
        c.is_pro = lambda: pro
        c.auth = type("Auth", (), {"get_access_token": lambda self: "token"})()
        return c

    def run_take(self, said, backend="local", cloud=True, answer="ANSWER", **kw):
        app, calls = self.app(**kw), []
        real = action_api.finish_dictation
        action_api.finish_dictation = lambda messages, token, timeout_s: (calls.append(messages), answer)[1]
        try:
            return app._finish_dictation(said, app._postprocess_transcript(said), backend, cloud), calls
        finally:
            action_api.finish_dictation = real

    ASK = "The class is called Payment Gateway Client, Pascal case, one word."

    def test_on_by_default_and_can_be_turned_off(self):
        self.assertTrue(main.DEFAULT["smart_dictation"])
        self.assertEqual(self.run_take("Go to gusan dot com.")[0], "Go to gusan.com.")
        self.assertEqual(self.run_take("Go to gusan dot com.", smart_dictation=False)[0], "Go to gusan dot com.")

    def test_i_mean_is_a_correction_not_a_filler(self):
        self.assertEqual(self.run_take("The meeting is on Tuesday, um, I mean Wednesday.")[0], "The meeting is on Wednesday.")

    def test_new_lines_are_kept(self):
        self.assertEqual(self.run_take("Hi Anna, new paragraph, thanks for today.")[0], "Hi Anna,\n\nThanks for today.")

    def test_words_heard_on_this_computer_never_go_to_the_cloud(self):
        for kw in (dict(backend="local"), dict(backend="google"), dict(backend="mistral"), dict(backend="managed", cloud=False),
                   dict(backend="managed", pro=False), dict(backend="managed", privacy_mode=True)):
            with self.subTest(**kw):
                self.assertEqual(self.run_take(self.ASK, **kw)[1], [])

    def test_a_gusan_cloud_take_may_ask(self):
        out, calls = self.run_take(self.ASK, backend="managed", answer="The class is called PaymentGatewayClient.")
        self.assertEqual((out, len(calls)), ("The class is called PaymentGatewayClient.", 1))

    def test_a_failure_pastes_the_cleaned_words(self):
        real, smart_dictation.finish = smart_dictation.finish, None
        try:
            self.assertEqual(self.run_take("Hello there.")[0], "Hello there.")
        finally:
            smart_dictation.finish = real


class TestFillersAreNotWords(unittest.TestCase):
    def test_kept_when_they_carry_meaning(self):
        for said in ("What kind of car is it?", "Do you know the answer?", "I mean it.", "It's a sort of blue.", "That's what I mean."):
            with self.subTest(said=said):
                self.assertEqual(text_cleanup.clean(said), said)

    def test_dropped_when_they_stand_alone(self):
        for said, want in (("It was, um, fine, you know, really.", "It was, fine, really."), ("You know, it works.", "It works."),
                           ("I mean, it is ready.", "It is ready."), ("Uh, let's go.", "let's go."),
                           ("Look at it, you know.", "Look at it."), ("Look at it, um, you know?", "Look at it?")):
            with self.subTest(said=said):
                self.assertEqual(text_cleanup.clean(said), want)


if __name__ == "__main__":
    unittest.main()
