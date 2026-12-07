import os
import sqlite3

# Секрет читается из переменной окружения, а не хранится в коде.
API_TOKEN = os.environ.get('NOTES_API_TOKEN', '')


def find_note(conn, title):
    query = "SELECT body FROM notes WHERE title = ?"
    return conn.execute(query, (title,)).fetchone()
