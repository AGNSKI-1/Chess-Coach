"""Streamlit entry point for the local chess coach."""
import chess.engine
import streamlit as st

from coach import OLLAMA_MODEL, OPENAI_MODEL, CoachError, explain_move
from history import HistoryError, day, recent_games, summarize
from review import board_svg, evaluate

st.set_page_config(page_title="Chess Coach", page_icon="♞", layout="wide")
st.title("♞ Chess Coach")
st.markdown("Replay a recent game, compare each move with Stockfish, and ask the coach to explain the difference.")

with st.sidebar:
    st.header("Coaching settings")
    provider = st.radio("Provider", ("Ollama", "OpenAI"))
    if provider == "Ollama":
        model = st.text_input("Ollama model", value=OLLAMA_MODEL).strip()
        st.caption("Use an installed local Ollama model.")
    else:
        model = st.text_input("OpenAI model", value=OPENAI_MODEL).strip()
        st.caption("Set OPENAI_API_KEY before launching Streamlit. Coaching requests send game evidence to OpenAI and may incur API charges.")

with st.form("game_history", border=False):
    username = st.text_input("Chess.com username", placeholder="e.g. Hikaru")
    submitted = st.form_submit_button("Load games", type="primary")

if submitted:
    for key in ("games", "reports", "lessons", "selected_game", "review_ply"):
        st.session_state.pop(key, None)
    try:
        with st.spinner("Loading public game history…"):
            st.session_state.games = recent_games(username)
    except HistoryError as error:
        st.error(str(error))

if "games" not in st.session_state:
    st.stop()

games = st.session_state.games
if not games:
    st.info("No completed standard games were found in the public archives.")
    st.stop()

stats = summarize(games)
st.header("Recent form")
st.caption(f"Completed standard games · {stats['earliest_utc']} to {stats['latest_utc']} (UTC)")
overall = stats["overall"]
for column, label, value in zip(
    st.columns(5), ("Games", "Wins", "Losses", "Draws", "Win rate"),
    (overall["games"], overall["wins"], overall["losses"], overall["draws"], f"{overall['win_pct']:g}%"),
):
    column.metric(label, value, border=True)

with st.expander("Results by color and time control"):
    rows = []
    for group, records in (("Color", stats["by_color"]), ("Time control", stats["by_format"])):
        for label, record in records.items():
            rating = stats["recent_rated_game_rating"].get(label) if group == "Time control" else None
            rows.append({
                "Group": group, "Category": label.title(), "Games": record["games"],
                "Wins": record["wins"], "Losses": record["losses"], "Draws": record["draws"],
                "Win rate": f"{record['win_pct']:g}%",
                "Rating in latest rated game": str(rating) if rating is not None else "—",
            })
    st.dataframe(rows, hide_index=True, width="stretch")


def label_game(index):
    game = games[index]
    return (
        f"{day(game['ended'])} · {game['format'].title()} · {game['result']} "
        f"as {game['side']} vs {game['opponent']}"
    )


def reset_review_ply():
    st.session_state.pop("review_ply", None)


st.header("Game review")
selected = st.selectbox("Choose a completed game", range(len(games)), format_func=label_game,
                        key="selected_game", on_change=reset_review_ply)
game = games[selected]
st.link_button("View game on Chess.com", game["url"])
reports = st.session_state.setdefault("reports", {})
lessons = st.session_state.setdefault("lessons", {})
game_url = game["url"]
if game_url not in reports and st.button("Analyze game", type="primary", disabled=not game["pgn"]):
    progress = st.progress(0.0, text="Stockfish is checking both sides…")
    try:
        reports[game_url] = evaluate(game["pgn"], game["side"], progress.progress)
        reset_review_ply()
    except ValueError as error:
        st.error(str(error))
    except (OSError, chess.engine.EngineError, TimeoutError):
        st.error("Stockfish could not complete the review. Check the executable and try again.")
    finally:
        progress.empty()

if not game["pgn"]:
    st.info("Chess.com did not publish a move record for this game. Choose another game.")
if game_url not in reports:
    st.stop()

report = reports[game_url]
moves = report["moves"]
critical = report["critical"]


def label_move(index):
    move = moves[index]
    dots = "." if move["side"] == "White" else "…"
    marker = " · Critical mistake" if index in critical else ""
    return f"{move['move_number']}{dots} {move['played']}{marker}"


def step_move(amount):
    st.session_state.review_ply += amount


st.subheader("Move-by-move review")
st.caption(f"{report['engine']} · {len(moves)} moves checked · Scores from the side to move")
ply = st.selectbox("Jump to a move", range(len(moves)), format_func=label_move, key="review_ply")
previous, following, counter = st.columns([1, 1, 4])
previous.button("Previous", disabled=ply == 0, on_click=step_move, args=(-1,))
following.button("Next", disabled=ply == len(moves) - 1, on_click=step_move, args=(1,))
counter.caption(f"Move {ply + 1} of {len(moves)}")

move = moves[ply]
position, lines = st.columns([1, 2])
position.image(board_svg(move, game["side"]), width=320)
position.caption("Position before the move · Orange played · Green Stockfish alternative")
lines.markdown(f"**Played · {move['played']}**")
lines.code(move["played_line"], language=None)
if move["forced"]:
    lines.caption("This was the only legal move.")
elif move["played"] == move["best"]:
    lines.caption("Stockfish preferred the move that was played.")
else:
    lines.markdown(f"**Stockfish preferred · {move['best']}**")
    lines.code(move["best_line"], language=None)
    lines.caption(f"Expected-score drop · {move['loss']:.0%}")
lines.caption(f"Engine scores (centipawns or mate) · Played {move['played_score']} · Preferred {move['best_score']}")

st.subheader("Coach")
st.caption(f"{provider} · {model or 'Choose a model'}")
lesson_key = (game_url, ply, provider, model)
if lesson_key not in lessons and st.button("Explain this move"):
    context = [moves[index] for index in critical if index < ply]
    for previous_game in games[selected + 1:]:
        prior = reports.get(previous_game["url"])
        if prior:
            context.extend(prior["moves"][index] for index in prior["critical"])
        if len(context) >= 3:
            break
    try:
        with st.spinner("Comparing the engine lines…"):
            lessons[lesson_key] = explain_move(
                stats, game, move, context[:3], provider=provider, model=model,
            )
    except CoachError as error:
        st.warning(str(error))

if lesson_key in lessons:
    lesson = lessons[lesson_key]
    st.text(lesson["explanation"])
    st.markdown("**Try this**")
    st.text(lesson["practice"])
