"""Bounded engine analysis of the selected player's moves."""
import asyncio
import io
import os
import shutil

import chess
import chess.engine
import chess.pgn
import chess.svg

NODES = 25_000
MIN_LOSS = 0.12


def evaluate(pgn, side, update):
    game = chess.pgn.read_game(io.StringIO(pgn or ""))
    if game is None or game.errors or not game.board().is_valid() or not game.variations:
        raise ValueError("This game has no usable move record.")

    path = os.environ.get("STOCKFISH_PATH") or shutil.which("stockfish")
    if not path:
        raise ValueError("Set STOCKFISH_PATH to your Stockfish executable to review games.")

    board = game.board()
    positions = []
    for move in game.mainline_moves():
        positions.append((board.copy(), move))
        board.push(move)
    # Streamlit can select a Windows event loop that cannot start subprocesses.
    loop_factory = asyncio.ProactorEventLoop if os.name == "nt" else None
    with asyncio.Runner(loop_factory=loop_factory) as runner:
        return runner.run(analyze_positions(path, positions, side, update))


async def analyze_positions(path, positions, side, update):
    transport, engine = await asyncio.wait_for(chess.engine.popen_uci([path]), timeout=10)
    findings = []
    limit = chess.engine.Limit(nodes=NODES)
    try:
        for index, (board, played) in enumerate(positions, 1):
            best = await asyncio.wait_for(engine.analyse(board, limit), timeout=10)
            actual = best
            if best["pv"][0] != played:
                actual = await asyncio.wait_for(
                    engine.analyse(board, limit, root_moves=[played]), timeout=10
                )
            best_score = best["score"].pov(board.turn)
            played_score = actual["score"].pov(board.turn)
            loss = (
                best_score.wdl(model="sf16", ply=board.ply()).expectation()
                - played_score.wdl(model="sf16", ply=board.ply()).expectation()
            )
            findings.append({
                "move_number": board.fullmove_number,
                "side": "White" if board.turn else "Black",
                "fen": board.fen(),
                "played": board.san(played),
                "best": board.san(best["pv"][0]),
                "played_line": board.variation_san(actual["pv"][:5]),
                "best_line": board.variation_san(best["pv"][:5]),
                "played_facts": line_facts(board, actual["pv"][:5]),
                "best_facts": line_facts(board, best["pv"][:5]),
                "played_score": str(played_score),
                "best_score": str(best_score),
                "loss": max(0.0, loss),
                "forced": board.legal_moves.count() == 1,
            })
            update(index / len(positions))
        critical = sorted(
            (i for i, move in enumerate(findings) if move["side"] == side and move["loss"] >= MIN_LOSS),
            key=lambda i: findings[i]["loss"], reverse=True,
        )[:3]
        return {"engine": engine.id.get("name", "UCI engine"), "moves": findings, "critical": sorted(critical)}

    finally:
        transport.close()
        await engine.returncode


def line_facts(board, moves):
    """Describe directly observable events in an engine continuation."""
    board = board.copy()
    facts = []
    for move in moves:
        step = {"move": board.san(move), "side": "White" if board.turn else "Black"}
        if board.is_capture(move):
            piece = chess.PAWN if board.is_en_passant(move) else board.piece_type_at(move.to_square)
            step["captures"] = chess.piece_name(piece)
        if move.promotion:
            step["promotes_to"] = chess.piece_name(move.promotion)
        board.push(move)
        if board.is_checkmate():
            step["checkmate"] = True
        elif board.is_check():
            step["check"] = True
        facts.append(step)
    return facts


def board_svg(moment, side):
    board = chess.Board(moment["fen"])
    played = board.parse_san(moment["played"])
    preferred = board.parse_san(moment["best"])
    arrows = [chess.svg.Arrow(played.from_square, played.to_square, color="#bb7444")]
    if preferred != played:
        arrows.append(chess.svg.Arrow(preferred.from_square, preferred.to_square, color="#315f4b"))
    return chess.svg.board(
        board, orientation=(side == "White"), size=320, arrows=arrows,
        colors={"square light": "#e6e2d3", "square dark": "#647f70"},
    )
