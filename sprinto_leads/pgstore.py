"""Postgres storage for the feedback loop: works with Supabase or Neon (both are plain Postgres).
Set DATABASE_URL and the before/after pairs and lessons live in three tables instead of feedback.json:

    feedback_records   one row per review: action, disagreement, before/after text, the full record as JSONB
    feedback_lessons   the lessons drawn from them, with their support count
    feedback_meta      the lessons version (drafts written with an older version get redrafted)

The tables are created on first use. If they are empty and a feedback.json exists, it is imported once."""
import json

import psycopg
from psycopg.types.json import Jsonb

SCHEMA = """
create table if not exists feedback_records (
    id text primary key, at timestamptz not null, lead_id text, company text, action text not null,
    rung int, disagreement real, before jsonb, after jsonb, record jsonb not null);
create index if not exists feedback_records_rung on feedback_records (rung, action);
create table if not exists feedback_lessons (
    id text primary key, rule text not null, part text, support int not null default 1,
    updated timestamptz, lesson jsonb not null);
create table if not exists feedback_meta (key text primary key, value jsonb not null);
"""


def redact_url(url: str) -> str:
    """postgresql://user:SECRET@host/db -> postgresql://user:***@host/db, for logs and errors."""
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        cred, host = rest.rsplit("@", 1)
        return f"{scheme}://{cred.split(':', 1)[0]}:***@{host}"
    return url


class PgBackend:
    def __init__(self, url: str):
        self.url = url
        try:
            with self._conn() as c:
                c.execute(SCHEMA)
        except psycopg.Error as e:
            raise RuntimeError(f"cannot reach the feedback database ({redact_url(url)}): "
                               f"{str(e).replace(url, redact_url(url))[:300]}") from None

    def _conn(self):
        # short-lived connections: Supabase's pooler and Neon's autosuspend both prefer it to one long-lived one
        return psycopg.connect(self.url, connect_timeout=15, autocommit=False)

    def load(self) -> dict | None:
        with self._conn() as c:
            recs = [r[0] for r in c.execute("select record from feedback_records order by at")]
            lessons = [r[0] for r in c.execute("select lesson from feedback_lessons order by support desc, updated desc")]
            v = c.execute("select value from feedback_meta where key = 'version'").fetchone()
        if not recs and not lessons and v is None:
            return None
        return {"version": int(v[0]) if v else 0, "records": recs, "lessons": lessons}

    def save(self, data: dict):
        """Write the whole store in one transaction: upsert what is there, delete what is gone."""
        recs, lessons = data["records"], data["lessons"]
        with self._conn() as c, c.transaction():
            for r in recs:
                c.execute(
                    """insert into feedback_records (id, at, lead_id, company, action, rung, disagreement, before, after, record)
                       values (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                       on conflict (id) do update set action = excluded.action, disagreement = excluded.disagreement,
                         before = excluded.before, after = excluded.after, record = excluded.record""",
                    (r["id"], r["at"], r.get("lead_id"), r.get("company"), r["action"], r.get("rung"),
                     r.get("disagreement"), Jsonb(r.get("before")), Jsonb(r.get("after")), Jsonb(r)))
            c.execute("delete from feedback_records where not (id = any(%s))", ([r["id"] for r in recs],))
            for l in lessons:
                c.execute(
                    """insert into feedback_lessons (id, rule, part, support, updated, lesson) values (%s, %s, %s, %s, %s, %s)
                       on conflict (id) do update set rule = excluded.rule, part = excluded.part,
                         support = excluded.support, updated = excluded.updated, lesson = excluded.lesson""",
                    (l["id"], l["rule"], l.get("part"), l.get("support", 1), l.get("updated"), Jsonb(l)))
            c.execute("delete from feedback_lessons where not (id = any(%s))", ([l["id"] for l in lessons],))
            c.execute("""insert into feedback_meta (key, value) values ('version', %s)
                         on conflict (key) do update set value = excluded.value""", (Jsonb(data["version"]),))


def import_file(backend: PgBackend, path) -> dict | None:
    if not path.exists():
        return None
    data = json.loads(path.read_text())
    backend.save(data)
    return data
