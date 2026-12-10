import sqlite3
from datetime import datetime

DB_NAME = "lost_and_found.db"


def get_db_connection():
    conn = sqlite3.connect(DB_NAME)
    conn.row_factory = sqlite3.Row
    return conn


def init_db():
    conn = get_db_connection()
    cursor = conn.cursor()

    # 1. Users table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            full_name TEXT NOT NULL,
            email TEXT UNIQUE NOT NULL,
            phone TEXT NOT NULL,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )
    """)

    # 2. Items table (stores both 'lost' and 'found' reports + AI features)
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            report_type TEXT NOT NULL,          -- 'lost' or 'found'
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            description TEXT NOT NULL,
            location TEXT NOT NULL,
            event_time TEXT NOT NULL,           -- ISO format datetime string
            image_filename TEXT,
            ai_color_signature TEXT,            -- Extracted RGB/color profile
            verification_question TEXT,         -- Secret question set by finder/owner
            verification_answer TEXT,           -- Expected answer for ownership check
            status TEXT DEFAULT 'open',         -- 'open', 'matched', 'recovered'
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    # 3. Matches & Verification table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lost_item_id INTEGER NOT NULL,
            found_item_id INTEGER NOT NULL,
            similarity_score REAL NOT NULL,
            match_reasons TEXT NOT NULL,
            claimant_answer TEXT,
            verification_status TEXT DEFAULT 'pending', -- 'pending', 'verified', 'rejected', 'recovered'
            created_at TEXT NOT NULL,
            FOREIGN KEY (lost_item_id) REFERENCES items (id),
            FOREIGN KEY (found_item_id) REFERENCES items (id)
        )
    """)

    # 4. Notifications table
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL,
            message TEXT NOT NULL,
            link TEXT,
            is_read INTEGER DEFAULT 0,
            created_at TEXT NOT NULL,
            FOREIGN KEY (user_id) REFERENCES users (id)
        )
    """)

    conn.commit()
    conn.close()
    print("Database initialized successfully!")


if __name__ == "__main__":
    init_db()