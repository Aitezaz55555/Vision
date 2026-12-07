"""
VISION AI - Persistent Chess Engine & Game State Manager
Backed by python-chess and SQLite (data/vision_memory.db) so that every move,
turn order, board FEN, and chronological SAN/UCI history persists across turns
and application restarts.
"""

import json
import os
import re
import sqlite3
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple

import chess

from modules.memory_db import DB_PATH, _get_connection

_chess_lock = threading.RLock()

# Piece-square & material evaluation tables (centipawns, from White's perspective)
_PIECE_VALUES = {
    chess.PAWN: 100,
    chess.KNIGHT: 320,
    chess.BISHOP: 330,
    chess.ROOK: 500,
    chess.QUEEN: 900,
    chess.KING: 20000,
}

_PAWN_PST = [
    0,  0,  0,  0,  0,  0,  0,  0,
    5, 10, 10,-20,-20, 10, 10,  5,
    5, -5,-10,  0,  0,-10, -5,  5,
    0,  0,  0, 20, 20,  0,  0,  0,
    5,  5, 10, 25, 25, 10,  5,  5,
    10, 10, 20, 30, 30, 20, 10, 10,
    50, 50, 50, 50, 50, 50, 50, 50,
    0,  0,  0,  0,  0,  0,  0,  0,
]

_KNIGHT_PST = [
    -50,-40,-30,-30,-30,-30,-40,-50,
    -40,-20,  0,  5,  5,  0,-20,-40,
    -30,  5, 10, 15, 15, 10,  5,-30,
    -30,  0, 15, 20, 20, 15,  0,-30,
    -30,  5, 15, 20, 20, 15,  5,-30,
    -30,  0, 10, 15, 15, 10,  0,-30,
    -40,-20,  0,  0,  0,  0,-20,-40,
    -50,-40,-30,-30,-30,-30,-40,-50,
]

_BISHOP_PST = [
    -20,-10,-10,-10,-10,-10,-10,-20,
    -10,  5,  0,  0,  0,  0,  5,-10,
    -10, 10, 10, 10, 10, 10, 10,-10,
    -10,  0, 10, 10, 10, 10,  0,-10,
    -10,  5,  5, 10, 10,  5,  5,-10,
    -10,  0,  5, 10, 10,  5,  0,-10,
    -10,  0,  0,  0,  0,  0,  0,-10,
    -20,-10,-10,-10,-10,-10,-10,-20,
]

_SPOKEN_PIECE_MAP = {
    "knight": "N",
    "night": "N",
    "horse": "N",
    "bishop": "B",
    "rook": "R",
    "castle": "R",
    "queen": "Q",
    "king": "K",
    "pawn": "",
}


def init_chess_db(db_path: Optional[str] = None):
    """Initialize persistent chess tables in SQLite."""
    with _chess_lock:
        conn = _get_connection(db_path)
        try:
            with conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS chess_games (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        status TEXT NOT NULL DEFAULT 'active',
                        user_color TEXT NOT NULL DEFAULT 'white',
                        vision_color TEXT NOT NULL DEFAULT 'black',
                        current_fen TEXT NOT NULL,
                        result TEXT DEFAULT '*',
                        termination TEXT DEFAULT '',
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                    );
                """)
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS chess_moves (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        game_id INTEGER NOT NULL,
                        ply INTEGER NOT NULL,
                        turn_color TEXT NOT NULL,
                        san TEXT NOT NULL,
                        uci TEXT NOT NULL,
                        fen_after TEXT NOT NULL,
                        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                        FOREIGN KEY(game_id) REFERENCES chess_games(id) ON DELETE CASCADE
                    );
                """)
                conn.execute("CREATE INDEX IF NOT EXISTS idx_chess_games_status ON chess_games(status);")
                conn.execute("CREATE INDEX IF NOT EXISTS idx_chess_moves_game_ply ON chess_moves(game_id, ply);")
        finally:
            conn.close()


