import sqlite3
from pathlib import Path
DB = Path(__file__).resolve().parent.parent / 'data' / 'kano.db'
def people():
    return sqlite3.connect(DB).execute('select count(*) from search_person').fetchone()[0]
