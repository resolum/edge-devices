import json, sqlite3, urllib.request
from pathlib import Path

def provision(base_url: str, token: str, database: str) -> str:
    request=urllib.request.Request(base_url.rstrip("/")+"/api/v1/edge/provision",
        data=json.dumps({"provisioningToken":token}).encode(), headers={"Content-Type":"application/json"}, method="POST")
    with urllib.request.urlopen(request, timeout=10) as response: credential=json.load(response)["credential"]
    path=Path(database)
    with sqlite3.connect(path) as db:
        db.execute("create table if not exists edge_identity (id integer primary key check(id=1), credential text not null, provisioned_at text not null default current_timestamp)")
        db.execute("insert into edge_identity(id,credential) values(1,?) on conflict(id) do update set credential=excluded.credential, provisioned_at=current_timestamp",(credential,))
    return credential

def stored_credential(database: str) -> str | None:
    if not Path(database).exists(): return None
    with sqlite3.connect(database) as db:
        try: row=db.execute("select credential from edge_identity where id=1").fetchone()
        except sqlite3.OperationalError: return None
    return row[0] if row else None