def _evaluate_board(board: chess.Board) -> int:
    """Static evaluation in centipawns from White's perspective."""
    if board.is_checkmate():
        return -99999 if board.turn == chess.WHITE else 99999
    if board.is_stalemate() or board.is_insufficient_material() or board.can_claim_fifty_moves():
        return 0

    score = 0
    for sq, piece in board.piece_map().items():
        val = _PIECE_VALUES.get(piece.piece_type, 0)
        pst_idx = sq if piece.color == chess.WHITE else chess.square_mirror(sq)
        pst = 0
        if piece.piece_type == chess.PAWN:
            pst = _PAWN_PST[pst_idx]
        elif piece.piece_type == chess.KNIGHT:
            pst = _KNIGHT_PST[pst_idx]
        elif piece.piece_type == chess.BISHOP:
            pst = _BISHOP_PST[pst_idx]

        if piece.color == chess.WHITE:
            score += val + pst
        else:
            score -= val + pst
    return score


def _minimax(board: chess.Board, depth: int, alpha: int, beta: int, maximizing: bool) -> Tuple[int, Optional[chess.Move]]:
    if depth == 0 or board.is_game_over():
        return _evaluate_board(board), None

    legal_moves = list(board.legal_moves)
    # Order captures and checks first for better alpha-beta pruning
    legal_moves.sort(key=lambda m: (board.is_capture(m), board.gives_check(m)), reverse=True)

    best_move: Optional[chess.Move] = legal_moves[0] if legal_moves else None

    if maximizing:
        max_eval = -10**9
        for move in legal_moves:
            board.push(move)
            ev, _ = _minimax(board, depth - 1, alpha, beta, False)
            board.pop()
            if ev > max_eval:
                max_eval = ev
                best_move = move
            alpha = max(alpha, ev)
            if beta <= alpha:
                break
        return max_eval, best_move
    else:
        min_eval = 10**9
        for move in legal_moves:
            board.push(move)
            ev, _ = _minimax(board, depth - 1, alpha, beta, True)
            board.pop()
            if ev < min_eval:
                min_eval = ev
                best_move = move
            beta = min(beta, ev)
            if beta <= alpha:
                break
        return min_eval, best_move


def choose_best_move(board: chess.Board, depth: int = 2) -> Optional[chess.Move]:
    """Selects a legal move directly from the current board state."""
    if board.is_game_over():
        return None
    _, move = _minimax(board, depth, -10**9, 10**9, board.turn == chess.WHITE)
    return move


def normalize_spoken_move(raw_text: str) -> str:
    """
    Converts natural-language / coordinate / SAN move text into a candidate SAN or UCI string.
    Examples:
      'e2 to e4' -> 'e2e4'
      'knight to f3' -> 'Nf3'
      'castle kingside' -> 'O-O'
      'Nc3' -> 'Nc3'
    """
    t = (raw_text or "").strip()
    t = re.sub(r"^(?:i\s+play|play|my\s+move\s+is|move|chess\s+move)\s+", "", t, flags=re.I).strip()
    t = t.rstrip(" .!?,;")

    low = t.lower()
    if re.search(r"\b(?:castle\s+king\s*side|short\s+castle|kingside\s+castle)\b", low) or low in ("o-o", "0-0"):
        return "O-O"
    if re.search(r"\b(?:castle\s+queen\s*side|long\s+castle|queenside\s+castle)\b", low) or low in ("o-o-o", "0-0-0"):
        return "O-O-O"

    # Coordinate notation with optional 'to' or dash: 'e2 to e4', 'e2-e4', 'e7 e8 q'
    m_coord = re.match(r"^([a-h][1-8])\s*(?:to|-|\s)?\s*([a-h][1-8])\s*([qrbn])?$", low)
    if m_coord:
        return f"{m_coord.group(1)}{m_coord.group(2)}{m_coord.group(3) or ''}"

    # Spoken piece move: 'knight to f3', 'bishop takes c4', 'pawn to e4'
    m_spoken = re.match(
        r"^(knight|night|horse|bishop|rook|castle|queen|king|pawn)\s+(?:to\s+|on\s+|takes\s+|captures\s+|x\s+)?([a-h][1-8])$",
        low,
    )
    if m_spoken:
        piece_sym = _SPOKEN_PIECE_MAP[m_spoken.group(1)]
        takes = "x" if re.search(r"\b(?:takes|captures)\b", low) else ""
        if not piece_sym and takes:
            # Pawn capture without source file is ambiguous
            return t
        return f"{piece_sym}{takes}{m_spoken.group(2)}"

    return t


