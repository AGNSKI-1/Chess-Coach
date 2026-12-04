"""Offline regression tests and an optional real Stockfish smoke test."""
import asyncio
import json
import os
from pathlib import Path
import shutil
from threading import Event
import unittest
from unittest.mock import Mock, patch

import chess
import requests
from streamlit.testing.v1 import AppTest
from streamlit.web import bootstrap

from coach import CoachError, explain_move
from history import API, HistoryError, recent_games, summarize
from review import board_svg, evaluate, line_facts

PGN = "1. f3 e5 2. g4 Qh4# 0-1"
GAME = {
    "url": "https://www.chess.com/game/live/1", "ended": 1750000000,
    "opponent": "opponent", "side": "White", "format": "blitz",
    "result": "Loss", "rated": True, "rating": 900, "pgn": PGN,
}
LESSON = {"explanation": "The move allows immediate mate.", "practice": "Look for checks."}


def archive_game(index, **changes):
    return {
        "url": f"https://www.chess.com/game/live/{index}", "end_time": 1750000000 + index,
        "rules": "chess", "time_class": "blitz", "rated": True, "pgn": PGN,
        "white": {"username": "player", "rating": 900, "result": "checkmated"},
        "black": {"username": "opponent", "result": "win"},
    } | changes


def reply(status=200, content=None, text=""):
    response = Mock(status_code=status, text=text)
    response.json.return_value = {"response": json.dumps(content)}
    return response


class HistoryTests(unittest.TestCase):
    def test_fetches_newest_standard_games_and_caps_sample(self):
        base = f"{API}/player/games"
        newer, older = f"{base}/2025/07", f"{base}/2025/06"
        archive = [archive_game(i) for i in range(1, 101)]
        with patch("history.fetch_json", side_effect=[
            {"archives": [older, newer, newer, "https://example.org/2025/08"]},
            {"games": archive + [archive[0], archive_game(101, rules="chess960"),
                                archive_game(102, end_time=None)]},
        ]) as fetch:
            games = recent_games(" Player ")
        self.assertEqual([call.args[0] for call in fetch.call_args_list], [base + "/archives", newer])
        self.assertEqual(len(games), 100)
        self.assertTrue(games[0]["url"].endswith("/100"))
        self.assertEqual(summarize(games)["overall"]["losses"], 100)

    def test_reads_older_month_for_small_sample_and_reports_splits(self):
        with patch("history.fetch_json", side_effect=[
            {"archives": [f"{API}/player/games/2025/{month}" for month in ("06", "07")]},
            {"games": [archive_game(2, rated=False)]},
            {"games": [archive_game(1, time_class="rapid",
                                    white={"username": "opponent", "result": "agreed"},
                                    black={"username": "player", "rating": 1050, "result": "agreed"})]},
        ]):
            stats = summarize(recent_games("player"))
        self.assertEqual(stats["by_color"]["Black"]["draws"], 1)
        self.assertEqual(stats["by_format"]["blitz"]["losses"], 1)
        self.assertEqual(stats["recent_rated_game_rating"], {"blitz": None, "rapid": 1050})

    def test_invalid_username_and_http_errors(self):
        with patch("history.requests.get") as get:
            with self.assertRaises(HistoryError):
                recent_games("bad/name")
            get.assert_not_called()
            for code, message in ((404, "could not find"), (429, "rate limiting")):
                with self.subTest(code=code):
                    get.return_value.raise_for_status.side_effect = requests.HTTPError(
                        response=Mock(status_code=code)
                    )
                    with self.assertRaisesRegex(HistoryError, message):
                        recent_games("player")


