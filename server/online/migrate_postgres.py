"""Run with the online service stopped or writes frozen. Requires psycopg[binary].
Set DATABASE_URL securely in the shell; never commit credentials.
Target must be empty. No source changes; no public export endpoint.
"""
import os
import sqlite3
from pathlib import Path
import psycopg
from psycopg import sql

TABLES = ('users','links','blocks','messages','limits','chat_groups','group_members','group_messages','group_bots')
def main():
    path = Path(os.environ.get('DATA_DIR', os.environ.get('RAILWAY_VOLUME_MOUNT_PATH','./data'))) / 'online.sqlite3'
    with sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True) as src, psycopg.connect(os.environ['DATABASE_URL']) as dst:
        src.execute('BEGIN')
        if src.execute('PRAGMA integrity_check').fetchone()[0] != 'ok':
            raise RuntimeError('Source integrity check failed')
        with dst.cursor() as cur:
            cur.execute('SET LOCAL search_path TO mio_online')
            for table in TABLES:
                cur.execute(sql.SQL('LOCK TABLE {} IN ACCESS EXCLUSIVE MODE').format(sql.Identifier(table)))
            for table in TABLES:
                cur.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table)))
                if cur.fetchone()[0]:
                    raise RuntimeError('Target not empty: '+table)
            for table in TABLES:
                rows = src.execute('SELECT * FROM '+table)
                columns = [d[0] for d in rows.description]
                query = sql.SQL('INSERT INTO {} ({}) VALUES ({})').format(sql.Identifier(table),sql.SQL(',').join(map(sql.Identifier,columns)),sql.SQL(',').join(sql.Placeholder() for _ in columns))
                count = 0
                while batch := rows.fetchmany(100):
                    cur.executemany(query,batch)
                    count += len(batch)
                cur.execute(sql.SQL('SELECT count(*) FROM {}').format(sql.Identifier(table)))
                if cur.fetchone()[0] != count:
                    raise RuntimeError('Count mismatch: '+table)
                print(table, count)
            for table in ('messages','group_messages'):
                cur.execute('SELECT pg_get_serial_sequence(%s,%s)',('mio_online.'+table,'id'))
                seq = cur.fetchone()[0]
                cur.execute(sql.SQL('SELECT coalesce(max(id),0) FROM {}').format(sql.Identifier(table)))
                highest = cur.fetchone()[0]
                cur.execute('SELECT setval(%s::regclass,%s,%s)',(seq,max(1,highest),highest>0))
        dst.commit()
if __name__ == '__main__':
    main()