class ChessSessionManager:
    """
    Persistent chess session manager backed by SQLite + python-chess.
    Maintains authoritative board position, full chronological move history,
    turn order, and game lifecycle across application restarts.
    """

    def __init__(self, db_path: Optional[str] = None):
        self.db_path = db_path or DB_PATH
        init_chess_db(self.db_path)

    def _get_active_row(self, conn: sqlite3.Connection) -> Optional[sqlite3.Row]:
        return conn.execute(
            "SELECT * FROM chess_games WHERE status = 'active' ORDER BY id DESC LIMIT 1;"
        ).fetchone()

    def has_active_game(self) -> bool:
        with _chess_lock:
            conn = _get_connection(self.db_path)
            try:
                return self._get_active_row(conn) is not None
            finally:
                conn.close()

    def _load_board_and_moves(self, conn: sqlite3.Connection, game_row: sqlite3.Row) -> Tuple[chess.Board, List[Dict[str, Any]]]:
        moves_rows = conn.execute(
            "SELECT * FROM chess_moves WHERE game_id = ? ORDER BY ply ASC;",
            (game_row["id"],),
        ).fetchall()

        board = chess.Board()
        history: List[Dict[str, Any]] = []
        for mr in moves_rows:
            mv = chess.Move.from_uci(mr["uci"])
            if mv not in board.legal_moves:
                raise ValueError(f"Corrupted move history at ply {mr['ply']}: {mr['uci']}")
            board.push(mv)
            history.append(dict(mr))

        if board.fen() != game_row["current_fen"]:
            # Re-verify board from authoritative move log
            board_from_fen = chess.Board(game_row["current_fen"])
            if board_from_fen.board_fen() != board.board_fen():
                raise ValueError("Board FEN mismatch against chronological move history.")

        return board, history

    def start_new_game(self, user_color: str = "white") -> Dict[str, Any]:
        """Abandon any prior active game and start a fresh standard chess match."""
        uc = "black" if str(user_color).lower().strip() == "black" else "white"
        vc = "white" if uc == "black" else "black"

        with _chess_lock:
            conn = _get_connection(self.db_path)
            try:
                with conn:
                    conn.execute(
                        "UPDATE chess_games SET status = 'abandoned', termination = 'new_game_started', updated_at = CURRENT_TIMESTAMP WHERE status = 'active';"
                    )
                    board = chess.Board()
                    cur = conn.execute(
                        """
                        INSERT INTO chess_games (status, user_color, vision_color, current_fen)
                        VALUES ('active', ?, ?, ?);
                        """,
                        (uc, vc, board.fen()),
                    )
                    game_id = cur.lastrowid

                    vision_opening = None
                    if vc == "white":
                        mv = choose_best_move(board, depth=2)
                        if mv:
                            san = board.san(mv)
                            board.push(mv)
                            conn.execute(
                                """
                                INSERT INTO chess_moves (game_id, ply, turn_color, san, uci, fen_after)
                                VALUES (?, 1, 'white', ?, ?, ?);
                                """,
                                (game_id, san, mv.uci(), board.fen()),
                            )
                            conn.execute(
                                "UPDATE chess_games SET current_fen = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                                (board.fen(), game_id),
                            )
                            vision_opening = san

                return {
                    "ok": True,
                    "game_id": game_id,
                    "user_color": uc,
                    "vision_color": vc,
                    "turn": "white" if board.turn == chess.WHITE else "black",
                    "fen": board.fen(),
                    "vision_opening_move": vision_opening,
                }
            finally:
                conn.close()

    def _parse_move_strict(self, board: chess.Board, move_str: str) -> Tuple[Optional[chess.Move], str]:
        """
        Parse SAN or UCI coordinate move against the current board.
        Returns (move, error_reason). Never guesses on ambiguity.
        """
        candidate = normalize_spoken_move(move_str)
        if not candidate:
            return None, "uncertain"

        # 1. Try SAN
        try:
            mv = board.parse_san(candidate)
            return mv, ""
        except chess.AmbiguousMoveError:
            return None, "ambiguous"
        except chess.IllegalMoveError:
            return None, "illegal"
        except chess.InvalidMoveError:
            pass

        # 2. Try UCI coordinate notation (e.g., e2e4, e7e8q)
        uci_cand = candidate.lower().replace(" ", "")
        if re.match(r"^[a-h][1-8][a-h][1-8][qrbn]?$", uci_cand):
            try:
                mv = chess.Move.from_uci(uci_cand)
                if mv in board.legal_moves:
                    return mv, ""
                return None, "illegal"
            except ValueError:
                return None, "invalid"

        return None, "invalid"

    def _check_game_over(self, board: chess.Board) -> Tuple[bool, str, str]:
        if not board.is_game_over(claim_draw=True):
            return False, "*", ""
        outcome = board.outcome(claim_draw=True)
        if outcome is None:
            return True, "1/2-1/2", "draw"
        term = outcome.termination.name.lower()
        return True, outcome.result(), term

    def apply_move(self, move_text: str, auto_reply: bool = True) -> Dict[str, Any]:
        """
        Validate and apply a move to the active game, persist to SQLite,
        and optionally generate Vision's deterministic reply move.
        """
        with _chess_lock:
            conn = _get_connection(self.db_path)
            try:
                row = self._get_active_row(conn)
                if row is None:
                    return {
                        "ok": False,
                        "status": "no_active_game",
                        "message": "There is no active chess game right now, Sir. Would you like to start a new game?",
                    }

                try:
                    board, history = self._load_board_and_moves(conn, row)
                except ValueError as e:
                    return {
                        "ok": False,
                        "status": "uncertain_board",
                        "message": f"The saved board state appears uncertain ({e}). Please clarify if you want to inspect the history or start a new game.",
                    }

                turn_name = "white" if board.turn == chess.WHITE else "black"
                mv, err = self._parse_move_strict(board, move_text)
                if mv is None:
                    if err == "ambiguous":
                        return {
                            "ok": False,
                            "status": "ambiguous_move",
                            "turn": turn_name,
                            "message": f"'{move_text}' is ambiguous on the current board because multiple pieces can move there. Please specify the starting file or square (e.g., coordinate notation like g1f3).",
                        }
                    if err == "illegal":
                        return {
                            "ok": False,
                            "status": "illegal_move",
                            "turn": turn_name,
                            "message": f"'{move_text}' is not a legal move for {turn_name.title()} in the current position. Please provide a valid move.",
                        }
                    return {
                        "ok": False,
                        "status": "invalid_move",
                        "turn": turn_name,
                        "message": f"I could not parse '{move_text}' as a valid chess move in SAN or coordinate notation. Please clarify your move.",
                    }

                user_san = board.san(mv)
                user_uci = mv.uci()
                board.push(mv)
                ply = len(history) + 1

                with conn:
                    conn.execute(
                        """
                        INSERT INTO chess_moves (game_id, ply, turn_color, san, uci, fen_after)
                        VALUES (?, ?, ?, ?, ?, ?);
                        """,
                        (row["id"], ply, turn_name, user_san, user_uci, board.fen()),
                    )

                    over, result, term = self._check_game_over(board)
                    vision_san = None
                    vision_uci = None

                    if over:
                        conn.execute(
                            "UPDATE chess_games SET status = 'finished', current_fen = ?, result = ?, termination = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                            (board.fen(), result, term, row["id"]),
                        )
                    else:
                        if auto_reply:
                            v_turn = "white" if board.turn == chess.WHITE else "black"
                            if v_turn == row["vision_color"]:
                                v_mv = choose_best_move(board, depth=2)
                                if v_mv:
                                    vision_san = board.san(v_mv)
                                    vision_uci = v_mv.uci()
                                    board.push(v_mv)
                                    ply += 1
                                    conn.execute(
                                        """
                                        INSERT INTO chess_moves (game_id, ply, turn_color, san, uci, fen_after)
                                        VALUES (?, ?, ?, ?, ?, ?);
                                        """,
                                        (row["id"], ply, v_turn, vision_san, vision_uci, board.fen()),
                                    )
                                    over, result, term = self._check_game_over(board)

                        new_status = "finished" if over else "active"
                        conn.execute(
                            "UPDATE chess_games SET status = ?, current_fen = ?, result = ?, termination = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                            (new_status, board.fen(), result, term, row["id"]),
                        )

                next_turn = "white" if board.turn == chess.WHITE else "black"
                return {
                    "ok": True,
                    "status": "game_over" if over else "moved",
                    "user_move_san": user_san,
                    "user_move_uci": user_uci,
                    "vision_move_san": vision_san,
                    "vision_move_uci": vision_uci,
                    "turn": next_turn,
                    "fen": board.fen(),
                    "in_check": board.is_check(),
                    "game_over": over,
                    "result": result,
                    "termination": term,
                    "move_count": ply,
                }
            finally:
                conn.close()

    def suggest_move(self) -> Dict[str, Any]:
        """Suggest a legal move strictly from the current persisted board position."""
        with _chess_lock:
            conn = _get_connection(self.db_path)
            try:
                row = self._get_active_row(conn)
                if row is None:
                    return {
                        "ok": False,
                        "status": "no_active_game",
                        "message": "There is no active chess game. Start a new game first, Sir.",
                    }
                board, _ = self._load_board_and_moves(conn, row)
                if board.is_game_over():
                    return {
                        "ok": False,
                        "status": "game_over",
                        "message": "The current chess game has already ended.",
                    }
                mv = choose_best_move(board, depth=2)
                if mv is None:
                    return {"ok": False, "status": "no_move", "message": "No legal moves available."}
                san = board.san(mv)
                turn_name = "White" if board.turn == chess.WHITE else "Black"
                return {
                    "ok": True,
                    "turn": turn_name,
                    "suggested_san": san,
                    "suggested_uci": mv.uci(),
                    "fen": board.fen(),
                }
            finally:
                conn.close()

    def get_status(self) -> Dict[str, Any]:
        """Return full current board, turn order, and chronological move history."""
        with _chess_lock:
            conn = _get_connection(self.db_path)
            try:
                row = self._get_active_row(conn)
                if row is None:
                    return {
                        "ok": True,
                        "active": False,
                        "message": "No active chess game is currently in progress, Sir.",
                    }
                board, history = self._load_board_and_moves(conn, row)
                turn_name = "White" if board.turn == chess.WHITE else "Black"
                san_list = [m["san"] for m in history]
                pgn_moves = []
                for idx in range(0, len(san_list), 2):
                    move_num = idx // 2 + 1
                    w = san_list[idx]
                    b = san_list[idx + 1] if idx + 1 < len(san_list) else ""
                    pgn_moves.append(f"{move_num}. {w}" + (f" {b}" if b else ""))
                return {
                    "ok": True,
                    "active": True,
                    "game_id": row["id"],
                    "user_color": row["user_color"],
                    "vision_color": row["vision_color"],
                    "turn": turn_name,
                    "in_check": board.is_check(),
                    "fen": board.fen(),
                    "moves": history,
                    "history_pgn": " ".join(pgn_moves) if pgn_moves else "No moves played yet.",
                    "board_ascii": str(board),
                }
            finally:
                conn.close()

    def end_game(self, reason: str = "resigned") -> Dict[str, Any]:
        """Explicitly end/resign the active chess session."""
        with _chess_lock:
            conn = _get_connection(self.db_path)
            try:
                row = self._get_active_row(conn)
                if row is None:
                    return {"ok": False, "message": "There is no active chess game to end, Sir."}
                with conn:
                    conn.execute(
                        "UPDATE chess_games SET status = 'finished', termination = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?;",
                        (reason, row["id"]),
                    )
                return {"ok": True, "game_id": row["id"], "message": f"Chess game ended ({reason}), Sir."}
            finally:
                conn.close()


_default_manager: Optional[ChessSessionManager] = None


def get_chess_manager(db_path: Optional[str] = None) -> ChessSessionManager:
    global _default_manager
    if db_path is not None:
        return ChessSessionManager(db_path=db_path)
    if _default_manager is None:
        _default_manager = ChessSessionManager()
    return _default_manager