class EngineTests(unittest.TestCase):
    def test_verified_line_facts_include_en_passant_promotion_and_mate(self):
        for fen, san, field, value in (
            ("4k3/8/8/3pP3/8/8/8/4K3 w - d6 0 1", "exd6", "captures", "pawn"),
            ("4k3/P7/8/8/8/8/8/4K3 w - - 0 1", "a8=Q+", "promotes_to", "queen"),
        ):
            board = chess.Board(fen)
            self.assertEqual(line_facts(board, [board.parse_san(san)])[0][field], value)
            self.assertEqual(board.fen(), fen)
        board = chess.Board()
        moves = []
        for san in ("f3", "e5", "g4", "Qh4#"):
            moves.append(board.push_san(san))
        self.assertTrue(line_facts(chess.Board(), moves)[-1]["checkmate"])

    def test_empty_pgn_is_rejected_before_engine_starts(self):
        with self.assertRaisesRegex(ValueError, "no usable move record"):
            evaluate("", "White", lambda _: None)

    @unittest.skipUnless(os.environ.get("STOCKFISH_PATH") or shutil.which("stockfish"),
                         "Set STOCKFISH_PATH or put Stockfish on PATH for the engine smoke test")
    def test_real_engine_under_streamlit_policy(self):
        if os.name == "nt":
            policy = asyncio.get_event_loop_policy()
            self.addCleanup(asyncio.set_event_loop_policy, policy)
            bootstrap._fix_tornado_crash()
        progress = []
        report = evaluate(PGN, "White", progress.append)
        self.assertEqual([move["played"] for move in report["moves"]], ["f3", "e5", "g4", "Qh4#"])
        self.assertIn(2, report["critical"])
        self.assertTrue(report["moves"][2]["played_facts"][1]["checkmate"])
        self.assertIn("<svg", board_svg(report["moves"][2], "White"))
        self.assertEqual(progress[-1], 1)


class CoachingTests(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("coach._cpu_only", Event()))
        session = self.enterContext(patch("coach.requests.Session"))
        self.client = session.return_value.__enter__.return_value

    def test_posts_verified_context_only_to_local_ollama(self):
        self.client.post.return_value = reply(content=LESSON)
        self.assertEqual(explain_move({}, GAME, {"played": "g4"}, [{"played": "f3"}]), LESSON)
        args, kwargs = self.client.post.call_args
        self.assertEqual(args, ("http://127.0.0.1:11434/api/generate",))
        self.assertFalse(self.client.trust_env)
        self.assertFalse(kwargs["allow_redirects"])
        self.assertEqual(kwargs["json"]["model"], "qwen3:4b")
        self.assertIn('"other_player_mistakes": [{"played": "f3"}]', kwargs["json"]["prompt"])
        self.assertNotIn(GAME["url"], kwargs["json"]["prompt"])
        self.assertNotIn(PGN, kwargs["json"]["prompt"])

    def test_cuda_failure_retries_on_cpu(self):
        self.client.post.side_effect = [reply(500, text="CUDA error"), reply(content=LESSON),
                                        reply(content=LESSON)]
        self.assertEqual(explain_move({}, GAME, {}, []), LESSON)
        self.assertEqual(explain_move({}, GAME, {"played": "f3"}, []), LESSON)
        options = [call.kwargs["json"]["options"] for call in self.client.post.call_args_list]
        self.assertEqual([option.get("num_gpu") for option in options], [None, 0, 0])

    def test_missing_model_offline_timeout_and_bad_lesson(self):
        for result, message in (
            (reply(404), "could not find"), (requests.ConnectionError(), "Could not reach"),
            (requests.Timeout(), "too long"), (reply(content={"explanation": ""}), "usable explanation"),
        ):
            with self.subTest(message=message):
                self.client.post.side_effect = [result]
                with self.assertRaisesRegex(CoachError, message):
                    explain_move({}, GAME, {}, [])

    def test_custom_ollama_model_uses_its_chat_template(self):
        self.client.post.return_value.json.return_value = {
            "message": {"content": json.dumps(LESSON)}
        }
        self.client.post.return_value.status_code = 200
        self.assertEqual(explain_move({}, GAME, {}, [], model="gemma3:4b"), LESSON)
        args, kwargs = self.client.post.call_args
        self.assertEqual(args, ("http://127.0.0.1:11434/api/chat",))
        self.assertEqual(kwargs["json"]["model"], "gemma3:4b")
        self.assertNotIn("raw", kwargs["json"])

    def test_openai_requires_key_and_uses_hosted_endpoint_only_when_selected(self):
        with patch.dict(os.environ, {"OPENAI_API_KEY": ""}), patch("coach.requests.post") as post:
            with self.assertRaisesRegex(CoachError, "OPENAI_API_KEY"):
                explain_move({}, GAME, {}, [], provider="OpenAI", model="gpt-4o-mini")
            post.assert_not_called()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-only"}), patch("coach.requests.post") as post:
            post.return_value.status_code = 200
            post.return_value.json.return_value = {"choices": [{"message": {"content": json.dumps(LESSON)}}]}
            self.assertEqual(explain_move({}, GAME, {}, [], provider="OpenAI", model="gpt-4o-mini"), LESSON)
            args, kwargs = post.call_args
            self.assertEqual(args, ("https://api.openai.com/v1/chat/completions",))
            self.assertEqual(kwargs["headers"]["Authorization"], "Bearer test-only")
            self.assertTrue(kwargs["json"]["response_format"]["json_schema"]["strict"])
            self.client.post.assert_not_called()


