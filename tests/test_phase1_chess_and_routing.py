"""
Phase 1 Verification Suite: Persistent Chess Engine + Router Non-Interference
Uses an isolated temporary SQLite database so real user data is untouched.
"""

import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))

import chess
from modules.chess_engine import ChessSessionManager
from modules.context import ConversationContext
from modules.router import match_deterministic_intent


def run_phase1_chess_tests():
    tmp_dir = tempfile.mkdtemp(prefix="vision_chess_test_")
    db_path = os.path.join(tmp_dir, "test_vision_memory.db")

    try:
        # 1. Start game & play multi-turn moves (SAN + coordinate + spoken)
        mgr = ChessSessionManager(db_path=db_path)
        start = mgr.start_new_game(user_color="white")
        assert start["ok"] and start["turn"] == "white"

        r1 = mgr.apply_move("e4", auto_reply=True)
        assert r1["ok"] and r1["user_move_san"] == "e4" and r1["vision_move_san"] is not None
        assert r1["turn"] == "white"

        # Coordinate notation ('g1 to f3')
        r2 = mgr.apply_move("g1 to f3", auto_reply=True)
        assert r2["ok"] and r2["user_move_san"] == "Nf3" and r2["vision_move_san"] is not None

        # 2. Illegal move rejection preserves board state
        fen_before = mgr.get_status()["fen"]
        bad = mgr.apply_move("e4", auto_reply=True)  # e4 pawn already moved
        assert not bad["ok"] and bad["status"] == "illegal_move"
        assert mgr.get_status()["fen"] == fen_before

        # 3. Persistence across simulated restart (new manager instance)
        mgr_restarted = ChessSessionManager(db_path=db_path)
        st = mgr_restarted.get_status()
        assert st["active"] is True
        assert st["fen"] == fen_before
        assert len(st["moves"]) == 4  # 2 user moves + 2 Vision replies
        assert st["moves"][0]["san"] == "e4"
        assert st["moves"][2]["san"] == "Nf3"
        assert st["turn"] == "White"

        # 4. Suggest move strictly from current board
        sug = mgr_restarted.suggest_move()
        assert sug["ok"] and sug["turn"] == "White"
        b_check = chess.Board(st["fen"])
        assert chess.Move.from_uci(sug["suggested_uci"]) in b_check.legal_moves

        # 5. Ambiguous move asks for clarification instead of guessing
        # Set up a position where two knights can move to d2: White knights on f3 and b1
        mgr2 = ChessSessionManager(db_path=os.path.join(tmp_dir, "ambig.db"))
        mgr2.start_new_game(user_color="white")
        assert mgr2.apply_move("d4", auto_reply=False)["ok"]
        assert mgr2.apply_move("d5", auto_reply=False)["ok"]
        assert mgr2.apply_move("Nf3", auto_reply=False)["ok"]
        assert mgr2.apply_move("Nf6", auto_reply=False)["ok"]
        # Now both Nb1 and Nf3 can move to d2!
        amb = mgr2.apply_move("Nd2", auto_reply=False)
        assert not amb["ok"] and amb["status"] == "ambiguous_move"
        # Disambiguated SAN succeeds
        ok_disamb = mgr2.apply_move("Nbd2", auto_reply=False)
        assert ok_disamb["ok"] and ok_disamb["user_move_san"] == "Nbd2"

        # 6. Checkmate detection & session end
        mgr3 = ChessSessionManager(db_path=os.path.join(tmp_dir, "mate.db"))
        mgr3.start_new_game(user_color="white")
        for mv in ["e4", "e5", "Qh5", "Nc6", "Bc4", "Nf6"]:
            res = mgr3.apply_move(mv, auto_reply=False)
            assert res["ok"] and not res["game_over"]
        mate = mgr3.apply_move("Qxf7#", auto_reply=False)
        assert mate["ok"] and mate["game_over"] is True
        assert mate["result"] == "1-0" and mate["termination"] == "checkmate"
        assert mgr3.has_active_game() is False

        # 7. Router integration & non-interference with normal chat/commands
        ctx = ConversationContext()
        import modules.router as router
        orig_active_fn = router._is_chess_active
        try:
            router._is_chess_active = lambda: True
            assert match_deterministic_intent("e4", ctx) == ("chess_move", {"move": "e4"})
            assert match_deterministic_intent("knight to f3", ctx) == ("chess_move", {"move": "knight to f3"})
            assert match_deterministic_intent("whose turn is it", ctx)[0] == "chess_status"
            assert match_deterministic_intent("suggest a move", ctx)[0] == "chess_suggest"
            # Normal chat & commands must NOT be hijacked
            assert match_deterministic_intent("What is gravity?", ctx)[0] == "chat"
            assert match_deterministic_intent("Open Chrome", ctx) == ("open_app", {"app": "chrome"})
            assert match_deterministic_intent("Remember that I prefer Free Fire over BGMI", ctx)[0] == "save_preference"
        finally:
            router._is_chess_active = orig_active_fn

        print("[SUCCESS] All Phase 1 Chess & Routing tests PASSED!")
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


if __name__ == "__main__":
    run_phase1_chess_tests()
