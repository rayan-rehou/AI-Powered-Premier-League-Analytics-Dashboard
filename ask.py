import re
import sqlite3

import pandas as pd
from openai import OpenAI

MODEL = "gpt-6-luna" # small, cheap OpenAI model

# the AI never sees our data, only this description of the table, so it knows which columns it can use
SCHEMA = """
Table: matches (one row per Premier League match this season)
- Date      TEXT     match date as YYYY-MM-DD
- HomeTeam  TEXT     home club name, e.g. 'Arsenal', 'Man United', 'Nott'm Forest'
- AwayTeam  TEXT     away club name
- FTHG      INTEGER  full-time home goals
- FTAG      INTEGER  full-time away goals
"""

INSTRUCTIONS = f"""You turn football questions into ONE SQLite query.
{SCHEMA}
Rules:
- Answer with the SQL only: no explanation, no ``` marks.
- Only write a SELECT (or WITH ... SELECT) query. Never change the data.
- Give the result columns clear names with AS, e.g. AS "Goals scored".
- Use only the team names that are in the table (the team list is given below).
- If the question can't be answered from this table, answer exactly: NOT_POSSIBLE
"""


def get_teams(): # the list of club names, so the AI writes 'Man United' and not 'Manchester United'
    connection = sqlite3.connect("football.db")
    try:
        teams = pd.read_sql_query("SELECT DISTINCT HomeTeam AS team FROM matches ORDER BY team", connection)
    finally:
        connection.close()
    return ", ".join(teams["team"])


def question_to_sql(question, api_key): # step 1: the AI writes the SQL
    client = OpenAI(api_key=api_key)
    response = client.chat.completions.create(
        model=MODEL,
        messages=[
            {"role": "system", "content": INSTRUCTIONS + "\nTeams: " + get_teams()},
            {"role": "user", "content": question},
        ],
    )
    sql = response.choices[0].message.content.strip()
    return sql.strip("`").removeprefix("sql").strip() # removes ``` marks in case the AI adds them anyway


def is_safe(sql): # step 2: we check the SQL ourselves before running it (never trust AI output blindly)
    lowered = sql.lower()
    starts_ok = lowered.startswith("select") or lowered.startswith("with")
    one_statement = ";" not in sql.rstrip(";") # blocks "SELECT ...; DROP TABLE ..."
    no_writes = not re.search(r"\b(insert|update|delete|drop|alter|create|replace|attach|pragma)\b", lowered)
    return starts_ok and one_statement and no_writes


def run_sql(sql): # step 3: run it on a READ-ONLY connection, so even a bad query can't change football.db
    connection = sqlite3.connect("file:football.db?mode=ro", uri=True)
    try:
        return pd.read_sql_query(sql, connection)
    finally:
        connection.close()


def ask_stats(question, api_key): # the one function app.py calls: question in, (sql, table, error) out
    try:
        sql = question_to_sql(question, api_key)
    except Exception: # OpenAI said no: spend limit reached, bad key, or no internet
        return None, None, "The AI is unavailable right now. Try again later."

    if sql == "NOT_POSSIBLE":
        return None, None, "I can only answer questions about this season's match results and goals."
    if not is_safe(sql):
        return sql, None, "That query wasn't safe to run, so I skipped it. Try asking another way."

    try:
        return sql, run_sql(sql), None
    except Exception: # the AI wrote SQL that doesn't work
        return sql, None, "I couldn't answer that one. Try asking it a different way."