class AppTests(unittest.TestCase):
    def test_missing_pgn_keeps_history_available(self):
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()
        next(field for field in app.text_input if field.label == "Chess.com username").set_value("player")
        with patch("history.recent_games", return_value=[GAME | {"pgn": None}]):
            app.button[0].click().run()
        self.assertFalse(app.exception)
        self.assertEqual(app.metric[0].value, "1")
        self.assertTrue(next(button for button in app.button if button.label == "Analyze game").disabled)
        self.assertIn("did not publish a move record", app.info[0].value)

    def test_navigation_context_and_cached_lessons(self):
        start = chess.Board()
        first = {
            "fen": start.fen(), "played": "f3", "best": "e4", "side": "White",
            "move_number": 1, "played_line": "1. f3", "best_line": "1. e4",
            "played_score": "-85", "best_score": "+35", "loss": 0.3, "forced": False,
        }
        start.push_san("f3")
        second = first | {
            "fen": start.fen(), "played": "e5", "best": "e5", "side": "Black",
            "played_line": "1... e5", "best_line": "1... e5", "loss": 0,
        }
        report = {"engine": "Fixture Stockfish", "moves": [first, second], "critical": [0]}
        older = GAME | {"url": "https://www.chess.com/game/live/2", "ended": 1740000000}
        app = AppTest.from_file(str(Path(__file__).resolve().parents[1] / "app.py")).run()

        def button(label):
            return next(item for item in app.button if item.label == label)

        def click(label):
            button(label).click().run()
            self.assertFalse(app.exception)

        next(field for field in app.text_input if field.label == "Chess.com username").set_value("player")
        with patch("history.recent_games", return_value=[GAME, older]):
            click("Load games")
        self.assertEqual(app.metric[0].value, "2")
        with patch("review.evaluate", return_value=report) as engine:
            app.selectbox[0].set_value(1).run()
            click("Analyze game")
            app.selectbox[0].set_value(0).run()
            click("Analyze game")
            self.assertTrue(button("Previous").disabled)
            click("Next")
            self.assertTrue(button("Next").disabled)
            with patch("coach.explain_move", return_value=LESSON) as coach:
                click("Explain this move")
            self.assertEqual(coach.call_args.args[2:], (second, [first, first]))
            click("Previous")
            self.assertFalse(app.text)
            app.selectbox[1].set_value(1).run()
            self.assertEqual(app.text[0].value, LESSON["explanation"])
            app.sidebar.radio[0].set_value("OpenAI").run()
            self.assertFalse(app.text)
            app.sidebar.radio[0].set_value("Ollama").run()
            self.assertEqual(app.text[0].value, LESSON["explanation"])
            self.assertEqual(engine.call_count, 2)


if __name__ == "__main__":
    unittest.main()
